"""
One-time batch script to harvest FPL community knowledge via SERP API.

Usage:
    python scripts/harvest_fpl_knowledge.py [--phase knowledge|reliability|both]

Phases:
  knowledge   — ~500-600 queries: team breakdowns, player profiles, chip strategy, common mistakes
  reliability — ~150 queries: top-150 player injury/absence history
  both        — run knowledge first, then reliability if budget remains (default)

Requirements:
  SERP_API_KEY env var
  DATABASE_URL env var
  ANTHROPIC_API_KEY env var (for Claude extraction)

Design:
  - Resumable: skips source_query values already in the DB
  - Rate limited: 1-second pause between SERP calls
  - Claude extracts structured JSON from SERP snippets
"""

import os
import sys
import json
import time
import logging
import argparse
import psycopg2
import requests
from datetime import datetime

# Allow running from repo root
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s')
logger = logging.getLogger(__name__)

SERP_API_KEY = os.getenv('SERP_API_KEY')
DATABASE_URL = os.getenv('DATABASE_URL')
ANTHROPIC_API_KEY = os.getenv('ANTHROPIC_API_KEY')
SERP_API_URL = 'https://serpapi.com/search'
ANTHROPIC_URL = 'https://api.anthropic.com/v1/messages'

PL_TEAMS = [
    'Arsenal', 'Aston Villa', 'Bournemouth', 'Brentford', 'Brighton',
    'Chelsea', 'Crystal Palace', 'Everton', 'Fulham', 'Ipswich',
    'Leicester', 'Liverpool', 'Man City', 'Man Utd', 'Newcastle',
    'Nottm Forest', 'Southampton', 'Spurs', 'West Ham', 'Wolves',
]

CHIP_QUERIES = [
    'FPL wildcard timing best gameweeks 2024-25',
    'FPL triple captain chip strategy 2024-25',
    'FPL bench boost chip when to use 2024-25',
    'FPL free hit chip best time to play 2024-25',
    'FPL chips strategy guide 2024-25 when to use',
    'FPL double gameweek chip strategy',
    'FPL blank gameweek free hit guide',
    'FPL wildcard squad building tips 2024-25',
    'FPL triple captain double gameweek 2024-25',
    'FPL chip timing mistakes to avoid',
    'best FPL chip combinations 2024-25',
    'FPL bench boost squad guide 2024-25',
]

MISTAKES_QUERIES = [
    'most common FPL mistakes experienced managers make',
    'FPL transfer mistakes to avoid 2024-25',
    'FPL captaincy mistakes common errors',
    'FPL chasing points mistakes',
    'FPL reactive transfers why they fail',
    'FPL over-captaining premium players mistake',
    'FPL ignoring fixtures common mistake',
    'FPL price rises how to plan transfers',
    'FPL rotation risk how to handle',
    'FPL differential picks when to take punts',
    'FPL team balance mistakes too many players one team',
    'FPL template vs differential strategy 2024-25',
]

TOP_PLAYER_QUERIES = [
    # Premium attacking assets
    'Erling Haaland FPL 2024-25 fixtures analysis',
    'Mohamed Salah FPL tips 2024-25',
    'Cole Palmer FPL 2024-25 value analysis',
    'Alexander Isak FPL 2024-25 fixtures',
    'Bukayo Saka FPL analysis 2024-25',
    'Bryan Mbeumo FPL 2024-25',
    'Ollie Watkins FPL 2024-25 form',
    'Son Heung-min FPL tips 2024-25',
    'Dominic Solanke FPL 2024-25',
    'Chris Wood FPL 2024-25',
    # Budget options
    'best FPL budget forwards 2024-25 under £6m',
    'best FPL budget midfielders 2024-25 under £6m',
    'FPL differential picks 2024-25 low ownership',
    'FPL cheap defenders who score goals 2024-25',
    'best FPL value picks 2024-25',
    # Defenders
    'Trent Alexander-Arnold FPL 2024-25',
    'Pedro Porro FPL 2024-25 analysis',
    'Joao Pedro FPL 2024-25',
    'Fabian Hurzeler Brighton FPL tactics',
    'best FPL attacking defenders 2024-25',
    # Goalkeepers
    'best FPL goalkeepers 2024-25 value picks',
    'David Raya FPL 2024-25',
    'Nick Pope FPL 2024-25',
    'Matz Sels FPL 2024-25',
    # Midfielders
    'Jarrod Bowen FPL 2024-25',
    'Morgan Rogers FPL 2024-25',
    'Phil Foden FPL 2024-25 form',
    'Marcus Rashford FPL 2024-25',
    'Yoane Wissa FPL 2024-25',
    'James Maddison FPL tips 2024-25',
]


