mod ai_providers;
mod management;

use ai_providers::{enhance_with_provider, AiProvider};
use axum::{
    extract::{Multipart, Path as AxumPath, Query, State},
    http::{header, StatusCode},
    response::{Html, IntoResponse, Response},
    routing::{get, post},
    Json, Router,
};
use imagesense_core::{
    export::export_document,
    hr::extract_hr_record,
    ingest::{demo_sample_bytes, ingest_document},
    models::{DocumentSchema, ExportFormat, ExtractedDocument, ReconcileReport},
    reconcile::{parse_schedule_bytes, reconcile},
    schema::{builtin_schemas, schema_from_template_bytes},
};
use management::{ManagementStore, Tenant};
use serde::{Deserialize, Serialize};
use std::{net::SocketAddr, path::PathBuf, sync::Arc};
use tokio::sync::RwLock;
use tower_http::{cors::CorsLayer, services::ServeDir};

#[derive(Clone)]
struct AppState {
    custom_schemas: Arc<RwLock<Vec<DocumentSchema>>>,
    http_client: reqwest::Client,
    mgmt: Arc<ManagementStore>,
}

#[derive(Deserialize)]
struct DemoQuery {
    scenario: Option<String>,
    schema_id: Option<String>,
}

#[derive(Deserialize)]
struct ExportPayload {
    document: ExtractedDocument,
    format: ExportFormat,
    reconcile: Option<ReconcileReport>,
}

#[derive(Deserialize)]
struct WebhookPayload {
    url: String,
    document: ExtractedDocument,
    reconcile: Option<ReconcileReport>,
}

#[derive(Deserialize)]
struct AiEnhanceRequest {
    tenant_id: Option<String>,
    provider: AiProvider,
    model: Option<String>,
    document: ExtractedDocument,
}

#[derive(Deserialize)]
struct CritiqueInput {
    tenant_id: Option<String>,
    rating: i32,
    category: String,
    model_used: String,
    comment: String,
}

#[derive(Deserialize)]
struct ResolveInput {
    resolved: bool,
}

#[derive(Serialize)]
struct ApiError {
    error: String,
}

fn err_resp(status: StatusCode, msg: impl Into<String>) -> Response {
    (status, Json(ApiError { error: msg.into() })).into_response()
}

async fn health() -> impl IntoResponse {
    Json(serde_json::json!({
        "status": "ok",
        "service": "imagesense-rust-server",
        "version": "0.2.0"
    }))
}

async fn list_schemas(State(state): State<AppState>) -> impl IntoResponse {
    let mut all = builtin_schemas();
    let custom = state.custom_schemas.read().await;
    all.extend(custom.iter().cloned());
    Json(all)
}

async fn create_schema_from_template(
    State(state): State<AppState>,
    mut multipart: Multipart,
) -> Response {
    let mut filename = String::from("template.csv");
    let mut file_bytes: Option<Vec<u8>> = None;
    let mut custom_name: Option<String> = None;

    while let Ok(Some(field)) = multipart.next_field().await {
        let name = field.name().unwrap_or("").to_string();
        if name == "file" {
            if let Some(fname) = field.file_name() {
                filename = fname.to_string();
            }
            if let Ok(bytes) = field.bytes().await {
                file_bytes = Some(bytes.to_vec());
            }
        } else if name == "name" {
            if let Ok(txt) = field.text().await {
                custom_name = Some(txt);
            }
        }
    }

    let Some(bytes) = file_bytes else {
        return err_resp(StatusCode::BAD_REQUEST, "Missing template file (.csv or .xlsx)");
    };

    match schema_from_template_bytes(&filename, &bytes, custom_name.as_deref()) {
        Ok(schema) => {
            state.custom_schemas.write().await.push(schema.clone());
            (StatusCode::CREATED, Json(schema)).into_response()
        }
        Err(e) => err_resp(StatusCode::BAD_REQUEST, e),
    }
}

