"""
LemonSqueezy Payment Service
REST API wrapper for LemonSqueezy payment processing.
LemonSqueezy is a merchant-of-record — they handle tax/VAT globally.
"""
import os
import hmac
import hashlib
import requests
import logging
from typing import Dict, Optional

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

BASE_URL = "https://api.lemonsqueezy.com/v1"

# Maps (plan, billing_cycle) → env var name holding the LS variant ID.
# Both premium_early and premium_regular share the same variants; the active
# price is set in the LS dashboard (swap variants when early-adopter slots fill up).
_VARIANT_ENV = {
    ('premium_early',   'monthly'): 'LS_VARIANT_PREMIUM_MONTHLY',
    ('premium_early',   'yearly'):  'LS_VARIANT_PREMIUM_YEARLY',
    ('premium_regular', 'monthly'): 'LS_VARIANT_PREMIUM_MONTHLY',
    ('premium_regular', 'yearly'):  'LS_VARIANT_PREMIUM_YEARLY',
    ('gw_pass',         'once'):    'LS_VARIANT_GW_PASS',
}


class LemonSqueezyService:
    """LemonSqueezy REST API wrapper."""

    def __init__(self):
        self.api_key       = os.getenv('LEMONSQUEEZY_API_KEY')
        self.store_id      = os.getenv('LEMONSQUEEZY_STORE_ID')
        self.webhook_secret = os.getenv('LEMONSQUEEZY_WEBHOOK_SECRET')
        self._variant_ids  = {
            key: os.getenv(env_name)
            for key, env_name in _VARIANT_ENV.items()
        }
        self.is_configured = bool(
            self.api_key and self.store_id and self.webhook_secret
            and all(self._variant_ids.values())
        )
        if not self.is_configured:
            logger.warning(
                "LemonSqueezy not configured — "
                "LEMONSQUEEZY_API_KEY / LEMONSQUEEZY_STORE_ID / "
                "LEMONSQUEEZY_WEBHOOK_SECRET / LS_VARIANT_* missing"
            )

    def _headers(self) -> Dict:
        return {
            'Authorization': f'Bearer {self.api_key}',
            'Accept': 'application/vnd.api+json',
            'Content-Type': 'application/vnd.api+json',
        }

    def get_variant_id(self, plan: str, billing_cycle: str) -> Optional[str]:
        """Return the LS variant ID for a given plan + billing cycle."""
        return self._variant_ids.get((plan, billing_cycle))

    # ------------------------------------------------------------------
    # CHECKOUT
    # ------------------------------------------------------------------
    def create_checkout(
        self,
        email: str,
        variant_id: str,
        custom_data: dict = None,
        redirect_url: str = None,
    ) -> Optional[str]:
        """
        Create a LemonSqueezy hosted checkout and return the checkout URL.

        custom_data is stored in meta.custom_data on webhook events so the
        webhook handler can recover plan/billing_cycle/user_id without a
        separate lookup.
        """
        if not self.is_configured:
            logger.error("LemonSqueezy not configured")
            return None

        attributes = {
            'checkout_data': {
                'email': email,
                'custom': custom_data or {},
            },
        }
        if redirect_url:
            attributes['product_options'] = {'redirect_url': redirect_url}

        payload = {
            'data': {
                'type': 'checkouts',
                'attributes': attributes,
                'relationships': {
                    'store': {
                        'data': {'type': 'stores', 'id': str(self.store_id)}
                    },
                    'variant': {
                        'data': {'type': 'variants', 'id': str(variant_id)}
                    },
                },
            }
        }

        try:
            resp = requests.post(
                f"{BASE_URL}/checkouts",
                json=payload,
                headers=self._headers(),
                timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()
            return data['data']['attributes']['url']
        except Exception as e:
            logger.error(f"LemonSqueezy create_checkout error: {e}")
            return None

    # ------------------------------------------------------------------
    # WEBHOOK VERIFICATION
    # ------------------------------------------------------------------
    def verify_webhook_signature(self, payload_bytes: bytes, signature: str) -> bool:
        """Verify LS webhook signature using HMAC-SHA256."""
        if not self.webhook_secret:
            return False
        expected = hmac.new(
            self.webhook_secret.encode('utf-8'),
            payload_bytes,
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected, signature)


# =========================================================================
# SINGLETON
# =========================================================================
_instance = None


def get_lemonsqueezy_service() -> LemonSqueezyService:
    global _instance
    if _instance is None:
        _instance = LemonSqueezyService()
    return _instance
