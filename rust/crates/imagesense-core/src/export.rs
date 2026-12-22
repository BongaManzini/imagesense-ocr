use crate::audit::parse_amount;
use crate::models::{ExportFormat, ExtractedDocument, FieldType, FlagSeverity, ReconcileReport};
use rust_xlsxwriter::{Color, Format, Workbook};
use std::collections::BTreeMap;
use std::io::{Cursor, Read, Write};
use zip::write::SimpleFileOptions;
use zip::{ZipArchive, ZipWriter};

fn xml_escape(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&apos;")
}

/// Exports an ExtractedDocument into the requested output format.
pub fn export_document(
    doc: &ExtractedDocument,
    format: ExportFormat,
    reconcile: Option<&ReconcileReport>,
    docx_template: Option<&[u8]>,
) -> Result<(Vec<u8>, &'static str, String), String> {
    let stem = doc.filename.rsplit('.').last().unwrap_or("export");
    let _ = stem;
    let base = doc
        .filename
        .split('.')
        .next()
        .unwrap_or("imagesense_export");

    match format {
        ExportFormat::Json => {
            let bytes = serde_json::to_vec_pretty(doc).map_err(|e| e.to_string())?;
            Ok((bytes, "application/json", format!("{base}.json")))
        }
        ExportFormat::Csv => {
            let bytes = build_csv_bytes(doc, false, false)?;
            Ok((bytes, "text/csv; charset=utf-8", format!("{base}.csv")))
        }
        ExportFormat::SagePastelCsv => {
            let bytes = build_csv_bytes(doc, true, false)?;
            Ok((bytes, "text/csv; charset=utf-8", format!("{base}_sage_pastel.csv")))
        }
        ExportFormat::XeroCsv => {
            let bytes = build_csv_bytes(doc, false, true)?;
            Ok((bytes, "text/csv; charset=utf-8", format!("{base}_xero.csv")))
        }
        ExportFormat::Xlsx => {
            let bytes = build_xlsx_bytes(doc, reconcile)?;
            Ok((
                bytes,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                format!("{base}_verified.xlsx"),
            ))
        }
        ExportFormat::Docx => {
            let bytes = if let Some(tpl) = docx_template {
                fill_docx_template(tpl, doc)?
            } else {
                build_docx_report(doc, reconcile)?
            };
            Ok((
                bytes,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                format!("{base}_report.docx"),
            ))
        }
        ExportFormat::HtmlReport => {
            let bytes = build_html_report(doc, reconcile).into_bytes();
            Ok((bytes, "text/html; charset=utf-8", format!("{base}_report.html")))
        }
    }
}

fn build_csv_bytes(doc: &ExtractedDocument, sage: bool, xero: bool) -> Result<Vec<u8>, String> {
    let mut out = Vec::from([0xEF, 0xBB, 0xBF]); // UTF-8 BOM for Excel
    {
        let mut wtr = csv::Writer::from_writer(&mut out);
        if sage {
            wtr.write_record([
                "Account",
                "Date",
                "Reference",
                "Description",
                "Amount",
                "Tax Type",
            ])
            .map_err(|e| e.to_string())?;
            for (i, row) in doc.rows.iter().enumerate() {
                let desc = row.cells.get("Description").cloned().unwrap_or_default();
                let date = row
                    .cells
                    .get("Date")
                    .or_else(|| row.cells.get("Pay Period"))
                    .cloned()
                    .unwrap_or_default();
                let amt = row
                    .cells
                    .get("Total")
                    .or_else(|| row.cells.get("Net Paid"))
                    .or_else(|| row.cells.get("Debit"))
                    .cloned()
                    .unwrap_or_else(|| "0.00".into());
                wtr.write_record([
                    "200",
                    &date,
                    &format!("IMG-{}", i + 1),
                    &desc,
                    &amt,
                    "Standard Rate (15%)",
                ])
                .map_err(|e| e.to_string())?;
            }
        } else if xero {
            wtr.write_record([
                "*ContactName",
                "*InvoiceNumber",
                "*InvoiceDate",
                "*DueDate",
                "*Description",
                "*Quantity",
                "*UnitAmount",
                "*AccountCode",
                "*TaxType",
            ])
            .map_err(|e| e.to_string())?;
            for (i, row) in doc.rows.iter().enumerate() {
                let desc = row.cells.get("Description").cloned().unwrap_or_default();
                let qty = row
                    .cells
                    .get("Quantity")
                    .cloned()
                    .unwrap_or_else(|| "1".into());
                let unit = row
                    .cells
                    .get("Unit Price")
                    .or_else(|| row.cells.get("Total"))
                    .cloned()
                    .unwrap_or_else(|| "0.00".into());
                wtr.write_record([
                    "Supplier",
                    &format!("INV-{}", i + 1),
                    "",
                    "",
                    &desc,
                    &qty,
                    &unit,
                    "200",
                    "Tax on Purchases",
                ])
                .map_err(|e| e.to_string())?;
            }
        } else {
            let headers: Vec<String> = doc
                .active_schema
                .columns
                .iter()
                .map(|c| c.name.clone())
                .collect();
            wtr.write_record(&headers).map_err(|e| e.to_string())?;
            for row in &doc.rows {
                let vals: Vec<String> = headers
                    .iter()
                    .map(|h| row.cells.get(h).cloned().unwrap_or_default())
                    .collect();
                wtr.write_record(&vals).map_err(|e| e.to_string())?;
            }
        }
        wtr.flush().map_err(|e| e.to_string())?;
    }
    Ok(out)
}