def _get_db_conn():
    return psycopg2.connect(DATABASE_URL, sslmode='require')


def _get_done_queries() -> set:
    """Return set of source_query values already in fpl_knowledge."""
    conn = _get_db_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT source_query FROM fpl_knowledge")
            return {row[0] for row in cur.fetchall()}
    finally:
        conn.close()


def _get_done_reliability_players(season: str) -> set:
    """Return set of player_names already in player_reliability for this season."""
    conn = _get_db_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT player_name FROM player_reliability WHERE season = %s", (season,))
            return {row[0] for row in cur.fetchall()}
    finally:
        conn.close()


def _serp_search(query: str, search_type: str = 'google') -> list:
    """Call SERP API and return list of result snippets with URLs."""
    params = {
        'q': query,
        'engine': search_type,
        'api_key': SERP_API_KEY,
        'num': 5,
    }
    resp = requests.get(SERP_API_URL, params=params, timeout=30)
    resp.raise_for_status()
    data = resp.json()

    results = []
    for item in data.get('organic_results', [])[:5]:
        results.append({
            'title': item.get('title', ''),
            'snippet': item.get('snippet', ''),
            'url': item.get('link', ''),
        })
    return results


def _claude_extract_knowledge(query: str, results: list, category_hint: str):
    """Use Claude to extract a structured knowledge entry from SERP results."""
    if not results:
        return None

    snippets = '\n'.join(
        f"- [{r['title']}] {r['snippet']}" for r in results if r['snippet']
    )

    prompt = f"""You are extracting FPL (Fantasy Premier League) knowledge from search results.

Search query: {query}
Category hint: {category_hint}

Search results:
{snippets}

Extract a single concise knowledge entry. Return ONLY valid JSON with these fields:
- "title": short descriptive title (max 60 chars)
- "content": actionable FPL insight or fact (max 300 chars, no fluff)
- "category": one of: team_breakdown, player_profile, chip_strategy, common_mistakes, general

Example:
{{"title": "Salah captaincy fixtures GW28-32", "content": "Salah faces Everton, Brentford, and Fulham across GW28-32 — all bottom-half defences. High captaincy priority during this run.", "category": "player_profile"}}

Return ONLY the JSON object, no explanation."""

    headers = {
        'x-api-key': ANTHROPIC_API_KEY,
        'anthropic-version': '2023-06-01',
        'content-type': 'application/json',
    }
    body = {
        'model': 'claude-haiku-4-5-20251001',
        'max_tokens': 256,
        'messages': [{'role': 'user', 'content': prompt}],
    }
    resp = requests.post(ANTHROPIC_URL, headers=headers, json=body, timeout=30)
    resp.raise_for_status()
    text = resp.json()['content'][0]['text'].strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Try to extract JSON from response if Claude added surrounding text
        import re
        match = re.search(r'\{.*\}', text, re.DOTALL)
        if match:
            return json.loads(match.group())
        return None


def _claude_extract_reliability(player_name: str, results: list):
    """Use Claude to extract injury/absence data from SERP results."""
    if not results:
        return None

    snippets = '\n'.join(
        f"- [{r['title']}] {r['snippet']}" for r in results if r['snippet']
    )

    prompt = f"""Extract injury and availability data for FPL player: {player_name}
Season: 2024-25 Premier League

Search results:
{snippets}

Return ONLY valid JSON with:
- "injury_count": number of distinct injury/illness incidents this season (integer, 0 if none found)
- "absence_gws": estimated gameweeks missed due to injury/suspension this season (integer, 0 if none)
- "notes": brief summary of injury history (max 200 chars, empty string if none)

Return ONLY the JSON object."""

    headers = {
        'x-api-key': ANTHROPIC_API_KEY,
        'anthropic-version': '2023-06-01',
        'content-type': 'application/json',
    }
    body = {
        'model': 'claude-haiku-4-5-20251001',
        'max_tokens': 128,
        'messages': [{'role': 'user', 'content': prompt}],
    }
    resp = requests.post(ANTHROPIC_URL, headers=headers, json=body, timeout=30)
    resp.raise_for_status()
    text = resp.json()['content'][0]['text'].strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        import re
        match = re.search(r'\{.*\}', text, re.DOTALL)
        if match:
            return json.loads(match.group())
        return None


