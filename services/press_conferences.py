"""
Press Conference Signals Service
Extracts player availability signals from FPL news and BBC RSS feeds
using Claude, and stores them for use in transfer recommendations.

Additive only — no effect on prediction pipeline.
If DB is unavailable or signals table is missing, all methods degrade gracefully.
"""
import os
import re
import json
import logging
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional

import psycopg2
import requests
from anthropic import Anthropic
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

VALID_SIGNALS = {'available', 'doubt', 'injured', 'suspended', 'rotation_risk', 'returning'}

BBC_TEAM_RSS_SLUGS = [
    'arsenal', 'aston-villa', 'brentford', 'brighton-and-hove-albion',
    'chelsea', 'crystal-palace', 'everton', 'fulham', 'ipswich-town',
    'leicester-city', 'liverpool', 'manchester-city', 'manchester-united',
    'newcastle-united', 'nottingham-forest', 'southampton', 'sunderland',
    'tottenham-hotspur', 'west-ham-united', 'wolverhampton-wanderers',
]
# Bournemouth returns 404 for team RSS — covered by general BBC PL feed

CLAUDE_PROMPT = """You are analyzing Premier League manager press conference news for FPL fantasy.
Extract player availability signals from the text below.

Return ONLY a JSON array of objects with these fields:
  player_name   - player's name as commonly known
  signal        - one of: available, doubt, injured, suspended, rotation_risk, returning
  confidence    - float 0.0-1.0
  quote         - the specific text that supports this signal (or null)

Signal definitions:
  available     - player is fit and expected to start
  doubt         - player has a fitness concern but may still play
  injured       - player will miss the upcoming fixture(s) due to injury
  suspended     - player is suspended (yellow/red accumulation or red-card ban)
  rotation_risk - player is fit but at elevated risk of being benched/rested.
                  Trigger cues: manager mentions rotation, "freshness", "manage
                  minutes", "make changes"; cup tie or European fixture nearby;
                  fixture congestion mentioned; player just returned from
                  international duty; a backup has been signed or is starting
                  well; a manager mentions a specific competition priority.
  returning     - player coming back from injury/suspension, likely to feature
                  this GW or next

Confidence calibration (match the language in the source):
  0.90+      "ruled out", "will miss", "confirmed", "definitely",
             direct verbatim quote from the manager
  0.75-0.89  "is a doubt", "we'll assess", "50/50", "knock", "concern",
             named-journalist reporting
  0.60-0.74  hedged speculation, single unverified report, indirect signal

Rules:
- Only include players with clear availability information
- Do not invent signals — only extract what the text explicitly states or
  strongly implies
- If a quote mentions rotation, freshness, or making changes alongside an
  upcoming cup/European fixture, produce rotation_risk for the named
  player(s) — this signal is otherwise systematically under-extracted
- Return [] if no clear signals are found

Text to analyze:
"""


def health_problem(total_stored: int, calls: int, failures: int) -> Optional[str]:
    """Why this run should fail the job, or None if it is healthy.

    Extraction errors are logged and swallowed per batch, so without this
    check a run where every Claude call failed still exited 0 (11 silent
    weeks from 2026-09-11, "credit balance is too low"). A normal week
    stores ~100 signals, so storing none is treated as broken too.
    """
    if calls and failures == calls:
        return f"all {calls} Claude extraction calls failed (see warnings above)"
    if total_stored == 0:
        return "no signals stored (sources empty or nothing extracted)"
    return None


