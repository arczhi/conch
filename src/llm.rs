//! Providers differ in three things: base_url, the auth header, and the wire format.
//! Two wire formats (OpenAI-compatible / Anthropic) cover them all; a table does the rest.

use serde_json::{json, Value};
use std::time::Duration;

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Flavor {
    OpenAi,
    Anthropic,
}

pub struct Msg {
    pub role: &'static str,
    pub text: String,
}

impl Msg {
    pub fn user(t: impl Into<String>) -> Self {
        Self { role: "user", text: t.into() }
    }
    pub fn assistant(t: impl Into<String>) -> Self {
        Self { role: "assistant", text: t.into() }
    }
}

pub struct Llm {
    base: String,
    flavor: Flavor,
    pub model: String,
    key: String,
    /// off/minimal/low/medium/high/max; both sides must match for a fair comparison
    effort: Option<String>,
    /// one shared agent so TLS and TCP stay warm across turns
    agent: ureq::Agent,
    reply_tokens: u64,
}

/// (name, base_url, flavor, default model, env var holding the key)
const PRESETS: &[(&str, &str, Flavor, &str, &str)] = &[
    ("deepseek", "https://api.deepseek.com/v1", Flavor::OpenAi, "deepseek-chat", "DEEPSEEK_API_KEY"),
    ("openai", "https://api.openai.com/v1", Flavor::OpenAi, "gpt-4.1-mini", "OPENAI_API_KEY"),
    ("anthropic", "https://api.anthropic.com/v1", Flavor::Anthropic, "claude-sonnet-4-5", "ANTHROPIC_API_KEY"),
    ("moonshot", "https://api.moonshot.cn/v1", Flavor::OpenAi, "kimi-k2-turbo-preview", "MOONSHOT_API_KEY"),
    ("zhipu", "https://open.bigmodel.cn/api/paas/v4", Flavor::OpenAi, "glm-4.6", "ZHIPU_API_KEY"),
    (
        "qwen",
        "https://dashscope.aliyuncs.com/compatible-mode/v1",
        Flavor::OpenAi,
        "qwen3-coder-plus",
        "DASHSCOPE_API_KEY",
    ),
    ("siliconflow", "https://api.siliconflow.cn/v1", Flavor::OpenAi, "deepseek-ai/DeepSeek-V3", "SILICONFLOW_API_KEY"),
    ("openrouter", "https://openrouter.ai/api/v1", Flavor::OpenAi, "deepseek/deepseek-chat", "OPENROUTER_API_KEY"),
    ("groq", "https://api.groq.com/openai/v1", Flavor::OpenAi, "llama-3.3-70b-versatile", "GROQ_API_KEY"),
    ("together", "https://api.together.xyz/v1", Flavor::OpenAi, "deepseek-ai/DeepSeek-V3", "TOGETHER_API_KEY"),
    (
        "gemini",
        "https://generativelanguage.googleapis.com/v1beta/openai",
        Flavor::OpenAi,
        "gemini-2.5-flash",
        "GEMINI_API_KEY",
    ),
    ("ollama", "http://localhost:11434/v1", Flavor::OpenAi, "qwen3", "OLLAMA_API_KEY"),
    ("vllm", "http://localhost:8000/v1", Flavor::OpenAi, "local", "VLLM_API_KEY"),
];

impl Llm {
    /// An unknown provider still works via --base-url against any OpenAI-compatible API.
    pub fn new(provider: &str, model: Option<&str>, base_url: Option<&str>, key: Option<&str>) -> Result<Self, String> {
        let preset = PRESETS.iter().find(|p| p.0 == provider);
        let (base, flavor, default_model, env) = match preset {
            Some(p) => (p.1.to_string(), p.2, p.3.to_string(), p.4),
            None if base_url.is_some() => (String::new(), Flavor::OpenAi, String::new(), ""),
            None => return Err(format!("unknown provider: {provider}\nknown: {}", names())),
        };
        let key = key.map(str::to_string).or_else(|| std::env::var(env).ok()).unwrap_or_default();
        let base = base_url.unwrap_or(&base).trim_end_matches('/').to_string();
        // plain http means local (self-hosted vllm, mock server), so no key is required
        if key.is_empty() && !base.starts_with("http://") {
            return Err(format!("missing API key: set ${env} or pass --key"));
        }
        let agent = ureq::AgentBuilder::new().timeout(Duration::from_secs(300)).no_delay(true).build();
        Ok(Self {
            base,
            flavor,
            model: model.unwrap_or(&default_model).to_string(),
            key,
            effort: None,
            agent,
            reply_tokens: 4096,
        })
    }

