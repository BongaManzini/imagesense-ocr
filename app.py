"""
ImageSense - Intelligent OCR to Excel & SMME Accounting Web Application
Extracts text and tabular data from scanned documents, receipts, invoices, and PDFs,
provides interactive side-by-side human-in-the-loop validation, automated arithmetic checking,
and direct exports for Excel (.xlsx), Sage Pastel, Xero, QuickBooks Online, CSV, Word, and JSON.
"""

import os
import re
import json
import time
import uuid
import shutil
from datetime import datetime
from typing import List, Dict, Any, Optional

from flask import (
    Flask, render_template, request, redirect, url_for,
    send_file, flash, jsonify, session, abort, make_response, g
)
from werkzeug.utils import secure_filename
from werkzeug.middleware.proxy_fix import ProxyFix
from PIL import Image, ImageOps

from imagesense.ocr import ocr_engine, llm_validator
from imagesense.accounting import audit_engine, schema_templates, bank_parsers
from imagesense.infra import security_utils, storage, jobs, plans, billing

app = Flask(__name__)

# Scope ProxyFix to trusted proxy hops (default 1 for Caddy) so X-Forwarded-For isn't spoofable
_proxy_hops = max(0, int(os.environ.get("TRUST_PROXY_HOPS", "1")))
if _proxy_hops > 0:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=_proxy_hops, x_proto=_proxy_hops, x_host=_proxy_hops)


def _sentry_before_send(event, hint):
    """Scrubs OCR text, filenames, cookies, and auth headers before sending to Sentry."""
    req = event.get("request")
    if isinstance(req, dict):
        req.pop("data", None)
        req.pop("cookies", None)
        headers = req.get("headers")
        if isinstance(headers, dict):
            for h in list(headers.keys()):
                if h.lower() in ("authorization", "x-api-key", "x-csrf-token", "cookie"):
                    headers[h] = "[REDACTED]"
    extra = event.get("extra")
    if isinstance(extra, dict):
        for k in ("raw_text", "table_data", "filename", "api_key"):
            extra.pop(k, None)
    return event


_sentry_dsn = os.environ.get("SENTRY_DSN", "").strip()
if _sentry_dsn:
    try:
        import sentry_sdk  # type: ignore
        sentry_sdk.init(dsn=_sentry_dsn, before_send=_sentry_before_send, send_default_pii=False)
    except ImportError:
        security_utils.logger.info("SENTRY_DSN set but sentry-sdk not installed; skipping.")

_env_secret = os.environ.get("FLASK_SECRET_KEY", "").strip()
if os.environ.get("FLASK_ENV") == "production":
    if not _env_secret or len(_env_secret) < 16:
        raise RuntimeError("FLASK_SECRET_KEY must be set to a strong (>=16 char) secret in production.")
    app.secret_key = _env_secret
elif _env_secret:
    app.secret_key = _env_secret
else:
    app.secret_key = os.urandom(32).hex()
    security_utils.logger.warning("FLASK_SECRET_KEY not set; using ephemeral secret (sessions reset on restart).")
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("FLASK_ENV") == "production"
app.config["CSRF_ENABLED"] = os.environ.get("CSRF_ENABLED", "true").lower() == "true"

_last_cleanup_ts: float = 0.0

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")
PROCESSED_FOLDER = os.path.join(BASE_DIR, "processed")
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "tiff", "bmp", "pdf", "gif"}

os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(PROCESSED_FOLDER, exist_ok=True)

app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["PROCESSED_FOLDER"] = PROCESSED_FOLDER
app.config["MAX_CONTENT_LENGTH"] = security_utils.MAX_UPLOAD_MB * 1024 * 1024

metadata_store = storage.create_metadata_store(BASE_DIR)
artifact_store = storage.LocalArtifactStore()
job_store = jobs.HybridJobStore(metadata_store)


def _current_tenant_id() -> str:
    """Returns the caller's isolated tenant/session ID."""
    auth_header = request.headers.get("Authorization", "")
    api_key = request.headers.get("X-API-Key", "")
    raw_token = ""
    if auth_header.startswith("Bearer "):
        raw_token = auth_header[7:].strip()
    elif api_key:
        raw_token = api_key.strip()

    if raw_token:
        return f"tok_{security_utils.hash_tenant_token(raw_token)}"

    if "tenant_id" not in session:
        session["tenant_id"] = f"sess_{uuid.uuid4().hex[:16]}"
    return session["tenant_id"]


def _get_csrf_token() -> str:
    if "csrf_token" not in session:
        session["csrf_token"] = uuid.uuid4().hex
    return session["csrf_token"]


def _register_artifact(filename: Optional[str], tenant_id: str) -> None:
    if filename:
        metadata_store.register_artifact(filename, tenant_id)


def _verify_artifact_access(filename: str, tenant_id: str) -> bool:
    return metadata_store.verify_artifact_owner(filename, tenant_id)


def _save_stripped_preview(src_path: str, dest_path: str) -> None:
    """Re-encodes an image without EXIF/metadata to protect privacy."""
    with Image.open(src_path) as img:
        clean = ImageOps.exif_transpose(img)
        if clean.mode not in ("RGB", "RGBA", "L"):
            clean = clean.convert("RGB")
        clean.save(dest_path, format="PNG")


@app.context_processor
def inject_security_context():
    tenant_id = _current_tenant_id()
    plan_id = metadata_store.get_tenant_plan(tenant_id)
    current_plan = plans.get_plan(plan_id)
    return {
        "csrf_token": _get_csrf_token(),
        "privacy_mode": security_utils.PRIVACY_MODE,
        "retention_hours": current_plan.retention_hours,
        "current_plan": current_plan,
        "all_plans": plans.PLANS,
    }