fn build_xlsx_bytes(
    doc: &ExtractedDocument,
    reconcile: Option<&ReconcileReport>,
) -> Result<Vec<u8>, String> {
    let mut wb = Workbook::new();

    let header_fmt = Format::new()
        .set_bold()
        .set_font_color(Color::White)
        .set_background_color(Color::RGB(0x0F172A))
        .set_border(rust_xlsxwriter::FormatBorder::Thin);
    let cell_fmt = Format::new().set_border(rust_xlsxwriter::FormatBorder::Thin);
    let currency_fmt = Format::new()
        .set_num_format("R #,##0.00")
        .set_border(rust_xlsxwriter::FormatBorder::Thin);
    let err_fmt = Format::new()
        .set_background_color(Color::RGB(0xFEE2E2))
        .set_font_color(Color::RGB(0x991B1B))
        .set_border(rust_xlsxwriter::FormatBorder::Thin);
    let ok_fmt = Format::new()
        .set_background_color(Color::RGB(0xDCFCE7))
        .set_font_color(Color::RGB(0x166534))
        .set_border(rust_xlsxwriter::FormatBorder::Thin);

    // Sheet 1: Extracted Data
    let ws = wb.add_worksheet();
    ws.set_name("Extracted Data").map_err(|e| e.to_string())?;

    let cols = &doc.active_schema.columns;
    for (ci, col) in cols.iter().enumerate() {
        ws.write_string_with_format(0, ci as u16, &col.name, &header_fmt)
            .map_err(|e| e.to_string())?;
        ws.set_column_width(ci as u16, 20.0)
            .map_err(|e| e.to_string())?;
    }
    let audit_col_idx = cols.len() as u16;
    ws.write_string_with_format(0, audit_col_idx, "Math Audit", &header_fmt)
        .map_err(|e| e.to_string())?;
    ws.set_column_width(audit_col_idx, 16.0)
        .map_err(|e| e.to_string())?;

    for (ri, row) in doc.rows.iter().enumerate() {
        let r = (ri + 1) as u32;
        let row_has_err = row.math_verified == Some(false);
        for (ci, col) in cols.iter().enumerate() {
            let val = row.cells.get(&col.name).map(|s| s.as_str()).unwrap_or("");
            let fmt = if row_has_err { &err_fmt } else { &cell_fmt };
            match col.field_type {
                FieldType::Currency => {
                    if let Some(num) = parse_amount(val) {
                        let f = if row_has_err { &err_fmt } else { &currency_fmt };
                        ws.write_number_with_format(r, ci as u16, num, f)
                            .map_err(|e| e.to_string())?;
                    } else {
                        ws.write_string_with_format(r, ci as u16, val, fmt)
                            .map_err(|e| e.to_string())?;
                    }
                }
                FieldType::Number => {
                    if let Some(num) = parse_amount(val) {
                        ws.write_number_with_format(r, ci as u16, num, fmt)
                            .map_err(|e| e.to_string())?;
                    } else {
                        ws.write_string_with_format(r, ci as u16, val, fmt)
                            .map_err(|e| e.to_string())?;
                    }
                }
                _ => {
                    ws.write_string_with_format(r, ci as u16, val, fmt)
                        .map_err(|e| e.to_string())?;
                }
            }
        }
        let (status_txt, status_fmt) = match row.math_verified {
            Some(true) => ("Verified", &ok_fmt),
            Some(false) => ("Mismatch", &err_fmt),
            None => ("N/A", &cell_fmt),
        };
        ws.write_string_with_format(r, audit_col_idx, status_txt, status_fmt)
            .map_err(|e| e.to_string())?;
    }

    // Sheet 2: Audit Flags & Provenance
    let ws2 = wb.add_worksheet();
    ws2.set_name("Audit Trail").map_err(|e| e.to_string())?;
    for (ci, h) in ["Row", "Column", "Severity", "Message"].iter().enumerate() {
        ws2.write_string_with_format(0, ci as u16, *h, &header_fmt)
            .map_err(|e| e.to_string())?;
        ws2.set_column_width(ci as u16, 26.0)
            .map_err(|e| e.to_string())?;
    }
    for (i, flag) in doc.flags.iter().enumerate() {
        let r = (i + 1) as u32;
        let sev = match flag.severity {
            FlagSeverity::Error => "ERROR",
            FlagSeverity::Warning => "WARNING",
            FlagSeverity::Info => "INFO",
        };
        ws2.write_number(r, 0, (flag.row_index + 1) as f64)
            .map_err(|e| e.to_string())?;
        ws2.write_string(r, 1, &flag.column)
            .map_err(|e| e.to_string())?;
        ws2.write_string(r, 2, sev).map_err(|e| e.to_string())?;
        ws2.write_string(r, 3, &flag.message)
            .map_err(|e| e.to_string())?;
    }

    // Optional Sheet 3: UIF / Cross-Document Reconciliation
    if let Some(rep) = reconcile {
        let ws3 = wb.add_worksheet();
        ws3.set_name("Reconciliation")
            .map_err(|e| e.to_string())?;
        for (ci, h) in [
            "Reference ID",
            "Employee / Entity",
            "Expected",
            "Extracted",
            "Variance",
            "Status",
            "Notes",
        ]
        .iter()
        .enumerate()
        {
            ws3.write_string_with_format(0, ci as u16, *h, &header_fmt)
                .map_err(|e| e.to_string())?;
            ws3.set_column_width(ci as u16, 20.0)
                .map_err(|e| e.to_string())?;
        }
        for (i, e) in rep.entries.iter().enumerate() {
            let r = (i + 1) as u32;
            ws3.write_string(r, 0, &e.reference_id)
                .map_err(|err| err.to_string())?;
            ws3.write_string(r, 1, &e.employee_or_entity)
                .map_err(|err| err.to_string())?;
            ws3.write_number_with_format(r, 2, e.expected_amount, &currency_fmt)
                .map_err(|err| err.to_string())?;
            ws3.write_number_with_format(r, 3, e.extracted_amount.unwrap_or(0.0), &currency_fmt)
                .map_err(|err| err.to_string())?;
            ws3.write_number_with_format(r, 4, e.variance, &currency_fmt)
                .map_err(|err| err.to_string())?;
            ws3.write_string(r, 5, format!("{:?}", e.status))
                .map_err(|err| err.to_string())?;
            ws3.write_string(r, 6, &e.notes)
                .map_err(|err| err.to_string())?;
        }
    }

    wb.save_to_buffer().map_err(|e| e.to_string())
}

