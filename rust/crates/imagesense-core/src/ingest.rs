use crate::audit::audit_rows;
use crate::models::{DocumentSchema, ExtractedDocument, ExtractedRow};
use crate::schema::{detect_schema_from_text, map_rows_to_schema};
use regex::Regex;
use std::collections::BTreeMap;
use std::io::Write;
use std::path::Path;
use std::process::Command;

/// Runs local Tesseract / pdftoppm if available on the host, or parses text/CSV directly.
pub fn run_ocr_on_bytes(filename: &str, bytes: &[u8]) -> (String, String) {
    let ext = filename.rsplit('.').next().unwrap_or("").to_lowercase();

    // Plain text / CSV / TSV can be parsed directly without OCR
    if matches!(ext.as_str(), "txt" | "csv" | "tsv") {
        let text = String::from_utf8_lossy(bytes).to_string();
        return (text, "direct_text_parser".into());
    }

    // Write temp file for pdftoppm / tesseract if binaries exist
    let tmp_dir = std::env::temp_dir().join(format!("imagesense_{}", uuid::Uuid::new_v4().simple()));
    let _ = std::fs::create_dir_all(&tmp_dir);
    let input_path = tmp_dir.join(format!("input.{ext}"));
    if let Ok(mut f) = std::fs::File::create(&input_path) {
        let _ = f.write_all(bytes);
    }

    let mut image_to_ocr = input_path.clone();
    if ext == "pdf" {
        let prefix = tmp_dir.join("page");
        if let Ok(status) = Command::new("pdftoppm")
            .args(["-png", "-f", "1", "-l", "1", input_path.to_str().unwrap_or(""), prefix.to_str().unwrap_or("")])
            .status()
        {
            if status.success() {
                let candidate = tmp_dir.join("page-1.png");
                if candidate.exists() {
                    image_to_ocr = candidate;
                }
            }
        }
    }

    // Validate image if it's an image format
    if matches!(ext.as_str(), "png" | "jpg" | "jpeg" | "webp") {
        let _ = image::load_from_memory(bytes);
    }

    // 1. Try pure-Rust neural OCR (ocrs) first if installed
    if let Ok(out) = Command::new("ocrs").arg(&image_to_ocr).output() {
        if out.status.success() {
            let txt = String::from_utf8_lossy(&out.stdout).to_string();
            if !txt.trim().is_empty() {
                let _ = std::fs::remove_dir_all(&tmp_dir);
                return (txt, "ocrs_rust_neural".into());
            }
        }
    }

    // 2. Fallback to Tesseract CLI if installed
    let mut cmd = Command::new("tesseract");
    cmd.args([image_to_ocr.to_str().unwrap_or(""), "stdout", "--psm", "6"]);
    let tessdata_dir = Path::new("bin/tessdata");
    if tessdata_dir.exists() {
        cmd.arg("--tessdata-dir").arg(tessdata_dir);
    }

    let output = cmd.output();
    let _ = std::fs::remove_dir_all(&tmp_dir);

    match output {
        Ok(out) if out.status.success() => {
            let txt = String::from_utf8_lossy(&out.stdout).to_string();
            (txt, "tesseract_cli".into())
        }
        _ => (
            format!(
                "[OCR Notice] Neither 'ocrs' nor 'tesseract' was available for '{filename}'. \
                Run 'cargo install ocrs-cli' or 'sudo apt install tesseract-ocr', or use the Live Demo Samples / CSV ingestion."
            ),
            "rust_fallback_notice".into(),
        ),
    }
}

/// Parses structured rows from raw OCR text (supports pipe-delimited, CSV, tab-separated, or whitespace-aligned tables).
pub fn parse_rows_from_text(raw_text: &str) -> (Vec<String>, Vec<ExtractedRow>) {
    let lines: Vec<&str> = raw_text
        .lines()
        .map(|l| l.trim())
        .filter(|l| !l.is_empty())
        .collect();

    if lines.is_empty() {
        return (vec![], vec![]);
    }

    // Try pipe-delimited or CSV-like header detection
    let sep_re = Regex::new(r"\s*\|\s*|\t").unwrap();
    let mut header_idx = None;
    let mut headers: Vec<String> = Vec::new();

    for (i, line) in lines.iter().enumerate() {
        let lower = line.to_lowercase();
        if (lower.contains("description") || lower.contains("date") || lower.contains("employee") || lower.contains("item"))
            && (line.contains('|') || line.contains('\t') || line.contains(','))
        {
            header_idx = Some(i);
            headers = if line.contains('|') || line.contains('\t') {
                sep_re.split(line).map(|s| s.trim().to_string()).filter(|s| !s.is_empty()).collect()
            } else {
                line.split(',').map(|s| s.trim().to_string()).filter(|s| !s.is_empty()).collect()
            };
            break;
        }
    }

    let mut rows = Vec::new();
    if let Some(h_idx) = header_idx {
        for line in &lines[h_idx + 1..] {
            if line.starts_with("---") || line.starts_with("===") {
                continue;
            }
            let parts: Vec<String> = if line.contains('|') || line.contains('\t') {
                sep_re.split(line).map(|s| s.trim().to_string()).collect()
            } else if line.contains(',') {
                line.split(',').map(|s| s.trim().to_string()).collect()
            } else {
                continue;
            };
            if parts.len() < 2 {
                continue;
            }
            let mut cells = BTreeMap::new();
            for (ci, h) in headers.iter().enumerate() {
                cells.insert(h.clone(), parts.get(ci).cloned().unwrap_or_default());
            }
            rows.push(ExtractedRow {
                cells,
                confidence: 0.94,
                math_verified: None,
            });
        }
    }

    // Key-value fallback (for HR contracts or single-slip forms)
    if rows.is_empty() {
        let kv_re = Regex::new(r"^([A-Za-z0-9\s/]+?)\s*[:\-]\s*(.+)$").unwrap();
        let mut cells = BTreeMap::new();
        for line in &lines {
            if let Some(caps) = kv_re.captures(line) {
                let k = caps[1].trim().to_string();
                let v = caps[2].trim().to_string();
                if !headers.contains(&k) {
                    headers.push(k.clone());
                }
                cells.insert(k, v);
            }
        }
        if !cells.is_empty() {
            rows.push(ExtractedRow {
                cells,
                confidence: 0.91,
                math_verified: None,
            });
        }
    }

    (headers, rows)
}

