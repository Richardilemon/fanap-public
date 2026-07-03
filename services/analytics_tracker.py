"""
Analytics Tracker Service
Logs page views and provides query methods for the admin dashboard.
Uses direct psycopg2 (same pattern as subscription_service.py).
"""
import os
import hashlib
import logging
import threading
from collections import deque
from datetime import datetime, timezone
from typing import Dict, List, Optional
from urllib.parse import urlparse

import psycopg2
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

# In-memory geo cache: ip_hash -> country_code
_geo_cache: Dict[str, Optional[str]] = {}
_geo_lock = threading.Lock()

# Page-view buffer (F-15): requests enqueue, a daemon thread flushes every
# FLUSH_INTERVAL seconds. Bounded so a request flood drops oldest analytics
# events instead of stacking DB connections. Worst case at restart: the last
# few seconds of events are lost — acceptable for analytics.
_EVENT_BUFFER_MAX = 500
_FLUSH_INTERVAL_SEC = 10


class AnalyticsTracker:

    def __init__(self):
        self.database_url = os.getenv("DATABASE_URL")
        if not self.database_url:
            raise ValueError("DATABASE_URL not found in environment")
        self._buffer = deque(maxlen=_EVENT_BUFFER_MAX)
        self._buffer_lock = threading.Lock()
        self._flusher_started = False

    # ------------------------------------------------------------------
    # DB helpers (same pattern as subscription_service.py)
    # ------------------------------------------------------------------
    def get_connection(self):
        return psycopg2.connect(self.database_url, sslmode='require')

    def execute_query(self, query: str, params: tuple = None) -> List[Dict]:
        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(query, params or ())
            if cursor.description:
                columns = [desc[0] for desc in cursor.description]
                return [dict(zip(columns, row)) for row in cursor.fetchall()]
            return []
        finally:
            conn.close()

    def execute_write(self, query: str, params: tuple = None):
        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(query, params or ())
            conn.commit()
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # IP hashing & geo lookup
    # ------------------------------------------------------------------
    @staticmethod
    def hash_ip(ip: str) -> str:
        """One-way hash of IP for privacy."""
        salt = os.getenv("FLASK_SECRET_KEY", "analytics-salt")
        return hashlib.sha256(f"{salt}:{ip}".encode()).hexdigest()

    def lookup_country(self, ip: str, ip_hash: str) -> Optional[str]:
        """Free geo lookup via ip-api.com. Cached in-memory by ip_hash."""
        with _geo_lock:
            if ip_hash in _geo_cache:
                return _geo_cache[ip_hash]

        # Skip private / loopback IPs
        if ip.startswith(("127.", "10.", "192.168.", "172.")) or ip == "::1":
            with _geo_lock:
                _geo_cache[ip_hash] = None
            return None

        try:
            import urllib.request
            import json
            url = f"http://ip-api.com/json/{ip}?fields=countryCode"
            req = urllib.request.Request(url, headers={"User-Agent": "fanap-analytics/1.0"})
            with urllib.request.urlopen(req, timeout=2) as resp:
                data = json.loads(resp.read())
                code = data.get("countryCode")
                with _geo_lock:
                    _geo_cache[ip_hash] = code
                return code
        except Exception:
            # Geo API timeouts are routine — debug, not warning, to avoid noise.
            logger.debug("geo lookup failed", exc_info=True)
            with _geo_lock:
                _geo_cache[ip_hash] = None
            return None

    # ------------------------------------------------------------------
    # Log page view
    # ------------------------------------------------------------------
    @staticmethod
    def country_from_accept_language(accept_lang: str) -> Optional[str]:
        """Infer country code from Accept-Language header.

        Maps primary language tags to likely countries. Not perfect but
        gives useful data when geo-IP lookup fails.
        """
        if not accept_lang:
            return None

        # Parse first language tag: "en-GB,en;q=0.9" -> "en-GB"
        primary = accept_lang.split(',')[0].strip().split(';')[0].strip()

        # If tag has region subtag, use it: "en-GB" -> "GB"
        if '-' in primary:
            region = primary.split('-')[1].upper()
            if len(region) == 2 and region.isalpha():
                return region

        # Fall back: map bare language to most common country
        _LANG_TO_COUNTRY = {
            'en': 'GB', 'fr': 'FR', 'de': 'DE', 'es': 'ES', 'pt': 'BR',
            'it': 'IT', 'nl': 'NL', 'pl': 'PL', 'sv': 'SE', 'da': 'DK',
            'no': 'NO', 'fi': 'FI', 'ru': 'RU', 'ja': 'JP', 'ko': 'KR',
            'zh': 'CN', 'ar': 'SA', 'hi': 'IN', 'tr': 'TR', 'he': 'IL',
            'th': 'TH', 'vi': 'VN', 'id': 'ID', 'ms': 'MY', 'cs': 'CZ',
            'hu': 'HU', 'ro': 'RO', 'el': 'GR', 'uk': 'UA', 'bg': 'BG',
        }
        lang = primary.lower()
        return _LANG_TO_COUNTRY.get(lang)

    def log_page_view(
        self,
        session_id: str,
        path: str,
        ip: str,
        user_agent: str = None,
        referrer: str = None,
        user_id: int = None,
        is_authenticated: bool = False,
        response_time_ms: int = None,
        accept_language: str = None,
        utm_source: str = None,
        utm_medium: str = None,
        utm_campaign: str = None,
    ):
        """Enqueue a page view; the background flusher writes it to the DB.

        Nothing here may block: no DB work, no geo HTTP call (that happens
        at flush time, off the request path).
        """
        self._buffer.append({
            'session_id': session_id,
            'user_id': user_id,
            'path': path,
            'referrer': referrer,
            'ip': ip,
            'user_agent': user_agent,
            'is_authenticated': is_authenticated,
            'response_time_ms': response_time_ms,
            'accept_language': accept_language,
            'utm_source': utm_source,
            'utm_medium': utm_medium,
            'utm_campaign': utm_campaign,
        })
        self._ensure_flusher()

    def _ensure_flusher(self):
        if self._flusher_started:
            return
        with self._buffer_lock:
            if self._flusher_started:
                return
            self._flusher_started = True

            def _run():
                import time as _time
                while True:
                    _time.sleep(_FLUSH_INTERVAL_SEC)
                    try:
                        self.flush()
                    except Exception:
                        logger.warning("analytics flush failed", exc_info=True)

            threading.Thread(target=_run, daemon=True, name="analytics-flusher").start()

    def flush(self):
        """Drain the buffer and batch-write to the DB (called off-request)."""
        events = []
        while True:
            try:
                events.append(self._buffer.popleft())
            except IndexError:
                break
        if not events:
            return
        for e in events:
            ip = e.pop('ip', '') or ''
            e['ip_hash'] = self.hash_ip(ip)
            country = self.lookup_country(ip, e['ip_hash'])
            accept_language = e.pop('accept_language', None)
            if not country and accept_language:
                country = self.country_from_accept_language(accept_language)
            e['country_code'] = country
        self._write_events(events)

    def _write_events(self, events: List[Dict]):
        """Batch INSERT on one connection."""
        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            cursor.executemany(
                """
                INSERT INTO page_views
                    (session_id, user_id, path, referrer, ip_hash, country_code,
                     user_agent, is_authenticated, response_time_ms,
                     utm_source, utm_medium, utm_campaign)
                VALUES (%(session_id)s, %(user_id)s, %(path)s, %(referrer)s,
                        %(ip_hash)s, %(country_code)s, %(user_agent)s,
                        %(is_authenticated)s, %(response_time_ms)s,
                        %(utm_source)s, %(utm_medium)s, %(utm_campaign)s)
                """,
                events,
            )
            conn.commit()
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Dashboard query methods
    # ------------------------------------------------------------------
    def get_daily_uniques(self, days: int = 30) -> List[Dict]:
        """Count distinct session_id per day."""
        return self.execute_query(
            """
            SELECT created_at::date AS day,
                   COUNT(DISTINCT session_id) AS uniques,
                   COUNT(*) AS views
            FROM page_views
            WHERE created_at >= NOW() - %s * INTERVAL '1 day'
            GROUP BY day ORDER BY day
            """,
            (days,),
        )

    def get_top_pages(self, days: int = 7, limit: int = 10) -> List[Dict]:
        return self.execute_query(
            """
            SELECT path,
                   COUNT(*) AS views,
                   COUNT(DISTINCT session_id) AS uniques
            FROM page_views
            WHERE created_at >= NOW() - %s * INTERVAL '1 day'
            GROUP BY path ORDER BY views DESC LIMIT %s
            """,
            (days, limit),
        )

    def get_top_referrers(self, days: int = 7, limit: int = 10) -> List[Dict]:
        return self.execute_query(
            """
            SELECT
                CASE
                    WHEN referrer IS NULL OR referrer = '' THEN '(direct)'
                    ELSE substring(referrer FROM '://([^/]+)')
                END AS domain,
                COUNT(*) AS hits
            FROM page_views
            WHERE created_at >= NOW() - %s * INTERVAL '1 day'
            GROUP BY domain ORDER BY hits DESC LIMIT %s
            """,
            (days, limit),
        )

    def get_growth_summary(self) -> Dict:
        """Week-over-week and month-over-month unique visitor growth."""
        rows = self.execute_query(
            """
            SELECT
                COUNT(DISTINCT CASE WHEN created_at >= NOW() - INTERVAL '7 days' THEN session_id END) AS this_week,
                COUNT(DISTINCT CASE WHEN created_at >= NOW() - INTERVAL '14 days'
                                     AND created_at < NOW() - INTERVAL '7 days' THEN session_id END) AS last_week,
                COUNT(DISTINCT CASE WHEN created_at >= NOW() - INTERVAL '30 days' THEN session_id END) AS this_month,
                COUNT(DISTINCT CASE WHEN created_at >= NOW() - INTERVAL '60 days'
                                     AND created_at < NOW() - INTERVAL '30 days' THEN session_id END) AS last_month,
                COUNT(DISTINCT CASE WHEN created_at::date = CURRENT_DATE THEN session_id END) AS today
            FROM page_views
            """
        )
        if not rows:
            return {"this_week": 0, "last_week": 0, "this_month": 0, "last_month": 0, "today": 0,
                    "wow_pct": 0, "mom_pct": 0}
        r = rows[0]
        wow = _pct_change(r["last_week"], r["this_week"])
        mom = _pct_change(r["last_month"], r["this_month"])
        return {**r, "wow_pct": wow, "mom_pct": mom}

    def get_connection_rate(self, days: int = 7) -> Dict:
        """% of sessions where user had an FPL team connected."""
        rows = self.execute_query(
            """
            SELECT
                COUNT(DISTINCT session_id) AS total_sessions,
                COUNT(DISTINCT CASE WHEN is_authenticated THEN session_id END) AS connected_sessions
            FROM page_views
            WHERE created_at >= NOW() - %s * INTERVAL '1 day'
            """,
            (days,),
        )
        if not rows or rows[0]["total_sessions"] == 0:
            return {"total": 0, "connected": 0, "rate_pct": 0}
        r = rows[0]
        rate = round(r["connected_sessions"] / r["total_sessions"] * 100, 1)
        return {"total": r["total_sessions"], "connected": r["connected_sessions"], "rate_pct": rate}

    def get_country_breakdown(self, days: int = 7, limit: int = 10) -> List[Dict]:
        return self.execute_query(
            """
            SELECT country_code AS country,
                   COUNT(DISTINCT session_id) AS uniques
            FROM page_views
            WHERE created_at >= NOW() - %s * INTERVAL '1 day'
              AND country_code IS NOT NULL
            GROUP BY country_code ORDER BY uniques DESC LIMIT %s
            """,
            (days, limit),
        )

    def get_top_utm(self, days: int = 7, limit: int = 10) -> Dict:
        """Top utm_source, utm_medium, utm_campaign values for the period."""
        params = (days, limit)
        sources = self.execute_query(
            """
            SELECT utm_source AS value, COUNT(*) AS hits
            FROM page_views
            WHERE created_at >= NOW() - %s * INTERVAL '1 day'
              AND utm_source IS NOT NULL
            GROUP BY utm_source ORDER BY hits DESC LIMIT %s
            """, params,
        )
        mediums = self.execute_query(
            """
            SELECT utm_medium AS value, COUNT(*) AS hits
            FROM page_views
            WHERE created_at >= NOW() - %s * INTERVAL '1 day'
              AND utm_medium IS NOT NULL
            GROUP BY utm_medium ORDER BY hits DESC LIMIT %s
            """, params,
        )
        campaigns = self.execute_query(
            """
            SELECT utm_campaign AS value, COUNT(*) AS hits
            FROM page_views
            WHERE created_at >= NOW() - %s * INTERVAL '1 day'
              AND utm_campaign IS NOT NULL
            GROUP BY utm_campaign ORDER BY hits DESC LIMIT %s
            """, params,
        )
        return {"sources": sources, "mediums": mediums, "campaigns": campaigns}

    def get_total_views(self, days: int = 7) -> int:
        rows = self.execute_query(
            "SELECT COUNT(*) AS cnt FROM page_views WHERE created_at >= NOW() - %s * INTERVAL '1 day'",
            (days,),
        )
        return rows[0]["cnt"] if rows else 0


def _pct_change(old: int, new: int) -> float:
    if old == 0:
        return 100.0 if new > 0 else 0.0
    return round((new - old) / old * 100, 1)


# Singleton
_instance = None


def get_analytics_tracker() -> AnalyticsTracker:
    global _instance
    if _instance is None:
        _instance = AnalyticsTracker()
    return _instance
