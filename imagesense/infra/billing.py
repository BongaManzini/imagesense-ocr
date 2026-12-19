"""
ImageSense - Production Billing Provider Integrations
Supports:
- PaystackBillingProvider (HMAC-SHA512 webhook verification + /transaction/initialize)
- PayFastBillingProvider (South Africa ITN MD5 signature verification)
- MockBillingProvider (strictly gated to dev/test environments)
"""

import os
import hmac
import json
import uuid
import hashlib
import urllib.request
import urllib.parse
from abc import ABC, abstractmethod
from typing import Dict, Any, Optional, Callable

from imagesense.infra import plans


class BillingProvider(ABC):
    name: str

    @abstractmethod
    def create_checkout_session(
        self,
        tenant_id: str,
        plan_id: str,
        success_url: str,
        cancel_url: str,
        customer_email: str = "billing@imagesense.local"
    ) -> Dict[str, Any]:
        pass

    @abstractmethod
    def verify_webhook_signature(self, raw_body: bytes, headers: Dict[str, str]) -> bool:
        pass

    @abstractmethod
    def parse_webhook_event(self, raw_body: bytes) -> Optional[Dict[str, Any]]:
        pass


class MockBillingProvider(BillingProvider):
    """Dev/test-only billing provider using HMAC-SHA256 signed webhooks."""

    name = "mock"

    def __init__(self, secret: Optional[str] = None):
        self.secret = (secret or os.environ.get("BILLING_WEBHOOK_SECRET") or "mock-billing-dev-secret").encode("utf-8")

    def create_checkout_session(
        self,
        tenant_id: str,
        plan_id: str,
        success_url: str,
        cancel_url: str,
        customer_email: str = "billing@imagesense.local"
    ) -> Dict[str, Any]:
        plan = plans.get_plan(plan_id)
        session_id = f"chk_{uuid.uuid4().hex[:16]}"
        return {
            "provider": self.name,
            "session_id": session_id,
            "reference": session_id,
            "authorization_url": f"{success_url}?session_id={session_id}&plan={plan.id}",
            "checkout_url": f"{success_url}?session_id={session_id}&plan={plan.id}",
            "amount_zar_cents": plan.price_zar_cents,
            "plan_id": plan.id,
            "tenant_id": tenant_id,
        }

    def sign_payload(self, raw_body: bytes) -> str:
        return hmac.new(self.secret, raw_body, hashlib.sha256).hexdigest()

    def verify_webhook_signature(self, raw_body: bytes, headers: Dict[str, str]) -> bool:
        supplied = headers.get("X-Billing-Signature") or headers.get("x-billing-signature") or ""
        if not supplied:
            return False
        expected = self.sign_payload(raw_body)
        return hmac.compare_digest(expected, supplied.strip())

    def parse_webhook_event(self, raw_body: bytes) -> Optional[Dict[str, Any]]:
        try:
            data = json.loads(raw_body.decode("utf-8"))
        except Exception:
            return None
        if not isinstance(data, dict):
            return None
        if data.get("event") not in ("subscription.activated", "charge.success"):
            return None
        plan_id = str(data.get("plan_id") or "pro")
        plan = plans.get_plan(plan_id)
        return {
            "event_id": str(data.get("event_id") or ""),
            "tenant_id": str(data.get("tenant_id") or ""),
            "plan_id": plan.id,
            "credits": plan.credits_granted,
        }