/// Fills {{placeholder}} tokens inside a user-uploaded .docx template using extracted fields.
pub fn fill_docx_template(tpl_bytes: &[u8], doc: &ExtractedDocument) -> Result<Vec<u8>, String> {
    let mut archive =
        ZipArchive::new(Cursor::new(tpl_bytes)).map_err(|e| format!("Invalid .docx template: {e}"))?;
    let mut out_buf = Vec::new();
    let mut replacements: BTreeMap<String, String> = BTreeMap::new();
    replacements.insert("filename".into(), doc.filename.clone());
    replacements.insert("schema".into(), doc.active_schema.name.clone());
    replacements.insert("rows_count".into(), doc.rows.len().to_string());
    if let Some(first) = doc.rows.first() {
        for (k, v) in &first.cells {
            replacements.insert(k.clone(), v.clone());
            replacements.insert(k.to_lowercase().replace(' ', "_"), v.clone());
        }
    }

    {
        let mut writer = ZipWriter::new(Cursor::new(&mut out_buf));
        let opts = SimpleFileOptions::default().compression_method(zip::CompressionMethod::Deflated);
        for i in 0..archive.len() {
            let mut file = archive.by_index(i).map_err(|e| e.to_string())?;
            let name = file.name().to_string();
            let mut data = Vec::new();
            file.read_to_end(&mut data).map_err(|e| e.to_string())?;
            if name == "word/document.xml" {
                let mut xml = String::from_utf8_lossy(&data).to_string();
                for (k, v) in &replacements {
                    xml = xml.replace(&format!("{{{{{k}}}}}"), &xml_escape(v));
                }
                data = xml.into_bytes();
            }
            writer.start_file(name, opts).map_err(|e| e.to_string())?;
            writer.write_all(&data).map_err(|e| e.to_string())?;
        }
        writer.finish().map_err(|e| e.to_string())?;
    }
    Ok(out_buf)
}

