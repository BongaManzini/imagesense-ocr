use chrono::Utc;
use rusqlite::{params, Connection};
use serde::{Deserialize, Serialize};
use std::sync::Mutex;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Tenant {
    pub id: String,
    pub name: String,
    pub plan: String,            // "free" | "premium"
    pub preferred_model: String, // "ocrs_local" | "deepseek" | "gemini"
    pub monthly_budget_usd: f64,
    pub active: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct UsageLog {
    pub id: i64,
    pub tenant_id: String,
    pub provider: String,
    pub model: String,
    pub filename: String,
    pub input_tokens: u64,
    pub output_tokens: u64,
    pub estimated_cost_usd: f64,
    pub latency_ms: u64,
    pub status: String,
    pub created_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Critique {
    pub id: i64,
    pub tenant_id: String,
    pub rating: i32,
    pub category: String,
    pub model_used: String,
    pub comment: String,
    pub resolved: bool,
    pub created_at: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct AdminOverview {
    pub total_requests: usize,
    pub total_cost_usd: f64,
    pub deepseek_configured: bool,
    pub gemini_configured: bool,
    pub tenants: Vec<Tenant>,
    pub recent_usage: Vec<UsageLog>,
    pub critiques: Vec<Critique>,
}

pub struct ManagementStore {
    conn: Mutex<Connection>,
}

impl ManagementStore {
    pub fn open(path: &str) -> Result<Self, String> {
        let conn = Connection::open(path).map_err(|e| format!("Failed to open SQLite DB: {e}"))?;
        conn.execute_batch(
            r#"
            CREATE TABLE IF NOT EXISTS tenants (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                plan TEXT NOT NULL DEFAULT 'free',
                preferred_model TEXT NOT NULL DEFAULT 'ocrs_local',
                monthly_budget_usd REAL NOT NULL DEFAULT 10.0,
                active INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS usage_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tenant_id TEXT NOT NULL,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                filename TEXT NOT NULL,
                input_tokens INTEGER NOT NULL,
                output_tokens INTEGER NOT NULL,
                estimated_cost_usd REAL NOT NULL,
                latency_ms INTEGER NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS critiques (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tenant_id TEXT NOT NULL,
                rating INTEGER NOT NULL,
                category TEXT NOT NULL,
                model_used TEXT NOT NULL,
                comment TEXT NOT NULL,
                resolved INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            "#,
        )
        .map_err(|e| format!("Failed to init management tables: {e}"))?;

        // Seed default demo tenants if empty
        let count: i64 = conn
            .query_row("SELECT COUNT(*) FROM tenants", [], |r| r.get(0))
            .unwrap_or(0);
        if count == 0 {
            let _ = conn.execute(
                "INSERT INTO tenants (id, name, plan, preferred_model, monthly_budget_usd, active) VALUES (?1, ?2, ?3, ?4, ?5, 1)",
                params!["demo-workspace", "Demo Practice (Premium)", "premium", "gemini", 25.0],
            );
            let _ = conn.execute(
                "INSERT INTO tenants (id, name, plan, preferred_model, monthly_budget_usd, active) VALUES (?1, ?2, ?3, ?4, ?5, 1)",
                params!["starter-client", "Starter SMME (Free)", "free", "ocrs_local", 0.0],
            );
        }

        Ok(Self {
            conn: Mutex::new(conn),
        })
    }

    pub fn get_tenant(&self, tenant_id: &str) -> Option<Tenant> {
        let conn = self.conn.lock().ok()?;
        conn.query_row(
            "SELECT id, name, plan, preferred_model, monthly_budget_usd, active FROM tenants WHERE id = ?1",
            params![tenant_id],
            |r| {
                Ok(Tenant {
                    id: r.get(0)?,
                    name: r.get(1)?,
                    plan: r.get(2)?,
                    preferred_model: r.get(3)?,
                    monthly_budget_usd: r.get(4)?,
                    active: r.get::<_, i64>(5)? != 0,
                })
            },
        )
        .ok()
    }

    pub fn upsert_tenant(&self, t: &Tenant) -> Result<(), String> {
        let conn = self.conn.lock().map_err(|e| e.to_string())?;
        conn.execute(
            "INSERT INTO tenants (id, name, plan, preferred_model, monthly_budget_usd, active)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6)
             ON CONFLICT(id) DO UPDATE SET
               name = excluded.name,
               plan = excluded.plan,
               preferred_model = excluded.preferred_model,
               monthly_budget_usd = excluded.monthly_budget_usd,
               active = excluded.active",
            params![
                t.id,
                t.name,
                t.plan,
                t.preferred_model,
                t.monthly_budget_usd,
                if t.active { 1 } else { 0 }
            ],
        )
        .map_err(|e| e.to_string())?;
        Ok(())
    }

    #[allow(clippy::too_many_arguments)]
    pub fn record_usage(
        &self,
        tenant_id: &str,
        provider: &str,
        model: &str,
        filename: &str,
        input_tokens: u64,
        output_tokens: u64,
        estimated_cost_usd: f64,
        latency_ms: u64,
        status: &str,
    ) {
        if let Ok(conn) = self.conn.lock() {
            let now = Utc::now().to_rfc3339();
            let _ = conn.execute(
                "INSERT INTO usage_logs (tenant_id, provider, model, filename, input_tokens, output_tokens, estimated_cost_usd, latency_ms, status, created_at)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10)",
                params![
                    tenant_id,
                    provider,
                    model,
                    filename,
                    input_tokens as i64,
                    output_tokens as i64,
                    estimated_cost_usd,
                    latency_ms as i64,
                    status,
                    now
                ],
            );
        }
    }

    pub fn add_critique(
        &self,
        tenant_id: &str,
        rating: i32,
        category: &str,
        model_used: &str,
        comment: &str,
    ) -> Result<Critique, String> {
        let conn = self.conn.lock().map_err(|e| e.to_string())?;
        let now = Utc::now().to_rfc3339();
        conn.execute(
            "INSERT INTO critiques (tenant_id, rating, category, model_used, comment, resolved, created_at)
             VALUES (?1, ?2, ?3, ?4, ?5, 0, ?6)",
            params![tenant_id, rating.clamp(1, 5), category, model_used, comment, now],
        )
        .map_err(|e| e.to_string())?;
        let id = conn.last_insert_rowid();
        Ok(Critique {
            id,
            tenant_id: tenant_id.to_string(),
            rating: rating.clamp(1, 5),
            category: category.to_string(),
            model_used: model_used.to_string(),
            comment: comment.to_string(),
            resolved: false,
            created_at: now,
        })
    }

    pub fn resolve_critique(&self, id: i64, resolved: bool) -> Result<(), String> {
        let conn = self.conn.lock().map_err(|e| e.to_string())?;
        conn.execute(
            "UPDATE critiques SET resolved = ?1 WHERE id = ?2",
            params![if resolved { 1 } else { 0 }, id],
        )
        .map_err(|e| e.to_string())?;
        Ok(())
    }

    pub fn overview(&self) -> Result<AdminOverview, String> {
        let conn = self.conn.lock().map_err(|e| e.to_string())?;

        let mut tenants = Vec::new();
        let mut stmt = conn
            .prepare("SELECT id, name, plan, preferred_model, monthly_budget_usd, active FROM tenants ORDER BY name")
            .map_err(|e| e.to_string())?;
        let t_rows = stmt
            .query_map([], |r| {
                Ok(Tenant {
                    id: r.get(0)?,
                    name: r.get(1)?,
                    plan: r.get(2)?,
                    preferred_model: r.get(3)?,
                    monthly_budget_usd: r.get(4)?,
                    active: r.get::<_, i64>(5)? != 0,
                })
            })
            .map_err(|e| e.to_string())?;
        for t in t_rows.flatten() {
            tenants.push(t);
        }

        let mut recent_usage = Vec::new();
        let mut u_stmt = conn
            .prepare(
                "SELECT id, tenant_id, provider, model, filename, input_tokens, output_tokens, estimated_cost_usd, latency_ms, status, created_at
                 FROM usage_logs ORDER BY id DESC LIMIT 50",
            )
            .map_err(|e| e.to_string())?;
        let u_rows = u_stmt
            .query_map([], |r| {
                Ok(UsageLog {
                    id: r.get(0)?,
                    tenant_id: r.get(1)?,
                    provider: r.get(2)?,
                    model: r.get(3)?,
                    filename: r.get(4)?,
                    input_tokens: r.get::<_, i64>(5)? as u64,
                    output_tokens: r.get::<_, i64>(6)? as u64,
                    estimated_cost_usd: r.get(7)?,
                    latency_ms: r.get::<_, i64>(8)? as u64,
                    status: r.get(9)?,
                    created_at: r.get(10)?,
                })
            })
            .map_err(|e| e.to_string())?;
        for u in u_rows.flatten() {
            recent_usage.push(u);
        }

        let (total_requests, total_cost_usd): (i64, f64) = conn
            .query_row(
                "SELECT COUNT(*), COALESCE(SUM(estimated_cost_usd), 0.0) FROM usage_logs",
                [],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .unwrap_or((0, 0.0));

        let mut critiques = Vec::new();
        let mut c_stmt = conn
            .prepare(
                "SELECT id, tenant_id, rating, category, model_used, comment, resolved, created_at
                 FROM critiques ORDER BY id DESC LIMIT 50",
            )
            .map_err(|e| e.to_string())?;
        let c_rows = c_stmt
            .query_map([], |r| {
                Ok(Critique {
                    id: r.get(0)?,
                    tenant_id: r.get(1)?,
                    rating: r.get(2)?,
                    category: r.get(3)?,
                    model_used: r.get(4)?,
                    comment: r.get(5)?,
                    resolved: r.get::<_, i64>(6)? != 0,
                    created_at: r.get(7)?,
                })
            })
            .map_err(|e| e.to_string())?;
        for c in c_rows.flatten() {
            critiques.push(c);
        }

        Ok(AdminOverview {
            total_requests: total_requests as usize,
            total_cost_usd,
            deepseek_configured: std::env::var("DEEPSEEK_API_KEY").is_ok(),
            gemini_configured: std::env::var("GEMINI_API_KEY").is_ok(),
            tenants,
            recent_usage,
            critiques,
        })
    }
}
