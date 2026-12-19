"""
Tests for iLovePDF-style Freemium Entitlements, SEO Routes, and Billing Webhooks.
Run via:
    python -m unittest tests/test_freemium_and_billing.py
"""

import io
import json
import unittest
from PIL import Image, ImageDraw

from imagesense.infra import billing
from app import app


def _make_png_bytes() -> bytes:
    img = Image.new("RGB", (400, 200), color=(255, 255, 255))
    ImageDraw.Draw(img).text((10, 20), "Item Qty Price Total\nOil 2 45.00 90.00", fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class TestFreemiumAndBilling(unittest.TestCase):

    def setUp(self):
        app.config["TESTING"] = True
        self.client = app.test_client()
        self.png = _make_png_bytes()

    def test_seo_tool_routes_and_pricing_page(self):
        for path in (
            "/till-slip-to-excel", "/bank-statement-to-csv", "/invoice-to-xero",
            "/waybill-to-excel", "/pricing", "/privacy", "/terms"
        ):
            r = self.client.get(path)
            self.assertEqual(r.status_code, 200, f"{path} should return 200")
            self.assertEqual(r.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(r.headers.get("X-Frame-Options"), "DENY")
            self.assertIn("Content-Security-Policy", r.headers)

    def test_free_guest_limits_enforced_and_webhook_upgrades_to_pro(self):
        # 1. Guest upload > 3 files rejected with 402
        r_over = self.client.post(
            "/upload",
            headers={"Accept": "application/json"},
            data={
                "document": [
                    (io.BytesIO(self.png), f"f{i}.png") for i in range(4)
                ],
                "preset": "auto",
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(r_over.status_code, 402)
        self.assertTrue(r_over.get_json()["upgrade_required"])

        # 2. Guest Free save_and_export -> CSV allowed, Xero gated (402)
        r_save = self.client.post(
            "/api/save_and_export",
            json={"table_data": [["Description", "Quantity", "Unit Price", "Total"], ["Oil", "2", "45.00", "90.00"]]},
        )
        self.assertEqual(r_save.status_code, 200)
        files = r_save.get_json()["files"]
        self.assertEqual(self.client.get(f"/download/{files['csv']}").status_code, 200)
        self.assertEqual(self.client.get(f"/download/{files['xero']}").status_code, 402)

        # 3. Cloud VLM gated on Free plan (402)
        r_vlm = self.client.post(
            "/api/llm_refine",
            json={"table_data": [["Description", "Total"], ["Oil", "90.00"]], "use_cloud_vlm": True},
        )
        self.assertEqual(r_vlm.status_code, 402)
        self.assertTrue(r_vlm.get_json()["upgrade_required"])

        # 4. Checkout & Webhook upgrade (invalid sig -> 401, valid sig -> 200, replay -> idempotent)
        r_chk = self.client.post("/api/billing/checkout", json={"plan_id": "pro"})
        self.assertEqual(r_chk.status_code, 200)
        tenant_id = r_chk.get_json()["tenant_id"]

        payload = json.dumps({
            "event": "subscription.activated",
            "event_id": "evt_test_upgrade_001",
            "tenant_id": tenant_id,
            "plan_id": "pro",
        }).encode("utf-8")

        r_bad_sig = self.client.post(
            "/api/billing/webhook",
            data=payload,
            headers={"Content-Type": "application/json", "X-Billing-Signature": "bad"},
        )
        self.assertEqual(r_bad_sig.status_code, 403)

        sig = billing.MockBillingProvider().sign_payload(payload)
        r_ok = self.client.post(
            "/api/billing/webhook",
            data=payload,
            headers={"Content-Type": "application/json", "X-Billing-Signature": sig},
        )
        self.assertEqual(r_ok.status_code, 200)
        self.assertTrue(r_ok.get_json()["processed"])

        # Replay is idempotent
        r_replay = self.client.post(
            "/api/billing/webhook",
            data=payload,
            headers={"Content-Type": "application/json", "X-Billing-Signature": sig},
        )
        self.assertEqual(r_replay.status_code, 200)
        self.assertFalse(r_replay.get_json()["processed"])

        # 5. Pro tenant can now download Xero CSV
        self.assertEqual(self.client.get(f"/download/{files['xero']}").status_code, 200)


if __name__ == "__main__":
    unittest.main()