async fn create_schema_json(
    State(state): State<AppState>,
    Json(mut schema): Json<DocumentSchema>,
) -> impl IntoResponse {
    schema.is_custom = true;
    if schema.id.trim().is_empty() {
        schema.id = format!("custom_{}", schema.name.to_lowercase().replace(' ', "_"));
    }
    state.custom_schemas.write().await.push(schema.clone());
    (StatusCode::CREATED, Json(schema))
}

async fn find_schema(state: &AppState, schema_id: Option<&str>) -> Option<DocumentSchema> {
    let id = schema_id?.trim();
    if id.is_empty() || id == "auto" {
        return None;
    }
    if let Some(s) = builtin_schemas().into_iter().find(|s| s.id == id) {
        return Some(s);
    }
    state
        .custom_schemas
        .read()
        .await
        .iter()
        .find(|s| s.id == id)
        .cloned()
}

async fn ingest_handler(
    State(state): State<AppState>,
    mut multipart: Multipart,
) -> Response {
    let mut filename = String::from("document.txt");
    let mut file_bytes: Option<Vec<u8>> = None;
    let mut schema_id: Option<String> = None;

    while let Ok(Some(field)) = multipart.next_field().await {
        let name = field.name().unwrap_or("").to_string();
        if name == "file" {
            if let Some(fname) = field.file_name() {
                filename = fname.to_string();
            }
            if let Ok(bytes) = field.bytes().await {
                file_bytes = Some(bytes.to_vec());
            }
        } else if name == "schema_id" {
            if let Ok(txt) = field.text().await {
                schema_id = Some(txt);
            }
        }
    }

    let Some(bytes) = file_bytes else {
        return err_resp(StatusCode::BAD_REQUEST, "Missing file upload");
    };

    let override_schema = find_schema(&state, schema_id.as_deref()).await;
    let doc = ingest_document(&filename, &bytes, override_schema);
    let hr_record = if doc.active_schema.id == "hr_signed_contract" {
        Some(extract_hr_record(&doc.filename, &doc.raw_text))
    } else {
        None
    };

    Json(serde_json::json!({
        "document": doc,
        "hr_record": hr_record
    }))
    .into_response()
}

async fn demo_handler(
    State(state): State<AppState>,
    Query(q): Query<DemoQuery>,
) -> impl IntoResponse {
    let scenario = q.scenario.as_deref().unwrap_or("supplier_invoice");
    let (fname, bytes) = demo_sample_bytes(scenario);
    let override_schema = find_schema(&state, q.schema_id.as_deref()).await;
    let doc = ingest_document(fname, bytes, override_schema);
    let hr_record = if doc.active_schema.id == "hr_signed_contract" || scenario == "hr_contract" {
        Some(extract_hr_record(&doc.filename, &doc.raw_text))
    } else {
        None
    };
    Json(serde_json::json!({
        "document": doc,
        "hr_record": hr_record
    }))
}

async fn reconcile_handler(mut multipart: Multipart) -> Response {
    let mut sched_name = String::from("schedule.csv");
    let mut sched_bytes: Option<Vec<u8>> = None;
    let mut docs_json: Option<String> = None;

    while let Ok(Some(field)) = multipart.next_field().await {
        let name = field.name().unwrap_or("").to_string();
        if name == "schedule" {
            if let Some(fname) = field.file_name() {
                sched_name = fname.to_string();
            }
            if let Ok(bytes) = field.bytes().await {
                sched_bytes = Some(bytes.to_vec());
            }
        } else if name == "documents" {
            if let Ok(txt) = field.text().await {
                docs_json = Some(txt);
            }
        }
    }

    let Some(s_bytes) = sched_bytes else {
        return err_resp(StatusCode::BAD_REQUEST, "Missing reference schedule (.csv or .xlsx)");
    };

    let schedule = match parse_schedule_bytes(&sched_name, &s_bytes) {
        Ok(s) => s,
        Err(e) => return err_resp(StatusCode::BAD_REQUEST, e),
    };

    let docs: Vec<ExtractedDocument> = match docs_json {
        Some(j) => serde_json::from_str(&j).unwrap_or_default(),
        None => vec![],
    };

    let report = reconcile(&schedule, &docs);
    Json(report).into_response()
}