@app.before_request
def enforce_security_guards():
    g.req_start_ts = time.perf_counter()
    tenant_id = _current_tenant_id()

    # Optional strict API/session auth gate
    required_token = os.environ.get("IMAGESENSE_AUTH_TOKEN", "").strip()
    if required_token and request.endpoint not in ("static",):
        auth_header = request.headers.get("Authorization", "")
        supplied = auth_header[7:].strip() if auth_header.startswith("Bearer ") else request.headers.get("X-API-Key", "").strip()
        if not supplied or not security_utils.constant_time_compare(supplied, required_token):
            if request.path.startswith("/api/"):
                return jsonify({"success": False, "error": "Unauthorized"}), 401
            abort(401)

    # CSRF check for state-changing requests (exempt signature-verified billing webhooks)
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and not request.path.startswith("/api/billing/webhook"):
        if app.config.get("CSRF_ENABLED") and not app.config.get("TESTING"):
            expected = session.get("csrf_token", "")
            supplied = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token", "")
            if not expected or not supplied or not security_utils.constant_time_compare(expected, supplied):
                if request.path.startswith("/api/"):
                    return jsonify({"success": False, "error": "CSRF token missing or invalid"}), 403
                abort(403)

    # Sliding-window rate limiting keyed strictly by IP (prevents session-rotation bypass)
    actor = request.remote_addr or "local"
    if request.path == "/upload" and request.method == "POST":
        ok, retry = security_utils.rate_limiter.allow(
            "upload", actor, int(os.environ.get("RATE_LIMIT_UPLOAD", "20")), 60
        )
        if not ok:
            return make_response(jsonify({"success": False, "error": "Rate limit exceeded"}), 429, {"Retry-After": str(retry)})
    elif request.path == "/api/llm_refine" and request.method == "POST":
        ok, retry = security_utils.rate_limiter.allow(
            "llm_refine", actor, int(os.environ.get("RATE_LIMIT_LLM", "15")), 60
        )
        if not ok:
            return make_response(jsonify({"success": False, "error": "Rate limit exceeded"}), 429, {"Retry-After": str(retry)})
    elif request.path.startswith("/api/"):
        ok, retry = security_utils.rate_limiter.allow("api", actor, 60, 60)
        if not ok:
            return make_response(jsonify({"success": False, "error": "Rate limit exceeded"}), 429, {"Retry-After": str(retry)})


@app.after_request
def add_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data: blob:; "
        "style-src 'self' 'unsafe-inline' https://cdn.tailwindcss.com; "
        "script-src 'self' 'unsafe-inline' https://cdn.tailwindcss.com https://unpkg.com; "
        "font-src 'self' https://fonts.gstatic.com data:;"
    )
    if request.is_secure or os.environ.get("FORCE_HSTS", "").lower() == "true":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")

    start_ts = getattr(g, "req_start_ts", None)
    duration_ms = round((time.perf_counter() - start_ts) * 1000.0, 2) if start_ts else 0.0
    security_utils.logger.info(json.dumps({
        "event": "http_request",
        "method": request.method,
        "path": request.path,
        "status": response.status_code,
        "duration_ms": duration_ms,
        "remote_addr": request.remote_addr or "local",
    }))
    return response


def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def cleanup_old_files(max_age_seconds: Optional[int] = None, min_interval_seconds: int = 300):
    """
    Automated POPIA retention & storage maintenance:
    Purges temporary files in uploads/ and processed/ older than RETENTION_HOURS.
    Throttled by min_interval_seconds so frequent GET / requests do not rescan disk.
    """
    global _last_cleanup_ts
    now = time.time()
    if now - _last_cleanup_ts < min_interval_seconds:
        return
    _last_cleanup_ts = now
    ttl = max_age_seconds if max_age_seconds is not None else int(security_utils.RETENTION_HOURS * 3600)
    for folder in (UPLOAD_FOLDER, PROCESSED_FOLDER):
        if not os.path.exists(folder):
            continue
        for fname in os.listdir(folder):
            fpath = os.path.join(folder, fname)
            try:
                if os.path.isfile(fpath) or os.path.islink(fpath):
                    if now - os.path.getmtime(fpath) > ttl:
                        os.remove(fpath)
                        metadata_store.remove_artifact(fname)
                elif os.path.isdir(fpath):
                    if now - os.path.getmtime(fpath) > ttl:
                        shutil.rmtree(fpath, ignore_errors=True)
            except Exception as e:
                security_utils.logger.warning("Error cleaning expired artifact (%s)", type(e).__name__)


@app.route("/healthz", methods=["GET"])
def healthz():
    return jsonify({"status": "ok"}), 200


@app.route("/readyz", methods=["GET"])
def readyz():
    checks = {"db": False, "redis": "skipped", "disk": False}
    try:
        metadata_store.artifact_exists("__readyz_probe__")
        checks["db"] = True
    except Exception:
        checks["db"] = False

    redis_url = os.environ.get("REDIS_URL", "").strip()
    if redis_url:
        try:
            rclient = security_utils._get_redis_client()
            checks["redis"] = bool(rclient and rclient.ping())
        except Exception:
            checks["redis"] = False

    try:
        free_mb = shutil.disk_usage(app.config["PROCESSED_FOLDER"]).free / (1024 * 1024)
        checks["disk"] = free_mb >= 100.0
    except Exception:
        checks["disk"] = False

    is_ready = checks["db"] and checks["disk"] and (checks["redis"] in ("skipped", True))
    return jsonify({"status": "ready" if is_ready else "degraded", "checks": checks}), (200 if is_ready else 503)


