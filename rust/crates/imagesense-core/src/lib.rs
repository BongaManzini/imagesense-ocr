pub mod audit;
pub mod export;
pub mod hr;
pub mod ingest;
pub mod models;
pub mod reconcile;
pub mod schema;

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::{ExportFormat, ReconcileStatus};

    #[test]
    fn test_auto_schema_detection_and_math_audit() {
        let (name, bytes) = ingest::demo_sample_bytes("supplier_invoice");
        let doc = ingest::ingest_document(name, bytes, None);
        assert_eq!(doc.active_schema.id, "retail_invoice");
        assert_eq!(doc.rows.len(), 3);
        // PRD-03 has 1 * 1150 != 1250 so math audit must flag it!
        assert!(!doc.flags.is_empty());
        assert_eq!(doc.rows[0].math_verified, Some(true));
        assert_eq!(doc.rows[2].math_verified, Some(false));
    }

    #[test]
    fn test_custom_csv_template_schema() {
        let csv_tpl = b"Item Code,Description,Total\n";
        let custom = schema::schema_from_template_bytes("my_bookkeeper_tpl.csv", csv_tpl, Some("My Format")).unwrap();
        assert!(custom.is_custom);
        assert_eq!(custom.columns.len(), 3);

        let (name, bytes) = ingest::demo_sample_bytes("supplier_invoice");
        let doc = ingest::ingest_document(name, bytes, Some(custom));
        assert_eq!(doc.active_schema.name, "My Format");
        assert_eq!(doc.rows[0].cells.len(), 3);
    }

    #[test]
    fn test_uif_reconciliation_exceptions() {
        let (name, bytes) = ingest::demo_sample_bytes("uif_audit");
        let doc = ingest::ingest_document(name, bytes, None);

        let sched_csv = b"Employee ID,Employee Name,Expected Payout\nEMP-101,Thabo Mokoena,8330.00\nEMP-103,Pieter van der Merwe,8820.00\nEMP-105,Missing Worker,5000.00\n";
        let sched = reconcile::parse_schedule_bytes("uif_schedule.csv", sched_csv).unwrap();
        let report = reconcile::reconcile(&sched, &[doc]);

        assert_eq!(report.matched_count, 1);
        assert!(report.entries.iter().any(|e| e.status == ReconcileStatus::AmountMismatch));
        assert!(report.entries.iter().any(|e| e.status == ReconcileStatus::MissingSlip));
        assert!(report.entries.iter().any(|e| e.status == ReconcileStatus::UnscheduledExtra));
    }

    #[test]
    fn test_hr_signed_contract_extraction() {
        let (name, bytes) = ingest::demo_sample_bytes("hr_contract");
        let doc = ingest::ingest_document(name, bytes, None);
        let hr_rec = hr::extract_hr_record(name, &doc.raw_text);
        assert_eq!(hr_rec.employee_name, "Sipho Ndlovu");
        assert!(hr_rec.signature_present);
        assert_eq!(hr_rec.status, "Digitized & Signed");
    }

    #[test]
    fn test_xlsx_and_docx_export_generation() {
        let (name, bytes) = ingest::demo_sample_bytes("bank_statement");
        let doc = ingest::ingest_document(name, bytes, None);

        let (xlsx, _, _) = export::export_document(&doc, ExportFormat::Xlsx, None, None).unwrap();
        assert!(xlsx.len() > 500);

        let (docx, _, _) = export::export_document(&doc, ExportFormat::Docx, None, None).unwrap();
        assert!(docx.len() > 300);
    }
}
