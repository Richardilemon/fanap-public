"""
SERP-Powered Penalty Taker Refresh
Uses Google SERP API to find each PL team's current penalty taker,
Claude Haiku to parse the results, and upserts into the penalty_takers table.

Usage:
    python scripts/refresh_penalty_takers.py              # full run, 20 teams
    python scripts/refresh_penalty_takers.py --dry-run    # print only, no DB writes
    python scripts/refresh_penalty_takers.py --team "Arsenal"  # single team
    python scripts/refresh_penalty_takers.py --season 2026-27  # override season (default: current)
"""
import os
import sys
import json
import argparse
import requests
import psycopg2

# Ensure project root is on path when run directly
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
import anthropic

from scripts.utils.infer_season import infer_season

load_dotenv()

SERP_API_KEY = os.getenv("SERP_API_KEY")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
DATABASE_URL = os.getenv("DATABASE_URL")
DEFAULT_SEASON = infer_season()


def search_penalty_taker(team_name: str, season: str) -> list[str]:
    """Run SERP query, return top snippet texts (title + snippet combined)."""
    if not SERP_API_KEY:
        raise RuntimeError("SERP_API_KEY not set in environment")

    query = f'"{team_name}" penalty taker {season} Premier League'
    resp = requests.get(
        "https://serpapi.com/search",
        params={
            "engine": "google",
            "q": query,
            "api_key": SERP_API_KEY,
            "num": 5,
        },
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json()

    snippets = []
    for result in data.get("organic_results", [])[:5]:
        title = result.get("title", "")
        snippet = result.get("snippet", "")
        if snippet:
            snippets.append(f"{title}: {snippet}")
    return snippets


def extract_with_claude(team_name: str, snippets: list[str], season: str) -> dict:
    """Call Claude Haiku to extract penalty taker info. Returns {primary, backup} dict."""
    if not ANTHROPIC_API_KEY:
        raise RuntimeError("ANTHROPIC_API_KEY not set in environment")

    if not snippets:
        return {
            "primary": {"name": "Unknown", "confidence": "uncertain", "quote": "No search results found"},
            "backup": None,
        }

    snippets_text = "\n".join(f"- {s}" for s in snippets)
    prompt = f"""Extract the current penalty taker(s) for {team_name} in the {season} Premier League season.
Return JSON: {{"primary": {{"name": "...", "confidence": "confirmed|likely|uncertain", "quote": "..."}}, "backup": {{"name": "...", "confidence": "confirmed|likely|uncertain", "quote": "..."}} | null}}
Only return the JSON object, nothing else. If unknown, set name to "Unknown" and confidence to "uncertain".

Search results:
{snippets_text}"""

    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    response = client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=300,
        messages=[{"role": "user", "content": prompt}],
    )
    raw = response.content[0].text.strip()

    # Extract JSON object regardless of surrounding markdown or text
    import re as _re
    json_match = _re.search(r'\{.*\}', raw, _re.DOTALL)
    if json_match:
        raw = json_match.group(0)

    try:
        result = json.loads(raw)
    except json.JSONDecodeError:
        result = {
            "primary": {"name": "Unknown", "confidence": "uncertain", "quote": raw[:200]},
            "backup": None,
        }
    return result


def upsert_penalty_takers(conn, team_code: int, team_name: str, primary: dict, backup, season: str):
    """Upsert priority=1 (primary) and optionally priority=2 (backup) rows."""
    sql = """
        INSERT INTO penalty_takers
            (team_code, team_name, player_name, season, priority, confidence, notes, last_updated)
        VALUES (%s, %s, %s, %s, %s, %s, %s, NOW())
        ON CONFLICT (team_code, season, priority) DO UPDATE SET
            player_name  = EXCLUDED.player_name,
            team_name    = EXCLUDED.team_name,
            confidence   = EXCLUDED.confidence,
            notes        = EXCLUDED.notes,
            last_updated = NOW()
    """
    with conn.cursor() as cur:
        cur.execute(sql, (
            team_code,
            team_name,
            primary["name"],
            season,
            1,
            primary.get("confidence", "uncertain"),
            primary.get("quote", ""),
        ))
        if backup and backup.get("name") and backup["name"] != "Unknown":
            cur.execute(sql, (
                team_code,
                team_name,
                backup["name"],
                season,
                2,
                backup.get("confidence", "uncertain"),
                backup.get("quote", ""),
            ))
    conn.commit()


def run(dry_run: bool = False, team_filter=None, season: str = DEFAULT_SEASON):
    from scripts.fpl_api_client import FPLAPIClient

    client = FPLAPIClient()
    bootstrap = client.get_bootstrap_static()
    if not bootstrap:
        print("ERROR: Could not fetch FPL bootstrap data")
        sys.exit(1)

    teams = bootstrap["teams"]  # list of dicts: id, code, name, short_name, ...

    if team_filter:
        teams = [t for t in teams if t["name"].lower() == team_filter.lower()]
        if not teams:
            # Try partial match
            teams = [t for t in bootstrap["teams"] if team_filter.lower() in t["name"].lower()]
        if not teams:
            print(f"ERROR: No team found matching '{team_filter}'")
            print("Available teams:", ", ".join(t["name"] for t in bootstrap["teams"]))
            sys.exit(1)

    conn = None
    if not dry_run:
        conn = psycopg2.connect(DATABASE_URL, sslmode="require")

    errors = []
    for team in teams:
        team_name = team["name"]
        team_code = team["code"]
        try:
            snippets = search_penalty_taker(team_name, season)
            result = extract_with_claude(team_name, snippets, season)
            primary = result.get("primary", {"name": "Unknown", "confidence": "uncertain", "quote": ""})
            backup = result.get("backup")

            if dry_run:
                backup_str = f" | backup: {backup['name']} ({backup['confidence']})" if backup else ""
                print(f"[DRY RUN] {team_name}: {primary['name']} ({primary['confidence']}){backup_str}")
                print(f"          quote: {primary.get('quote', '')[:100]}")
            else:
                upsert_penalty_takers(conn, team_code, team_name, primary, backup, season)
                backup_str = f" | backup: {backup['name']}" if backup else ""
                print(f"✓ {team_name}: {primary['name']} ({primary['confidence']}){backup_str}")

        except Exception as e:
            print(f"✗ {team_name}: ERROR — {e}")
            errors.append((team_name, str(e)))

    if conn:
        conn.close()

    if errors:
        print(f"\n{len(errors)} error(s):")
        for team_name, err in errors:
            print(f"  {team_name}: {err}")
        sys.exit(1)
    else:
        label = "DRY RUN complete" if dry_run else f"Done — {len(teams)} team(s) upserted"
        print(f"\n{label} (season: {season})")


def main():
    parser = argparse.ArgumentParser(description="Refresh penalty takers via SERP + Claude Haiku")
    parser.add_argument("--dry-run", action="store_true", help="Print results without writing to DB")
    parser.add_argument("--team", metavar="TEAM", help='Refresh a single team, e.g. "Arsenal"')
    parser.add_argument("--season", default=DEFAULT_SEASON, help=f"Season string (default: {DEFAULT_SEASON})")
    args = parser.parse_args()

    run(dry_run=args.dry_run, team_filter=args.team, season=args.season)


if __name__ == "__main__":
    main()
