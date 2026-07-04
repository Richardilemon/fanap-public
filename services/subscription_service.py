"""
Subscription Service
Manages freemium tiers, scout rate limiting, and subscription lifecycle.
Follows manager_dna.py pattern -- direct psycopg2 via get_connection().
"""
import os
import uuid
import psycopg2
from datetime import datetime, timedelta, date, timezone
from typing import Dict, List, Optional
from functools import wraps
import logging

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

# =========================================================================
# CONSTANTS
# =========================================================================
EARLY_ADOPTER_LIMIT = 1000
FREE_SCOUT_DAILY_LIMIT = 3
FREE_TRIAL_DAYS = 30

PLAN_PRICES = {
    'free':             {'monthly': 0,   'yearly': 0},
    'gw_pass':          {'once': 100},                      # $1.00 / one gameweek
    'premium_early':    {'monthly': 200, 'yearly': 2200},   # $2/mo, $22/yr
    'premium_regular':  {'monthly': 300, 'yearly': 2700},   # $3/mo, $27/yr
}


def _fetch_bootstrap():
    """Cached FPL bootstrap for GW pass window resolution (module-level so
    tests can monkeypatch it)."""
    from services.cache import cached
    from scripts.fpl_api_client import FPLAPIClient
    return cached('bootstrap', lambda: FPLAPIClient().get_bootstrap_static(), ttl=300)

PREMIUM_PLANS = ('premium_early', 'premium_regular', 'gw_pass', 'free_trial')
# Premium plans that exclude the one-off GW Pass -- used to gate
# Premium-only features (Manager DNA, Anti-Template) that the GW Pass does not include.
FULL_PREMIUM_PLANS = ('premium_early', 'premium_regular', 'free_trial')

# Emails granted permanent full access without paying (owner / comps).
# Set COMP_EMAILS in the environment, comma-separated.
COMP_EMAILS = {e.strip().lower() for e in os.getenv('COMP_EMAILS', '').split(',') if e.strip()}