/// Builds a clean standalone .docx report from an ExtractedDocument (+ optional reconciliation).
pub fn build_docx_report(
    doc: &ExtractedDocument,
    reconcile: Option<&ReconcileReport>,
) -> Result<Vec<u8>, String> {
    let mut paragraphs = String::new();
    let add_p = |buf: &mut String, text: &str| {
        buf.push_str("<w:p><w:r><w:t xml:space=\"preserve\">");
        buf.push_str(&xml_escape(text));
        buf.push_str("</w:t></w:r></w:p>");
    };

    add_p(&mut paragraphs, &format!("ImageSense Report — {}", doc.filename));
    add_p(&mut paragraphs, &format!("Detected Type: {} | Schema: {}", doc.detected_kind, doc.active_schema.name));
    add_p(&mut paragraphs, "");

    for (i, row) in doc.rows.iter().enumerate() {
        let line = row
            .cells
            .iter()
            .map(|(k, v)| format!("{k}: {v}"))
            .collect::<Vec<_>>()
            .join(" | ");
        add_p(&mut paragraphs, &format!("Row {}: {line}", i + 1));
    }

    if let Some(rep) = reconcile {
        add_p(&mut paragraphs, "");
        add_p(
            &mut paragraphs,
            &format!(
                "Reconciliation Summary: Expected R {:.2} | Extracted R {:.2} | Variance R {:.2} | Exceptions: {}",
                rep.total_expected, rep.total_extracted, rep.total_variance, rep.exception_count
            ),
        );
        for e in &rep.entries {
            add_p(
                &mut paragraphs,
                &format!(
                    "[{}] {} ({}) — Expected: {:.2}, Extracted: {:.2} | {}",
                    format!("{:?}", e.status),
                    e.reference_id,
                    e.employee_or_entity,
                    e.expected_amount,
                    e.extracted_amount.unwrap_or(0.0),
                    e.notes
                ),
            );
        }
    }

    let doc_xml = format!(
        r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>{paragraphs}<w:sectPr/></w:body>
</w:document>"#
    );

    let content_types = r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"#;

    let rels = r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"#;

    let mut out = Vec::new();
    {
        let mut zip = ZipWriter::new(Cursor::new(&mut out));
        let opts = SimpleFileOptions::default().compression_method(zip::CompressionMethod::Deflated);
        zip.start_file("[Content_Types].xml", opts).map_err(|e| e.to_string())?;
        zip.write_all(content_types.as_bytes()).map_err(|e| e.to_string())?;
        zip.start_file("_rels/.rels", opts).map_err(|e| e.to_string())?;
        zip.write_all(rels.as_bytes()).map_err(|e| e.to_string())?;
        zip.start_file("word/document.xml", opts).map_err(|e| e.to_string())?;
        zip.write_all(doc_xml.as_bytes()).map_err(|e| e.to_string())?;
        zip.finish().map_err(|e| e.to_string())?;
    }
    Ok(out)
}

fn build_html_report(doc: &ExtractedDocument, reconcile: Option<&ReconcileReport>) -> String {
    let cols = &doc.active_schema.columns;
    let ths: String = cols.iter().map(|c| format!("<th>{}</th>", xml_escape(&c.name))).collect();
    let mut trs = String::new();
    for row in &doc.rows {
        let tds: String = cols
            .iter()
            .map(|c| format!("<td>{}</td>", xml_escape(row.cells.get(&c.name).map(|s| s.as_str()).unwrap_or(""))))
            .collect();
        trs.push_str(&format!("<tr>{tds}</tr>"));
    }

    let rec_html = if let Some(rep) = reconcile {
        format!(
            "<h2>Audit Reconciliation</h2><p>Expected: <b>R {:.2}</b> | Extracted: <b>R {:.2}</b> | Exceptions: <b>{}</b></p>",
            rep.total_expected, rep.total_extracted, rep.exception_count
        )
    } else {
        String::new()
    };

    format!(
        r#"<!doctype html>
<html><head><meta charset="utf-8"><title>ImageSense Report</title>
<style>body{{font-family:system-ui,sans-serif;padding:32px;color:#0f172a}}table{{border-collapse:collapse;width:100%;margin-top:16px}}th,td{{border:1px solid #cbd5e1;padding:8px;text-align:left}}th{{background:#0f172a;color:#fff}}</style>
</head><body>
<h1>ImageSense Document Report</h1>
<p><b>Source:</b> {} | <b>Schema:</b> {}</p>
<table><thead><tr>{ths}</tr></thead><tbody>{trs}</tbody></table>
{rec_html}
<script>window.print && setTimeout(()=>window.print(),300);</script>
</body></html>"#,
        xml_escape(&doc.filename),
        xml_escape(&doc.active_schema.name)
    )
}