def _insert_knowledge(entry: dict, source_query: str, source_url: str):
    conn = _get_db_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO fpl_knowledge (category, title, content, source_url, source_query, fetched_at)
                VALUES (%s, %s, %s, %s, %s, NOW())
                ON CONFLICT (source_query) DO NOTHING
            """, (entry['category'], entry['title'], entry['content'][:300], source_url, source_query))
        conn.commit()
    finally:
        conn.close()


def _insert_reliability(player_name: str, season: str, data: dict):
    absence_gws = min(max(int(data.get('absence_gws', 0)), 0), 38)
    reliability_score = round(max(0.0, min(1.0, 1 - absence_gws / 38)), 4)
    conn = _get_db_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO player_reliability (player_name, season, injury_count, absence_gws, reliability_score, notes, fetched_at)
                VALUES (%s, %s, %s, %s, %s, %s, NOW())
                ON CONFLICT (player_name, season) DO UPDATE SET
                    injury_count = EXCLUDED.injury_count,
                    absence_gws = EXCLUDED.absence_gws,
                    reliability_score = EXCLUDED.reliability_score,
                    notes = EXCLUDED.notes,
                    fetched_at = NOW()
            """, (player_name, season, int(data.get('injury_count', 0)), absence_gws, reliability_score, data.get('notes', '')[:200]))
        conn.commit()
    finally:
        conn.close()


def build_all_queries() -> list[tuple[str, str]]:
    """Return list of (query, category_hint) tuples for the knowledge phase."""
    queries = []

    # Team breakdowns
    for team in PL_TEAMS:
        queries.append((f'{team} FPL tips 2024-25 best players to own', 'team_breakdown'))
        queries.append((f'{team} FPL attacking threat fixtures 2024-25', 'team_breakdown'))
        queries.append((f'{team} FPL clean sheet potential 2024-25', 'team_breakdown'))

    # Player profiles
    for q in TOP_PLAYER_QUERIES:
        queries.append((q, 'player_profile'))

    # Chip strategy
    for q in CHIP_QUERIES:
        queries.append((q, 'chip_strategy'))

    # Common mistakes
    for q in MISTAKES_QUERIES:
        queries.append((q, 'common_mistakes'))

    return queries


def get_top_players_from_bootstrap(limit: int = 150) -> list[str]:
    """Fetch top FPL players by ownership from bootstrap-static."""
    try:
        from scripts.fpl_api_client import FPLAPIClient
        bootstrap = FPLAPIClient()._make_request('bootstrap-static') or {}
        elements = bootstrap.get('elements', [])
        sorted_players = sorted(
            elements,
            key=lambda e: float(e.get('selected_by_percent', '0') or '0'),
            reverse=True
        )
        names = []
        for e in sorted_players[:limit]:
            first = e.get('first_name', '')
            last = e.get('second_name', '')
            names.append(f"{first} {last}".strip())
        return names
    except Exception as e:
        logger.error(f"Could not fetch bootstrap players: {e}")
        return []


def estimate_remaining_budget(done_count: int, total_queries: int) -> int:
    """Rough estimate of queries remaining based on starting budget."""
    STARTING_BUDGET = 2000
    return max(0, STARTING_BUDGET - done_count)