async fn demo_reconcile_handler() -> impl IntoResponse {
    let (fname, bytes) = demo_sample_bytes("uif_audit");
    let doc = ingest_document(fname, bytes, None);
    let sched_csv = b"Employee ID,Employee Name,Expected Payout\nEMP-101,Thabo Mokoena,8330.00\nEMP-102,Zanele Khumalo,10976.00\nEMP-103,Pieter van der Merwe,8820.00\nEMP-105,Lerato Molefe,6400.00\n";
    let sched = parse_schedule_bytes("uif_reference_schedule.csv", sched_csv).unwrap_or_default();
    let report = reconcile(&sched, &[doc.clone()]);
    Json(serde_json::json!({
        "document": doc,
        "report": report
    }))
}

async fn ai_enhance_handler(
    State(state): State<AppState>,
    Json(payload): Json<AiEnhanceRequest>,
) -> Response {
    let tenant_id = payload
        .tenant_id
        .as_deref()
        .unwrap_or("demo-workspace")
        .to_string();

    if let Some(tenant) = state.mgmt.get_tenant(&tenant_id) {
        if !tenant.active || tenant.plan != "premium" {
            state.mgmt.record_usage(
                &tenant_id,
                payload.provider.as_str(),
                payload
                    .model
                    .as_deref()
                    .unwrap_or_else(|| payload.provider.default_model()),
                &payload.document.filename,
                0,
                0,
                0.0,
                0,
                "blocked_free_plan",
            );
            return err_resp(
                StatusCode::PAYMENT_REQUIRED,
                format!(
                    "Tenant '{}' is on the '{}' plan. Upgrade to Premium in the Management tab to unlock DeepSeek/Gemini enhancement.",
                    tenant.name, tenant.plan
                ),
            );
        }
    }

    let fname = payload.document.filename.clone();
    let provider_str = payload.provider.as_str().to_string();
    let model_name = payload
        .model
        .as_deref()
        .unwrap_or_else(|| payload.provider.default_model())
        .to_string();

    match enhance_with_provider(
        &state.http_client,
        payload.provider,
        payload.model.as_deref(),
        payload.document,
    )
    .await
    {
        Ok(res) => {
            state.mgmt.record_usage(
                &tenant_id,
                &res.provider,
                &res.model,
                &res.document.filename,
                res.input_tokens,
                res.output_tokens,
                res.estimated_cost_usd,
                res.latency_ms,
                "success",
            );
            Json(res).into_response()
        }
        Err(e) => {
            state.mgmt.record_usage(
                &tenant_id,
                &provider_str,
                &model_name,
                &fname,
                0,
                0,
                0.0,
                0,
                "error",
            );
            err_resp(StatusCode::BAD_GATEWAY, e)
        }
    }
}

async fn admin_overview_handler(State(state): State<AppState>) -> Response {
    match state.mgmt.overview() {
        Ok(ov) => Json(ov).into_response(),
        Err(e) => err_resp(StatusCode::INTERNAL_SERVER_ERROR, e),
    }
}

async fn upsert_tenant_handler(
    State(state): State<AppState>,
    Json(tenant): Json<Tenant>,
) -> Response {
    match state.mgmt.upsert_tenant(&tenant) {
        Ok(()) => Json(tenant).into_response(),
        Err(e) => err_resp(StatusCode::BAD_REQUEST, e),
    }
}

async fn add_critique_handler(
    State(state): State<AppState>,
    Json(input): Json<CritiqueInput>,
) -> Response {
    let tid = input.tenant_id.as_deref().unwrap_or("demo-workspace");
    match state.mgmt.add_critique(
        tid,
        input.rating,
        &input.category,
        &input.model_used,
        &input.comment,
    ) {
        Ok(c) => (StatusCode::CREATED, Json(c)).into_response(),
        Err(e) => err_resp(StatusCode::BAD_REQUEST, e),
    }
}