def _render_tool_home(
    active_tool: str = "till_slip",
    default_schema: str = "auto",
    default_export: str = "excel",
    page_title: str = "ImageSense – Convert Slips, Invoices & Statements to Excel",
    page_subtitle: str = "Drop smartphone photos or PDFs. Offline-first OCR, math verification, and instant Excel/CSV exports."
):
    cleanup_old_files()
    engine_ready = bool(ocr_engine.TESSERACT_CMD)
    return render_template(
        "index.html",
        engine_ready=engine_ready,
        schemas=schema_templates.SCHEMAS,
        active_tool=active_tool,
        default_schema=default_schema,
        default_export=default_export,
        page_title=page_title,
        page_subtitle=page_subtitle,
    )


@app.route("/")
def index():
    return _render_tool_home()


@app.route("/till-slip-to-excel")
def tool_till_slip_to_excel():
    return _render_tool_home(
        active_tool="till_slip",
        default_schema="retail_invoice",
        default_export="excel",
        page_title="Till Slip to Excel – ImageSense OCR",
        page_subtitle="Snap or drop faded thermal till slips and get a math-verified Excel spreadsheet in seconds.",
    )


@app.route("/bank-statement-to-csv")
def tool_bank_statement_to_csv():
    return _render_tool_home(
        active_tool="bank_statement",
        default_schema="bank_statement",
        default_export="csv",
        page_title="Bank Statement PDF to CSV – ImageSense OCR",
        page_subtitle=f"Convert scanned bank statements into clean CSV files ({bank_parsers.get_bank_parser_status('generic_bank')}).",
    )


@app.route("/fnb-bank-statement-to-excel")
def tool_fnb_bank_statement_to_excel():
    return _render_tool_home(
        active_tool="bank_statement",
        default_schema="bank_statement",
        default_export="excel",
        page_title="FNB Bank Statement to Excel – ImageSense OCR",
        page_subtitle=f"Convert FNB PDF statements to Excel with running-balance checks ({bank_parsers.get_bank_parser_status('fnb')}).",
    )


@app.route("/invoice-to-xero")
def tool_invoice_to_xero():
    return _render_tool_home(
        active_tool="invoice_xero",
        default_schema="retail_invoice",
        default_export="xero",
        page_title="Invoice to Xero, Sage & QuickBooks – ImageSense OCR",
        page_subtitle="Extract supplier invoices directly into Xero Bill, Sage Pastel, and QuickBooks Online formats.",
    )


@app.route("/waybill-to-excel")
def tool_waybill_to_excel():
    return _render_tool_home(
        active_tool="waybill",
        default_schema="logistics_waybill",
        default_export="excel",
        page_title="Waybill & POD to Excel – ImageSense OCR",
        page_subtitle="Capture signed delivery notes and waybills into structured logistics spreadsheets.",
    )


@app.route("/pricing")
def pricing_page():
    return render_template("pricing.html")


@app.route("/privacy")
def privacy_page():
    return render_template("privacy.html")


@app.route("/terms")
def terms_page():
    return render_template("privacy.html")


@app.route("/preview/<filename>")
def preview_file(filename):
    """Safely serves uploaded or preprocessed preview images for the side-by-side UI."""
    tenant_id = _current_tenant_id()
    safe_name = secure_filename(filename)
    if not safe_name or not _verify_artifact_access(safe_name, tenant_id):
        abort(403 if metadata_store.artifact_exists(safe_name) else 404)

    fpath = security_utils.safe_resolve_in_dir(app.config["PROCESSED_FOLDER"], safe_name)
    if not fpath or not os.path.exists(fpath):
        fpath = security_utils.safe_resolve_in_dir(app.config["UPLOAD_FOLDER"], safe_name)

    if fpath and os.path.exists(fpath):
        mimetype = "image/png"
        if safe_name.lower().endswith((".jpg", ".jpeg")):
            mimetype = "image/jpeg"
        elif safe_name.lower().endswith(".webp"):
            mimetype = "image/webp"
        try:
            resp = send_file(fpath, mimetype=mimetype)
            resp.headers["X-Content-Type-Options"] = "nosniff"
            return resp
        except FileNotFoundError:
            return "File not found", 404

    return "File not found", 404