class PaystackBillingProvider(BillingProvider):
    """Production Paystack Checkout & HMAC-SHA512 Webhook integration."""

    name = "paystack"

    def __init__(
        self,
        secret_key: Optional[str] = None,
        http_poster: Optional[Callable[[str, bytes, Dict[str, str]], Dict[str, Any]]] = None
    ):
        key = (secret_key or os.environ.get("PAYSTACK_SECRET_KEY") or "").strip()
        if not key:
            raise RuntimeError("PAYSTACK_SECRET_KEY must be configured for PaystackBillingProvider.")
        self.secret_key = key
        self._http_poster = http_poster

    def create_checkout_session(
        self,
        tenant_id: str,
        plan_id: str,
        success_url: str,
        cancel_url: str,
        customer_email: str = "billing@imagesense.local"
    ) -> Dict[str, Any]:
        plan = plans.get_plan(plan_id)
        if plan.price_zar_cents <= 0:
            raise ValueError("Cannot create paid checkout for free plan.")

        reference = f"img_{uuid.uuid4().hex[:16]}"
        payload = json.dumps({
            "email": customer_email,
            "amount": plan.price_zar_cents,  # Always server-derived from plans.py
            "currency": "ZAR",
            "reference": reference,
            "callback_url": success_url,
            "metadata": {
                "tenant_id": tenant_id,
                "plan_id": plan.id,
                "cancel_action": cancel_url,
            },
        }).encode("utf-8")

        headers = {
            "Authorization": f"Bearer {self.secret_key}",
            "Content-Type": "application/json",
        }
        url = "https://api.paystack.co/transaction/initialize"

        if self._http_poster is not None:
            res_json = self._http_poster(url, payload, headers)
        else:
            req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=15) as resp:
                res_json = json.loads(resp.read().decode("utf-8"))

        if not res_json.get("status"):
            raise RuntimeError(f"Paystack initialization failed: {res_json.get('message', 'unknown error')}")

        data = res_json.get("data", {})
        return {
            "provider": self.name,
            "session_id": data.get("reference", reference),
            "reference": data.get("reference", reference),
            "authorization_url": data.get("authorization_url", ""),
            "checkout_url": data.get("authorization_url", ""),
            "amount_zar_cents": plan.price_zar_cents,
            "plan_id": plan.id,
            "tenant_id": tenant_id,
        }

    def verify_webhook_signature(self, raw_body: bytes, headers: Dict[str, str]) -> bool:
        supplied = ""
        for k, v in headers.items():
            if k.lower() == "x-paystack-signature":
                supplied = v.strip()
                break
        if not supplied:
            return False
        expected = hmac.new(self.secret_key.encode("utf-8"), raw_body, hashlib.sha512).hexdigest()
        return hmac.compare_digest(expected.lower(), supplied.lower())

    def parse_webhook_event(self, raw_body: bytes) -> Optional[Dict[str, Any]]:
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except Exception:
            return None
        if not isinstance(payload, dict):
            return None
        if payload.get("event") not in ("charge.success", "subscription.create"):
            return None

        data = payload.get("data") or {}
        metadata = data.get("metadata") or {}
        plan_id = str(metadata.get("plan_id") or "pro")
        plan = plans.get_plan(plan_id)
        event_id = str(data.get("id") or data.get("reference") or "")
        tenant_id = str(metadata.get("tenant_id") or "")
        if not event_id or not tenant_id:
            return None
        return {
            "event_id": event_id,
            "tenant_id": tenant_id,
            "plan_id": plan.id,
            "credits": plan.credits_granted,
        }