async fn resolve_critique_handler(
    State(state): State<AppState>,
    AxumPath(id): AxumPath<i64>,
    Json(input): Json<ResolveInput>,
) -> Response {
    match state.mgmt.resolve_critique(id, input.resolved) {
        Ok(()) => Json(serde_json::json!({ "id": id, "resolved": input.resolved })).into_response(),
        Err(e) => err_resp(StatusCode::BAD_REQUEST, e),
    }
}

async fn export_handler(Json(payload): Json<ExportPayload>) -> Response {
    match export_document(
        &payload.document,
        payload.format,
        payload.reconcile.as_ref(),
        None,
    ) {
        Ok((bytes, content_type, download_name)) => (
            StatusCode::OK,
            [
                (header::CONTENT_TYPE, content_type.to_string()),
                (
                    header::CONTENT_DISPOSITION,
                    format!("attachment; filename=\"{download_name}\""),
                ),
            ],
            bytes,
        )
            .into_response(),
        Err(e) => err_resp(StatusCode::BAD_REQUEST, e),
    }
}

async fn webhook_push_handler(
    State(state): State<AppState>,
    Json(payload): Json<WebhookPayload>,
) -> Response {
    if !(payload.url.starts_with("http://") || payload.url.starts_with("https://")) {
        return err_resp(
            StatusCode::BAD_REQUEST,
            "Webhook URL must start with http:// or https://",
        );
    }

    let body = serde_json::json!({
        "source": "ImageSense",
        "document": payload.document,
        "reconcile": payload.reconcile,
    });

    match state.http_client.post(&payload.url).json(&body).send().await {
        Ok(resp) => Json(serde_json::json!({
            "delivered": resp.status().is_success(),
            "status_code": resp.status().as_u16()
        }))
        .into_response(),
        Err(e) => err_resp(StatusCode::BAD_GATEWAY, format!("Webhook delivery failed: {e}")),
    }
}

async fn fallback_info() -> impl IntoResponse {
    Html("<h1>ImageSense Rust Server</h1><p>Build the frontend in <code>frontend/</code> (<code>npm run build</code>) to serve the live web studio here.</p>")
}

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt::init();

    let db_path = std::env::var("IMAGESENSE_MGMT_DB")
        .unwrap_or_else(|_| "imagesense_mgmt.db".to_string());
    let mgmt = Arc::new(
        ManagementStore::open(&db_path).expect("Failed to initialize SQLite management store"),
    );

    let state = AppState {
        custom_schemas: Arc::new(RwLock::new(Vec::new())),
        http_client: reqwest::Client::new(),
        mgmt,
    };

    let frontend_dist = PathBuf::from("../frontend/dist");
    let alt_dist = PathBuf::from("frontend/dist");
    let static_dir = if frontend_dist.exists() {
        frontend_dist
    } else {
        alt_dist
    };

    let app = Router::new()
        .route("/api/health", get(health))
        .route("/api/schemas", get(list_schemas).post(create_schema_json))
        .route("/api/schemas/from-template", post(create_schema_from_template))
        .route("/api/ingest", post(ingest_handler))
        .route("/api/demo", get(demo_handler))
        .route("/api/reconcile", post(reconcile_handler))
        .route("/api/demo/reconcile", get(demo_reconcile_handler))
        .route("/api/ai/enhance", post(ai_enhance_handler))
        .route("/api/admin/overview", get(admin_overview_handler))
        .route("/api/admin/tenants", post(upsert_tenant_handler))
        .route("/api/critiques", post(add_critique_handler))
        .route("/api/critiques/:id/resolve", post(resolve_critique_handler))
        .route("/api/export", post(export_handler))
        .route("/api/webhook/push", post(webhook_push_handler))
        .fallback_service(ServeDir::new(static_dir).fallback(get(fallback_info)))
        .layer(CorsLayer::permissive())
        .with_state(state);

    let port: u16 = std::env::var("PORT")
        .ok()
        .and_then(|s| s.parse().ok())
        .unwrap_or(8787);
    let addr = SocketAddr::from(([0, 0, 0, 0], port));
    println!("ImageSense Rust Server listening on http://localhost:{port}");

    let listener = tokio::net::TcpListener::bind(addr).await.unwrap();
    axum::serve(listener, app).await.unwrap();
}
