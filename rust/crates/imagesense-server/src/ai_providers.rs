use imagesense_core::{
    audit::audit_rows,
    models::{ExtractedDocument, ExtractedRow},
};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::time::Instant;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum AiProvider {
    Deepseek,
    Gemini,
}

impl AiProvider {
    pub fn as_str(&self) -> &'static str {
        match self {
            AiProvider::Deepseek => "deepseek",
            AiProvider::Gemini => "gemini",
        }
    }

    pub fn default_model(&self) -> &'static str {
        match self {
            AiProvider::Deepseek => "deepseek-chat",
            AiProvider::Gemini => "gemini-2.0-flash",
        }
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct AiEnhanceResult {
    pub document: ExtractedDocument,
    pub provider: String,
    pub model: String,
    pub input_tokens: u64,
    pub output_tokens: u64,
    pub estimated_cost_usd: f64,
    pub latency_ms: u64,
}

/// Rough per-1M token pricing in USD for operator cost estimation.
pub fn estimate_cost_usd(provider: &AiProvider, input_tokens: u64, output_tokens: u64) -> f64 {
    let (in_per_m, out_per_m) = match provider {
        AiProvider::Deepseek => (0.27_f64, 1.10_f64),
        AiProvider::Gemini => (0.10_f64, 0.40_f64),
    };
    (input_tokens as f64 / 1_000_000.0) * in_per_m
        + (output_tokens as f64 / 1_000_000.0) * out_per_m
}

fn build_prompt(doc: &ExtractedDocument) -> String {
    let cols: Vec<String> = doc
        .active_schema
        .columns
        .iter()
        .map(|c| c.name.clone())
        .collect();
    format!(
        "You are a precision document data-capture engine.\n\
         Extract all rows from the OCR text below into a JSON array of objects.\n\
         Each object MUST use ONLY these exact keys: {cols:?}.\n\
         Normalize currency values cleanly (e.g. '1250.00') and dates to YYYY-MM-DD.\n\
         Return ONLY raw JSON (an array of objects), with no markdown fences or extra commentary.\n\n\
         OCR TEXT:\n{}",
        doc.raw_text
    )
}

fn strip_json_fences(s: &str) -> &str {
    let t = s.trim();
    let t = t.strip_prefix("```json").or_else(|| t.strip_prefix("```")).unwrap_or(t);
    let t = t.strip_suffix("```").unwrap_or(t);
    t.trim()
}

pub async fn enhance_with_provider(
    client: &reqwest::Client,
    provider: AiProvider,
    model_override: Option<&str>,
    mut doc: ExtractedDocument,
) -> Result<AiEnhanceResult, String> {
    let model = model_override
        .map(|s| s.trim())
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| provider.default_model())
        .to_string();

    let prompt = build_prompt(&doc);
    let started = Instant::now();

    let (raw_json_text, in_tok, out_tok) = match provider {
        AiProvider::Deepseek => {
            let api_key = std::env::var("DEEPSEEK_API_KEY")
                .map_err(|_| "DEEPSEEK_API_KEY is not configured on the server.".to_string())?;
            let resp = client
                .post("https://api.deepseek.com/chat/completions")
                .bearer_auth(api_key)
                .json(&serde_json::json!({
                    "model": model,
                    "temperature": 0.0,
                    "messages": [
                        { "role": "system", "content": "Return only valid JSON array." },
                        { "role": "user", "content": prompt }
                    ]
                }))
                .send()
                .await
                .map_err(|e| format!("DeepSeek request failed: {e}"))?;

            let status = resp.status();
            let val: serde_json::Value = resp
                .json()
                .await
                .map_err(|e| format!("DeepSeek JSON parse error: {e}"))?;
            if !status.is_success() {
                return Err(format!("DeepSeek API error ({status}): {val}"));
            }
            let content = val["choices"][0]["message"]["content"]
                .as_str()
                .unwrap_or("[]")
                .to_string();
            let in_t = val["usage"]["prompt_tokens"].as_u64().unwrap_or(0);
            let out_t = val["usage"]["completion_tokens"].as_u64().unwrap_or(0);
            (content, in_t, out_t)
        }
        AiProvider::Gemini => {
            let api_key = std::env::var("GEMINI_API_KEY")
                .map_err(|_| "GEMINI_API_KEY is not configured on the server.".to_string())?;
            let url = format!(
                "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            );
            let resp = client
                .post(&url)
                .header("x-goog-api-key", api_key)
                .json(&serde_json::json!({
                    "contents": [{ "parts": [{ "text": prompt }] }],
                    "generationConfig": { "temperature": 0.0, "responseMimeType": "application/json" }
                }))
                .send()
                .await
                .map_err(|e| format!("Gemini request failed: {e}"))?;

            let status = resp.status();
            let val: serde_json::Value = resp
                .json()
                .await
                .map_err(|e| format!("Gemini JSON parse error: {e}"))?;
            if !status.is_success() {
                return Err(format!("Gemini API error ({status}): {val}"));
            }
            let content = val["candidates"][0]["content"]["parts"][0]["text"]
                .as_str()
                .unwrap_or("[]")
                .to_string();
            let in_t = val["usageMetadata"]["promptTokenCount"].as_u64().unwrap_or(0);
            let out_t = val["usageMetadata"]["candidatesTokenCount"].as_u64().unwrap_or(0);
            (content, in_t, out_t)
        }
    };

    let latency_ms = started.elapsed().as_millis() as u64;
    let cleaned = strip_json_fences(&raw_json_text);
    let parsed_rows: Vec<BTreeMap<String, serde_json::Value>> = serde_json::from_str(cleaned)
        .map_err(|e| format!("AI returned invalid JSON rows: {e}"))?;

    let mut new_rows: Vec<ExtractedRow> = parsed_rows
        .into_iter()
        .map(|obj| {
            let mut cells = BTreeMap::new();
            for col in &doc.active_schema.columns {
                let v = obj
                    .get(&col.name)
                    .map(|val| match val {
                        serde_json::Value::String(s) => s.clone(),
                        serde_json::Value::Null => String::new(),
                        other => other.to_string(),
                    })
                    .unwrap_or_default();
                cells.insert(col.name.clone(), v);
            }
            ExtractedRow {
                cells,
                confidence: 0.99,
                math_verified: None,
            }
        })
        .collect();

    // Deterministic Rust math audit always runs on top of AI output
    let flags = audit_rows(&mut new_rows, doc.active_schema.math_rule.as_deref());
    doc.rows = new_rows;
    doc.flags = flags;
    doc.ocr_engine = format!("{}+{}", doc.ocr_engine, provider.as_str());

    let cost = estimate_cost_usd(&provider, in_tok, out_tok);
    Ok(AiEnhanceResult {
        document: doc,
        provider: provider.as_str().to_string(),
        model,
        input_tokens: in_tok,
        output_tokens: out_tok,
        estimated_cost_usd: cost,
        latency_ms,
    })
}
