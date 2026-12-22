# ImageSense OCR

**Discipline:** AI & Data Science

ImageSense OCR converts scanned documents, receipts, invoices, and PDFs into styled Excel spreadsheets and accounting CSV imports for small businesses. Standard OCR merges adjacent columns and shifts empty cells on skewed smartphone photos or borderless tables, so this pipeline pairs OpenCV preprocessing and multi-tier grid extraction with arithmetic auditing and a side-by-side review UI.

## What it does

- **Image preprocessing:** Runs 4-point perspective correction on angled camera shots and morphological background subtraction to remove shadows and uneven lighting.
- **Multi-tier table extraction:** Detects bordered tables with OpenCV morphological contours, falls back to horizontal/vertical whitespace histogram projection on borderless tables, then word bounding-box clustering, with an optional multimodal VLM fallback (`GEMINI_API_KEY` or compatible).
- **Schema mapping & accounting exports:** Classifies documents into Retail, Logistics, Construction, Medical/Dental, Education, or Banking templates and exports `.xlsx` (with formulas), `.docx`, CSV, JSON, Sage Pastel, Xero Bills, and QuickBooks Online import files.
- **Fuzzy header matching:** Normalizes punctuation artifacts (e.g., `Qt.y` -> `qty`) and scores headers via Levenshtein similarity into confidence bands (`HIGH_CONFIDENCE` >= 0.85, `MODERATE` 0.65–0.84, `LOW_CONFIDENCE` 0.50–0.64, `ORDINAL_FALLBACK` 0.40, `UNMAPPED` 0.00), with support for custom aliases.
- **Math & OCR cleanup:** Checks line-item equations (`Qty × Unit Price == Total`), fixes common character confusions (`O`/`0`, `l`/`1`) in SKUs and numbers, and normalizes dates to `YYYY-MM-DD`.
- **Side-by-side review UI:** Displays the original/preprocessed document next to an editable grid highlighting low-confidence cells and math mismatches, with batch drill-down and JSON endpoints (`/upload`, `/api/audit`, `/api/auto_repair`, `/api/llm_refine`, `/api/save_and_export`).
- **Benchmarking:** Includes a Tree-Edit-Distance-based Similarity (TEDS) evaluator under `benchmarks/`.

## Stack

- **Backend & Web UI:** Python, Flask, Jinja2, TailwindCSS, Gunicorn, Redis
- **Vision & OCR:** OpenCV (`opencv-python-headless`), Tesseract OCR (`pytesseract`), Pillow, NumPy, Poppler (`pdf2image`), `pypdf`
- **Exports:** `openpyxl`, `python-docx`, Sage / Xero / QuickBooks CSV formatters

## Running locally

### Prerequisites

Install Tesseract OCR and Poppler so `pytesseract` and `pdf2image` can read images and PDFs:

- **Ubuntu / Debian:**
  ```bash
  sudo apt update && sudo apt install -y tesseract-ocr poppler-utils
  ```
- **macOS:**
  ```bash
  brew install tesseract poppler
  ```
- **Windows:** Install Tesseract OCR and Poppler for Windows and add both to `PATH`.

### Python setup

```bash
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

The app listens on `http://127.0.0.1:5000`.

### Docker Compose

`docker-compose.yml` runs the Gunicorn app behind Caddy with Redis for async jobs and requires `FLASK_SECRET_KEY`:

```bash
FLASK_SECRET_KEY=change-me docker compose up --build -d
```

### Tests

```bash
python tests/test_pipeline.py
```

## License

MIT
