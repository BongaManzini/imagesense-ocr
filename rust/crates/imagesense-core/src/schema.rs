use crate::models::{ColumnSpec, DocumentSchema, ExtractedRow, FieldType};
use calamine::{open_workbook_auto_from_rs, Reader};
use std::collections::BTreeMap;
use std::io::Cursor;

pub fn builtin_schemas() -> Vec<DocumentSchema> {
    vec![
        DocumentSchema {
            id: "retail_invoice".into(),
            name: "Retail & Supplier Invoice".into(),
            category: "Bookkeeping".into(),
            description: "Supplier invoices, till slips, and delivery notes with line-item math check.".into(),
            columns: vec![
                col("Item Code", FieldType::Text, &["code", "sku", "ref", "item"]),
                col("Description", FieldType::Text, &["desc", "description", "item name", "particulars"]),
                col("Quantity", FieldType::Number, &["qty", "quantity", "units", "count"]),
                col("Unit Price", FieldType::Currency, &["unit price", "price", "rate", "cost"]),
                col("VAT / Tax", FieldType::Currency, &["vat", "tax"]),
                col("Total", FieldType::Currency, &["total", "amount", "line total", "inclusive"]),
            ],
            math_rule: Some("Quantity * Unit Price == Total".into()),
            is_custom: false,
        },
        DocumentSchema {
            id: "bank_statement".into(),
            name: "SA Bank Statement".into(),
            category: "Bookkeeping".into(),
            description: "Bank statement transactions (FNB, Capitec, Standard Bank, Nedbank, Absa).".into(),
            columns: vec![
                col("Date", FieldType::Date, &["date", "trans date", "posting date"]),
                col("Description", FieldType::Text, &["description", "details", "narrative", "reference"]),
                col("Debit", FieldType::Currency, &["debit", "withdrawal", "out", "dr"]),
                col("Credit", FieldType::Currency, &["credit", "deposit", "in", "cr"]),
                col("Balance", FieldType::Currency, &["balance", "running balance"]),
            ],
            math_rule: None,
            is_custom: false,
        },
        DocumentSchema {
            id: "uif_payroll_slip".into(),
            name: "UIF & Payroll Payout Audit".into(),
            category: "Auditing".into(),
            description: "Payroll slips & UIF TERS/benefit payout bundles for audit reconciliation.".into(),
            columns: vec![
                col("Employee ID", FieldType::Text, &["id", "id number", "emp id", "uif ref", "ref"]),
                col("Employee Name", FieldType::Text, &["name", "employee", "beneficiary", "worker"]),
                col("Pay Period", FieldType::Date, &["period", "date", "month"]),
                col("Gross Pay", FieldType::Currency, &["gross", "gross pay", "declared"]),
                col("UIF / Deductions", FieldType::Currency, &["uif", "deduction", "tax"]),
                col("Net Paid", FieldType::Currency, &["net", "net paid", "paid", "payout"]),
            ],
            math_rule: Some("Gross Pay - UIF / Deductions == Net Paid".into()),
            is_custom: false,
        },
        DocumentSchema {
            id: "hr_signed_contract".into(),
            name: "HR Paper Contract & Signed Copy".into(),
            category: "HR Digitizer".into(),
            description: "Paper employment contracts, onboarding forms, and signed compliance records.".into(),
            columns: vec![
                col("Employee Name", FieldType::Text, &["name", "employee", "full name"]),
                col("ID Number", FieldType::Text, &["id", "id number", "sa id"]),
                col("Role / Title", FieldType::Text, &["role", "title", "position"]),
                col("Effective Date", FieldType::Date, &["date", "start date", "effective"]),
                col("Signature Present", FieldType::Boolean, &["signed", "signature"]),
            ],
            math_rule: None,
            is_custom: false,
        },
    ]
}

fn col(name: &str, field_type: FieldType, aliases: &[&str]) -> ColumnSpec {
    ColumnSpec {
        name: name.to_string(),
        field_type,
        aliases: aliases.iter().map(|s| s.to_string()).collect(),
        required: false,
    }
}

fn infer_field_type(header: &str) -> FieldType {
    let h = header.to_lowercase();
    if h.contains("date") || h.contains("period") {
        FieldType::Date
    } else if h.contains("price")
        || h.contains("amount")
        || h.contains("total")
        || h.contains("debit")
        || h.contains("credit")
        || h.contains("balance")
        || h.contains("pay")
        || h.contains("vat")
        || h.contains("uif")
    {
        FieldType::Currency
    } else if h.contains("qty") || h.contains("quantity") || h.contains("hours") || h.contains("count") {
        FieldType::Number
    } else if h.contains("signed") || h.contains("verified") || h.contains("present") {
        FieldType::Boolean
    } else {
        FieldType::Text
    }
}

