import { useEffect, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Cpu,
  Download,
  FileCheck2,
  FileSpreadsheet,
  FileText,
  MessageSquare,
  Send,
  ShieldCheck,
  Sparkles,
  Upload,
  Users,
} from 'lucide-react';
import type {
  AdminOverview,
  DocumentSchema,
  ExportFormat,
  ExtractedDocument,
  HrRecord,
  ReconcileReport,
  Tenant,
} from './types';

type Tab = 'extract' | 'reconcile' | 'hr' | 'export' | 'admin';

export default function App() {
  const [tab, setTab] = useState<Tab>('extract');
  const [schemas, setSchemas] = useState<DocumentSchema[]>([]);
  const [selectedSchemaId, setSelectedSchemaId] = useState<string>('auto');
  const [activeTenantId, setActiveTenantId] = useState<string>('demo-workspace');
  const [doc, setDoc] = useState<ExtractedDocument | null>(null);
  const [hrRecord, setHrRecord] = useState<HrRecord | null>(null);
  const [reconcileReport, setReconcileReport] = useState<ReconcileReport | null>(null);
  const [adminOverview, setAdminOverview] = useState<AdminOverview | null>(null);
  const [aiTelemetry, setAiTelemetry] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [webhookUrl, setWebhookUrl] = useState('');
  const [webhookStatus, setWebhookStatus] = useState<string | null>(null);
  const [customColInput, setCustomColInput] = useState('');
  const [customSchemaName, setCustomSchemaName] = useState('');

  // Critique form state
  const [critiqueRating, setCritiqueRating] = useState(5);
  const [critiqueCategory, setCritiqueCategory] = useState('OCR Accuracy');
  const [critiqueComment, setCritiqueComment] = useState('');
  const [critiqueSaved, setCritiqueSaved] = useState(false);

  // New tenant form state
  const [newTenantName, setNewTenantName] = useState('');
  const [newTenantPlan, setNewTenantPlan] = useState<'free' | 'premium'>('premium');

  async function refreshAdmin() {
    try {
      const res = await fetch('/api/admin/overview');
      if (res.ok) {
        const data: AdminOverview = await res.json();
        setAdminOverview(data);
      }
    } catch {
      // ignore initial load error
    }
  }

  useEffect(() => {
    fetch('/api/schemas')
      .then((r) => r.json())
      .then((data) => {
        if (Array.isArray(data)) setSchemas(data);
      })
      .catch(() => {});
    refreshAdmin();
  }, []);

  async function runDemo(scenario: string) {
    setLoading(true);
    setError(null);
    setAiTelemetry(null);
    try {
      const params = new URLSearchParams({ scenario });
      if (selectedSchemaId !== 'auto') params.set('schema_id', selectedSchemaId);
      const res = await fetch(`/api/demo?${params.toString()}`);
      const data = await res.json();
      setDoc(data.document);
      setHrRecord(data.hr_record ?? null);
      if (scenario === 'hr_contract') setTab('hr');
    } catch (e) {
      setError(String(e));
    } finally {
      setLoading(false);
    }
  }

  async function handleUploadDocument(file: File) {
    setLoading(true);
    setError(null);
    setAiTelemetry(null);
    try {
      const fd = new FormData();
      fd.append('file', file);
      fd.append('schema_id', selectedSchemaId);
      const res = await fetch('/api/ingest', { method: 'POST', body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Upload failed');
      setDoc(data.document);
      setHrRecord(data.hr_record ?? null);
    } catch (e) {
      setError(String(e));
    } finally {
      setLoading(false);
    }
  }

  async function handleAiEnhance(provider: 'deepseek' | 'gemini') {
    if (!doc) return;
    setLoading(true);
    setError(null);
    setAiTelemetry(null);
    try {
      const res = await fetch('/api/ai/enhance', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          tenant_id: activeTenantId,
          provider,
          document: doc,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'AI enhancement failed');
      setDoc(data.document);
      setAiTelemetry(
        `Enhanced with ${data.provider} (${data.model}) • ${data.input_tokens + data.output_tokens} tokens • $${data.estimated_cost_usd.toFixed(6)} • ${data.latency_ms}ms`
      );
      refreshAdmin();
    } catch (e) {
      setError(String(e));
      refreshAdmin();
    } finally {
      setLoading(false);
    }
  }

  async function handleSubmitCritique() {
    if (!critiqueComment.trim()) return;
    setLoading(true);
    setCritiqueSaved(false);
    try {
      const res = await fetch('/api/critiques', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          tenant_id: activeTenantId,
          rating: critiqueRating,
          category: critiqueCategory,
          model_used: doc?.ocr_engine || 'ocrs_local',
          comment: critiqueComment.trim(),
        }),
      });
      if (res.ok) {
        setCritiqueComment('');
        setCritiqueSaved(true);
        refreshAdmin();
      }
    } finally {
      setLoading(false);
    }
  }

  async function handleUpdateTenant(t: Tenant) {
    await fetch('/api/admin/tenants', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(t),
    });
    refreshAdmin();
  }

  async function handleCreateTenant() {
    if (!newTenantName.trim()) return;
    const id = newTenantName.trim().toLowerCase().replace(/[^a-z0-9]+/g, '-');
    await handleUpdateTenant({
      id,
      name: newTenantName.trim(),
      plan: newTenantPlan,
      preferred_model: newTenantPlan === 'premium' ? 'gemini' : 'ocrs_local',
      monthly_budget_usd: newTenantPlan === 'premium' ? 25 : 0,
      active: true,
    });
    setNewTenantName('');
  }

  async function handleToggleCritiqueResolved(id: number, resolved: boolean) {
    await fetch(`/api/critiques/${id}/resolve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ resolved }),
    });
    refreshAdmin();
  }

  async function handleUploadTemplate(file: File) {
    setLoading(true);
    setError(null);
    try {
      const fd = new FormData();
      fd.append('file', file);
      if (customSchemaName.trim()) fd.append('name', customSchemaName.trim());
      const res = await fetch('/api/schemas/from-template', { method: 'POST', body: fd });
      const created = await res.json();
      if (!res.ok) throw new Error(created.error || 'Template import failed');
      setSchemas((prev) => [...prev, created]);
      setSelectedSchemaId(created.id);
      setCustomSchemaName('');
    } catch (e) {
      setError(String(e));
    } finally {
      setLoading(false);
    }
  }

  async function handleCreateQuickSchema() {
    const cols = customColInput
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);
    if (cols.length === 0) return;
    setLoading(true);
    setError(null);
    try {
      const payload: DocumentSchema = {
        id: '',
        name: customSchemaName.trim() || 'Custom Workspace Schema',
        category: 'Custom',
        description: 'Created from user-defined column list',
        columns: cols.map((name) => ({
          name,
          field_type: 'text',
          aliases: [name.toLowerCase()],
          required: false,
        })),
        math_rule: null,
        is_custom: true,
      };
      const res = await fetch('/api/schemas', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const created = await res.json();
      setSchemas((prev) => [...prev, created]);
      setSelectedSchemaId(created.id);
      setCustomColInput('');
      setCustomSchemaName('');
    } catch (e) {
      setError(String(e));
    } finally {
      setLoading(false);
    }
  }

  async function runDemoReconcile() {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch('/api/demo/reconcile');
      const data = await res.json();
      setDoc(data.document);
      setReconcileReport(data.report);
      setTab('reconcile');
    } catch (e) {
      setError(String(e));
    } finally {
      setLoading(false);
    }
  }

  async function handleUploadSchedule(file: File) {
    if (!doc) {
      setError('Ingest or load a document batch first before reconciling against a schedule.');
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const fd = new FormData();
      fd.append('schedule', file);
      fd.append('documents', JSON.stringify([doc]));
      const res = await fetch('/api/reconcile', { method: 'POST', body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Reconciliation failed');
      setReconcileReport(data);
    } catch (e) {
      setError(String(e));
    } finally {
      setLoading(false);
    }
  }

  function updateCell(rowIdx: number, colName: string, value: string) {
    if (!doc) return;
    const nextRows = doc.rows.map((r, i) =>
      i === rowIdx ? { ...r, cells: { ...r.cells, [colName]: value } } : r
    );
    setDoc({ ...doc, rows: nextRows });
  }

  async function handleExport(format: ExportFormat) {
    if (!doc) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch('/api/export', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          document: doc,
          format,
          reconcile: reconcileReport,
        }),
      });
      if (!res.ok) {
        const err = await res.json();
        throw new Error(err.error || 'Export failed');
      }
      const blob = await res.blob();
      const disp = res.headers.get('content-disposition') || '';
      const match = disp.match(/filename="([^"]+)"/);
      const fname = match ? match[1] : `imagesense_export.${format}`;

      if (format === 'html_report') {
        const url = URL.createObjectURL(blob);
        window.open(url, '_blank');
      } else {
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = fname;
        a.click();
        URL.revokeObjectURL(url);
      }
    } catch (e) {
      setError(String(e));
    } finally {
      setLoading(false);
    }
  }

  async function handleWebhookPush() {
    if (!doc || !webhookUrl.trim()) return;
    setLoading(true);
    setWebhookStatus(null);
    try {
      const res = await fetch('/api/webhook/push', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          url: webhookUrl.trim(),
          document: doc,
          reconcile: reconcileReport,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Webhook failed');
      setWebhookStatus(`Delivered (HTTP ${data.status_code})`);
    } catch (e) {
      setWebhookStatus(`Failed: ${String(e)}`);
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="min-h-screen flex flex-col bg-slate-950 text-slate-100">
      {/* Top Bar */}
      <header className="border-b border-slate-800/80 bg-slate-900/60 backdrop-blur">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 py-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="h-9 w-9 rounded-lg bg-emerald-500/15 border border-emerald-500/40 flex items-center justify-center text-emerald-400">
              <FileSpreadsheet className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-lg font-semibold tracking-tight text-white">
                ImageSense Studio
              </h1>
              <p className="text-xs text-slate-400">
                Rust OCR + DeepSeek &amp; Gemini Premium AI • Bookkeeping, UIF Audit &amp; HR Digitization
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {adminOverview && (
              <select
                value={activeTenantId}
                onChange={(e) => setActiveTenantId(e.target.value)}
                className="px-2.5 py-1.5 text-xs rounded-md bg-slate-950 border border-slate-700 text-slate-200"
                title="Active Workspace / Client Plan"
              >
                {adminOverview.tenants.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name} [{t.plan.toUpperCase()}]
                  </option>
                ))}
              </select>
            )}
            <button
              onClick={() => runDemo('supplier_invoice')}
              className="px-3 py-1.5 text-xs font-medium rounded-md bg-slate-800 hover:bg-slate-700 border border-slate-700 transition"
            >
              Demo: Invoice
            </button>
            <button
              onClick={() => runDemo('bank_statement')}
              className="px-3 py-1.5 text-xs font-medium rounded-md bg-slate-800 hover:bg-slate-700 border border-slate-700 transition"
            >
              Demo: Bank
            </button>
            <button
              onClick={runDemoReconcile}
              className="px-3 py-1.5 text-xs font-medium rounded-md bg-emerald-600/20 hover:bg-emerald-600/30 text-emerald-300 border border-emerald-500/40 transition"
            >
              Demo: UIF Audit
            </button>
            <button
              onClick={() => runDemo('hr_contract')}
              className="px-3 py-1.5 text-xs font-medium rounded-md bg-sky-600/20 hover:bg-sky-600/30 text-sky-300 border border-sky-500/40 transition"
            >
              Demo: HR Contract
            </button>
          </div>
        </div>

        {/* Navigation Tabs */}
        <div className="max-w-7xl mx-auto px-4 sm:px-6 flex flex-wrap gap-1 border-t border-slate-800/60">
          {[
            { id: 'extract', label: '1. Capture & Schema', icon: Sparkles },
            { id: 'reconcile', label: '2. Audit & Reconcile (UIF)', icon: ShieldCheck },
            { id: 'hr', label: '3. HR Paper Digitizer', icon: Users },
            { id: 'export', label: '4. Export & Push', icon: Download },
            { id: 'admin', label: '5. Admin & AI Management', icon: Activity },
          ].map((t) => {
            const Icon = t.icon;
            const active = tab === t.id;
            return (
              <button
                key={t.id}
                onClick={() => {
                  setTab(t.id as Tab);
                  if (t.id === 'admin') refreshAdmin();
                }}
                className={`flex items-center gap-2 px-4 py-2.5 text-xs font-medium border-b-2 transition ${
                  active
                    ? 'border-emerald-400 text-emerald-300 bg-slate-900/60'
                    : 'border-transparent text-slate-400 hover:text-slate-200'
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                {t.label}
              </button>
            );
          })}
        </div>
      </header>

      {/* Main Content */}
      <main className="flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 py-6 space-y-6">
        {error && (
          <div className="p-3 rounded-lg bg-red-950/60 border border-red-700/60 text-red-200 text-sm flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {aiTelemetry && (
          <div className="p-3 rounded-lg bg-emerald-950/50 border border-emerald-700/50 text-emerald-200 text-xs flex items-center gap-2">
            <Cpu className="h-4 w-4 shrink-0 text-emerald-400" />
            <span>{aiTelemetry}</span>
          </div>
        )}

        {tab === 'extract' && (
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
            {/* Left Controls */}
            <div className="lg:col-span-4 space-y-4">
              <div className="p-4 rounded-xl bg-slate-900/70 border border-slate-800 space-y-3">
                <h2 className="text-sm font-semibold text-white flex items-center gap-2">
                  <Upload className="h-4 w-4 text-emerald-400" />
                  Upload Document (Image, PDF, CSV)
                </h2>
                <p className="text-xs text-slate-400">
                  Leave schema on <b>Auto-Detect</b> to sort using the document&apos;s own structure, or pick/import your own template.
                </p>

                <label className="block">
                  <span className="text-xs text-slate-300">Target Schema</span>
                  <select
                    value={selectedSchemaId}
                    onChange={(e) => setSelectedSchemaId(e.target.value)}
                    className="mt-1 w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-xs text-slate-100"
                  >
                    <option value="auto">Auto-Detect from Document (Default)</option>
                    {schemas.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name} ({s.category})
                      </option>
                    ))}
                  </select>
                </label>

                <label className="flex flex-col items-center justify-center border-2 border-dashed border-slate-700 hover:border-emerald-500/60 rounded-lg p-5 cursor-pointer transition bg-slate-950/50">
                  <Upload className="h-6 w-6 text-slate-400 mb-2" />
                  <span className="text-xs text-slate-300 font-medium">
                    Click to upload PNG, JPG, PDF, or TXT/CSV
                  </span>
                  <input
                    type="file"
                    accept=".png,.jpg,.jpeg,.webp,.pdf,.csv,.txt,.tsv"
                    className="hidden"
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      if (f) handleUploadDocument(f);
                    }}
                  />
                </label>
              </div>

              {/* Bring Your Own Template */}
              <div className="p-4 rounded-xl bg-slate-900/70 border border-slate-800 space-y-3">
                <h2 className="text-sm font-semibold text-white">
                  Bring Your Own Template
                </h2>
                <p className="text-xs text-slate-400">
                  Upload any blank <code>.xlsx</code> or <code>.csv</code> header—or type columns directly—to map scans into your exact format.
                </p>
                <input
                  type="text"
                  placeholder="Preset name (e.g. UIF Audit Sheet)"
                  value={customSchemaName}
                  onChange={(e) => setCustomSchemaName(e.target.value)}
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-xs"
                />
                <label className="block text-center px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-medium cursor-pointer">
                  Import Columns from .XLSX / .CSV
                  <input
                    type="file"
                    accept=".xlsx,.xls,.csv,.tsv"
                    className="hidden"
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      if (f) handleUploadTemplate(f);
                    }}
                  />
                </label>

                <div className="pt-2 border-t border-slate-800 space-y-2">
                  <input
                    type="text"
                    placeholder="Or type columns: ID, Name, Amount, Date"
                    value={customColInput}
                    onChange={(e) => setCustomColInput(e.target.value)}
                    className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-xs"
                  />
                  <button
                    onClick={handleCreateQuickSchema}
                    className="w-full py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-xs font-medium text-white transition"
                  >
                    Save Custom Columns
                  </button>
                </div>
              </div>
            </div>

            {/* Right Pane */}
            <div className="lg:col-span-8 space-y-4">
              {!doc ? (
                <div className="h-full min-h-[360px] rounded-xl border border-slate-800 bg-slate-900/40 flex flex-col items-center justify-center p-8 text-center">
                  <FileText className="h-10 w-10 text-slate-600 mb-3" />
                  <h3 className="text-sm font-medium text-slate-200">
                    No document loaded yet
                  </h3>
                  <p className="text-xs text-slate-400 max-w-md mt-1">
                    Click one of the <b>Demo</b> buttons above or upload an invoice, bank statement, UIF slip, or HR contract on the left.
                  </p>
                </div>
              ) : (
                <div className="p-4 rounded-xl bg-slate-900/70 border border-slate-800 space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h3 className="text-sm font-semibold text-white">
                        {doc.filename}
                      </h3>
                      <p className="text-xs text-slate-400">
                        Detected: <span className="text-emerald-300">{doc.detected_kind}</span> • Engine: <code>{doc.ocr_engine}</code>
                      </p>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <button
                        disabled={loading}
                        onClick={() => handleAiEnhance('deepseek')}
                        className="px-3 py-1.5 rounded-lg bg-indigo-600/25 hover:bg-indigo-600/40 border border-indigo-500/40 text-indigo-200 text-xs font-medium flex items-center gap-1.5"
                      >
                        <Cpu className="h-3.5 w-3.5" />
                        Enhance: DeepSeek
                      </button>
                      <button
                        disabled={loading}
                        onClick={() => handleAiEnhance('gemini')}
                        className="px-3 py-1.5 rounded-lg bg-purple-600/25 hover:bg-purple-600/40 border border-purple-500/40 text-purple-200 text-xs font-medium flex items-center gap-1.5"
                      >
                        <Sparkles className="h-3.5 w-3.5" />
                        Enhance: Gemini
                      </button>
                      <button
                        onClick={() => handleExport('xlsx')}
                        className="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-xs font-medium text-white flex items-center gap-1.5"
                      >
                        <Download className="h-3.5 w-3.5" />
                        .XLSX
                      </button>
                      <button
                        onClick={() => handleExport('docx')}
                        className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-medium flex items-center gap-1.5"
                      >
                        <FileCheck2 className="h-3.5 w-3.5" />
                        .DOCX
                      </button>
                    </div>
                  </div>

                  {/* Editable Grid */}
                  <div className="overflow-x-auto rounded-lg border border-slate-800">
                    <table className="w-full text-xs text-left">
                      <thead className="bg-slate-950 text-slate-300 border-b border-slate-800">
                        <tr>
                          <th className="px-3 py-2">#</th>
                          {doc.active_schema.columns.map((c) => (
                            <th key={c.name} className="px-3 py-2">
                              {c.name}
                            </th>
                          ))}
                          <th className="px-3 py-2">Audit</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/70">
                        {doc.rows.map((row, ri) => (
                          <tr
                            key={ri}
                            className={
                              row.math_verified === false
                                ? 'bg-red-950/30'
                                : 'hover:bg-slate-800/40'
                            }
                          >
                            <td className="px-3 py-2 text-slate-500">{ri + 1}</td>
                            {doc.active_schema.columns.map((c) => (
                              <td key={c.name} className="px-2 py-1.5">
                                <input
                                  value={row.cells[c.name] ?? ''}
                                  onChange={(e) => updateCell(ri, c.name, e.target.value)}
                                  className="w-full bg-transparent border border-transparent focus:border-emerald-500/60 rounded px-1.5 py-1 text-slate-100 outline-none"
                                />
                              </td>
                            ))}
                            <td className="px-3 py-2">
                              {row.math_verified === true && (
                                <span className="inline-flex items-center gap-1 text-emerald-400">
                                  <CheckCircle2 className="h-3.5 w-3.5" /> OK
                                </span>
                              )}
                              {row.math_verified === false && (
                                <span className="inline-flex items-center gap-1 text-red-400">
                                  <AlertTriangle className="h-3.5 w-3.5" /> Mismatch
                                </span>
                              )}
                              {row.math_verified == null && (
                                <span className="text-slate-500">—</span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>

                  {/* Audit Flags */}
                  {doc.flags.length > 0 && (
                    <div className="space-y-1.5">
                      <h4 className="text-xs font-semibold text-amber-300">
                        Audit &amp; Verification Flags ({doc.flags.length})
                      </h4>
                      {doc.flags.map((f, i) => (
                        <div
                          key={i}
                          className="text-xs px-3 py-2 rounded-lg bg-amber-950/30 border border-amber-700/40 text-amber-200"
                        >
                          Row {f.row_index + 1} ({f.column}): {f.message}
                        </div>
                      ))}
                    </div>
                  )}

                  {/* User Critique / Feedback Box */}
                  <div className="pt-3 border-t border-slate-800 space-y-2">
                    <h4 className="text-xs font-semibold text-slate-200 flex items-center gap-1.5">
                      <MessageSquare className="h-3.5 w-3.5 text-emerald-400" />
                      Submit Extraction Critique (Sent to Admin Management)
                    </h4>
                    <div className="flex flex-wrap gap-2">
                      <select
                        value={critiqueRating}
                        onChange={(e) => setCritiqueRating(Number(e.target.value))}
                        className="rounded-lg bg-slate-950 border border-slate-700 px-2.5 py-1.5 text-xs"
                      >
                        {[5, 4, 3, 2, 1].map((n) => (
                          <option key={n} value={n}>
                            {n} / 5 Stars
                          </option>
                        ))}
                      </select>
                      <select
                        value={critiqueCategory}
                        onChange={(e) => setCritiqueCategory(e.target.value)}
                        className="rounded-lg bg-slate-950 border border-slate-700 px-2.5 py-1.5 text-xs"
                      >
                        <option>OCR Accuracy</option>
                        <option>Schema Mapping</option>
                        <option>Export Formatting</option>
                        <option>UIF / Audit Logic</option>
                      </select>
                      <input
                        type="text"
                        placeholder="Share feedback on accuracy or missing fields..."
                        value={critiqueComment}
                        onChange={(e) => setCritiqueComment(e.target.value)}
                        className="flex-1 min-w-[200px] rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-xs"
                      />
                      <button
                        onClick={handleSubmitCritique}
                        className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-medium"
                      >
                        Send Critique
                      </button>
                    </div>
                    {critiqueSaved && (
                      <p className="text-xs text-emerald-400">
                        Critique logged to Management System.
                      </p>
                    )}
                  </div>
                </div>
              )}
            </div>
          </div>
        )}

        {tab === 'reconcile' && (
          <div className="space-y-4">
            <div className="p-4 rounded-xl bg-slate-900/70 border border-slate-800 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
              <div>
                <h2 className="text-sm font-semibold text-white">
                  Cross-Document Audit &amp; UIF Reconciliation
                </h2>
                <p className="text-xs text-slate-400">
                  Compare extracted payout slips against a reference payroll/UIF schedule CSV or XLSX to catch missing slips, amount mismatches, and duplicates.
                </p>
              </div>
              <div className="flex gap-2">
                <button
                  onClick={runDemoReconcile}
                  className="px-3 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-xs font-medium text-white"
                >
                  Run UIF Audit Demo
                </button>
                <label className="px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-medium cursor-pointer">
                  Upload Reference Schedule
                  <input
                    type="file"
                    accept=".csv,.xlsx,.xls"
                    className="hidden"
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      if (f) handleUploadSchedule(f);
                    }}
                  />
                </label>
              </div>
            </div>

            {reconcileReport && (
              <div className="space-y-4">
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                  <div className="p-3 rounded-xl bg-slate-900 border border-slate-800">
                    <div className="text-xs text-slate-400">Expected Total</div>
                    <div className="text-lg font-semibold text-white">
                      R {reconcileReport.total_expected.toFixed(2)}
                    </div>
                  </div>
                  <div className="p-3 rounded-xl bg-slate-900 border border-slate-800">
                    <div className="text-xs text-slate-400">Extracted Total</div>
                    <div className="text-lg font-semibold text-white">
                      R {reconcileReport.total_extracted.toFixed(2)}
                    </div>
                  </div>
                  <div className="p-3 rounded-xl bg-slate-900 border border-slate-800">
                    <div className="text-xs text-slate-400">Matched Slips</div>
                    <div className="text-lg font-semibold text-emerald-400">
                      {reconcileReport.matched_count}
                    </div>
                  </div>
                  <div className="p-3 rounded-xl bg-slate-900 border border-slate-800">
                    <div className="text-xs text-slate-400">Exceptions Flagged</div>
                    <div className="text-lg font-semibold text-red-400">
                      {reconcileReport.exception_count}
                    </div>
                  </div>
                </div>

                <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/60">
                  <table className="w-full text-xs text-left">
                    <thead className="bg-slate-950 text-slate-300 border-b border-slate-800">
                      <tr>
                        <th className="px-3 py-2.5">Ref ID</th>
                        <th className="px-3 py-2.5">Employee / Entity</th>
                        <th className="px-3 py-2.5">Expected</th>
                        <th className="px-3 py-2.5">Extracted</th>
                        <th className="px-3 py-2.5">Variance</th>
                        <th className="px-3 py-2.5">Status</th>
                        <th className="px-3 py-2.5">Audit Notes</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/70">
                      {reconcileReport.entries.map((e, i) => (
                        <tr key={i}>
                          <td className="px-3 py-2 font-mono">{e.reference_id}</td>
                          <td className="px-3 py-2">{e.employee_or_entity}</td>
                          <td className="px-3 py-2">R {e.expected_amount.toFixed(2)}</td>
                          <td className="px-3 py-2">
                            {e.extracted_amount != null ? `R ${e.extracted_amount.toFixed(2)}` : '—'}
                          </td>
                          <td className="px-3 py-2">R {e.variance.toFixed(2)}</td>
                          <td className="px-3 py-2">
                            <span
                              className={`px-2 py-0.5 rounded-full text-[11px] font-medium ${
                                e.status === 'matched'
                                  ? 'bg-emerald-500/15 text-emerald-300'
                                  : 'bg-red-500/15 text-red-300'
                              }`}
                            >
                              {e.status.replace('_', ' ')}
                            </span>
                          </td>
                          <td className="px-3 py-2 text-slate-400">{e.notes}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </div>
        )}

        {tab === 'hr' && (
          <div className="p-5 rounded-xl bg-slate-900/70 border border-slate-800 space-y-4">
            <div className="flex items-center justify-between">
              <div>
                <h2 className="text-sm font-semibold text-white">
                  HR Paper Contract &amp; Signed Copy Digitizer
                </h2>
                <p className="text-xs text-slate-400">
                  Ingests photographed paper contracts, extracts ID numbers &amp; roles, and verifies physical signature + HR/witness stamps.
                </p>
              </div>
              <button
                onClick={() => runDemo('hr_contract')}
                className="px-3 py-1.5 rounded-lg bg-sky-600 hover:bg-sky-500 text-xs font-medium text-white"
              >
                Load Signed Contract Demo
              </button>
            </div>

            {hrRecord ? (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 pt-2">
                <div className="p-4 rounded-lg bg-slate-950 border border-slate-800 space-y-2 text-xs">
                  <div><span className="text-slate-400">Employee:</span> <b>{hrRecord.employee_name}</b></div>
                  <div><span className="text-slate-400">ID Number:</span> <code>{hrRecord.id_number}</code></div>
                  <div><span className="text-slate-400">Role / Type:</span> {hrRecord.role_or_contract_type}</div>
                  <div><span className="text-slate-400">Effective Date:</span> {hrRecord.effective_date}</div>
                </div>
                <div className="p-4 rounded-lg bg-slate-950 border border-slate-800 space-y-2 text-xs">
                  <div>
                    <span className="text-slate-400">Status:</span>{' '}
                    <span className="text-emerald-300 font-medium">{hrRecord.status}</span>
                  </div>
                  <div>
                    <span className="text-slate-400">Physical Signature:</span>{' '}
                    {hrRecord.signature_present ? 'Verified Present' : 'Missing'}
                  </div>
                  <div>
                    <span className="text-slate-400">HR / Witness Stamp:</span>{' '}
                    {hrRecord.witness_or_hr_stamp ? 'Present' : 'Not Detected'}
                  </div>
                </div>
              </div>
            ) : (
              <p className="text-xs text-slate-400">
                Upload an HR contract or click <b>Load Signed Contract Demo</b> above.
              </p>
            )}
          </div>
        )}

        {tab === 'export' && (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
            <div className="p-5 rounded-xl bg-slate-900/70 border border-slate-800 space-y-3">
              <h2 className="text-sm font-semibold text-white">
                Download in Any Format
              </h2>
              <p className="text-xs text-slate-400">
                Export your verified extraction or audit pack into the exact format your company or client requires.
              </p>
              <div className="grid grid-cols-2 gap-2 pt-2">
                {[
                  { fmt: 'xlsx', label: 'Styled Excel (.xlsx)' },
                  { fmt: 'docx', label: 'Word Report (.docx)' },
                  { fmt: 'html_report', label: 'Print / PDF Report' },
                  { fmt: 'sage_pastel_csv', label: 'Sage Pastel CSV' },
                  { fmt: 'xero_csv', label: 'Xero Bill CSV' },
                  { fmt: 'csv', label: 'Standard CSV' },
                  { fmt: 'json', label: 'Structured JSON' },
                ].map((b) => (
                  <button
                    key={b.fmt}
                    disabled={!doc || loading}
                    onClick={() => handleExport(b.fmt as ExportFormat)}
                    className="px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 border border-slate-700 text-xs font-medium text-left"
                  >
                    {b.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="p-5 rounded-xl bg-slate-900/70 border border-slate-800 space-y-3">
              <h2 className="text-sm font-semibold text-white flex items-center gap-2">
                <Send className="h-4 w-4 text-emerald-400" />
                Direct Webhook / API Push
              </h2>
              <p className="text-xs text-slate-400">
                Push verified JSON payloads straight into your ERP, Google Apps Script, or internal database endpoint.
              </p>
              <input
                type="url"
                placeholder="https://your-erp.example.com/webhooks/imagesense"
                value={webhookUrl}
                onChange={(e) => setWebhookUrl(e.target.value)}
                className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-xs"
              />
              <button
                disabled={!doc || !webhookUrl.trim() || loading}
                onClick={handleWebhookPush}
                className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-xs font-medium text-white"
              >
                Push Verified Payload
              </button>
              {webhookStatus && (
                <p className="text-xs text-emerald-300">{webhookStatus}</p>
              )}
            </div>
          </div>
        )}

        {tab === 'admin' && adminOverview && (
          <div className="space-y-6">
            {/* Top Telemetry Cards */}
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div className="p-4 rounded-xl bg-slate-900 border border-slate-800">
                <div className="text-xs text-slate-400">Total AI Calls</div>
                <div className="text-xl font-semibold text-white">
                  {adminOverview.total_requests}
                </div>
              </div>
              <div className="p-4 rounded-xl bg-slate-900 border border-slate-800">
                <div className="text-xs text-slate-400">Estimated API Cost</div>
                <div className="text-xl font-semibold text-emerald-400">
                  ${adminOverview.total_cost_usd.toFixed(4)}
                </div>
              </div>
              <div className="p-4 rounded-xl bg-slate-900 border border-slate-800">
                <div className="text-xs text-slate-400">DeepSeek API Key</div>
                <div className="text-sm font-semibold mt-1">
                  {adminOverview.deepseek_configured ? (
                    <span className="text-emerald-400">Configured (Env)</span>
                  ) : (
                    <span className="text-amber-300">Set DEEPSEEK_API_KEY</span>
                  )}
                </div>
              </div>
              <div className="p-4 rounded-xl bg-slate-900 border border-slate-800">
                <div className="text-xs text-slate-400">Gemini API Key</div>
                <div className="text-sm font-semibold mt-1">
                  {adminOverview.gemini_configured ? (
                    <span className="text-emerald-400">Configured (Env)</span>
                  ) : (
                    <span className="text-amber-300">Set GEMINI_API_KEY</span>
                  )}
                </div>
              </div>
            </div>

            {/* Tenant & Plan Manager */}
            <div className="p-4 rounded-xl bg-slate-900/70 border border-slate-800 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-sm font-semibold text-white">
                  Customer Workspaces &amp; Premium AI Access
                </h2>
                <div className="flex gap-2">
                  <input
                    type="text"
                    placeholder="New client/practice name"
                    value={newTenantName}
                    onChange={(e) => setNewTenantName(e.target.value)}
                    className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-xs"
                  />
                  <select
                    value={newTenantPlan}
                    onChange={(e) => setNewTenantPlan(e.target.value as 'free' | 'premium')}
                    className="rounded-lg bg-slate-950 border border-slate-700 px-2.5 py-1.5 text-xs"
                  >
                    <option value="premium">Premium</option>
                    <option value="free">Free</option>
                  </select>
                  <button
                    onClick={handleCreateTenant}
                    className="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-xs font-medium text-white"
                  >
                    Add Client
                  </button>
                </div>
              </div>

              <div className="overflow-x-auto rounded-lg border border-slate-800">
                <table className="w-full text-xs text-left">
                  <thead className="bg-slate-950 text-slate-300 border-b border-slate-800">
                    <tr>
                      <th className="px-3 py-2">Workspace</th>
                      <th className="px-3 py-2">Plan</th>
                      <th className="px-3 py-2">Preferred Model</th>
                      <th className="px-3 py-2">Budget (USD)</th>
                      <th className="px-3 py-2">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {adminOverview.tenants.map((t) => (
                      <tr key={t.id}>
                        <td className="px-3 py-2 font-medium">{t.name}</td>
                        <td className="px-3 py-2">
                          <span
                            className={`px-2 py-0.5 rounded-full text-[11px] ${
                              t.plan === 'premium'
                                ? 'bg-emerald-500/15 text-emerald-300'
                                : 'bg-slate-700 text-slate-300'
                            }`}
                          >
                            {t.plan.toUpperCase()}
                          </span>
                        </td>
                        <td className="px-3 py-2">
                          <select
                            value={t.preferred_model}
                            onChange={(e) =>
                              handleUpdateTenant({
                                ...t,
                                preferred_model: e.target.value as Tenant['preferred_model'],
                              })
                            }
                            className="rounded bg-slate-950 border border-slate-700 px-2 py-1 text-xs"
                          >
                            <option value="ocrs_local">ocrs_local (Free)</option>
                            <option value="deepseek">deepseek (Premium)</option>
                            <option value="gemini">gemini (Premium)</option>
                          </select>
                        </td>
                        <td className="px-3 py-2">${t.monthly_budget_usd.toFixed(2)}</td>
                        <td className="px-3 py-2">
                          <button
                            onClick={() =>
                              handleUpdateTenant({
                                ...t,
                                plan: t.plan === 'premium' ? 'free' : 'premium',
                              })
                            }
                            className="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs"
                          >
                            Switch to {t.plan === 'premium' ? 'Free' : 'Premium'}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            {/* Usage Ledger + Critiques */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
              <div className="p-4 rounded-xl bg-slate-900/70 border border-slate-800 space-y-3">
                <h3 className="text-sm font-semibold text-white">
                  API Usage &amp; Cost Ledger
                </h3>
                <div className="overflow-x-auto max-h-72 rounded-lg border border-slate-800">
                  <table className="w-full text-xs text-left">
                    <thead className="bg-slate-950 text-slate-300 border-b border-slate-800">
                      <tr>
                        <th className="px-2.5 py-2">Tenant</th>
                        <th className="px-2.5 py-2">Model</th>
                        <th className="px-2.5 py-2">Tokens</th>
                        <th className="px-2.5 py-2">Cost</th>
                        <th className="px-2.5 py-2">Status</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/70">
                      {adminOverview.recent_usage.length === 0 ? (
                        <tr>
                          <td colSpan={5} className="px-3 py-4 text-center text-slate-500">
                            No AI calls logged yet.
                          </td>
                        </tr>
                      ) : (
                        adminOverview.recent_usage.map((u) => (
                          <tr key={u.id}>
                            <td className="px-2.5 py-1.5">{u.tenant_id}</td>
                            <td className="px-2.5 py-1.5 font-mono">{u.model}</td>
                            <td className="px-2.5 py-1.5">{u.input_tokens + u.output_tokens}</td>
                            <td className="px-2.5 py-1.5">${u.estimated_cost_usd.toFixed(5)}</td>
                            <td className="px-2.5 py-1.5">{u.status}</td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>
              </div>

              <div className="p-4 rounded-xl bg-slate-900/70 border border-slate-800 space-y-3">
                <h3 className="text-sm font-semibold text-white">
                  User Critiques &amp; Accuracy Feedback ({adminOverview.critiques.length})
                </h3>
                <div className="space-y-2 max-h-72 overflow-y-auto">
                  {adminOverview.critiques.length === 0 ? (
                    <p className="text-xs text-slate-500">No critiques submitted yet.</p>
                  ) : (
                    adminOverview.critiques.map((c) => (
                      <div
                        key={c.id}
                        className="p-3 rounded-lg bg-slate-950 border border-slate-800 flex items-start justify-between gap-3 text-xs"
                      >
                        <div className="space-y-1">
                          <div className="flex items-center gap-2">
                            <span className="font-semibold text-amber-300">{c.rating}/5 ★</span>
                            <span className="text-slate-300 font-medium">{c.category}</span>
                            <code className="text-[11px] text-slate-500">{c.model_used}</code>
                          </div>
                          <p className="text-slate-300">{c.comment}</p>
                        </div>
                        <button
                          onClick={() => handleToggleCritiqueResolved(c.id, !c.resolved)}
                          className={`px-2 py-1 rounded text-[11px] shrink-0 ${
                            c.resolved
                              ? 'bg-emerald-500/15 text-emerald-300'
                              : 'bg-slate-800 text-slate-300'
                          }`}
                        >
                          {c.resolved ? 'Resolved' : 'Mark Resolved'}
                        </button>
                      </div>
                    ))
                  )}
                </div>
              </div>
            </div>
          </div>
        )}
      </main>

      {/* Business-First Footer */}
      <footer className="border-t border-slate-800/80 bg-slate-950/90">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 py-4 flex flex-col sm:flex-row items-center justify-between gap-2 text-xs text-slate-400">
          <div>
            © 2026 <span className="text-slate-200 font-medium">ImageSense™</span> • Document Intelligence, Audit Reconciliation &amp; Digital Operations • Local-First POPIA-Ready Architecture
          </div>
          <div className="flex items-center gap-4">
            <span>Engineered &amp; Developed by <span className="text-slate-200">Bonga Manzini</span></span>
            <a
              href="https://github.com/BongaManzini/ImageSense-OCR"
              target="_blank"
              rel="noreferrer"
              className="text-emerald-400 hover:text-emerald-300 underline underline-offset-2"
            >
              GitHub
            </a>
          </div>
        </div>
      </footer>
    </div>
  );
}