class PayFastBillingProvider(BillingProvider):
    """South Africa PayFast ITN checkout & MD5 signature verification."""

    name = "payfast"

    def __init__(
        self,
        merchant_id: Optional[str] = None,
        merchant_key: Optional[str] = None,
        passphrase: Optional[str] = None
    ):
        self.merchant_id = (merchant_id or os.environ.get("PAYFAST_MERCHANT_ID") or "").strip()
        self.merchant_key = (merchant_key or os.environ.get("PAYFAST_MERCHANT_KEY") or "").strip()
        self.passphrase = (passphrase or os.environ.get("PAYFAST_PASSPHRASE") or "").strip()
        if not self.merchant_id or not self.merchant_key:
            raise RuntimeError("PAYFAST_MERCHANT_ID and PAYFAST_MERCHANT_KEY must be configured for PayFastBillingProvider.")

    def _compute_signature(self, params: Dict[str, str]) -> str:
        filtered = [(k, str(v).strip()) for k, v in params.items() if k != "signature" and str(v).strip() != ""]
        query = "&".join(f"{k}={urllib.parse.quote_plus(v)}" for k, v in filtered)
        if self.passphrase:
            query += f"&passphrase={urllib.parse.quote_plus(self.passphrase)}"
        return hashlib.md5(query.encode("utf-8")).hexdigest()  # nosec B324 - PayFast ITN protocol requires MD5

    def create_checkout_session(
        self,
        tenant_id: str,
        plan_id: str,
        success_url: str,
        cancel_url: str,
        customer_email: str = "billing@imagesense.local"
    ) -> Dict[str, Any]:
        plan = plans.get_plan(plan_id)
        if plan.price_zar_cents <= 0:
            raise ValueError("Cannot create paid checkout for free plan.")
        ref = f"pf_{uuid.uuid4().hex[:14]}"
        params = {
            "merchant_id": self.merchant_id,
            "merchant_key": self.merchant_key,
            "return_url": success_url,
            "cancel_url": cancel_url,
            "m_payment_id": ref,
            "amount": f"{plan.price_zar_cents / 100:.2f}",
            "item_name": f"ImageSense {plan.name}",
            "custom_str1": tenant_id,
            "custom_str2": plan.id,
        }
        params["signature"] = self._compute_signature(params)
        base_host = "https://sandbox.payfast.co.za/eng/process" if os.environ.get("PAYFAST_SANDBOX", "true").lower() == "true" else "https://www.payfast.co.za/eng/process"
        auth_url = f"{base_host}?{urllib.parse.urlencode(params)}"
        return {
            "provider": self.name,
            "session_id": ref,
            "reference": ref,
            "authorization_url": auth_url,
            "checkout_url": auth_url,
            "amount_zar_cents": plan.price_zar_cents,
            "plan_id": plan.id,
            "tenant_id": tenant_id,
        }

    def verify_webhook_signature(self, raw_body: bytes, headers: Dict[str, str]) -> bool:
        try:
            parsed = urllib.parse.parse_qs(raw_body.decode("utf-8"), keep_blank_values=True)
            flat = {k: v[0] for k, v in parsed.items()}
        except Exception:
            return False
        supplied = flat.get("signature", "").strip()
        if not supplied:
            return False
        expected = self._compute_signature(flat)
        return hmac.compare_digest(expected.lower(), supplied.lower())

    def parse_webhook_event(self, raw_body: bytes) -> Optional[Dict[str, Any]]:
        try:
            parsed = urllib.parse.parse_qs(raw_body.decode("utf-8"), keep_blank_values=True)
            flat = {k: v[0] for k, v in parsed.items()}
        except Exception:
            return None
        if flat.get("payment_status", "").upper() != "COMPLETE":
            return None
        plan_id = flat.get("custom_str2") or "pro"
        plan = plans.get_plan(plan_id)
        event_id = flat.get("pf_payment_id") or flat.get("m_payment_id") or ""
        tenant_id = flat.get("custom_str1") or ""
        if not event_id or not tenant_id:
            return None
        return {
            "event_id": event_id,
            "tenant_id": tenant_id,
            "plan_id": plan.id,
            "credits": plan.credits_granted,
        }


def get_billing_provider(provider_override: Optional[str] = None) -> BillingProvider:
    provider = (provider_override or os.environ.get("BILLING_PROVIDER") or "mock").strip().lower()
    is_prod = os.environ.get("FLASK_ENV", "").strip().lower() == "production"

    if provider == "paystack":
        return PaystackBillingProvider()
    if provider == "payfast":
        return PayFastBillingProvider()
    if is_prod:
        raise RuntimeError("BILLING_PROVIDER='mock' is forbidden in production. Configure 'paystack' or 'payfast'.")
    return MockBillingProvider()
