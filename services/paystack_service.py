"""
Paystack Payment Service
REST API wrapper for Paystack payment processing.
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

BASE_URL = "https://api.paystack.co"


class PaystackService:
    """Paystack REST API wrapper."""

    def __init__(self):
        self.secret_key = os.getenv("PAYSTACK_SECRET_KEY")
        self.public_key = os.getenv("PAYSTACK_PUBLIC_KEY")
        self.is_configured = bool(self.secret_key and self.public_key)
        if not self.is_configured:
            logger.warning("Paystack not configured -- PAYSTACK_SECRET_KEY / PAYSTACK_PUBLIC_KEY missing")

    def _headers(self) -> Dict:
        return {
            "Authorization": f"Bearer {self.secret_key}",
            "Content-Type": "application/json",
        }

    # ------------------------------------------------------------------
    # TRANSACTIONS
    # ------------------------------------------------------------------
    def initialize_transaction(
        self,
        email: str,
        amount_cents: int,
        reference: str,
        callback_url: str,
        metadata: dict = None
    ) -> Optional[Dict]:
        """
        Initialize a Paystack transaction.
        amount_cents is in the smallest currency unit (kobo for NGN, cents for USD/GHS).
        Returns dict with authorization_url, access_code, reference.
        """
        if not self.is_configured:
            logger.error("Paystack not configured")
            return None

        payload = {
            "email": email,
            "amount": amount_cents,
            "reference": reference,
            "callback_url": callback_url,
            "currency": "USD",
        }
        if metadata:
            payload["metadata"] = metadata

        try:
            resp = requests.post(f"{BASE_URL}/transaction/initialize", json=payload, headers=self._headers(), timeout=15)
            data = resp.json()
            if data.get("status"):
                return data["data"]
            logger.error(f"Paystack initialize failed: {data.get('message')}")
            return None
        except Exception as e:
            logger.error(f"Paystack initialize error: {e}")
            return None

    def verify_transaction(self, reference: str) -> Optional[Dict]:
        """Verify a Paystack transaction by reference."""
        if not self.is_configured:
            return None
        try:
            resp = requests.get(f"{BASE_URL}/transaction/verify/{reference}", headers=self._headers(), timeout=15)
            data = resp.json()
            if data.get("status"):
                return data["data"]
            logger.error(f"Paystack verify failed: {data.get('message')}")
            return None
        except Exception as e:
            logger.error(f"Paystack verify error: {e}")
            return None

    # ------------------------------------------------------------------
    # SUBSCRIPTIONS
    # ------------------------------------------------------------------
    def create_subscription(self, customer_email: str, plan_code: str, authorization_code: str = None) -> Optional[Dict]:
        """Create a recurring subscription."""
        if not self.is_configured:
            return None
        payload = {
            "customer": customer_email,
            "plan": plan_code,
        }
        if authorization_code:
            payload["authorization"] = authorization_code
        try:
            resp = requests.post(f"{BASE_URL}/subscription", json=payload, headers=self._headers(), timeout=15)
            data = resp.json()
            if data.get("status"):
                return data["data"]
            logger.error(f"Paystack create subscription failed: {data.get('message')}")
            return None
        except Exception as e:
            logger.error(f"Paystack subscription error: {e}")
            return None

    def cancel_subscription(self, subscription_code: str, email_token: str) -> bool:
        """Cancel a Paystack subscription."""
        if not self.is_configured:
            return False
        payload = {
            "code": subscription_code,
            "token": email_token,
        }
        try:
            resp = requests.post(f"{BASE_URL}/subscription/disable", json=payload, headers=self._headers(), timeout=15)
            data = resp.json()
            return data.get("status", False)
        except Exception as e:
            logger.error(f"Paystack cancel error: {e}")
            return False

    # ------------------------------------------------------------------
    # WEBHOOK VERIFICATION
    # ------------------------------------------------------------------
    def verify_webhook_signature(self, payload_bytes: bytes, signature: str) -> bool:
        """Verify Paystack webhook signature using HMAC-SHA512."""
        if not self.secret_key:
            return False
        expected = hmac.new(
            self.secret_key.encode('utf-8'),
            payload_bytes,
            hashlib.sha512
        ).hexdigest()
        return hmac.compare_digest(expected, signature)


# =========================================================================
# SINGLETON
# =========================================================================
_instance = None


def get_paystack_service() -> PaystackService:
    global _instance
    if _instance is None:
        _instance = PaystackService()
    return _instance
