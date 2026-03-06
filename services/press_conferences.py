"""
Press Conference Signals Service
Extracts player availability signals from FPL news and BBC RSS feeds
using Claude, and stores them for use in transfer recommendations.

Additive only — no effect on prediction pipeline.
If DB is unavailable or signals table is missing, all methods degrade gracefully.
"""
import os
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

CLAUDE_PROMPT = """You are analyzing Premier League manager press conference news for FPL.
Extract player availability signals from the text below.

Return ONLY a JSON array of objects with these fields:
  player_name   - player's name as commonly known
  signal        - one of: available, doubt, injured, suspended, rotation_risk, returning
  confidence    - float 0.0-1.0
  quote         - the specific text that supports this signal (or null)

Rules:
- Only include players with clear availability information
- Do not invent signals — only extract what the text explicitly states
- confidence 0.9+ = certain (e.g. "will miss"), 0.7-0.9 = probable, 0.5-0.7 = possible
- Return [] if no clear signals are found

Text to analyze:
"""


class PressConferenceService:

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
                    texts.append(f"{web_name}: {news}")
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

    def _extract_with_claude(self, texts: List[str]) -> List[Dict]:
        """Send texts to Claude Haiku and parse structured availability signals."""
        if not texts:
            return []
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

        # --- FPL news (primary source) ---
        fpl_texts = self._fetch_fpl_news()
        if fpl_texts:
            print(f"  FPL news: {len(fpl_texts)} player blurbs")
            fpl_signals = self._extract_with_claude(fpl_texts)
            stored = self.store_signals(gameweek, season, fpl_signals, 'fpl_news')
            print(f"  FPL signals stored: {stored}")
            total += stored

        # --- BBC RSS (supplementary source) ---
        bbc_texts = self._fetch_bbc_rss()
        if bbc_texts:
            print(f"  BBC RSS: {len(bbc_texts)} relevant items")
            bbc_signals = self._extract_with_claude(bbc_texts)
            stored = self.store_signals(gameweek, season, bbc_signals, 'bbc_rss')
            print(f"  BBC signals stored: {stored}")
            total += stored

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