/// "Bring Your Own Template": reads headers from a user-uploaded .csv or .xlsx file
/// and turns them into a reusable custom DocumentSchema.
pub fn schema_from_template_bytes(filename: &str, bytes: &[u8], custom_name: Option<&str>) -> Result<DocumentSchema, String> {
    let ext = filename.rsplit('.').next().unwrap_or("").to_lowercase();
    let headers: Vec<String> = if ext == "csv" || ext == "tsv" {
        let delimiter = if ext == "tsv" { b'\t' } else { b',' };
        let mut rdr = csv::ReaderBuilder::new()
            .delimiter(delimiter)
            .from_reader(Cursor::new(bytes));
        let hdrs = rdr.headers().map_err(|e| format!("Failed to read CSV headers: {e}"))?;
        hdrs.iter().map(|s| s.trim().to_string()).filter(|s| !s.is_empty()).collect()
    } else if ext == "xlsx" || ext == "xls" || ext == "ods" {
        let mut wb = open_workbook_auto_from_rs(Cursor::new(bytes))
            .map_err(|e| format!("Failed to open spreadsheet template: {e}"))?;
        let first_sheet = wb
            .sheet_names()
            .first()
            .cloned()
            .ok_or_else(|| "Spreadsheet has no sheets".to_string())?;
        let range = wb
            .worksheet_range(&first_sheet)
            .map_err(|e| format!("Failed to read sheet {first_sheet}: {e}"))?;
        let first_row = range
            .rows()
            .next()
            .ok_or_else(|| "Template sheet is empty".to_string())?;
        first_row
            .iter()
            .map(|c| c.to_string().trim().to_string())
            .filter(|s| !s.is_empty())
            .collect()
    } else {
        return Err("Unsupported template format. Please upload a .csv or .xlsx file.".into());
    };

    if headers.is_empty() {
        return Err("No column headers found in the uploaded template.".into());
    }

    let columns = headers
        .into_iter()
        .map(|h| {
            let ft = infer_field_type(&h);
            ColumnSpec {
                aliases: vec![h.to_lowercase()],
                name: h,
                field_type: ft,
                required: false,
            }
        })
        .collect();

    let name = custom_name
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| format!("Custom Template ({filename})"));

    Ok(DocumentSchema {
        id: format!("custom_{}", uuid::Uuid::new_v4().simple()),
        name,
        category: "Custom Template".into(),
        description: format!("User-defined schema imported from {filename}."),
        columns,
        math_rule: None,
        is_custom: true,
    })
}

/// Auto-detects the document's natural schema when the user does not specify one.
pub fn detect_schema_from_text(raw_text: &str, detected_headers: &[String]) -> (String, DocumentSchema) {
    let lower = raw_text.to_lowercase();
    let schemas = builtin_schemas();

    if lower.contains("uif") || lower.contains("payroll") || lower.contains("net paid") || lower.contains("ters") {
        return ("UIF / Payroll Slip".into(), schemas[2].clone());
    }
    if lower.contains("bank") || (lower.contains("debit") && lower.contains("credit") && lower.contains("balance")) {
        return ("Bank Statement".into(), schemas[1].clone());
    }
    if lower.contains("employment contract") || lower.contains("signature") && lower.contains("employee") {
        return ("HR Paper Contract".into(), schemas[3].clone());
    }
    if lower.contains("invoice") || lower.contains("vat") || lower.contains("qty") || lower.contains("till") {
        return ("Supplier Invoice / Receipt".into(), schemas[0].clone());
    }

    // Fallback: build a schema directly from the document's own detected headers
    if !detected_headers.is_empty() {
        let cols = detected_headers
            .iter()
            .map(|h| ColumnSpec {
                aliases: vec![h.to_lowercase()],
                name: h.clone(),
                field_type: infer_field_type(h),
                required: false,
            })
            .collect();
        return (
            "Auto-Detected Document Table".into(),
            DocumentSchema {
                id: "auto_detected".into(),
                name: "Auto-Detected Document Schema".into(),
                category: "Auto".into(),
                description: "Automatically inferred from the columns present in the document.".into(),
                columns: cols,
                math_rule: None,
                is_custom: false,
            },
        );
    }

    ("Supplier Invoice / Receipt".into(), schemas[0].clone())
}

/// Maps raw extracted rows into any target schema using column name + alias matching.
pub fn map_rows_to_schema(raw_rows: Vec<ExtractedRow>, schema: &DocumentSchema) -> Vec<ExtractedRow> {
    raw_rows
        .into_iter()
        .map(|row| {
            let mut mapped = BTreeMap::new();
            for col in &schema.columns {
                let mut matched_val = String::new();
                // 1. Exact match
                if let Some(v) = row.cells.get(&col.name) {
                    matched_val = v.clone();
                } else {
                    // 2. Case-insensitive / alias match
                    for (rk, rv) in &row.cells {
                        let rkl = rk.to_lowercase();
                        if rkl == col.name.to_lowercase()
                            || col.aliases.iter().any(|a| rkl.contains(&a.to_lowercase()))
                            || rkl.contains(&col.name.to_lowercase())
                        {
                            matched_val = rv.clone();
                            break;
                        }
                    }
                }
                mapped.insert(col.name.clone(), matched_val);
            }
            ExtractedRow {
                cells: mapped,
                confidence: row.confidence,
                math_verified: row.math_verified,
            }
        })
        .collect()
}
