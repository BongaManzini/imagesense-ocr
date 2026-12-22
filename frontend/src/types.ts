export type FieldType = 'text' | 'number' | 'currency' | 'date' | 'boolean';

export interface ColumnSpec {
  name: string;
  field_type: FieldType;
  aliases: string[];
  required: boolean;
}

export interface DocumentSchema {
  id: string;
  name: string;
  category: string;
  description: string;
  columns: ColumnSpec[];
  math_rule?: string | null;
  is_custom: boolean;
}

export interface AuditFlag {
  row_index: number;
  column: string;
  severity: 'info' | 'warning' | 'error';
  message: string;
}

export interface ExtractedRow {
  cells: Record<string, string>;
  confidence: number;
  math_verified?: boolean | null;
}

export interface ExtractedDocument {
  id: string;
  filename: string;
  detected_kind: string;
  active_schema: DocumentSchema;
  rows: ExtractedRow[];
  flags: AuditFlag[];
  raw_text: string;
  ocr_engine: string;
  summary: Record<string, string>;
}

export type ReconcileStatus =
  | 'matched'
  | 'amount_mismatch'
  | 'missing_slip'
  | 'duplicate_slip'
  | 'unscheduled_extra';

export interface ReconcileEntry {
  reference_id: string;
  employee_or_entity: string;
  expected_amount: number;
  extracted_amount?: number | null;
  variance: number;
  status: ReconcileStatus;
  source_document?: string | null;
  notes: string;
}

export interface ReconcileReport {
  total_expected: number;
  total_extracted: number;
  total_variance: number;
  matched_count: number;
  exception_count: number;
  entries: ReconcileEntry[];
}

export interface HrRecord {
  document_name: string;
  employee_name: string;
  id_number: string;
  role_or_contract_type: string;
  effective_date: string;
  signature_present: boolean;
  witness_or_hr_stamp: boolean;
  status: string;
  notes: string[];
}

export type ExportFormat =
  | 'xlsx'
  | 'csv'
  | 'sage_pastel_csv'
  | 'xero_csv'
  | 'json'
  | 'docx'
  | 'html_report';

export interface Tenant {
  id: string;
  name: string;
  plan: 'free' | 'premium';
  preferred_model: 'ocrs_local' | 'deepseek' | 'gemini';
  monthly_budget_usd: number;
  active: boolean;
}

export interface UsageLog {
  id: number;
  tenant_id: string;
  provider: string;
  model: string;
  filename: string;
  input_tokens: number;
  output_tokens: number;
  estimated_cost_usd: number;
  latency_ms: number;
  status: string;
  created_at: string;
}

export interface Critique {
  id: number;
  tenant_id: string;
  rating: number;
  category: string;
  model_used: string;
  comment: string;
  resolved: boolean;
  created_at: string;
}

export interface AdminOverview {
  total_requests: number;
  total_cost_usd: number;
  deepseek_configured: boolean;
  gemini_configured: boolean;
  tenants: Tenant[];
  recent_usage: UsageLog[];
  critiques: Critique[];
}
