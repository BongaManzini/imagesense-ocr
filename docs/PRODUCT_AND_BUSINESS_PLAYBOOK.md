# ImageSense-OCR — Product, Unit Economics & Go-To-Market Playbook

> **Note on Assumptions:** All market pricing, conversion rates, CAC, and Cloud VLM/payment-gateway fees below are marked `[ASSUMPTION]` where live market or production telemetry is required to validate them. Technical capabilities are grounded strictly in the current repository.

---

## 1. Product Reality Check (What We Actually Have)

### Genuine Capabilities vs. Aspirational / Partial
| Area | What Genuinely Works Today | What Is Partial / Aspirational |
|---|---|---|
| **Web Pipeline (`app.py`, `ocr_engine.py`)** | Flask + Gunicorn web app with magic-byte validation, UUID storage, EXIF stripping, OpenCV 4-point perspective warp, shadow removal, morphological grid + whitespace-projection OCR, side-by-side review UI, `.xlsx`/CSV/JSON/Word exports. | `ASYNC_MODE=async` uses an in-process `ThreadPoolExecutor` + SQLite/Redis status mirror rather than a dedicated external Celery/RQ worker process; real-world faded thermal slip accuracy depends heavily on photo quality. |
| **Audit & Repair (`audit_engine.py`)** | Deterministic OCR confusion repair (`O→0`, `l/I/\|→1`, `.S→.5`), US & SA comma-decimal (`R 1 250,50`) parsing, `DMY`/`MDY` date normalization, `Qty × Unit Price == Total` verification, cell-level provenance. | `repair_numeric_ocr_confusions` only catches `S→5` after a decimal (`.S0`), not arbitrary handwritten digit noise. |
| **Accounting Exports (`schema_templates.py`)** | UTF-8-BOM CSVs for Sage Pastel (10-col), Xero (15-col), QuickBooks Online (12-col), `.xlsx` with Audit Trail sheet, formula-injection sanitization. | Default account codes (`200`), tax labels (`Standard Rate (15%)`, `Tax on Purchases`, `Standard`), and single-line `INV-1` references must be verified/mapped to each client's actual chart of accounts. |
| **Cloud VLM (`llm_validator.py`)** | Optional `gemini-2.0-flash` refinement with `x-goog-api-key`, randomized `UNTRUSTED_*` delimiters, row-bound validation, and offline fallback. | Currently gated behind `IMAGESENSE_PRIVACY_MODE=cloud_vlm` env var; no per-user UI consent toggle wired to live billing credits yet. |
| **Billing (`plans.py`, `billing.py`)** | Server-side `free` vs `pro` entitlements, `MockBillingProvider` with HMAC-signed idempotent webhooks. | `PaystackBillingProvider`, `PayFastBillingProvider`, and `StripeBillingProvider` are currently stub subclasses of `MockBillingProvider`—live gateway API calls and signature headers are not yet integrated. |
| **Multi-Platform (`gui.py`, `kotlin/`)** | Desktop Tkinter GUI (`gui.py`), pure-Kotlin `:core` + `:cli` with golden parity fixtures, hardened Android `:app` scaffolding (Compose, CameraX, Room, WorkManager, Keystore). | **Over-engineered for Day 1.** Maintaining Web + Desktop + Android simultaneously will stall a solo/small team before product-market fit. `:app` is untested on physical devices here. |

