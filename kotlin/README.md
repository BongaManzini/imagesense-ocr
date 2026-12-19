# ImageSense-OCR (Kotlin / JVM)

A Kotlin/JVM port of the ImageSense-OCR auditing, schema-mapping, accounting export, and hybrid Gemini validation pipeline.

## Structure

- `src/main/kotlin/com/imagesense/AuditEngine.kt` — OCR confusion repair (`O`→`0`, `l`/`I`/`|`→`1`), locale-aware numeric parsing (`1,250.00` & `1.250,00`), `DMY`/`MDY` date standardization, and `Qty × Unit Price == Total` math verification.
- `src/main/kotlin/com/imagesense/SchemaTemplates.kt` — SMME industry schemas, Levenshtein fuzzy header matching, and CSV exporters for Sage Pastel, Xero, and QuickBooks Online.
- `src/main/kotlin/com/imagesense/LlmValidator.kt` — Hybrid Gemini Flash (`gemini-2.0-flash`) REST client with `x-goog-api-key` header and optional multimodal image attachment, plus offline heuristic fallback.
- `src/main/kotlin/com/imagesense/Main.kt` — CLI runner for auditing CSV tables and exporting accounting-ready CSVs.
- `src/test/kotlin/com/imagesense/ImageSenseTest.kt` — JUnit 5 / `kotlin.test` unit tests.

## Running

Requires JDK 17+ and Gradle:

```bash
cd kotlin

# Run tests
gradle test

# Run built-in demo
gradle run

# Audit a CSV file and export to Xero format
gradle run --args="--audit invoice.csv --schema retail_invoice --export xero"
```

Set `GEMINI_API_KEY` (or `GOOGLE_API_KEY`) to enable cloud Gemini Flash refinement; otherwise it runs 100% offline using `AuditEngine`.
