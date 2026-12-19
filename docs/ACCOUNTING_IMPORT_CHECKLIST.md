# Accounting Sandbox Import Verification Checklist

Use the sample files in `artifacts/sample_exports/` to verify imports in trial/sandbox accounts before onboarding SMME clients.

## 1. Sage Pastel / Sage Business Cloud (`sample_sage_pastel.csv`)
1. Log into your Sage Business Cloud / Pastel Partner sandbox.
2. Navigate to **Suppliers / Customers → Import Transactions** (or **Data Import → Invoices**).
3. Upload `sample_sage_pastel.csv` (UTF-8).
4. **Verify**:
   - `RecordType` (`LINE`), `AccountCode` (`CASH001`), `Date` (`YYYY-MM-DD`), `ItemCode`, `Description`, `Quantity`, `UnitPrice`, `TaxType` (`Standard Rate (15%)`), and `LineTotal` map automatically.
   - Negative line (`-35.00`) imports as a credit/adjustment without stripping the `-` sign.

## 2. Xero (`sample_xero_bill.csv`)
1. Open your Xero Demo Company (**Business → Bills to pay → Import**).
2. Upload `sample_xero_bill.csv`.
3. **Verify**:
   - Required `*`-prefixed columns (`*ContactName`, `*InvoiceNumber`, `*InvoiceDate`, `*Description`, `*Quantity`, `*UnitAmount`, `*AccountCode`, `*TaxType`) pass Xero's pre-import validator with 0 errors.
   - Account code `200` and tax type `Tax on Purchases` match your Xero chart of accounts (adjust per client COA if needed).
   - Negative unit amount (`-35.00`) is accepted on the bill line.

## 3. QuickBooks Online (`sample_quickbooks_bill.csv`)
1. Open your QuickBooks Online sandbox (**Gear Icon → Import Data → Bills / Expenses**).
2. Upload `sample_quickbooks_bill.csv` and confirm column mapping (`*Vendor`, `*InvoiceNo`, `*InvoiceDate`, `*Item`, `*Description`, `*Quantity`, `*Rate`, `*Amount`, `*TaxCode`).
3. **Verify**:
   - `YYYY-MM-DD` date format is selected in the QBO import wizard.
   - `TaxCode` (`Standard`) maps to your regional VAT/GST code (e.g., `Standard` / `15%` in ZA).
   - Negative amount (`-35.00`) imports cleanly without currency-symbol or comma-decimal errors.