@app.route("/upload", methods=["POST"])
def upload_file():
    cleanup_old_files()

    uploaded_files = request.files.getlist("document")
    files = [f for f in uploaded_files if f and f.filename and allowed_file(f.filename)]

    if not files:
        flash("Please select at least one valid image (PNG, JPG, TIFF, WEBP, BMP) or PDF file.")
        return redirect(url_for("index"))

    # Processing options from form
    preset = request.form.get("preset", "auto")
    deskew = request.form.get("deskew") in ("on", "true", "1")
    perspective_correct = request.form.get("perspective") not in ("off", "false", "0")
    remove_shadows = request.form.get("shadows") not in ("off", "false", "0")
    schema_id = request.form.get("schema", "auto")

    psm_str = request.form.get("psm", "6")
    try:
        psm = int(psm_str)
    except ValueError:
        psm = 6

    tenant_id = _current_tenant_id()
    current_plan = plans.get_plan(metadata_store.get_tenant_plan(tenant_id))

    total_bytes = 0
    for f in files:
        pos = f.stream.tell()
        f.stream.seek(0, os.SEEK_END)
        total_bytes += f.stream.tell()
        f.stream.seek(pos)

    entitled, limit_msg = plans.check_upload_entitlements(current_plan, len(files), total_bytes)
    if not entitled:
        if "application/json" in request.headers.get("Accept", ""):
            return jsonify({"success": False, "upgrade_required": True, "error": limit_msg}), 402
        flash(limit_msg)
        return redirect(url_for("pricing_page")), 402

    batch_id = uuid.uuid4().hex
    saved_paths = []
    display_names = {}

    for f in files:
        orig_safe_name = secure_filename(f.filename)
        claimed_ext = orig_safe_name.rsplit(".", 1)[1].lower() if "." in orig_safe_name else ""
        magic_ok, detected_fmt, magic_msg = security_utils.validate_magic_bytes(f, claimed_ext=claimed_ext)
        if not magic_ok:
            flash(f"Rejected '{orig_safe_name}': {magic_msg}")
            return redirect(url_for("index"))

        opaque_name = security_utils.generate_opaque_filename(detected_fmt or claimed_ext)
        dest_path = os.path.join(app.config["UPLOAD_FOLDER"], opaque_name)
        f.save(dest_path)
        saved_paths.append(dest_path)
        display_names[dest_path] = orig_safe_name

    # -----------------------------------------------------------------------
    # Case 1: Single Document Upload (Side-by-Side Review Station)
    # -----------------------------------------------------------------------
    if len(saved_paths) == 1:
        target_path = saved_paths[0]
        orig_filename = secure_filename(files[0].filename)
        is_pdf = target_path.lower().endswith(".pdf")

        try:
            doc_pages = ocr_engine.process_document_all_pages(
                target_path,
                preset=preset,
                deskew=deskew,
                perspective_correct=perspective_correct,
                remove_shadows=remove_shadows,
                psm=psm,
                max_pages=current_plan.max_pdf_pages,
                schema_id=schema_id
            )
            if not doc_pages:
                flash("No text could be extracted from this document.")
                return redirect(url_for("index"))

            first_page = doc_pages[0]
            table_data = first_page["table_data"]
            raw_text = first_page["raw_text"]
            confidence = first_page["confidence"]
            detected_schema = first_page.get("schema_id", "retail_invoice")
            schema_name = first_page.get("schema_name", "Retail & Supplier Invoice")
            audit = first_page.get("audit", {})
            cell_confidences = first_page.get("cell_confidences", {})

            # Save preview images for side-by-side display
            prep_filename = f"prep_{batch_id}.png"
            overlay_filename = f"overlay_{batch_id}.png"
            orig_preview_name = f"orig_{batch_id}.png"

            if first_page.get("preprocessed_image"):
                first_page["preprocessed_image"].save(os.path.join(app.config["PROCESSED_FOLDER"], prep_filename))
            if first_page.get("overlay_image"):
                first_page["overlay_image"].save(os.path.join(app.config["PROCESSED_FOLDER"], overlay_filename))

            if not is_pdf:
                # Re-encode without EXIF/metadata for privacy
                _save_stripped_preview(target_path, os.path.join(app.config["PROCESSED_FOLDER"], orig_preview_name))
            else:
                # For PDF, use preprocessed as base view
                if first_page.get("preprocessed_image"):
                    first_page["preprocessed_image"].save(os.path.join(app.config["PROCESSED_FOLDER"], orig_preview_name))

            # Generate export files (Standard Excel, Accounting Formats, CSV, Word, JSON)
            excel_filename = f"extracted_{batch_id}.xlsx"
            ocr_engine.export_to_excel(table_data, os.path.join(app.config["PROCESSED_FOLDER"], excel_filename))

            sage_filename = f"extracted_sage_{batch_id}.csv"
            ocr_engine.export_to_sage_pastel(table_data, os.path.join(app.config["PROCESSED_FOLDER"], sage_filename))

            xero_filename = f"extracted_xero_{batch_id}.csv"
            ocr_engine.export_to_xero(table_data, os.path.join(app.config["PROCESSED_FOLDER"], xero_filename))

            qb_filename = f"extracted_qb_{batch_id}.csv"
            ocr_engine.export_to_quickbooks(table_data, os.path.join(app.config["PROCESSED_FOLDER"], qb_filename))

            csv_filename = f"extracted_{batch_id}.csv"
            ocr_engine.export_to_csv(table_data, os.path.join(app.config["PROCESSED_FOLDER"], csv_filename))

            docx_filename = f"extracted_{batch_id}.docx"
            try:
                ocr_engine.export_to_docx(table_data, raw_text, os.path.join(app.config["PROCESSED_FOLDER"], docx_filename))
            except Exception:
                docx_filename = None

            json_filename = f"extracted_{batch_id}.json"
            ocr_engine.export_to_json(table_data, raw_text, confidence, os.path.join(app.config["PROCESSED_FOLDER"], json_filename))

            for art in (
                orig_preview_name, prep_filename, overlay_filename,
                excel_filename, sage_filename, xero_filename, qb_filename,
                csv_filename, docx_filename, json_filename
            ):
                _register_artifact(art, tenant_id)

            metadata_store.save_batch_meta(batch_id, tenant_id, {
                "batch_id": batch_id,
                "owner_tenant": tenant_id,
                "single": True
            })

            return render_template(
                "result.html",
                is_batch=False,
                batch_id=batch_id,
                filename=orig_filename,
                excel_filename=excel_filename,
                sage_filename=sage_filename,
                xero_filename=xero_filename,
                qb_filename=qb_filename,
                csv_filename=csv_filename,
                docx_filename=docx_filename,
                json_filename=json_filename,
                orig_preview=orig_preview_name,
                prep_preview=prep_filename,
                overlay_preview=overlay_filename,
                raw_text=raw_text,
                table_data=table_data,
                row_count=len(table_data),
                col_count=len(table_data[0]) if table_data else 0,
                confidence=confidence,
                page_count=len(doc_pages),
                is_pdf=is_pdf,
                schema_id=detected_schema,
                schema_name=schema_name,
                audit=audit,
                cell_confidences=cell_confidences,
                schemas=schema_templates.SCHEMAS
            )

        except Exception as e:
            flash(f"Error processing file '{orig_filename}': {str(e)}")
            return redirect(url_for("index"))

    # -----------------------------------------------------------------------
    # Case 2: Batch Processing (Sync or Async via JobStore)
    # -----------------------------------------------------------------------
    def _run_batch_job() -> Dict[str, Any]:
        batch_result = ocr_engine.batch_process_files(
            saved_paths,
            preset=preset,
            deskew=deskew,
            perspective_correct=perspective_correct,
            remove_shadows=remove_shadows,
            psm=psm,
            max_workers=4,
            schema_id=schema_id
        )

        combined_excel_name = f"batch_combined_{batch_id}.xlsx"
        ocr_engine.export_batch_to_excel(batch_result, os.path.join(app.config["PROCESSED_FOLDER"], combined_excel_name))
        _register_artifact(combined_excel_name, tenant_id)

        batch_zip_name = f"batch_archive_{batch_id}.zip"
        ocr_engine.export_batch_to_zip(batch_result, os.path.join(app.config["PROCESSED_FOLDER"], batch_zip_name))
        _register_artifact(batch_zip_name, tenant_id)

        file_items = []
        items_list = batch_result.get("items") or list(batch_result.get("results", {}).items())
        for idx, (path, pages) in enumerate(items_list):
            base_orig = display_names.get(path, os.path.basename(path))
            p1 = pages[0] if pages else {}
            t_data = p1.get("table_data", [])
            raw_t = p1.get("raw_text", "")
            conf = p1.get("confidence", 0.0)
            s_id = p1.get("schema_id", "retail_invoice")
            s_name = p1.get("schema_name", "Retail & Supplier Invoice")
            aud = p1.get("audit", {})
            cell_confs = p1.get("cell_confidences", {})

            item_orig_preview = f"orig_{batch_id}_{idx}.png"
            item_prep_preview = f"prep_{batch_id}_{idx}.png"
            item_overlay_preview = f"overlay_{batch_id}_{idx}.png"

            if p1.get("preprocessed_image"):
                p1["preprocessed_image"].save(os.path.join(app.config["PROCESSED_FOLDER"], item_prep_preview))
            if p1.get("overlay_image"):
                p1["overlay_image"].save(os.path.join(app.config["PROCESSED_FOLDER"], item_overlay_preview))

            is_item_pdf = path.lower().endswith(".pdf")
            if not is_item_pdf and os.path.exists(path):
                _save_stripped_preview(path, os.path.join(app.config["PROCESSED_FOLDER"], item_orig_preview))
            elif p1.get("preprocessed_image"):
                p1["preprocessed_image"].save(os.path.join(app.config["PROCESSED_FOLDER"], item_orig_preview))

            item_excel = f"extracted_{batch_id}_{idx}.xlsx"
            ocr_engine.export_to_excel(t_data, os.path.join(app.config["PROCESSED_FOLDER"], item_excel))

            item_sage = f"extracted_sage_{batch_id}_{idx}.csv"
            ocr_engine.export_to_sage_pastel(t_data, os.path.join(app.config["PROCESSED_FOLDER"], item_sage))

            item_xero = f"extracted_xero_{batch_id}_{idx}.csv"
            ocr_engine.export_to_xero(t_data, os.path.join(app.config["PROCESSED_FOLDER"], item_xero))

            item_qb = f"extracted_qb_{batch_id}_{idx}.csv"
            ocr_engine.export_to_quickbooks(t_data, os.path.join(app.config["PROCESSED_FOLDER"], item_qb))

            item_csv = f"extracted_{batch_id}_{idx}.csv"
            ocr_engine.export_to_csv(t_data, os.path.join(app.config["PROCESSED_FOLDER"], item_csv))

            item_docx = f"extracted_{batch_id}_{idx}.docx"
            try:
                ocr_engine.export_to_docx(t_data, raw_t, os.path.join(app.config["PROCESSED_FOLDER"], item_docx))
            except Exception:
                item_docx = None

            item_json = f"extracted_{batch_id}_{idx}.json"
            ocr_engine.export_to_json(t_data, raw_t, conf, os.path.join(app.config["PROCESSED_FOLDER"], item_json))

            for art in (
                item_orig_preview, item_prep_preview, item_overlay_preview,
                item_excel, item_sage, item_xero, item_qb,
                item_csv, item_docx, item_json
            ):
                _register_artifact(art, tenant_id)

            file_items.append({
                "index": idx,
                "filename": base_orig,
                "confidence": conf,
                "row_count": p1.get("row_count", 0),
                "col_count": p1.get("col_count", 0),
                "pages": len(pages),
                "table_data": t_data,
                "raw_text": raw_t,
                "schema_id": s_id,
                "schema_name": s_name,
                "audit": aud,
                "cell_confidences": cell_confs,
                "orig_preview": item_orig_preview,
                "prep_preview": item_prep_preview,
                "overlay_preview": item_overlay_preview,
                "excel_filename": item_excel,
                "sage_filename": item_sage,
                "xero_filename": item_xero,
                "qb_filename": item_qb,
                "csv_filename": item_csv,
                "docx_filename": item_docx,
                "json_filename": item_json
            })

        batch_meta = {
            "batch_id": batch_id,
            "owner_tenant": tenant_id,
            "total_files": batch_result["total_files"],
            "processed_files": batch_result["processed_files"],
            "total_pages": batch_result["total_pages"],
            "average_confidence": batch_result["average_confidence"],
            "elapsed_seconds": batch_result["elapsed_seconds"],
            "combined_excel": combined_excel_name,
            "batch_zip": batch_zip_name,
            "file_items": file_items,
            "errors": batch_result.get("errors", [])
        }
        metadata_store.save_batch_meta(batch_id, tenant_id, batch_meta)
        return {"batch_id": batch_id, "result_url": url_for("view_batch_summary", batch_id=batch_id), "batch_meta": batch_meta}

    try:
        if job_store.async_enabled:
            job_info = job_store.submit_batch(tenant_id, _run_batch_job)
            return jsonify({
                "success": True,
                "job_id": job_info["job_id"],
                "status": job_info["status"],
                "status_url": url_for("api_job_status", job_id=job_info["job_id"])
            }), 202

        job_res = job_store.submit_batch(tenant_id, _run_batch_job)
        batch_meta = job_res["batch_meta"]

        return render_template(
            "result.html",
            is_batch=True,
            batch_id=batch_id,
            total_files=batch_meta["total_files"],
            processed_files=batch_meta["processed_files"],
            total_pages=batch_meta["total_pages"],
            average_confidence=batch_meta["average_confidence"],
            elapsed_seconds=batch_meta["elapsed_seconds"],
            combined_excel=batch_meta["combined_excel"],
            batch_zip=batch_meta["batch_zip"],
            file_items=batch_meta["file_items"],
            errors=batch_meta.get("errors", []),
            schemas=schema_templates.SCHEMAS
        )

    except Exception as e:
        import traceback
        traceback.print_exc()
        flash(f"Batch processing failed: {str(e)}")
        return redirect(url_for("index"))