class SubscriptionService:
    """Manages subscriptions, payments, and scout usage tracking."""

    def __init__(self):
        self.database_url = os.getenv("DATABASE_URL")
        if not self.database_url:
            raise ValueError("DATABASE_URL not found in environment")

    # ------------------------------------------------------------------
    # DB helpers (same pattern as manager_dna.py)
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

    def execute_write(self, query: str, params: tuple = None) -> Optional[int]:
        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(query, params or ())
            conn.commit()
            try:
                return cursor.fetchone()[0] if cursor.description else None
            except Exception:
                return None
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # SUBSCRIPTION QUERIES
    # ------------------------------------------------------------------
    def get_user_subscription(self, user_id: int) -> Optional[Dict]:
        """Get the current active subscription for a user."""
        query = """
            SELECT id, plan, status, billing_cycle, price_cents, currency,
                   started_at, expires_at, cancelled_at, payment_provider,
                   is_early_adopter, early_adopter_slot,
                   access_starts_at, gw_pass_gameweek
            FROM subscriptions
            WHERE user_id = %s AND status IN ('active', 'past_due')
            ORDER BY created_at DESC
            LIMIT 1
        """
        rows = self.execute_query(query, (user_id,))
        if not rows:
            return None
        sub = rows[0]
        # Check expiry
        if sub.get('expires_at') and sub['expires_at'] < datetime.now(timezone.utc):
            self._expire_subscription(sub['id'])
            return None
        return sub

    def has_active_premium(self, user_id: int, allow_gw_pass: bool = True) -> bool:
        sub = self.get_user_subscription(user_id)
        if not sub:
            return False
        # A pass bound to a future gameweek isn't premium until its window opens.
        starts = sub.get('access_starts_at')
        if starts and starts > datetime.now(timezone.utc):
            return False
        allowed = PREMIUM_PLANS if allow_gw_pass else FULL_PREMIUM_PLANS
        return sub['plan'] in allowed and sub['status'] == 'active'

    def _expire_subscription(self, subscription_id: int):
        self.execute_write(
            "UPDATE subscriptions SET status = 'expired', updated_at = NOW() WHERE id = %s",
            (subscription_id,)
        )

    # ------------------------------------------------------------------
    # SCOUT USAGE / RATE LIMITING
    # ------------------------------------------------------------------
    def get_session_fingerprint(self, flask_session) -> str:
        """Get or create a stable session fingerprint for anonymous rate limiting."""
        fp = flask_session.get('session_fingerprint')
        if not fp:
            fp = str(uuid.uuid4())
            flask_session['session_fingerprint'] = fp
        return fp

    def _scout_bucket_count(self, session_id: str, today) -> int:
        rows = self.execute_query(
            "SELECT COUNT(*) as cnt FROM scout_usage WHERE session_id = %s AND usage_date = %s",
            (session_id, today),
        )
        return rows[0]['cnt'] if rows else 0

    def check_scout_usage(self, session_id: str, user_id: int = None, alt_id: str = None) -> Dict:
        """Check how many scout messages remain today.

        Quota binds to the busiest of several buckets so clearing cookies
        doesn't mint a fresh allowance: logged-in users count by user_id;
        anonymous users count by max(session fingerprint, IP+UA hash).
        """
        # Premium users get unlimited
        if user_id:
            if self.has_active_premium(user_id):
                return {'remaining': 999, 'is_premium': True, 'used_today': 0}

        today = date.today()
        if user_id:
            rows = self.execute_query(
                "SELECT COUNT(*) as cnt FROM scout_usage WHERE user_id = %s AND usage_date = %s",
                (user_id, today),
            )
            used = rows[0]['cnt'] if rows else 0
        else:
            used = self._scout_bucket_count(session_id, today)
            if alt_id:
                used = max(used, self._scout_bucket_count(alt_id, today))
        remaining = max(0, FREE_SCOUT_DAILY_LIMIT - used)
        return {'remaining': remaining, 'is_premium': False, 'used_today': used}

    def record_scout_usage(self, session_id: str, user_id: int = None, alt_id: str = None):
        """Record a scout message usage.

        Logged-in usage is one row (counted by user_id). Anonymous usage
        writes the session bucket and, when available, the IP+UA bucket —
        counting takes the max per bucket, never the sum.
        """
        query = """
            INSERT INTO scout_usage (session_id, user_id, usage_date, used_at)
            VALUES (%s, %s, CURRENT_DATE, NOW())
        """
        self.execute_write(query, (session_id, user_id))
        if alt_id and not user_id:
            self.execute_write(query, (alt_id, None))

    # ------------------------------------------------------------------
    # EARLY ADOPTER
    # ------------------------------------------------------------------
    def get_early_adopter_slots_remaining(self) -> int:
        query = """
            SELECT COUNT(*) as cnt FROM subscriptions
            WHERE is_early_adopter = TRUE AND status IN ('active', 'cancelled')
        """
        rows = self.execute_query(query)
        taken = rows[0]['cnt'] if rows else 0
        return max(0, EARLY_ADOPTER_LIMIT - taken)

    # ------------------------------------------------------------------
    # SUBSCRIPTION LIFECYCLE
    # ------------------------------------------------------------------
    def create_subscription(
        self,
        user_id: int,
        plan: str,
        payment_provider: str,
        billing_cycle: str = 'monthly',
        paystack_subscription_code: str = None,
        paystack_customer_code: str = None,
        expires_at_override: datetime = None,
        access_starts_at: datetime = None,
        gw_pass_gameweek: int = None,
    ) -> Optional[int]:
        """Create a new subscription atomically. Returns subscription ID.

        The cancel-existing + insert-new happens in a single transaction.
        For premium_early plans, a SELECT FOR UPDATE on existing early-adopter
        rows serializes slot allocation so concurrent checkouts can't oversell
        past EARLY_ADOPTER_LIMIT.
        """
        now = datetime.now(timezone.utc)
        if expires_at_override is not None:
            expires = expires_at_override
        elif billing_cycle == 'monthly':
            expires = now + timedelta(days=30)
        elif billing_cycle == 'yearly':
            expires = now + timedelta(days=365)
        elif billing_cycle == 'once':
            expires = now + timedelta(hours=48)
        else:
            expires = now + timedelta(days=30)

        conn = self.get_connection()
        try:
            cursor = conn.cursor()

            is_early = False
            slot = None

            if plan == 'premium_early':
                # Lock all early-adopter rows so concurrent transactions queue
                # behind this one rather than racing to the same slot number.
                cursor.execute(
                    "SELECT COUNT(*) FROM subscriptions "
                    "WHERE is_early_adopter = TRUE AND status IN ('active', 'cancelled') "
                    "FOR UPDATE"
                )
                taken = cursor.fetchone()[0]
                if taken >= EARLY_ADOPTER_LIMIT:
                    plan = 'premium_regular'
                else:
                    slot = taken + 1
                    is_early = True

            price = PLAN_PRICES.get(plan, {}).get(billing_cycle, 0)

            # Cancel existing active subscriptions in the same transaction so
            # there is never a window where two active rows exist for the user.
            cursor.execute(
                "UPDATE subscriptions SET status = 'cancelled', cancelled_at = NOW(), "
                "updated_at = NOW() WHERE user_id = %s AND status = 'active'",
                (user_id,)
            )

            cursor.execute("""
                INSERT INTO subscriptions (
                    user_id, plan, status, billing_cycle, price_cents, currency,
                    started_at, expires_at, payment_provider,
                    paystack_subscription_code, paystack_customer_code,
                    is_early_adopter, early_adopter_slot,
                    access_starts_at, gw_pass_gameweek
                ) VALUES (%s, %s, 'active', %s, %s, 'USD', NOW(), %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
            """, (
                user_id, plan, billing_cycle, price, expires, payment_provider,
                paystack_subscription_code, paystack_customer_code,
                is_early, slot,
                access_starts_at, gw_pass_gameweek
            ))

            sub_id = cursor.fetchone()[0]
            conn.commit()
            return sub_id
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def activate_gw_pass(self, user_id: int, payment_provider: str,
                         gameweek: int = None) -> Optional[int]:
        """Activate a gameweek pass anchored to `gameweek` (default: next GW).

        The access window runs from up to PASS_LEAD_DAYS before the chosen
        GW's deadline until the following GW's deadline — so the pass always
        covers a real gameweek regardless of when it was bought. Falls back
        to the legacy 48h window only if no upcoming deadline can be resolved
        (shouldn't happen: purchase is blocked off-season, but a webhook can
        arrive after a state change).
        """
        from services.gw_pass import resolve_pass_gw, pass_window_for_gw

        starts = None
        expires = None
        bound_gw = None
        try:
            bootstrap = _fetch_bootstrap()
            bound_gw = resolve_pass_gw(bootstrap, gameweek)
            if bound_gw is not None:
                window = pass_window_for_gw(bootstrap, bound_gw)
                if window:
                    starts, expires = window
        except Exception:
            logger.exception("GW pass window resolution failed; using 48h fallback")

        if expires is None:
            bound_gw = None
            expires = datetime.now(timezone.utc) + timedelta(hours=48)
            logger.warning(
                "GW pass for user %s activated without a resolvable gameweek "
                "(requested gw=%s) — legacy 48h window applied", user_id, gameweek
            )

        return self.create_subscription(
            user_id=user_id,
            plan='gw_pass',
            payment_provider=payment_provider,
            billing_cycle='once',
            expires_at_override=expires,
            access_starts_at=starts,
            gw_pass_gameweek=bound_gw,
        )

    def cancel_subscription(self, subscription_id: int):
        """Cancel a subscription (keeps access until expiry)."""
        self.execute_write(
            "UPDATE subscriptions SET status = 'cancelled', cancelled_at = NOW(), updated_at = NOW() WHERE id = %s",
            (subscription_id,)
        )

    # ------------------------------------------------------------------
    # FREE TRIAL
    # ------------------------------------------------------------------
    def start_trial(self, user_id: int) -> bool:
        """Start a free trial for a new user. No-ops if any subscription already exists. Returns True if trial was created."""
        existing = self.execute_query(
            "SELECT id FROM subscriptions WHERE user_id = %s LIMIT 1",
            (user_id,)
        )
        if existing:
            return False
        now = datetime.now(timezone.utc)
        expires = now + timedelta(days=FREE_TRIAL_DAYS)
        self.execute_write(
            """
            INSERT INTO subscriptions (
                user_id, plan, status, billing_cycle, price_cents, currency,
                started_at, expires_at, trial_started_at, trial_expires_at,
                payment_provider
            ) VALUES (%s, 'free_trial', 'active', 'once', 0, 'USD', %s, %s, %s, %s, 'trial')
            """,
            (user_id, now, expires, now, expires)
        )
        logger.info(f"Started 30-day free trial for user {user_id}")
        return True

    def get_trial_days_remaining(self, user_id: int) -> Optional[int]:
        """Returns whole days remaining in an active free trial, or None if not in trial."""
        rows = self.execute_query(
            """
            SELECT trial_expires_at FROM subscriptions
            WHERE user_id = %s AND plan = 'free_trial' AND status = 'active'
            ORDER BY created_at DESC LIMIT 1
            """,
            (user_id,)
        )
        if not rows or not rows[0].get('trial_expires_at'):
            return None
        expires_at = rows[0]['trial_expires_at']
        now = datetime.now(timezone.utc)
        if expires_at < now:
            return None
        return max(0, (expires_at.date() - now.date()).days)

    # ------------------------------------------------------------------
    # PAYMENTS
    # ------------------------------------------------------------------
    def record_payment(
        self,
        user_id: int,
        amount_cents: int,
        currency: str,
        provider: str,
        provider_reference: str = None,
        provider_data: dict = None,
        subscription_id: int = None,
        crypto_currency: str = None,
        crypto_amount: str = None,
        crypto_address: str = None,
        status: str = 'pending'
    ) -> Optional[int]:
        """Record a payment. Returns payment ID."""
        import json as _json
        query = """
            INSERT INTO payments (
                user_id, subscription_id, amount_cents, currency, status,
                provider, provider_reference, provider_data,
                crypto_currency, crypto_amount, crypto_address
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
        """
        return self.execute_write(query, (
            user_id, subscription_id, amount_cents, currency, status,
            provider, provider_reference,
            _json.dumps(provider_data) if provider_data else None,
            crypto_currency, crypto_amount, crypto_address
        ))

    def update_payment_status(self, payment_id: int, status: str, provider_data: dict = None):
        import json as _json
        if provider_data:
            self.execute_write(
                "UPDATE payments SET status = %s, provider_data = %s, updated_at = NOW() WHERE id = %s",
                (status, _json.dumps(provider_data), payment_id)
            )
        else:
            self.execute_write(
                "UPDATE payments SET status = %s, updated_at = NOW() WHERE id = %s",
                (status, payment_id)
            )

    def get_payment_by_reference(self, provider_reference: str) -> Optional[Dict]:
        query = "SELECT * FROM payments WHERE provider_reference = %s"
        rows = self.execute_query(query, (provider_reference,))
        return rows[0] if rows else None