def run_knowledge_phase(dry_run: bool = False) -> int:
    """Run the knowledge base harvest. Returns number of queries executed."""
    all_queries = build_all_queries()
    done_queries = _get_done_queries()
    pending = [(q, cat) for q, cat in all_queries if q not in done_queries]

    logger.info(f"Knowledge phase: {len(all_queries)} total queries, {len(done_queries)} already done, {len(pending)} pending")

    if dry_run:
        logger.info("[DRY RUN] Would execute %d queries", len(pending))
        return 0

    executed = 0
    for i, (query, category_hint) in enumerate(pending, 1):
        logger.info(f"[{i}/{len(pending)}] Searching: {query}")
        try:
            results = _serp_search(query)
            if not results:
                logger.warning(f"  No results for: {query}")
                time.sleep(1)
                executed += 1
                continue

            entry = _claude_extract_knowledge(query, results, category_hint)
            if entry and all(k in entry for k in ('title', 'content', 'category')):
                source_url = results[0]['url'] if results else ''
                _insert_knowledge(entry, query, source_url)
                logger.info(f"  Saved [{entry['category']}]: {entry['title']}")
            else:
                logger.warning(f"  Claude returned invalid entry for: {query}")

        except Exception as e:
            logger.error(f"  Error processing '{query}': {e}")

        executed += 1
        time.sleep(1)

    logger.info(f"Knowledge phase complete: {executed} queries executed")
    return executed


def run_reliability_phase(knowledge_executed: int, dry_run: bool = False) -> int:
    """Run the player reliability harvest. Returns number of queries executed."""
    from scripts.utils.infer_season import infer_season
    season = infer_season()

    remaining_budget = estimate_remaining_budget(knowledge_executed, 2000)
    if remaining_budget < 50:
        logger.warning(f"Estimated remaining SERP budget too low ({remaining_budget}). Skipping reliability phase.")
        return 0

    players = get_top_players_from_bootstrap(150)
    if not players:
        logger.error("Could not fetch player list from bootstrap. Skipping reliability phase.")
        return 0

    done_players = _get_done_reliability_players(season)
    pending = [p for p in players if p not in done_players]

    logger.info(f"Reliability phase: {len(players)} total players, {len(done_players)} already done, {len(pending)} pending")
    logger.info(f"Estimated remaining SERP budget: {remaining_budget}")

    if dry_run:
        logger.info("[DRY RUN] Would execute %d queries", len(pending))
        return 0

    executed = 0
    for i, player_name in enumerate(pending, 1):
        if remaining_budget - executed < 10:
            logger.warning(f"Budget nearly exhausted, stopping at player {i}")
            break

        query = f"{player_name} injury history absence 2024-25 Premier League"
        logger.info(f"[{i}/{len(pending)}] Reliability: {player_name}")
        try:
            results = _serp_search(query)
            data = _claude_extract_reliability(player_name, results)
            if data:
                _insert_reliability(player_name, season, data)
                logger.info(f"  Saved: {player_name} — injuries={data.get('injury_count', 0)}, absent_gws={data.get('absence_gws', 0)}")
            else:
                logger.warning(f"  Claude returned invalid data for: {player_name}")
        except Exception as e:
            logger.error(f"  Error processing '{player_name}': {e}")

        executed += 1
        time.sleep(1)

    logger.info(f"Reliability phase complete: {executed} queries executed")
    return executed


def main():
    parser = argparse.ArgumentParser(description='Harvest FPL knowledge via SERP API')
    parser.add_argument('--phase', choices=['knowledge', 'reliability', 'both'], default='both',
                        help='Which phase to run (default: both)')
    parser.add_argument('--dry-run', action='store_true',
                        help='Show what would be done without calling APIs')
    args = parser.parse_args()

    if not SERP_API_KEY:
        logger.error("SERP_API_KEY environment variable not set")
        sys.exit(1)
    if not DATABASE_URL:
        logger.error("DATABASE_URL environment variable not set")
        sys.exit(1)
    if not ANTHROPIC_API_KEY:
        logger.error("ANTHROPIC_API_KEY environment variable not set")
        sys.exit(1)

    knowledge_executed = 0

    if args.phase in ('knowledge', 'both'):
        knowledge_executed = run_knowledge_phase(dry_run=args.dry_run)

    if args.phase in ('reliability', 'both'):
        run_reliability_phase(knowledge_executed, dry_run=args.dry_run)

    logger.info("Harvest complete.")


if __name__ == '__main__':
    main()