@app.route("/batch/<batch_id>")
def view_batch_summary(batch_id):
    """Restores and views the full batch overview from durable MetadataStore."""
    tenant_id = _current_tenant_id()
    safe_batch = secure_filename(batch_id)
    batch_meta = metadata_store.get_batch_meta(safe_batch)
    if not batch_meta:
        flash("Batch record not found or expired.")
        return redirect(url_for("index"))

    owner = batch_meta.get("owner_tenant")
    if owner and not security_utils.constant_time_compare(owner, tenant_id):
        abort(403)

    return render_template(
        "result.html",
        is_batch=True,
        batch_id=batch_meta["batch_id"],
        total_files=batch_meta["total_files"],
        processed_files=batch_meta["processed_files"],
        total_pages=batch_meta["total_pages"],
        average_confidence=batch_meta["average_confidence"],
        elapsed_seconds=batch_meta["elapsed_seconds"],
        combined_excel=batch_meta["combined_excel"],
        batch_zip=batch_meta["batch_zip"],
        file_items=batch_meta["file_items"],
        errors=batch_meta.get("errors", []),
        schemas=schema_templates.SCHEMAS
    )


@app.route("/batch/<batch_id>/review/<int:item_index>")
def review_batch_item(batch_id, item_index):
    """Opens a specific document from a batch inside the dual-pane Review & Audit Station."""
    tenant_id = _current_tenant_id()
    safe_batch = secure_filename(batch_id)
    batch_meta = metadata_store.get_batch_meta(safe_batch)
    if not batch_meta:
        flash("Batch record not found or expired.")
        return redirect(url_for("index"))

    owner = batch_meta.get("owner_tenant")
    if owner and not security_utils.constant_time_compare(owner, tenant_id):
        abort(403)

    items = batch_meta.get("file_items", [])
    if item_index < 0 or item_index >= len(items):
        flash("Document item not found in batch.")
        return redirect(url_for("view_batch_summary", batch_id=batch_id))

    item = items[item_index]
    t_data = item.get("table_data", [])

    return render_template(
        "result.html",
        is_batch=False,
        batch_id=f"{safe_batch}_{item_index}",
        batch_parent_id=safe_batch,
        batch_item_index=item_index,
        filename=item["filename"],
        excel_filename=item["excel_filename"],
        sage_filename=item["sage_filename"],
        xero_filename=item["xero_filename"],
        qb_filename=item["qb_filename"],
        csv_filename=item["csv_filename"],
        docx_filename=item.get("docx_filename"),
        json_filename=item["json_filename"],
        orig_preview=item.get("orig_preview"),
        prep_preview=item.get("prep_preview"),
        overlay_preview=item.get("overlay_preview"),
        raw_text=item.get("raw_text", ""),
        table_data=t_data,
        row_count=len(t_data),
        col_count=len(t_data[0]) if t_data else 0,
        confidence=item.get("confidence", 0.0),
        page_count=item.get("pages", 1),
        is_pdf=False,
        schema_id=item.get("schema_id", "retail_invoice"),
        schema_name=item.get("schema_name", "Retail & Supplier Invoice"),
        audit=item.get("audit", {}),
        cell_confidences=item.get("cell_confidences", {}),
        schemas=schema_templates.SCHEMAS
    )


