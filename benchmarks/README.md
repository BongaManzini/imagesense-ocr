# ImageSense-OCR Real-World Benchmark Suite

## Privacy & POPIA Rules (Read First)
- **Never commit real customer slips, invoices, bank statements, or medical records.**
- Place all real-world test documents inside `benchmarks/real_samples/` (which is git-ignored).
- **Anonymization checklist before adding samples**:
  1. Black out or blur customer names, ID/passport numbers, phone numbers, email addresses, and physical addresses.
  2. Mask full bank account numbers (leave only the last 4 digits if needed for layout).
  3. Strip EXIF/GPS metadata from smartphone photos (`exiftool -all= *.jpg`).

## Recommended 50–100 Sample Mix
- **15–20 Faded thermal till slips** (low contrast, crumpled paper, thermal ink fade)
- **15–20 Skewed smartphone photos** (angled perspective, uneven table shadows)
- **10–15 Crumpled delivery notes / PODs** (stamps, signatures overlapping text)
- **10–15 South African bank statement PDFs** (multi-page, `R 1 250,50` comma-decimals, debit/credit columns)
- **10–15 Handwritten site / clinic sheets** (timesheets, quantities, mixed printed + handwritten)

## `manifest.json` Schema
```json
{
  "dataset_name": "SMME Real-World Benchmark",
  "samples": [
    {
      "id": "till_001",
      "file": "till_001.png",
      "category": "faded_thermal_till_slip",
      "schema_id": "retail_invoice",
      "preset": "auto",
      "date_order": "DMY",
      "ground_truth": [
        ["Description", "Quantity", "Unit Price", "Total"],
        ["2L Cooking Oil", "2", "45.50", "91.00"]
      ]
    }
  ]
}
```

## Running Benchmarks
```bash
# 1. Run default CI synthetic regression benchmark (exits non-zero if below threshold)
python teds_evaluator.py

# 2. Run on the tiny included synthetic sample
python teds_evaluator.py --dataset benchmarks/synthetic_sample/manifest.json

# 3. Compare offline_only vs cloud_vlm on your private real_samples dataset
IMAGESENSE_PRIVACY_MODE=cloud_vlm GEMINI_API_KEY=your_key \
  python teds_evaluator.py --dataset benchmarks/real_samples/manifest.json --compare-vlm
```
Reports are written to `benchmarks/reports/benchmark_report.md` and `benchmarks/reports/benchmark_report.json`.
