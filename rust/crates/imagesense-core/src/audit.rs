use crate::models::{AuditFlag, ExtractedRow, FlagSeverity};
use regex::Regex;
use std::collections::BTreeMap;

/// Repairs common OCR character confusions in numeric strings and parses ZAR / US decimals.
pub fn parse_amount(raw: &str) -> Option<f64> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return None;
    }

    let mut cleaned = trimmed
        .replace("ZAR", "")
        .replace('R', "")
        .replace('$', "")
        .replace(' ', "")
        .replace('\u{00A0}', "");

    // Common OCR confusions inside numbers
    cleaned = cleaned
        .replace('O', "0")
        .replace('o', "0")
        .replace('l', "1")
        .replace('I', "1")
        .replace('|', "1")
        .replace(".S", ".5")
        .replace(",S", ",5");

    // Handle South African / EU comma decimal: "1.250,50" or "1250,50"
    if let Some(comma_idx) = cleaned.rfind(',') {
        let after = &cleaned[comma_idx + 1..];
        if after.len() == 2 && after.chars().all(|c| c.is_ascii_digit()) {
            cleaned = cleaned.replace('.', "");
            cleaned = cleaned.replace(',', ".");
        } else {
            cleaned = cleaned.replace(',', "");
        }
    }

    cleaned.parse::<f64>().ok()
}

/// Normalizes common SA / international dates to YYYY-MM-DD when possible.
pub fn normalize_date(raw: &str) -> String {
    let s = raw.trim();
    let dmy = Regex::new(r"^(\d{1,2})[/\-](\d{1,2})[/\-](\d{4})$").unwrap();
    if let Some(caps) = dmy.captures(s) {
        let d: u32 = caps[1].parse().unwrap_or(0);
        let m: u32 = caps[2].parse().unwrap_or(0);
        let y = &caps[3];
        if (1..=31).contains(&d) && (1..=12).contains(&m) {
            return format!("{y}-{m:02}-{d:02}");
        }
    }
    s.to_string()
}

fn find_ci<'a>(cells: &'a BTreeMap<String, String>, candidates: &[&str]) -> Option<&'a str> {
    for (k, v) in cells {
        let kl = k.to_lowercase();
        if candidates.iter().any(|c| kl.contains(c)) {
            return Some(v.as_str());
        }
    }
    None
}

/// Verifies row-level arithmetic (Qty * Unit Price == Total, or Gross - Deductions == Net)
/// and emits structured AuditFlags.
pub fn audit_rows(rows: &mut [ExtractedRow], math_rule: Option<&str>) -> Vec<AuditFlag> {
    let mut flags = Vec::new();
    let rule = math_rule.unwrap_or("").to_lowercase();

    for (idx, row) in rows.iter_mut().enumerate() {
        // Normalize any date-like column
        let keys: Vec<String> = row.cells.keys().cloned().collect();
        for k in keys {
            if k.to_lowercase().contains("date") {
                if let Some(val) = row.cells.get(&k).cloned() {
                    row.cells.insert(k, normalize_date(&val));
                }
            }
        }

        if rule.contains("gross") && rule.contains("net") {
            let gross = find_ci(&row.cells, &["gross"]).and_then(parse_amount);
            let ded = find_ci(&row.cells, &["deduction", "uif", "tax"]).and_then(parse_amount);
            let net = find_ci(&row.cells, &["net", "paid"]).and_then(parse_amount);
            if let (Some(g), Some(d), Some(n)) = (gross, ded, net) {
                let expected = g - d;
                let diff = (expected - n).abs();
                if diff <= 0.05 {
                    row.math_verified = Some(true);
                } else {
                    row.math_verified = Some(false);
                    flags.push(AuditFlag {
                        row_index: idx,
                        column: "Net Paid".to_string(),
                        severity: FlagSeverity::Error,
                        message: format!(
                            "Gross ({g:.2}) - Deductions ({d:.2}) = {expected:.2}, but slip shows {n:.2} (diff {diff:.2})"
                        ),
                    });
                }
            }
        } else {
            let qty = find_ci(&row.cells, &["qty", "quantity", "hours"]).and_then(parse_amount);
            let unit = find_ci(&row.cells, &["unit price", "price", "rate"]).and_then(parse_amount);
            let total = find_ci(&row.cells, &["total", "amount"]).and_then(parse_amount);

            if let (Some(q), Some(u), Some(t)) = (qty, unit, total) {
                let expected = q * u;
                let diff = (expected - t).abs();
                if diff <= 0.05 {
                    row.math_verified = Some(true);
                } else {
                    row.math_verified = Some(false);
                    flags.push(AuditFlag {
                        row_index: idx,
                        column: "Total".to_string(),
                        severity: FlagSeverity::Error,
                        message: format!(
                            "Qty ({q}) × Unit ({u:.2}) = {expected:.2}, but line shows {t:.2} (diff {diff:.2})"
                        ),
                    });
                }
            }
        }

        if row.confidence < 0.75 {
            flags.push(AuditFlag {
                row_index: idx,
                column: "*".to_string(),
                severity: FlagSeverity::Warning,
                message: format!(
                    "Low OCR confidence ({:.0}%): verify row visually before export.",
                    row.confidence * 100.0
                ),
            });
        }
    }

    flags
}