@app.route("/api/llm_refine", methods=["POST"])
def api_llm_refine():
    """Applies Hybrid Vision/LLM validation and table refinement using Google Gemini or local heuristics."""
    try:
        data = request.get_json(force=True)
        table_data = data.get("table_data", [])
        schema_id = data.get("schema_id", "retail_invoice")
        raw_text = data.get("raw_text", "")
        api_key = data.get("api_key")

        tenant_id = _current_tenant_id()
        current_plan = plans.get_plan(metadata_store.get_tenant_plan(tenant_id))
        if data.get("use_cloud_vlm") and not current_plan.allow_cloud_vlm:
            return jsonify({
                "success": False,
                "upgrade_required": True,
                "error": "Cloud VLM refinement requires the Pro plan."
            }), 402

        res = llm_validator.refine_table_with_llm(
            table_data=table_data,
            schema_id=schema_id,
            raw_text=raw_text,
            api_key=api_key,
            tenant_id=tenant_id
        )
        if res.get("success") and res.get("table_data"):
            src = "llm_refined" if "Cloud" in res.get("model_used", "") else "auto_repaired"
            res["provenance"] = audit_engine.merge_cell_provenance(
                data.get("provenance"), res["table_data"], source=src, actor=_current_tenant_id()
            )
        return jsonify(res)
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 400


