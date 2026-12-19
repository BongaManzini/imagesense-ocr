# Privacy, POPIA & Data Handling Notice — ImageSense-OCR

> **Operator Details (Replace before production launch):**
> - **Legal Entity Name:** `[Your Company (Pty) Ltd]`
> - **Information Officer (POPIA):** `[Full Name]`
> - **Privacy & Support Email:** `[privacy@yourdomain.co.za]`

---

## 1. Plain-English Summary
ImageSense-OCR converts photos and PDFs of till slips, invoices, waybills, and bank statements into spreadsheets. We built it to process your documents **locally on our server by default** and **automatically delete** your files after a short retention window.

## 2. Offline-Only Mode (`offline_only` — Default)
- **What happens:** Your uploaded image or PDF is processed on our server using local OpenCV and Tesseract OCR.
- **What leaves the server:** **Nothing.** No document images, OCR text, or financial amounts are sent to external AI providers.

## 3. Optional Cloud VLM Mode (`cloud_vlm` — Opt-In Only)
- **What happens:** Only when `IMAGESENSE_PRIVACY_MODE=cloud_vlm` is enabled and you explicitly trigger Cloud VLM refinement (Pro plan) are the extracted table, raw text excerpt, and/or preprocessed image transmitted over HTTPS to Google Gemini (`GEMINI_MODEL`) to improve accuracy on complex or handwritten slips.
- **Cross-border notice (POPIA Section 72):** Using Cloud VLM involves transmitting document data to external cloud AI infrastructure outside South Africa. Keep `offline_only` enabled if you require 100% local processing.

## 4. Retention & Automatic Deletion
- **Free Guest plan:** Uploaded files, previews, and generated exports are automatically purged after **1 hour** (or the configured `RETENTION_HOURS`).
- **Pro plan:** Artifacts are retained for up to **48 hours** (`RETENTION_HOURS=48`) to allow batch review and re-export, then automatically deleted.

## 5. Cookies, Sessions & Logs
- **Session cookie:** We use a single `HttpOnly`, `SameSite=Lax` session cookie (`tenant_id` and `csrf_token`) to isolate your uploads from other users and protect forms against CSRF.
- **Zero-logging of slip contents:** Structured server logs record only HTTP method, path, status code, response time, and client IP. Raw OCR text, uploaded images, bank/medical values, and filenames are **never** written to application logs or error trackers.