/// Full ingestion pipeline: OCR/text -> Auto or Custom Schema -> Map -> Audit Math.
pub fn ingest_document(
    filename: &str,
    bytes: &[u8],
    override_schema: Option<DocumentSchema>,
) -> ExtractedDocument {
    let (raw_text, ocr_engine) = run_ocr_on_bytes(filename, bytes);
    let (detected_headers, raw_rows) = parse_rows_from_text(&raw_text);

    let (detected_kind, active_schema) = match override_schema {
        Some(s) => (format!("User Schema ({})", s.name), s),
        None => detect_schema_from_text(&raw_text, &detected_headers),
    };

    let mut mapped_rows = map_rows_to_schema(raw_rows, &active_schema);
    let flags = audit_rows(&mut mapped_rows, active_schema.math_rule.as_deref());

    let mut summary = BTreeMap::new();
    summary.insert("rows_extracted".into(), mapped_rows.len().to_string());
    summary.insert("flags_count".into(), flags.len().to_string());
    summary.insert("schema_used".into(), active_schema.name.clone());

    ExtractedDocument {
        id: uuid::Uuid::new_v4().to_string(),
        filename: filename.to_string(),
        detected_kind,
        active_schema,
        rows: mapped_rows,
        flags,
        raw_text,
        ocr_engine,
        summary,
    }
}

/// Built-in live showcase samples so anyone testing the web demo can see every workflow immediately.
pub fn demo_sample_bytes(scenario: &str) -> (&'static str, &'static [u8]) {
    match scenario {
        "bank_statement" => (
            "fnb_business_statement_demo.txt",
            br#"FNB Business Cheque Account Statement
Date | Description | Debit | Credit | Balance
01/11/2026 | Opening Balance | | | R 42 500,00
02/11/2026 | Makro Wholesale Stock | R 4 850,00 | | R 37 650,00
03/11/2026 | EFT Customer Settlement #409 | | R 12 400,00 | R 50 050,00
05/11/2026 | Telkom Fibre Business | R 1 199,00 | | R 48 851,00
06/11/2026 | UIF Monthly Contribution | R 2 340,00 | | R 46 511,00"#,
        ),
        "uif_audit" => (
            "uif_payout_bundle_demo.txt",
            br#"UIF TERS & Payroll Payout Batch - November 2026
Employee ID | Employee Name | Pay Period | Gross Pay | UIF / Deductions | Net Paid
EMP-101 | Thabo Mokoena | 25/11/2026 | R 8 500,00 | R 170,00 | R 8 330,00
EMP-102 | Zanele Khumalo | 25/11/2026 | R 11 200,00 | R 224,00 | R 10 976,00
EMP-103 | Pieter van der Merwe | 25/11/2026 | R 9 000,00 | R 180,00 | R 8 200,00
EMP-104 | Nomsa Dlamini | 25/11/2026 | R 7 400,00 | R 148,00 | R 7 252,00"#,
        ),
        "hr_contract" => (
            "signed_employment_contract_demo.txt",
            br#"EMPLOYMENT CONTRACT - PAPER SCAN RECORD
Employee Name: Sipho Ndlovu
ID Number: 9405125800083
Role / Title: Junior Bookkeeper
Effective Date: 01/12/2026
Signature: [PRESENT] /s/ Sipho Ndlovu
Witness / HR Stamp: Verified by HR Dept"#,
        ),
        _ => (
            "supplier_invoice_demo.txt",
            br#"TAX INVOICE - JOHANNESBURG WHOLESALE SUPPLIES
Item Code | Description | Quantity | Unit Price | VAT / Tax | Total
PRD-01 | A4 Copy Paper Box (5 Reams) | 4 | R 320,00 | R 192,00 | R 1 280,00
PRD-02 | Thermal Till Rolls 80mm (Box) | 2 | R 450,00 | R 135,00 | R 900,00
PRD-03 | Laser Toner Cartridge Black | 1 | R 1 150,00 | R 172,50 | R 1 250,00"#,
        ),
    }
}