# ---------------------------------------------------------------------------
# Human-in-the-Loop Interactive Review API Endpoints
# ---------------------------------------------------------------------------

@app.route("/api/audit", methods=["POST"])
def api_audit():
    """Runs instant mathematical and business audit on table data."""
    try:
        data = request.get_json(force=True)
        table_data = data.get("table_data", [])
        schema_id = data.get("schema_id", "retail_invoice")
        audit_res = audit_engine.audit_document_table(table_data, schema_id=schema_id)
        return jsonify({"success": True, "audit": audit_res})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 400


@app.route("/api/auto_repair", methods=["POST"])
def api_auto_repair():
    """Applies automated OCR character confusion fixes and date standardization."""
    try:
        data = request.get_json(force=True)
        table_data = data.get("table_data", [])
        schema_id = data.get("schema_id", "retail_invoice")

        initial_audit = audit_engine.audit_document_table(table_data, schema_id=schema_id)
        repaired_table, changelog = audit_engine.auto_repair_table(table_data, initial_audit)
        new_audit = audit_engine.audit_document_table(repaired_table, schema_id=schema_id)
        provenance = audit_engine.merge_cell_provenance(
            data.get("provenance"), repaired_table, source="auto_repaired", actor=_current_tenant_id()
        )

        return jsonify({
            "success": True,
            "repaired_table": repaired_table,
            "changelog": changelog,
            "audit": new_audit,
            "provenance": provenance
        })
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 400


@app.route("/api/export_presets", methods=["GET", "POST"])
def api_export_presets():
    tenant_id = _current_tenant_id()
    if request.method == "GET":
        return jsonify({
            "success": True,
            "presets": metadata_store.list_export_presets(tenant_id),
            "default": metadata_store.get_export_preset(tenant_id, "default") or schema_templates.ExportMappingConfig().to_dict(),
        })
    data = request.get_json(force=True) or {}
    preset_name = secure_filename(str(data.get("preset_name") or "default")) or "default"
    cfg = schema_templates.ExportMappingConfig.from_dict(data.get("config") or data)
    metadata_store.save_export_preset(tenant_id, preset_name, cfg.to_dict())
    return jsonify({"success": True, "preset_name": preset_name, "config": cfg.to_dict()})


@app.route("/api/save_and_export", methods=["POST"])
def api_save_and_export():
    """
    Saves edited table data from the browser grid and re-generates
    all export packages (Excel, Sage Pastel, Xero, QuickBooks, CSV, JSON).
    """
    try:
        data = request.get_json(force=True)
        table_data = data.get("table_data", [])
        tenant_id = _current_tenant_id()
        supplied_batch_id = data.get("batch_id")
        if supplied_batch_id:
            batch_id = secure_filename(str(supplied_batch_id))
            existing_meta = metadata_store.get_batch_meta(batch_id)
            if existing_meta and existing_meta.get("owner_tenant"):
                if not security_utils.constant_time_compare(existing_meta["owner_tenant"], tenant_id):
                    return jsonify({"success": False, "error": "Forbidden"}), 403
        else:
            batch_id = uuid.uuid4().hex

        schema_id = data.get("schema_id", "retail_invoice")
        filename = data.get("filename", "document")

        provenance = audit_engine.merge_cell_provenance(
            data.get("provenance"), table_data, source="manual_edit", actor=tenant_id
        )

        excel_filename = f"extracted_{batch_id}.xlsx"
        sage_filename = f"extracted_sage_{batch_id}.csv"
        xero_filename = f"extracted_xero_{batch_id}.csv"
        qb_filename = f"extracted_qb_{batch_id}.csv"
        csv_filename = f"extracted_{batch_id}.csv"
        json_filename = f"extracted_{batch_id}.json"

        try:
            for art in (excel_filename, sage_filename, xero_filename, qb_filename, csv_filename, json_filename):
                _register_artifact(art, tenant_id)
        except PermissionError:
            return jsonify({"success": False, "error": "Forbidden"}), 403

        current_plan = plans.get_plan(metadata_store.get_tenant_plan(tenant_id))
        raw_cfg = data.get("export_config") or metadata_store.get_export_preset(tenant_id, "default")
        mapping_cfg = schema_templates.ExportMappingConfig.from_dict(raw_cfg)

        ocr_engine.export_to_excel(
            table_data,
            os.path.join(app.config["PROCESSED_FOLDER"], excel_filename),
            provenance=provenance if current_plan.allow_audit_trail else None
        )
        ocr_engine.export_to_sage_pastel(
            table_data, os.path.join(app.config["PROCESSED_FOLDER"], sage_filename), mapping_config=mapping_cfg
        )
        ocr_engine.export_to_xero(
            table_data, os.path.join(app.config["PROCESSED_FOLDER"], xero_filename), mapping_config=mapping_cfg
        )
        ocr_engine.export_to_quickbooks(
            table_data, os.path.join(app.config["PROCESSED_FOLDER"], qb_filename), mapping_config=mapping_cfg
        )
        ocr_engine.export_to_csv(table_data, os.path.join(app.config["PROCESSED_FOLDER"], csv_filename))
        ocr_engine.export_to_json(
            table_data, "", 100.0,
            os.path.join(app.config["PROCESSED_FOLDER"], json_filename),
            provenance=provenance
        )

        new_audit = audit_engine.audit_document_table(table_data, schema_id=schema_id)

        return jsonify({
            "success": True,
            "audit": new_audit,
            "provenance": provenance,
            "files": {
                "excel": excel_filename,
                "sage": sage_filename,
                "xero": xero_filename,
                "qb": qb_filename,
                "csv": csv_filename,
                "json": json_filename
            }
        })
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 400