### Schemas & Exports: Readiness vs. Willingness to Pay
| Schema / Export | Real-World Readiness | Willingness to Pay (WTP) | Verdict |
|---|---|---|---|
| **`retail_invoice`** (Till slips, supplier invoices) | High (grid + whitespace + math check) | **High** (saves hours of manual capture) | **Core Wedge** |
| **`bank_statement`** (SA bank PDFs → CSV/Excel) | Medium (generic grid/projection; no bank-specific parsers for FNB/Capitec/Standard Bank/Nedbank layouts) | **Very High** (bookkeepers hate re-keying PDF statements) | **Fast Follow (#2)** |
| **`logistics_waybill`** (PODs, waybills) | Medium (printed tables work; stamps/signatures hurt Tesseract) | Medium | Defer |
| **`construction_timesheet`** (Handwritten site sheets) | Low–Medium (Tesseract struggles on handwriting without Cloud VLM) | Medium | Defer |
| **`medical_clinic`** / **`education_register`** | Low–Medium (high compliance burden, niche formats) | Low–Medium | **Cut / Freeze** |
| **Sage Pastel / Xero / QBO CSV + `.xlsx`** | High | **High** (direct accounting import is the paid unlock) | **Keep** |
| **`.docx` / `.json` / Desktop `gui.py`** | High | Low | Freeze `gui.py`; keep `.json` for API |

### The Single Sharpest Wedge
- **Document:** Supplier invoices & faded retail till slips (batch of 5–25 pages).
- **Buyer:** **Independent South African Bookkeeper / Small Accounting Practice** (managing 10–50 SMME clients on Sage Pastel or Xero).
- **Export:** **Xero Bill CSV / Sage Pastel CSV + Math-Verified Excel (`.xlsx`)**.
- **Why:** Bookkeepers feel this pain every single month-end, hold the corporate card, understand VAT/tax codes, and immediately value `Qty × Price == Total` catching OCR/slip errors before import.

### Keep, Defer, Cut
- **Keep:** Flask Web Studio (`app.py`), `ocr_engine.py`, `audit_engine.py`, `schema_templates.py`, `plans.py`, `security_utils.py`, Docker/Caddy prod stack, `teds_evaluator.py`, and `:core` Kotlin parity library.
- **Defer / Freeze:** Android `:app` (freeze until Web hits 50 paying users; drivers can use mobile browser `/upload` today), `logistics_waybill`, `construction_timesheet`.
- **Cut:** `gui.py` (Tkinter desktop app—zero distribution leverage, doubles UI maintenance), `medical_clinic` and `education_register` schemas (distract from the bookkeeping wedge).

---

## 2. Customers, Jobs-to-be-Done & Switching Friction

| Persona | Pain Frequency | Current Workaround | Cardholder & Upgrade Trigger |
|---|---|---|---|
| **1. Independent SA Bookkeeper / Accounting Clerk** (10–40 SMME clients) | **Weekly & Month-End** (20–100+ slips/statements per client) | Manual Excel typing; clients WhatsApp blurry slip photos; Dext/Hubdoc (too expensive in ZAR for micro-clients) | **Bookkeeper / Practice Owner.** Upgrades when Free 3-file batch cap blocks a client's month-end shoebox, or when needing direct Sage Pastel / Xero CSV import. |
| **2. Retail / Spaza / Hardware Shop Owner** | **Daily / Weekly** (supplier delivery notes & till reconciliations) | Typing supplier invoices into POS/Excel late at night; ignoring discrepancies | **Owner.** Upgrades via Pay-As-You-Go pack at month-end when reconciling >3 invoices or needing comma-decimal `R 1 250,50` cleanup. |
| **3. Logistics / Site Admin** (PODs & material dockets) | **Daily** | Photographing dockets into WhatsApp groups; admin re-keys into Google Sheets | **Ops Manager.** Only converts once multi-page/handwritten accuracy is proven (requires Cloud VLM opt-in). |

### The <60-Second "Aha!" Moment
1. User lands on `/till-slip-to-excel` or `/invoice-to-xero` with **zero signup**.
2. Drops a skewed smartphone photo of a messy supplier invoice.
3. Within 5–10 seconds, sees the **straightened image on the left** and the **editable spreadsheet on the right**—with `R 1 250,50` parsed cleanly, `PRD-O1` auto-repaired to `PRD-01`, and a red/green **Math Verified** badge (`2 × 45.50 = 91.00 ✓`).
4. Downloads a clean `.xlsx` in 1 click. *That* is when they trust it enough to upload a 15-file batch.

---

## 3. Competitive Landscape & Defensible Moat

| Competitor | Strengths | Weaknesses for SA SMMEs | ImageSense-OCR Edge |
|---|---|---|---|
| **Dext / Hubdoc / AutoEntry** | Deep Xero/QBO integrations, mature mobile apps | Priced in USD/GBP per client (`$15–$40+/mo`), weak/no native Sage Pastel CSV focus, requires onboarding & login | Zero-login iLovePDF-style web entry, ZAR pricing, native Sage Pastel + Xero + QBO, offline-first POPIA mode. |
| **Veryfi / Mindee / AWS Textract / Google DocAI** | High raw accuracy, developer APIs | Raw JSON only—no human-in-the-loop review UI, no `Qty × Price = Total` repair, no Sage/Xero CSVs | End-to-end workflow (upload → side-by-side audit → accounting CSV) out of the box. |
| **iLovePDF / Smallpdf** | Massive SEO distribution, instant guest UX | Converts PDF→generic Excel/Word; breaks on angled phone photos, lacks `R` comma-decimal parsing & math checks | Purpose-built for financial tables (perspective warp, math audit, accounting schemas). |
| **ChatGPT / Gemini Photo Upload** | Great at reading messy handwriting | **Noisy/unreliable for accounting:** hallucinates or silently drops rows, mixes commas/dots, no deterministic math check, no batch ZIP/master Excel, sends PII/bank statements to US servers by default | Deterministic `Qty × Price == Total` verification, zero dropped rows, batch 25-doc Excel/ZIP, 1-click Xero/Sage CSV, `offline_only` POPIA guarantee + Audit Trail. |

---

## 4. Pricing, Packaging & Unit Economics

### Recommended Tiers (ZAR + USD Equivalent `[ASSUMPTION]`)
| Tier | Price (ZAR / USD) | Limits & Features | Target Buyer |
|---|---|---|---|
| **Free Guest** | **R0** (`$0`) | No login, 3 files/batch, 10 MB, 3 PDF pages, `offline_only`, CSV/JSON/basic `.xlsx`, 1h TTL | Trial & single-slip users |
| **Pay-As-You-Go Pack** | **R99** (`$5`) for 100 pages (valid 6 months) | Pro exports (Sage/Xero/QBO), Audit Trail `.xlsx`, up to 25 files/batch, optional Cloud VLM | Month-end micro-SMMEs |
| **Pro Monthly** | **R199/mo** (`$11/mo`) | 500 pages/mo, all accounting exports, Cloud VLM opt-in, 48h TTL, priority queue | Active shop/SMME owners |
| **Accountant Firm** | **R599/mo** (`$33/mo`) | 2,500 pages/mo, multi-client batch ZIPs, Audit Trail, shared team seat `[FUTURE]` | Bookkeepers & practices |

### Unit Economics per 100 Pages `[ASSUMPTION — verify with live telemetry]`
- **Local Tesseract (`offline_only`) Hosting Cost:**
  - Single 4 GB VPS (~R350–R500/mo / `$20–$28/mo`) handles ~30,000+ local OCR pages/month → **~R1.50 (`$0.08`) per 100 pages** amortized CPU/RAM.
- **Cloud VLM (`cloud_vlm`, Gemini Flash) API Cost:**
  - ~258 image tokens + ~600 output tokens ≈ `$0.0003–$0.0015`/page → **~R1.00–R2.80 (`$0.05–$0.15`) per 100 pages** (plus prompt/image overhead).
- **Payment Gateway Fees (Paystack / PayFast / Stripe):**
  - ~2.9%–3.5% + R2–R3 per transaction (`~R9–R10` on a R199 Pro subscription).
- **Gross Margin:**
  - **Pro Monthly (R199, 500 pages, 100% offline):** ~R199 - R7.50 (compute) - R9 (fees) = **R182.50 (~91.7% gross margin)**.
  - **Pro Monthly (R199, 500 pages, 50% Cloud VLM):** ~R199 - R14.50 (compute + VLM) - R9 (fees) = **R175.50 (~88.2% gross margin)**.
- **Break-Even:**
  - Fixed infra (VPS R450 + domain/backups/monitoring R150 = **R600/mo**): **4 Pro Monthly users** (`4 × R182 = R728`) cover infrastructure break-even.
- **Abuse-Safe Free Cap:**
  - 3 files/batch, 10 MB, 3 PDF pages, `offline_only` (zero API cost), 1h TTL, and IP rate-limit (20 uploads/min) keeps Free marginal cost near zero while forcing multi-client month-end batches to convert.

---

## 5. Distribution & Growth Engine (iLovePDF Playbook)

### Top 15 High-Intent SEO Tool Pages to Launch First
| # | Route | Target Keyword | Conversion Hook |
|---|---|---|---|
| 1 | `/till-slip-to-excel` | "convert till slip photo to excel" | Instant `.xlsx` download; Pro for batch >3 |
| 2 | `/invoice-to-xero` | "convert pdf invoice to xero csv" | Preview Xero columns; Pro to download CSV |
| 3 | `/invoice-to-sage-pastel` | "import supplier invoice sage pastel csv" | Pre-mapped `Standard Rate (15%)` |
| 4 | `/bank-statement-to-csv` | "pdf bank statement to csv south africa" | `R 1 250,50` comma-decimal parser |
| 5 | `/fnb-bank-statement-to-excel` | "fnb pdf statement to excel" | Zero-upload-to-AI POPIA badge |
| 6 | `/capitec-statement-to-csv` | "capitec bank statement pdf to csv" | Instant Debit/Credit split |
| 7 | `/standard-bank-statement-to-excel` | "standard bank pdf to excel" | Math-verified running balance |
| 8 | `/nedbank-statement-to-csv` | "nedbank statement pdf to csv" | ISO `YYYY-MM-DD` date cleanup |
| 9 | `/absa-bank-statement-to-excel` | "absa pdf statement to excel" | Batch multi-page PDF support |
| 10 | `/invoice-to-quickbooks` | "convert invoice to quickbooks bill csv" | Pre-formatted `*Vendor`/`*TaxCode` |
| 11 | `/waybill-to-excel` | "proof of delivery pod to excel" | Waybill # + Destination extraction |
| 12 | `/receipt-to-excel` | "receipt photo to excel spreadsheet" | Side-by-side math verification |
| 13 | `/whatsapp-slip-to-excel` | "whatsapp receipt image to excel" | Shadow & perspective removal |
| 14 | `/delivery-note-to-csv` | "supplier delivery note to csv" | SKU `O→0` auto-repair |
| 15 | `/scanned-pdf-table-to-excel` | "extract table from scanned pdf to excel" | Borderless whitespace projection |

### Non-Paid Distribution for First 50 Paying Customers
1. **SA Bookkeeper & Accounting Communities:** Direct outreach + 15-second Loom/TikTok screen-recordings in SA Bookkeeper Facebook/LinkedIn groups and ICB/SAIBA forums showing a crumpled supplier invoice → verified Sage Pastel/Xero CSV.
2. **Xero & Sage Partner Accountants:** Offer free 3-month Accountant Firm pilots to 10 boutique practices in exchange for testing real anonymized client slips.
3. **YouTube / TikTok Shorts:** "Stop typing till slips at month-end" side-by-side speed demos linking directly to `/till-slip-to-excel`.

### Non-Spammy Free → Paid Upgrade Triggers
1. **Accounting Format Click:** User completes a Free scan, sees their clean table, and clicks **Download Xero / Sage Pastel / QuickBooks CSV** → `#upgrade-modal` opens.
2. **Batch Volume (>3 files or >3 PDF pages):** User drops 10 month-end slips → clean inline prompt to unlock 25-file batches.
3. **Low-Confidence / Handwritten Slip:** When `audit` flags <75% confidence or math mismatches on a messy slip, offer 1-click **Cloud VLM Refine (Pro)**.

---

## 6. Risks, Compliance & Kill Criteria

### Top 5 Operational & Business Risks
1. **Faded Thermal Slip / Handwriting Disappointment:** Local Tesseract fails on very faded or handwritten slips; if users expect magic on Free (`offline_only`), they bounce before seeing Cloud VLM. *Mitigation:* Show honest confidence badge + before/after preview + 1-click Cloud VLM trial on Pro.
2. **Silent Accounting Import Errors:** Wrong VAT code or flipped `DMY`/`MDY` date corrupts a client's ledger. *Mitigation:* Mandatory side-by-side human review + sandbox checklist (`docs/ACCOUNTING_IMPORT_CHECKLIST.md`).
3. **POPIA Breach / Trust Loss:** Bank statements and slips contain PII. *Mitigation:* `offline_only` default, 1h/48h TTL purge, EXIF stripping, zero-PII logs, transparent `/privacy` page.
4. **Runaway VLM Costs:** Uncapped Cloud VLM on large batches erodes margin. *Mitigation:* `DailyVlmQuotaTracker` atomic caps + per-tier page limits.
5. **Solo-Founder Maintenance Drag:** Supporting Web + Tkinter + Android simultaneously. *Mitigation:* Freeze `gui.py` and Android `:app` until Web reaches 50 paying customers.

### Pre-Launch Legal & Trust Essentials
- Replace placeholders in `docs/PRIVACY_AND_POPIA.md` and `templates/privacy.html` (Legal Entity, Information Officer, support email).
- Publish clear **Refund Policy** (e.g., 7-day refund if exports fail to import) and **Terms of Use** (user must verify accounting figures before posting).
- Wire live **Paystack** or **PayFast** webhook signatures (`x-paystack-signature` / PayFast ITN validation) before accepting real cards.

### 30 / 60 / 90-Day Milestones & Kill/Pivot Criteria `[ASSUMPTION]`
| Horizon | Target Milestone | Success Metric | Kill / Pivot Trigger |
|---|---|---|---|
| **Day 30** | Live VPS deploy + 15 SEO pages + Paystack/PayFast live | 200+ guest uploads; ≥60% upload→download completion | <30% upload→download completion → fix OCR preprocessing before marketing |
| **Day 60** | 10–15 paying SMME / bookkeeper users | ≥3% Free→Paid conversion; <10% support tickets on import errors | <1% Free→Paid after 1,000 uploads → pivot wedge from till slips to **SA Bank Statement PDF→CSV** |
| **Day 90** | **50 paying customers** (~R10,000+ MRR) | ≥80% month-2 retention; positive unit margin | <15 paying customers after 90 days → pause B2C freemium and sell B2B API / white-label to accounting firms |
