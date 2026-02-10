"""
Crypto Payment Service (NOWPayments)
REST API wrapper for cryptocurrency payments.
"""
import os
import hmac
import hashlib
import requests
import logging
import json
from typing import Dict, Optional

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

BASE_URL = "https://api.nowpayments.io/v1"

SUPPORTED_CURRENCIES = {
    'usdttrc20': {'name': 'USDT (TRC-20)', 'icon': 'usdt'},
    'usdctrc20': {'name': 'USDC (TRC-20)', 'icon': 'usdc'},
    'btc':       {'name': 'Bitcoin',        'icon': 'btc'},
    'eth':       {'name': 'Ethereum',       'icon': 'eth'},
}


class CryptoService:
    """NOWPayments API wrapper for crypto payments."""

    def __init__(self):
        self.api_key = os.getenv("NOWPAYMENTS_API_KEY")
        self.ipn_secret = os.getenv("NOWPAYMENTS_IPN_SECRET")
        self.is_configured = bool(self.api_key)
        if not self.is_configured:
            logger.warning("NOWPayments not configured -- NOWPAYMENTS_API_KEY missing")

    def _headers(self) -> Dict:
        return {
            "x-api-key": self.api_key,
            "Content-Type": "application/json",
        }

    # ------------------------------------------------------------------
    # PAYMENTS
    # ------------------------------------------------------------------
    def create_payment(
        self,
        amount_usd: float,
        order_id: str,
        crypto_currency: str = 'usdttrc20',
        description: str = 'Fanap Premium'
    ) -> Optional[Dict]:
        """
        Create a NOWPayments invoice.
        Returns dict with payment_id, pay_address, pay_amount, pay_currency, etc.
        """
        if not self.is_configured:
            logger.error("NOWPayments not configured")
            return None

        payload = {
            "price_amount": amount_usd,
            "price_currency": "usd",
            "pay_currency": crypto_currency,
            "order_id": order_id,
            "order_description": description,
        }

        try:
            resp = requests.post(f"{BASE_URL}/payment", json=payload, headers=self._headers(), timeout=15)
            data = resp.json()
            if 'payment_id' in data:
                return data
            logger.error(f"NOWPayments create failed: {data}")
            return None
        except Exception as e:
            logger.error(f"NOWPayments create error: {e}")
            return None

    def get_payment_status(self, payment_id: str) -> Optional[Dict]:
        """Get payment status from NOWPayments."""
        if not self.is_configured:
            return None
        try:
            resp = requests.get(f"{BASE_URL}/payment/{payment_id}", headers=self._headers(), timeout=15)
            data = resp.json()
            return data if 'payment_status' in data else None
        except Exception as e:
            logger.error(f"NOWPayments status error: {e}")
            return None

    # ------------------------------------------------------------------
    # IPN VERIFICATION
    # ------------------------------------------------------------------
    def verify_ipn_signature(self, payload_bytes: bytes, signature: str) -> bool:
        """Verify NOWPayments IPN callback signature using HMAC-SHA512."""
        if not self.ipn_secret:
            return False
        # NOWPayments sorts the JSON keys before hashing
        try:
            payload_dict = json.loads(payload_bytes)
            sorted_payload = json.dumps(payload_dict, sort_keys=True, separators=(',', ':'))
            expected = hmac.new(
                self.ipn_secret.encode('utf-8'),
                sorted_payload.encode('utf-8'),
                hashlib.sha512
            ).hexdigest()
            return hmac.compare_digest(expected, signature)
        except Exception as e:
            logger.error(f"IPN signature verification error: {e}")
            return False


# =========================================================================
# SINGLETON
# =========================================================================
_instance = None


def get_crypto_service() -> CryptoService:
    global _instance
    if _instance is None:
        _instance = CryptoService()
    return _instance
