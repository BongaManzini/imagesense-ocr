use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum FieldType {
    Text,
    Number,
    Currency,
    Date,
    Boolean,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ColumnSpec {
    pub name: String,
    pub field_type: FieldType,
    #[serde(default)]
    pub aliases: Vec<String>,
    #[serde(default)]
    pub required: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DocumentSchema {
    pub id: String,
    pub name: String,
    pub category: String,
    pub description: String,
    pub columns: Vec<ColumnSpec>,
    #[serde(default)]
    pub math_rule: Option<String>,
    #[serde(default)]
    pub is_custom: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum FlagSeverity {
    Info,
    Warning,
    Error,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AuditFlag {
    pub row_index: usize,
    pub column: String,
    pub severity: FlagSeverity,
    pub message: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ExtractedRow {
    pub cells: BTreeMap<String, String>,
    pub confidence: f32,
    pub math_verified: Option<bool>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ExtractedDocument {
    pub id: String,
    pub filename: String,
    pub detected_kind: String,
    pub active_schema: DocumentSchema,
    pub rows: Vec<ExtractedRow>,
    pub flags: Vec<AuditFlag>,
    pub raw_text: String,
    pub ocr_engine: String,
    pub summary: BTreeMap<String, String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum ReconcileStatus {
    Matched,
    AmountMismatch,
    MissingSlip,
    DuplicateSlip,
    UnscheduledExtra,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ReconcileEntry {
    pub reference_id: String,
    pub employee_or_entity: String,
    pub expected_amount: f64,
    pub extracted_amount: Option<f64>,
    pub variance: f64,
    pub status: ReconcileStatus,
    pub source_document: Option<String>,
    pub notes: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ReconcileReport {
    pub total_expected: f64,
    pub total_extracted: f64,
    pub total_variance: f64,
    pub matched_count: usize,
    pub exception_count: usize,
    pub entries: Vec<ReconcileEntry>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HrRecord {
    pub document_name: String,
    pub employee_name: String,
    pub id_number: String,
    pub role_or_contract_type: String,
    pub effective_date: String,
    pub signature_present: bool,
    pub witness_or_hr_stamp: bool,
    pub status: String,
    pub notes: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum ExportFormat {
    Xlsx,
    Csv,
    SagePastelCsv,
    XeroCsv,
    Json,
    Docx,
    HtmlReport,
}