# =========================================================================
# ACCESS HELPER + DECORATOR
# =========================================================================
def session_has_premium_access(allow_gw_pass: bool = True) -> bool:
    """Single source of truth for premium access, used by the decorator and the
    template context. Honors admin sessions and the COMP_EMAILS allowlist before
    falling back to the user's subscription.

    allow_gw_pass=False gates Premium-only features (excludes the one-off GW Pass).
    """
    from flask import session
    if session.get('is_admin'):
        return True
    email = (session.get('user_email') or '').strip().lower()
    if email and email in COMP_EMAILS:
        return True
    user_id = session.get('user_id')
    if not user_id:
        return False
    try:
        return get_subscription_service().has_active_premium(user_id, allow_gw_pass)
    except Exception as e:
        logger.error(f"Error checking premium status: {e}")
        return True  # fail-open on DB errors -- don't block paying users on an outage


def premium_required(feature=None, allow_gw_pass: bool = True):
    """Decorator to gate routes behind premium subscription.

    Returns a 402 JSON payload for AJAX/API requests and a redirect to /pricing
    for full-page requests.
    """
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            from flask import request, redirect, url_for, jsonify
            if session_has_premium_access(allow_gw_pass):
                return f(*args, **kwargs)
            wants_json = (
                request.path.startswith('/api') or '/api/' in request.path
                or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
                or 'application/json' in (request.headers.get('Accept') or '')
            )
            if wants_json:
                return jsonify({
                    'error': 'premium_required',
                    'upgrade_url': url_for('subscription.pricing'),
                }), 402
            return redirect(url_for('subscription.pricing'))
        return decorated_function
    return decorator


# =========================================================================
# SINGLETON
# =========================================================================
_instance = None


def get_subscription_service() -> SubscriptionService:
    global _instance
    if _instance is None:
        _instance = SubscriptionService()
    return _instance
