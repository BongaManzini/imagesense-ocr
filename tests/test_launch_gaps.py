"""
Tests for Launch Gaps 1-3:
1. Production Paystack / PayFast billing, HMAC-SHA512 webhook verification, idempotency & PAYG credits
2. Configurable ExportMappingConfig & tenant-isolated export presets
3. SA Bank-Statement adapters (FNB, Capitec, Standard Bank, Nedbank, Absa) & running-balance verification
"""

import os
import hmac
import json
import hashlib
import tempfile
import unittest

from imagesense.infra import billing, plans
from imagesense.accounting import bank_parsers, audit_engine, schema_templates
from app import app, metadata_store


class TestLaunchGaps(unittest.TestCase):

    def setUp(self):
        app.config["TESTING"] = True
        self.client = app.test_client()

    # --- Gap 1: Billing ---
    def test_paystack_checkout_ignores_client_amount_and_webhook_is_idempotent(self):
        secret = "sk_test_paystack_dummy_12345"
        captured_payload = {}

        def fake_poster(url, body_bytes, headers):
            captured_payload.update(json.loads(body_bytes.decode("utf-8")))
            return {
                "status": True,
                "data": {
                    "authorization_url": "https://checkout.paystack.com/abc123",
                    "reference": captured_payload["reference"],
                },
            }

        provider = billing.PaystackBillingProvider(secret_key=secret, http_poster=fake_poster)
        res = provider.create_checkout_session(
            tenant_id="sess_tenant_1",
            plan_id="payg_100",
            success_url="https://app.example/pricing",
            cancel_url="https://app.example/pricing",
        )
        self.assertEqual(captured_payload["amount"], plans.PLANS["payg_100"].price_zar_cents)
        self.assertEqual(res["authorization_url"], "https://checkout.paystack.com/abc123")

        # Tampered webhook signature rejected
        webhook_body = json.dumps({
            "event": "charge.success",
            "data": {
                "id": "evt_ps_9001",
                "reference": res["reference"],
                "metadata": {"tenant_id": "sess_tenant_1", "plan_id": "payg_100"},
            },
        }).encode("utf-8")
        self.assertFalse(provider.verify_webhook_signature(webhook_body, {"x-paystack-signature": "deadbeef"}))

        # Valid HMAC-SHA512 signature accepted & credits granted once
        sig = hmac.new(secret.encode("utf-8"), webhook_body, hashlib.sha512).hexdigest()
        self.assertTrue(provider.verify_webhook_signature(webhook_body, {"x-paystack-signature": sig}))
        evt = provider.parse_webhook_event(webhook_body)
        self.assertEqual(evt["credits"], 100)

        first = metadata_store.record_billing_event_if_new(evt["event_id"], evt["tenant_id"], evt["plan_id"])
        second = metadata_store.record_billing_event_if_new(evt["event_id"], evt["tenant_id"], evt["plan_id"])
        self.assertTrue(first)
        self.assertFalse(second)

        new_bal = metadata_store.add_tenant_credits(evt["tenant_id"], evt["credits"])
        self.assertGreaterEqual(new_bal, 100)

    def test_production_forbids_mock_billing(self):
        old_env = os.environ.get("FLASK_ENV")
        old_prov = os.environ.get("BILLING_PROVIDER")
        try:
            os.environ["FLASK_ENV"] = "production"
            os.environ["BILLING_PROVIDER"] = "mock"
            with self.assertRaises(RuntimeError):
                billing.get_billing_provider()
        finally:
            if old_env is None:
                os.environ.pop("FLASK_ENV", None)
            else:
                os.environ["FLASK_ENV"] = old_env
            if old_prov is None:
                os.environ.pop("BILLING_PROVIDER", None)
            else:
                os.environ["BILLING_PROVIDER"] = old_prov

    # --- Gap 2: Configurable Export Mappings ---
    def test_export_mapping_config_and_presets(self):
        cfg = schema_templates.ExportMappingConfig(
            account_code="4100",
            customer_code="CUST99",
            sage_tax_type="Zero Rated (0%)",
            xero_tax_type="Zero Rated Purchases",
            qbo_tax_code="Zero",
            invoice_prefix="ACME",
            starting_number=500,
            vendor_default="Acme Supplies",
        )
        table = [
            ["Item Code", "Description", "Quantity", "Unit Price", "Total", "Date"],
            ["SKU-1", "Flour 10kg", "2", "R150.00", "R300.00", "19/12/2026"],
        ]
        with tempfile.TemporaryDirectory() as tmp:
            xero_path = os.path.join(tmp, "xero.csv")
            sage_path = os.path.join(tmp, "sage.csv")
            qbo_path = os.path.join(tmp, "qbo.csv")
            schema_templates.export_to_xero_csv(table, xero_path, mapping_config=cfg)
            schema_templates.export_to_sage_pastel_csv(table, sage_path, mapping_config=cfg)
            schema_templates.export_to_quickbooks_csv(table, qbo_path, mapping_config=cfg)

            with open(xero_path, "r", encoding="utf-8-sig") as xf:
                x_txt = xf.read()
            self.assertIn("Acme Supplies", x_txt)
            self.assertIn("ACME-OCR-500", x_txt)
            self.assertIn("4100", x_txt)
            self.assertIn("Zero Rated Purchases", x_txt)

            with open(sage_path, "r", encoding="utf-8-sig") as sf:
                s_txt = sf.read()
            self.assertIn("CUST99", s_txt)
            self.assertIn("ACME-500", s_txt)
            self.assertIn("Zero Rated (0%)", s_txt)

            with open(qbo_path, "r", encoding="utf-8-sig") as qf:
                q_txt = qf.read()
            self.assertIn("ACME-500", q_txt)
            self.assertIn("Zero", q_txt)

        # Preset persistence API
        r_post = self.client.post("/api/export_presets", json={"preset_name": "client_a", "config": cfg.to_dict()})
        self.assertEqual(r_post.status_code, 200)
        r_get = self.client.get("/api/export_presets")
        self.assertEqual(r_get.status_code, 200)
        self.assertTrue(any(p["preset_name"] == "client_a" for p in r_get.get_json()["presets"]))

    # --- Gap 3: SA Bank Statement Adapters & Running Balance ---
    def test_sa_bank_adapters_and_running_balance(self):
        samples = [
            ("FNB Cheque Account Statement", "fnb"),
            ("Capitec Bank Global One", "capitec"),
            ("Standard Bank Prestige", "standard_bank"),
            ("Nedbank Current Account", "nedbank"),
            ("Absa Gold Cheque", "absa"),
        ]
        raw_rows = [
            ["Date", "Description", "Amount", "Balance"],
            ["01/12/2026", "Opening Balance", "", "R 1 000,00"],
            ["02/12/2026", "EFT Deposit", "R 2 500,00 CR", "R 3 500,00"],
            ["03/12/2026", "POS Purchase", "R 150,50 DR", "R 3 349,50"],
        ]
        for header_text, expected_id in samples:
            parsed = bank_parsers.detect_and_parse_bank_statement(raw_rows, raw_text=header_text)
            self.assertEqual(parsed["bank_id"], expected_id)
            self.assertEqual(parsed["parser_status"], "Beta / Generic Table Mode")
            audit_res = audit_engine.audit_document_table(parsed["table_data"], schema_id="bank_statement")
            self.assertEqual(audit_res["balance_summary"]["passed"], 2)
            self.assertEqual(audit_res["balance_summary"]["failed"], 0)

        # Running-balance mismatch detection
        bad_rows = [
            ["Date", "Description", "Debit", "Credit", "Balance"],
            ["2026-12-01", "Opening", "", "", "1000.00"],
            ["2026-12-02", "Payment", "200.00", "", "900.00"],  # Should be 800.00
        ]
        audit_bad = audit_engine.audit_document_table(bad_rows, schema_id="bank_statement")
        self.assertEqual(audit_bad["balance_summary"]["failed"], 1)
        self.assertEqual(audit_bad["status"], "NEEDS_REVIEW")


if __name__ == "__main__":
    unittest.main()
