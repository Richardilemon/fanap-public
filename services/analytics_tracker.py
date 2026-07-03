"""
Analytics Tracker Service
Logs page views and provides query methods for the admin dashboard.
Uses direct psycopg2 (same pattern as subscription_service.py).
"""
import os
import hashlib
import logging
import threading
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


class AnalyticsTracker:

    def __init__(self):
        self.database_url = os.getenv("DATABASE_URL")
        if not self.database_url:
            raise ValueError("DATABASE_URL not found in environment")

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
        ip_hash = self.hash_ip(ip)
        country_code = self.lookup_country(ip, ip_hash)

        # Fallback: infer from Accept-Language header
        if not country_code and accept_language:
            country_code = self.country_from_accept_language(accept_language)

        self.execute_write(
            """
            INSERT INTO page_views
                (session_id, user_id, path, referrer, ip_hash, country_code,
                 user_agent, is_authenticated, response_time_ms,
                 utm_source, utm_medium, utm_campaign)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                session_id, user_id, path, referrer, ip_hash, country_code,
                user_agent, is_authenticated, response_time_ms,
                utm_source, utm_medium, utm_campaign,
            ),
        )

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
            WHERE created_at >= NOW() - INTERVAL '%s days'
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
            WHERE created_at >= NOW() - INTERVAL '%s days'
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
            WHERE created_at >= NOW() - INTERVAL '%s days'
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
            WHERE created_at >= NOW() - INTERVAL '%s days'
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
            WHERE created_at >= NOW() - INTERVAL '%s days'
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
            WHERE created_at >= NOW() - INTERVAL '%s days'
              AND utm_source IS NOT NULL
            GROUP BY utm_source ORDER BY hits DESC LIMIT %s
            """, params,
        )
        mediums = self.execute_query(
            """
            SELECT utm_medium AS value, COUNT(*) AS hits
            FROM page_views
            WHERE created_at >= NOW() - INTERVAL '%s days'
              AND utm_medium IS NOT NULL
            GROUP BY utm_medium ORDER BY hits DESC LIMIT %s
            """, params,
        )
        campaigns = self.execute_query(
            """
            SELECT utm_campaign AS value, COUNT(*) AS hits
            FROM page_views
            WHERE created_at >= NOW() - INTERVAL '%s days'
              AND utm_campaign IS NOT NULL
            GROUP BY utm_campaign ORDER BY hits DESC LIMIT %s
            """, params,
        )
        return {"sources": sources, "mediums": mediums, "campaigns": campaigns}

    def get_total_views(self, days: int = 7) -> int:
        rows = self.execute_query(
            "SELECT COUNT(*) AS cnt FROM page_views WHERE created_at >= NOW() - INTERVAL '%s days'",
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
