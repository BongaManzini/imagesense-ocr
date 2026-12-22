use crate::audit::parse_amount;
use crate::models::{ExtractedDocument, ReconcileEntry, ReconcileReport, ReconcileStatus};
use calamine::{open_workbook_auto_from_rs, Reader};
use std::collections::{BTreeMap, HashMap, HashSet};
use std::io::Cursor;

#[derive(Debug, Clone)]
pub struct ScheduleRow {
    pub reference_id: String,
    pub entity: String,
    pub expected_amount: f64,
}

fn find_val(map: &BTreeMap<String, String>, keys: &[&str]) -> Option<String> {
    for (k, v) in map {
        let kl = k.to_lowercase();
        if keys.iter().any(|cand| kl.contains(cand)) && !v.trim().is_empty() {
            return Some(v.trim().to_string());
        }
    }
    None
}

/// Parses a reference payroll / UIF / payout schedule from CSV or XLSX bytes.
pub fn parse_schedule_bytes(filename: &str, bytes: &[u8]) -> Result<Vec<ScheduleRow>, String> {
    let ext = filename.rsplit('.').next().unwrap_or("").to_lowercase();
    let mut maps: Vec<BTreeMap<String, String>> = Vec::new();

    if ext == "csv" || ext == "tsv" || ext == "txt" {
        let delimiter = if ext == "tsv" { b'\t' } else { b',' };
        let mut rdr = csv::ReaderBuilder::new()
            .delimiter(delimiter)
            .from_reader(Cursor::new(bytes));
        let headers = rdr
            .headers()
            .map_err(|e| format!("Failed to read schedule headers: {e}"))?
            .clone();
        for rec in rdr.records() {
            let rec = rec.map_err(|e| format!("Failed to read schedule row: {e}"))?;
            let mut m = BTreeMap::new();
            for (i, h) in headers.iter().enumerate() {
                if let Some(val) = rec.get(i) {
                    m.insert(h.trim().to_string(), val.trim().to_string());
                }
            }
            maps.push(m);
        }
    } else if ext == "xlsx" || ext == "xls" || ext == "ods" {
        let mut wb = open_workbook_auto_from_rs(Cursor::new(bytes))
            .map_err(|e| format!("Failed to open schedule workbook: {e}"))?;
        let sheet = wb
            .sheet_names()
            .first()
            .cloned()
            .ok_or_else(|| "Schedule workbook has no sheets".to_string())?;
        let range = wb
            .worksheet_range(&sheet)
            .map_err(|e| format!("Failed to read sheet: {e}"))?;
        let mut rows_iter = range.rows();
        let headers: Vec<String> = rows_iter
            .next()
            .ok_or_else(|| "Schedule sheet is empty".to_string())?
            .iter()
            .map(|c| c.to_string().trim().to_string())
            .collect();
        for r in rows_iter {
            let mut m = BTreeMap::new();
            for (i, h) in headers.iter().enumerate() {
                if let Some(val) = r.get(i) {
                    m.insert(h.clone(), val.to_string().trim().to_string());
                }
            }
            maps.push(m);
        }
    } else {
        return Err("Unsupported schedule format. Upload a .csv or .xlsx file.".into());
    }

    let mut out = Vec::new();
    for (idx, m) in maps.into_iter().enumerate() {
        let ref_id = find_val(&m, &["id", "ref", "employee id", "uif", "code"])
            .unwrap_or_else(|| format!("ROW-{}", idx + 1));
        let entity = find_val(&m, &["name", "employee", "beneficiary", "entity", "worker"])
            .unwrap_or_else(|| ref_id.clone());
        let expected = find_val(&m, &["expected", "declared", "net", "amount", "payout", "total"])
            .and_then(|s| parse_amount(&s))
            .unwrap_or(0.0);
        out.push(ScheduleRow {
            reference_id: ref_id,
            entity,
            expected_amount: expected,
        });
    }

    Ok(out)
}