@app.route("/api/jobs/<job_id>", methods=["GET"])
def api_job_status(job_id):
    """Returns async OCR job status & result URL with tenant ownership enforcement."""
    tenant_id = _current_tenant_id()
    safe_job_id = secure_filename(job_id)
    job = job_store.get_status(safe_job_id)
    if not job:
        return jsonify({"success": False, "error": "Job not found"}), 404
    owner = job.get("owner_tenant")
    if owner and not security_utils.constant_time_compare(owner, tenant_id):
        return jsonify({"success": False, "error": "Forbidden"}), 403
    return jsonify({"success": True, **{k: v for k, v in job.items() if k != "owner_tenant"}})


@app.route("/api/billing/checkout", methods=["POST"])
def api_billing_checkout():
    tenant_id = _current_tenant_id()
    data = request.get_json(silent=True) or {}
    plan_id = data.get("plan_id", "pro")
    if plan_id not in plans.PLANS or plans.get_plan(plan_id).price_zar_cents <= 0:
        return jsonify({"success": False, "error": "Invalid paid plan"}), 400
    customer_email = str(data.get("email") or "billing@imagesense.local").strip()[:120]
    provider = billing.get_billing_provider()
    checkout = provider.create_checkout_session(
        tenant_id=tenant_id,
        plan_id=plan_id,
        success_url=url_for("pricing_page", _external=True),
        cancel_url=url_for("pricing_page", _external=True),
        customer_email=customer_email,
    )
    return jsonify({"success": True, **checkout})


def _handle_billing_webhook(provider: billing.BillingProvider):
    raw_body = request.get_data()
    if not provider.verify_webhook_signature(raw_body, dict(request.headers)):
        return jsonify({"success": False, "error": "Invalid webhook signature"}), 403
    event = provider.parse_webhook_event(raw_body)
    if not event or not event.get("event_id") or not event.get("tenant_id"):
        return jsonify({"success": False, "error": "Malformed webhook payload"}), 400

    is_new = metadata_store.record_billing_event_if_new(
        event["event_id"], event["tenant_id"], event["plan_id"]
    )
    if is_new:
        metadata_store.set_tenant_plan(event["tenant_id"], event["plan_id"])
        if event.get("credits", 0) > 0:
            metadata_store.add_tenant_credits(event["tenant_id"], int(event["credits"]))
    return jsonify({"success": True, "processed": is_new}), 200


@app.route("/api/billing/webhook", methods=["POST"])
def api_billing_webhook():
    return _handle_billing_webhook(billing.get_billing_provider())


@app.route("/api/billing/webhook/paystack", methods=["POST"])
def api_billing_webhook_paystack():
    return _handle_billing_webhook(billing.get_billing_provider("paystack"))


@app.route("/api/billing/webhook/payfast", methods=["POST"])
def api_billing_webhook_payfast():
    return _handle_billing_webhook(billing.get_billing_provider("payfast"))


@app.route("/download/<filename>")
def download_file(filename):
    tenant_id = _current_tenant_id()
    safe_filename = secure_filename(filename)
    if not safe_filename or not _verify_artifact_access(safe_filename, tenant_id):
        abort(403 if metadata_store.artifact_exists(safe_filename) else 404)

    current_plan = plans.get_plan(metadata_store.get_tenant_plan(tenant_id))
    if safe_filename.startswith(("extracted_sage_", "extracted_xero_", "extracted_qb_")) and not current_plan.allow_accounting_exports:
        return jsonify({
            "success": False,
            "upgrade_required": True,
            "error": "Sage Pastel, Xero, and QuickBooks exports require the Pro plan."
        }), 402

    file_path = security_utils.safe_resolve_in_dir(app.config["PROCESSED_FOLDER"], safe_filename)
    if file_path and os.path.exists(file_path):
        try:
            resp = send_file(file_path, as_attachment=True, download_name=safe_filename)
            resp.headers["Content-Disposition"] = f'attachment; filename="{safe_filename}"'
            resp.headers["X-Content-Type-Options"] = "nosniff"
            return resp
        except FileNotFoundError:
            return "File not found", 404
    flash("The requested file was not found or has expired.")
    return redirect(url_for("index"))


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