class PressConferenceService:
    # Per-run Claude extraction health, read by health_problem() via the CLI.
    extraction_calls = 0
    extraction_failures = 0

    def __init__(self):
        self.database_url = os.getenv("DATABASE_URL")
        self.anthropic = Anthropic()

    def get_connection(self):
        return psycopg2.connect(self.database_url, sslmode='require')

    def _fetch_fpl_news(self) -> List[str]:
        """Fetch player news blurbs from FPL bootstrap-static."""
        try:
            from scripts.fpl_api_client import FPLAPIClient
            client = FPLAPIClient()
            bootstrap = client.get_bootstrap_static()
            if not bootstrap:
                return []
            texts = []
            for player in bootstrap.get('elements', []):
                news = player.get('news', '').strip()
                if news:
                    web_name = player.get('web_name', 'Unknown')
                    cop = player.get('chance_of_playing_this_round')
                    cop_str = f" [{cop}% chance this GW]" if cop is not None else ""
                    texts.append(f"{web_name}: {news}{cop_str}")
            return texts
        except Exception as e:
            logger.warning(f"FPL news fetch failed: {e}")
            return []

    def _fetch_bbc_rss(self) -> List[str]:
        """Fetch Premier League news from BBC Sport RSS, filtering for injury/fitness items."""
        try:
            resp = requests.get(
                'https://feeds.bbci.co.uk/sport/football/premier-league/rss.xml',
                timeout=10,
                headers={'User-Agent': 'fanap-fpl/1.0'}
            )
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
            ns = {'media': 'http://search.yahoo.com/mrss/'}

            keywords = ('press conference', 'injury', 'fitness', 'doubt', 'miss', 'return', 'suspend')
            texts = []
            for item in root.iter('item'):
                title = item.findtext('title', '') or ''
                desc = item.findtext('description', '') or ''
                combined = (title + ' ' + desc).lower()
                if any(kw in combined for kw in keywords):
                    texts.append(f"{title} — {desc}")
            return texts
        except Exception as e:
            logger.warning(f"BBC RSS fetch failed: {e}")
            return []

    def _fetch_guardian_rss(self) -> List[str]:
        """Fetch Premier League articles from Guardian RSS, filtering for injury/fitness items."""
        try:
            resp = requests.get('https://www.theguardian.com/football/premierleague/rss',
                                timeout=10, headers={'User-Agent': 'fanap-fpl/1.0'})
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
            keywords = ('press conference', 'injury', 'fitness', 'doubt', 'miss',
                        'return', 'suspend', 'out for', 'ruled out', 'team news',
                        'available', 'knock', 'hamstring', 'ankle', 'knee', 'calf',
                        'muscle', 'concern', 'squad')
            texts = []
            for item in root.iter('item'):
                title = item.findtext('title', '') or ''
                desc = item.findtext('description', '') or ''
                clean_desc = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', desc)).strip()
                if any(kw in (title + ' ' + clean_desc).lower() for kw in keywords):
                    texts.append(f"{title} — {clean_desc[:600]}")
            return texts
        except Exception as e:
            logger.warning(f"Guardian RSS fetch failed: {e}")
            return []

    def _fetch_bbc_team_rss(self) -> List[str]:
        """Fetch team-scoped BBC Sport RSS feeds for all PL teams, deduplicating by title."""
        keywords = ('press conference', 'injury', 'fitness', 'doubt', 'miss',
                    'return', 'suspend', 'out for', 'ruled out', 'team news',
                    'available', 'concern', 'knock', 'hamstring', 'squad')
        texts = []
        seen_titles = set()
        for slug in BBC_TEAM_RSS_SLUGS:
            try:
                resp = requests.get(
                    f'https://www.bbc.co.uk/sport/football/teams/{slug}/rss.xml',
                    timeout=8, headers={'User-Agent': 'fanap-fpl/1.0'})
                if resp.status_code == 404:
                    continue
                resp.raise_for_status()
                root = ET.fromstring(resp.content)
                for item in root.iter('item'):
                    title = item.findtext('title', '') or ''
                    desc = item.findtext('description', '') or ''
                    if any(kw in (title + ' ' + desc).lower() for kw in keywords):
                        key = title.strip().lower()
                        if key not in seen_titles:
                            seen_titles.add(key)
                            texts.append(f"{title} — {desc}")
            except Exception as e:
                logger.debug(f"BBC team RSS failed for {slug}: {e}")
                continue
        return texts

    def _fetch_press_serp(self, team_names: List[str]) -> List[str]:
        """SERP-sourced press-conference snippets per PL team.

        Targets press conferences specifically (where managers actually voice
        rotation/return/fitness nuance) rather than generic injury headlines.
        Google's result snippets routinely quote the manager. Uses the same
        SERP_API_KEY as the penalty-taker harvester; returns [] if it's unset so
        the rest of the pipeline still runs.
        """
        key = os.getenv('SERP_API_KEY')
        if not key:
            logger.info("SERP_API_KEY not set — skipping press-conference SERP source")
            return []
        texts: List[str] = []
        for team in team_names:
            try:
                resp = requests.get(
                    "https://serpapi.com/search",
                    params={
                        "engine": "google",
                        "q": f"{team} press conference team news injury",
                        "tbs": "qdr:w",        # past week — keep to the latest presser
                        "num": 5,
                        "api_key": key,
                    },
                    timeout=15,
                )
                resp.raise_for_status()
                for r in resp.json().get("organic_results", [])[:5]:
                    title = (r.get("title") or "").strip()
                    snippet = (r.get("snippet") or "").strip()
                    if snippet:
                        # Team prefix helps Claude attribute players to the club.
                        texts.append(f"[{team}] {title}: {snippet}")
            except Exception as e:
                logger.warning(f"press SERP failed for {team}: {e}")
                continue
        return texts

    def _batch_extract(self, texts: List[str], batch_size: int = 50) -> List[Dict]:
        """Split large text lists into batches before sending to Claude."""
        if not texts:
            return []
        all_signals = []
        for i in range(0, len(texts), batch_size):
            all_signals.extend(self._extract_with_claude(texts[i:i + batch_size]))
        return all_signals

    def _extract_with_claude(self, texts: List[str]) -> List[Dict]:
        """Send texts to Claude Haiku and parse structured availability signals."""
        if not texts:
            return []
        self.extraction_calls += 1
        try:
            combined = '\n'.join(texts)
            message = self.anthropic.messages.create(
                model='claude-haiku-4-5-20251001',
                max_tokens=2048,
                messages=[{
                    'role': 'user',
                    'content': CLAUDE_PROMPT + combined
                }]
            )
            raw = message.content[0].text.strip()
            # Strip markdown fences if present
            if raw.startswith('```'):
                raw = raw.split('```')[1]
                if raw.startswith('json'):
                    raw = raw[4:]
            return json.loads(raw)
        except Exception as e:
            logger.warning(f"Claude extraction failed: {e}")
            self.extraction_failures += 1
            return []

    def store_signals(self, gameweek: int, season: str, signals: List[Dict], source: str) -> int:
        """
        Upsert signals to press_conference_signals table.
        Skips signals with confidence < 0.4 or unknown signal types.
        Returns count of rows inserted/updated.
        """
        if not signals or not self.database_url:
            return 0
        count = 0
        try:
            conn = self.get_connection()
            try:
                cursor = conn.cursor()
                for sig in signals:
                    player_name = sig.get('player_name', '').strip()
                    signal = sig.get('signal', '').strip().lower()
                    confidence = float(sig.get('confidence', 0))
                    quote = sig.get('quote') or sig.get('raw_quote')

                    if not player_name or signal not in VALID_SIGNALS:
                        continue
                    if confidence < 0.4:
                        continue

                    cursor.execute("""
                        INSERT INTO press_conference_signals
                            (season, gameweek, player_name, signal, confidence, raw_quote, source)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (season, gameweek, player_name, signal)
                        DO UPDATE SET
                            confidence = EXCLUDED.confidence,
                            raw_quote = EXCLUDED.raw_quote,
                            source = EXCLUDED.source,
                            created_at = NOW()
                    """, (season, gameweek, player_name, signal, confidence, quote, source))
                    count += 1
                conn.commit()
            finally:
                conn.close()
        except Exception as e:
            logger.error(f"store_signals failed: {e}")
        return count

    def run(self, gameweek: int, season: str) -> int:
        """
        Orchestrate full pipeline: fetch → extract → store.
        Returns total signals stored.
        """
        total = 0

        fpl_texts = self._fetch_fpl_news()
        if fpl_texts:
            print(f"  FPL news: {len(fpl_texts)} player blurbs")
            stored = self.store_signals(gameweek, season, self._batch_extract(fpl_texts), 'fpl_news')
            print(f"  FPL signals stored: {stored}"); total += stored

        bbc_texts = self._fetch_bbc_rss()
        if bbc_texts:
            print(f"  BBC PL RSS: {len(bbc_texts)} items")
            stored = self.store_signals(gameweek, season, self._extract_with_claude(bbc_texts), 'bbc_rss')
            print(f"  BBC RSS signals stored: {stored}"); total += stored

        guardian_texts = self._fetch_guardian_rss()
        if guardian_texts:
            print(f"  Guardian PL RSS: {len(guardian_texts)} items")
            stored = self.store_signals(gameweek, season, self._extract_with_claude(guardian_texts), 'guardian_rss')
            print(f"  Guardian signals stored: {stored}"); total += stored

        bbc_team_texts = self._fetch_bbc_team_rss()
        if bbc_team_texts:
            print(f"  BBC team RSS: {len(bbc_team_texts)} items")
            stored = self.store_signals(gameweek, season, self._extract_with_claude(bbc_team_texts), 'bbc_team_rss')
            print(f"  BBC team signals stored: {stored}"); total += stored

        # Press-conference SERP source — the manager-quote layer (rotation/return
        # nuance) the RSS/FPL sources miss. PL team names come from the bootstrap
        # so the set tracks promoted/relegated clubs automatically.
        try:
            from scripts.fpl_api_client import FPLAPIClient
            bootstrap = FPLAPIClient().get_bootstrap_static() or {}
            team_names = [t.get('name') for t in bootstrap.get('teams', []) if t.get('name')]
        except Exception as e:
            logger.warning(f"Could not load team names for SERP source: {e}")
            team_names = []
        if team_names:
            serp_texts = self._fetch_press_serp(team_names)
            if serp_texts:
                print(f"  Press SERP: {len(serp_texts)} snippets across {len(team_names)} teams")
                stored = self.store_signals(gameweek, season, self._batch_extract(serp_texts), 'press_serp')
                print(f"  Press SERP signals stored: {stored}"); total += stored

        return total

    def get_signals(
        self,
        gameweek: int,
        season: str,
        min_confidence: float = 0.6
    ) -> Dict[str, Dict]:
        """
        Query press_conference_signals for a gameweek.
        Returns dict[player_name -> {signal, confidence, quote}].
        Returns {} on any error (fail-safe).
        """
        if not self.database_url:
            return {}
        try:
            conn = self.get_connection()
            try:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT player_name, signal, confidence, raw_quote
                    FROM press_conference_signals
                    WHERE season = %s
                      AND gameweek = %s
                      AND confidence >= %s
                    ORDER BY confidence DESC
                """, (season, gameweek, min_confidence))
                result = {}
                for row in cursor.fetchall():
                    player_name, signal, confidence, quote = row
                    # Higher-confidence signal wins if duplicate player
                    if player_name not in result:
                        result[player_name] = {
                            'signal': signal,
                            'confidence': float(confidence),
                            'quote': quote,
                        }
                return result
            finally:
                conn.close()
        except Exception as e:
            logger.warning(f"get_signals failed: {e}")
            return {}


# Singleton
_instance: Optional[PressConferenceService] = None


def get_press_conference_service() -> PressConferenceService:
    global _instance
    if _instance is None:
        _instance = PressConferenceService()
    return _instance