/// Cross-document audit reconciliation: matches extracted slip/document rows
/// against a reference schedule (e.g. UIF payout bundle or payroll run).
pub fn reconcile(schedule: &[ScheduleRow], docs: &[ExtractedDocument]) -> ReconcileReport {
    struct SeenSlip {
        amount: f64,
        source: String,
    }

    let mut slip_map: HashMap<String, Vec<SeenSlip>> = HashMap::new();

    for doc in docs {
        for row in &doc.rows {
            let key = find_val(&row.cells, &["employee id", "id number", "uif ref", "ref", "id", "code"])
                .or_else(|| find_val(&row.cells, &["employee name", "name", "description"]))
                .unwrap_or_default()
                .to_lowercase();
            if key.is_empty() {
                continue;
            }
            let amt = find_val(&row.cells, &["net paid", "paid", "payout", "total", "amount", "credit"])
                .and_then(|s| parse_amount(&s))
                .unwrap_or(0.0);
            slip_map.entry(key).or_default().push(SeenSlip {
                amount: amt,
                source: doc.filename.clone(),
            });
        }
    }

    let mut entries = Vec::new();
    let mut matched_keys = HashSet::new();
    let mut total_expected = 0.0;
    let mut total_extracted = 0.0;
    let mut matched_count = 0;
    let mut exception_count = 0;

    for sched in schedule {
        total_expected += sched.expected_amount;
        let key_id = sched.reference_id.to_lowercase();
        let key_name = sched.entity.to_lowercase();

        let matched_key = if slip_map.contains_key(&key_id) {
            Some(key_id)
        } else if slip_map.contains_key(&key_name) {
            Some(key_name)
        } else {
            None
        };

        if let Some(k) = matched_key {
            matched_keys.insert(k.clone());
            let slips = &slip_map[&k];
            let sum_amt: f64 = slips.iter().map(|s| s.amount).sum();
            total_extracted += sum_amt;

            if slips.len() > 1 {
                exception_count += 1;
                entries.push(ReconcileEntry {
                    reference_id: sched.reference_id.clone(),
                    employee_or_entity: sched.entity.clone(),
                    expected_amount: sched.expected_amount,
                    extracted_amount: Some(sum_amt),
                    variance: sum_amt - sched.expected_amount,
                    status: ReconcileStatus::DuplicateSlip,
                    source_document: Some(slips.iter().map(|s| s.source.clone()).collect::<Vec<_>>().join(", ")),
                    notes: format!("Duplicate slip detected ({} submissions for same reference).", slips.len()),
                });
            } else {
                let amt = slips[0].amount;
                let diff = amt - sched.expected_amount;
                if diff.abs() <= 0.50 {
                    matched_count += 1;
                    entries.push(ReconcileEntry {
                        reference_id: sched.reference_id.clone(),
                        employee_or_entity: sched.entity.clone(),
                        expected_amount: sched.expected_amount,
                        extracted_amount: Some(amt),
                        variance: diff,
                        status: ReconcileStatus::Matched,
                        source_document: Some(slips[0].source.clone()),
                        notes: "Verified against payout slip.".into(),
                    });
                } else {
                    exception_count += 1;
                    entries.push(ReconcileEntry {
                        reference_id: sched.reference_id.clone(),
                        employee_or_entity: sched.entity.clone(),
                        expected_amount: sched.expected_amount,
                        extracted_amount: Some(amt),
                        variance: diff,
                        status: ReconcileStatus::AmountMismatch,
                        source_document: Some(slips[0].source.clone()),
                        notes: format!("Amount mismatch: expected {:.2}, slip shows {:.2}.", sched.expected_amount, amt),
                    });
                }
            }
        } else {
            exception_count += 1;
            entries.push(ReconcileEntry {
                reference_id: sched.reference_id.clone(),
                employee_or_entity: sched.entity.clone(),
                expected_amount: sched.expected_amount,
                extracted_amount: None,
                variance: -sched.expected_amount,
                status: ReconcileStatus::MissingSlip,
                source_document: None,
                notes: "No matching payout slip or proof of payment found.".into(),
            });
        }
    }

    // Any slips that were not on the reference schedule
    for (k, slips) in slip_map {
        if !matched_keys.contains(&k) {
            for s in slips {
                total_extracted += s.amount;
                exception_count += 1;
                entries.push(ReconcileEntry {
                    reference_id: k.to_uppercase(),
                    employee_or_entity: k.clone(),
                    expected_amount: 0.0,
                    extracted_amount: Some(s.amount),
                    variance: s.amount,
                    status: ReconcileStatus::UnscheduledExtra,
                    source_document: Some(s.source),
                    notes: "Slip present in batch but missing from reference schedule.".into(),
                });
            }
        }
    }

    ReconcileReport {
        total_expected,
        total_extracted,
        total_variance: total_extracted - total_expected,
        matched_count,
        exception_count,
        entries,
    }
}
