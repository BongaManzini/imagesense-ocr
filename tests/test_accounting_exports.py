"""
Strict Accounting Import Specification Validator for Sage Pastel, Xero, and QuickBooks Online.
Run via:
    python -m unittest tests/test_accounting_exports.py
"""

import os
import re
import csv
import codecs
import tempfile
import unittest

from imagesense.accounting import schema_templates
from imagesense.ocr import ocr_engine

SAGE_HEADERS = [
    "RecordType", "AccountCode", "Date", "Reference",
    "ItemCode", "Description", "Quantity", "UnitPrice", "TaxType", "LineTotal"
]
XERO_HEADERS = [
    "*ContactName", "EmailAddress", "POAddressLine1", "*InvoiceNumber", "Reference",
    "*InvoiceDate", "*DueDate", "Total", "InventoryItemCode", "*Description",
    "*Quantity", "*UnitAmount", "Discount", "*AccountCode", "*TaxType"
]
QBO_HEADERS = [
    "*Vendor", "*InvoiceNo", "*InvoiceDate", "*DueDate", "*Terms",
    "*Location", "*Item", "*Description", "*Quantity", "*Rate", "*Amount", "*TaxCode"
]

ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DOT_MONEY_RE = re.compile(r"^-?\d+\.\d{2}$")
DOT_QTY_RE = re.compile(r"^-?\d+(\.\d+)?$")


class TestAccountingExports(unittest.TestCase):

    def setUp(self):
        self.sample_table = [
            ["Item Code", "Description", "Quantity", "Unit Price", "Total", "Date"],
            ["SKU-001", "2L Cooking Oil, \"Pure\" Grade", "2", "R 1 250,50", "R 2 501,00", "19/12/2026"],
            ["SKU-002", "Credit Note: Damaged Stock", "1", "-R 150,00", "-R 150,00", "19/12/2026"],
            ["SKU-003", "\u200b=CMD|' /C calc'!A0", "3", "$10.00", "$30.00", "19/12/2026"],
        ]

    def _read_utf8_bom_csv(self, path: str):
        with open(path, "rb") as bf:
            raw = bf.read()
        self.assertTrue(raw.startswith(codecs.BOM_UTF8), f"{path} must be UTF-8 with BOM")
        self.assertIn(b"\r\n", raw, f"{path} must use RFC-4180 CRLF line endings")
        text = raw.decode("utf-8-sig")
        return list(csv.reader(text.splitlines()))

    def test_sage_pastel_import_spec(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "sage.csv")
            ocr_engine.export_to_sage_pastel(self.sample_table, out)
            rows = self._read_utf8_bom_csv(out)

            self.assertEqual(rows[0], SAGE_HEADERS)
            self.assertEqual(len(rows), 4)

            # Row 1: comma-decimal Rand + quotes escaped cleanly
            self.assertEqual(rows[1][0], "LINE")
            self.assertRegex(rows[1][2], ISO_DATE_RE)
            self.assertEqual(rows[1][5], '2L Cooking Oil, "Pure" Grade')
            self.assertRegex(rows[1][6], DOT_QTY_RE)
            self.assertEqual(rows[1][7], "1250.50")
            self.assertEqual(rows[1][8], "Standard Rate (15%)")
            self.assertEqual(rows[1][9], "2501.00")

            # Row 2: negative credit note preserved
            self.assertEqual(rows[2][7], "-150.00")
            self.assertEqual(rows[2][9], "-150.00")
            self.assertRegex(rows[2][9], DOT_MONEY_RE)

            # Row 3: invisible Unicode formula neutralized
            self.assertTrue(rows[3][5].startswith("'\u200b="))

    def test_xero_bill_import_spec(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "xero.csv")
            ocr_engine.export_to_xero(
                self.sample_table, out,
                contact_name="Ubuntu Wholesalers",
                invoice_number="INV-2026-01",
                invoice_date="19/12/2026"
            )
            rows = self._read_utf8_bom_csv(out)

            self.assertEqual(rows[0], XERO_HEADERS)
            self.assertEqual(len(rows), 4)
            self.assertEqual(rows[1][0], "Ubuntu Wholesalers")
            self.assertEqual(rows[1][3], "INV-2026-01")
            self.assertEqual(rows[1][5], "2026-12-19")
            self.assertEqual(rows[1][7], "2501.00")
            self.assertEqual(rows[1][11], "1250.50")
            self.assertEqual(rows[1][13], "200")
            self.assertEqual(rows[1][14], "Tax on Purchases")

            # Negative credit note preserved
            self.assertEqual(rows[2][7], "-150.00")
            self.assertEqual(rows[2][11], "-150.00")
            # Formula neutralized
            self.assertTrue(rows[3][9].startswith("'\u200b="))

    def test_quickbooks_online_import_spec(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "qbo.csv")
            ocr_engine.export_to_quickbooks(
                self.sample_table, out,
                vendor_name="Ubuntu Wholesalers",
                invoice_no="BILL-2026-01",
                invoice_date="19/12/2026"
            )
            rows = self._read_utf8_bom_csv(out)

            self.assertEqual(rows[0], QBO_HEADERS)
            self.assertEqual(len(rows), 4)
            self.assertEqual(rows[1][0], "Ubuntu Wholesalers")
            self.assertEqual(rows[1][1], "BILL-2026-01")
            self.assertEqual(rows[1][2], "2026-12-19")
            self.assertEqual(rows[1][9], "1250.50")
            self.assertEqual(rows[1][10], "2501.00")
            self.assertEqual(rows[1][11], "Standard")

            # Negative credit note preserved
            self.assertEqual(rows[2][9], "-150.00")
            self.assertEqual(rows[2][10], "-150.00")
            # Formula neutralized
            self.assertTrue(rows[3][7].startswith("'\u200b="))


if __name__ == "__main__":
    unittest.main()