    pub fn with_effort(mut self, effort: Option<&str>) -> Self {
        self.effort = effort.map(str::to_string).filter(|e| e != "off");
        self
    }

    pub fn with_reply_tokens(mut self, n: u64) -> Self {
        self.reply_tokens = n.max(256);
        self
    }

    /// Returns (text, tokens billed for this turn).
    pub fn complete(&self, system: &str, msgs: &[Msg]) -> Result<(String, u64), String> {
        let turns: Vec<Value> = msgs.iter().map(|m| json!({"role": m.role, "content": m.text})).collect();
        let (path, headers, body) = match self.flavor {
            Flavor::OpenAi => {
                let mut all = vec![json!({"role": "system", "content": system})];
                all.extend(turns);
                ("/chat/completions", vec![("Authorization".to_string(), format!("Bearer {}", self.key))], {
                    let mut b = json!({"model": self.model, "temperature": 0, "max_tokens": self.reply_tokens,
                                       "messages": all});
                    if let Some(e) = &self.effort {
                        b["reasoning_effort"] = json!(e);
                    }
                    b
                })
            }
            Flavor::Anthropic => (
                "/messages",
                vec![
                    ("x-api-key".to_string(), self.key.clone()),
                    ("anthropic-version".to_string(), "2023-06-01".to_string()),
                ],
                {
                    let mut b = json!({"model": self.model, "max_tokens": 4096, "system": system,
                                       "messages": turns});
                    if let Some(e) = &self.effort {
                        let budget = match e.as_str() {
                            "minimal" | "low" => 1024,
                            "high" => 16384,
                            "max" => 32768,
                            _ => 8192,
                        };
                        b["thinking"] = json!({"type": "enabled", "budget_tokens": budget});
                    }
                    b
                },
            ),
        };

        let url = format!("{}{path}", self.base);
        let payload = body.to_string();
        let mut last = String::new();
        for attempt in 1..=3 {
            match post(&self.agent, &url, &headers, &payload, self.flavor) {
                Ok(v) => return Ok(v),
                // retrying a bad-request or auth error only burns time and quota
                Err(e) if ["HTTP 400", "HTTP 401", "HTTP 403", "HTTP 404"].iter().any(|c| e.starts_with(c)) => {
                    return Err(e)
                }
                Err(e) => {
                    last = e;
                    if attempt < 3 {
                        std::thread::sleep(Duration::from_secs(2 * attempt));
                    }
                }
            }
        }
        Err(last)
    }
}

fn post(
    agent: &ureq::Agent,
    url: &str,
    headers: &[(String, String)],
    body: &str,
    flavor: Flavor,
) -> Result<(String, u64), String> {
    let mut req = agent.post(url).set("Content-Type", "application/json");
    for (k, v) in headers {
        req = req.set(k, v);
    }
    let text = match req.send_string(body) {
        Ok(r) => r.into_string().map_err(|e| e.to_string())?,
        Err(ureq::Error::Status(code, r)) => {
            let detail = r.into_string().unwrap_or_default();
            return Err(format!("HTTP {code}: {}", detail.chars().take(400).collect::<String>()));
        }
        Err(e) => return Err(e.to_string()),
    };
    let v: Value = serde_json::from_str(&text).map_err(|e| format!("response is not JSON: {e}"))?;
    // a reply cut at the cap usually means the step was too big; surface it, do not hide it
    if v["choices"][0]["finish_reason"].as_str() == Some("length") {
        eprintln!("warning: reply hit the token cap and was cut short");
    }
    let content = match flavor {
        Flavor::OpenAi => v["choices"][0]["message"]["content"].as_str().unwrap_or_default().to_string(),
        Flavor::Anthropic => v["content"]
            .as_array()
            .map(|blocks| blocks.iter().filter_map(|b| b["text"].as_str()).collect::<String>())
            .unwrap_or_default(),
    };
    if content.is_empty() {
        return Err(format!("model returned empty content: {}", text.chars().take(400).collect::<String>()));
    }
    let usage = &v["usage"];
    let tokens = match flavor {
        Flavor::OpenAi => usage["total_tokens"].as_u64().unwrap_or(0),
        Flavor::Anthropic => usage["input_tokens"].as_u64().unwrap_or(0) + usage["output_tokens"].as_u64().unwrap_or(0),
    };
    Ok((content, tokens))
}

pub fn names() -> String {
    PRESETS.iter().map(|p| p.0).collect::<Vec<_>>().join(", ")
}
