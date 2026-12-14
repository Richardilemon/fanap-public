"""
Polar.sh Payment Service
REST API wrapper for Polar.sh payment processing.
Polar is a merchant-of-record (Stripe-backed) — they handle global VAT/tax.
"""
import os
import hmac
import base64
import hashlib
import time
import requests
import logging
from typing import Dict, Optional, Mapping

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

BASE_URL = "https://api.polar.sh/v1"
WEBHOOK_TOLERANCE_SECONDS = 5 * 60

# Polar selects the API version from the `Polar-Version` header, not the URL.
# Pin it explicitly: an unpinned client follows Polar's default, which moves to
# 2027-01 (breaking changes) on 2027-01-11. Bump only after testing the new
# version in the Polar sandbox. The webhook endpoint's api_version is set
# separately in the Polar dashboard; keep it on the same version.
POLAR_API_VERSION = "2026-10"  # season-pinned: Polar API date (YYYY-MM), not a season

# Maps (plan, billing_cycle) → env var name holding the Polar Product ID.
# Both premium_early and premium_regular share the same Products; the active
# Price is set in the Polar dashboard (swap Products when early-adopter slots fill up).
_PRODUCT_ENV = {
    ('premium_early',   'monthly'): 'POLAR_PRODUCT_PREMIUM_MONTHLY',
    ('premium_early',   'yearly'):  'POLAR_PRODUCT_PREMIUM_YEARLY',
    ('premium_regular', 'monthly'): 'POLAR_PRODUCT_PREMIUM_MONTHLY',
    ('premium_regular', 'yearly'):  'POLAR_PRODUCT_PREMIUM_YEARLY',
    ('gw_pass',         'once'):    'POLAR_PRODUCT_GW_PASS',
}


class PolarService:
    """Polar.sh REST API wrapper."""

    def __init__(self):
        self.access_token    = os.getenv('POLAR_ACCESS_TOKEN')
        self.organization_id = os.getenv('POLAR_ORGANIZATION_ID')
        self.webhook_secret  = os.getenv('POLAR_WEBHOOK_SECRET')
        self._product_ids = {
            key: os.getenv(env_name)
            for key, env_name in _PRODUCT_ENV.items()
        }
        self.is_configured = bool(
            self.access_token and self.organization_id and self.webhook_secret
            and all(self._product_ids.values())
        )
        if not self.is_configured:
            # Name the exact vars that are missing/blank so Render (or any deploy)
            # logs point straight at the culprit — a single mis-keyed var (e.g. a
            # bulk .env paste leaving trailing spaces in the key) disables the
            # whole card path.
            required = {
                'POLAR_ACCESS_TOKEN': self.access_token,
                'POLAR_ORGANIZATION_ID': self.organization_id,
                'POLAR_WEBHOOK_SECRET': self.webhook_secret,
            }
            required.update({
                env_name: self._product_ids[key]
                for key, env_name in _PRODUCT_ENV.items()
            })
            missing = sorted(name for name, val in required.items() if not val)
            logger.warning(
                "Polar not configured — card payments disabled. "
                "Missing/blank env vars: %s",
                ", ".join(missing),
            )

    def _headers(self) -> Dict:
        return {
            'Authorization': f'Bearer {self.access_token}',
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'Polar-Version': POLAR_API_VERSION,
        }

    def get_product_id(self, plan: str, billing_cycle: str) -> Optional[str]:
        """Return the Polar Product ID for a given plan + billing cycle."""
        return self._product_ids.get((plan, billing_cycle))

    # ------------------------------------------------------------------
    # CHECKOUT
    # ------------------------------------------------------------------
    def create_checkout(
        self,
        email: str,
        product_id: str,
        custom_data: dict = None,
        success_url: str = None,
    ) -> Optional[str]:
        """
        Create a Polar hosted checkout and return the checkout URL.

        custom_data is stored as `metadata` on the resulting subscription/order,
        so the webhook handler can recover plan/billing_cycle/user_id without a
        separate lookup.
        """
        if not self.is_configured:
            logger.error("Polar not configured")
            return None

        # Polar validates each metadata value (min_length 1); drop empties so a
        # blank value can never 422 the whole checkout.
        metadata = {k: v for k, v in (custom_data or {}).items() if v not in (None, '')}
        payload = {
            'products': [product_id],
            'customer_email': email,
            'metadata': metadata,
        }
        if success_url:
            payload['success_url'] = success_url

        try:
            resp = requests.post(
                f"{BASE_URL}/checkouts",
                json=payload,
                headers=self._headers(),
                timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()
            return data.get('url')
        except Exception as e:
            logger.error(f"Polar create_checkout error: {e}")
            return None

    # ------------------------------------------------------------------
    # WEBHOOK VERIFICATION (Standard Webhooks spec)
    # ------------------------------------------------------------------
    def verify_webhook_signature(
        self,
        payload_bytes: bytes,
        headers: Mapping[str, str],
    ) -> bool:
        """
        Verify Polar webhook signature per the Standard Webhooks spec.

        Headers expected:
          webhook-id        — unique event id
          webhook-timestamp — unix seconds, validated within ±5 min
          webhook-signature — space-separated `v1,<base64sig>` entries

        Secret format: `whsec_<base64-encoded-secret>` — the base64-decoded
        bytes are the HMAC-SHA256 key.
        """
        if not self.webhook_secret:
            return False

        # Header names are case-insensitive; Flask's request.headers is a
        # case-insensitive dict, but we normalize defensively.
        h = {k.lower(): v for k, v in headers.items()}
        msg_id    = h.get('webhook-id')
        timestamp = h.get('webhook-timestamp')
        signature = h.get('webhook-signature')

        if not (msg_id and timestamp and signature):
            return False

        # Reject stale/forward-dated timestamps to limit replay window
        try:
            ts = int(timestamp)
        except (TypeError, ValueError):
            logger.warning("Polar webhook rejected: invalid timestamp header")
            return False
        if abs(time.time() - ts) > WEBHOOK_TOLERANCE_SECONDS:
            return False

        # Strip the `whsec_` prefix and base64-decode to get the HMAC key
        secret = self.webhook_secret
        if secret.startswith('whsec_'):
            secret = secret[len('whsec_'):]
        try:
            key = base64.b64decode(secret)
        except Exception:
            # Misconfiguration — no webhook will ever verify with a bad secret.
            logger.error("POLAR_WEBHOOK_SECRET is not valid base64; rejecting webhook")
            return False

        signed_payload = f"{msg_id}.{timestamp}.".encode('utf-8') + payload_bytes
        expected = base64.b64encode(
            hmac.new(key, signed_payload, hashlib.sha256).digest()
        ).decode('utf-8')

        # `signature` may contain multiple space-separated `v1,<sig>` entries
        for part in signature.split(' '):
            version, _, sig = part.partition(',')
            if version == 'v1' and hmac.compare_digest(sig, expected):
                return True
        return False


# =========================================================================
# SINGLETON
# =========================================================================
_instance = None


def get_polar_service() -> PolarService:
    global _instance
    if _instance is None:
        _instance = PolarService()
    return _instance
