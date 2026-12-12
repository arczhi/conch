//! 主流服务商都只差三件事:base_url、鉴权头、请求/响应结构。
//! 把结构归成两种(OpenAI 兼容 / Anthropic),剩下的用一张表。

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
}

/// (名字, base_url, 结构, 默认模型, key 的环境变量)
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
    /// 未知 provider 时仍可用 --base-url 指向任意 OpenAI 兼容服务。
    pub fn new(provider: &str, model: Option<&str>, base_url: Option<&str>, key: Option<&str>) -> Result<Self, String> {
        let preset = PRESETS.iter().find(|p| p.0 == provider);
        let (base, flavor, default_model, env) = match preset {
            Some(p) => (p.1.to_string(), p.2, p.3.to_string(), p.4),
            None if base_url.is_some() => (String::new(), Flavor::OpenAi, String::new(), ""),
            None => return Err(format!("未知 provider: {provider}\n可用: {}", names())),
        };
        let key = key.map(str::to_string).or_else(|| std::env::var(env).ok()).unwrap_or_default();
        let base = base_url.unwrap_or(&base).trim_end_matches('/').to_string();
        // 明文 http 视为本地服务(自建 vllm / 假服务),不要求 key
        if key.is_empty() && !base.starts_with("http://") {
            return Err(format!("缺少 API key: 设 ${env} 或传 --key"));
        }
        Ok(Self { base, flavor, model: model.unwrap_or(&default_model).to_string(), key })
    }

    /// 返回 (正文, 本轮 token 数)。
    pub fn complete(&self, system: &str, msgs: &[Msg]) -> Result<(String, u64), String> {
        let turns: Vec<Value> = msgs.iter().map(|m| json!({"role": m.role, "content": m.text})).collect();
        let (path, headers, body) = match self.flavor {
            Flavor::OpenAi => {
                let mut all = vec![json!({"role": "system", "content": system})];
                all.extend(turns);
                (
                    "/chat/completions",
                    vec![("Authorization".to_string(), format!("Bearer {}", self.key))],
                    json!({"model": self.model, "temperature": 0, "messages": all}),
                )
            }
            Flavor::Anthropic => (
                "/messages",
                vec![
                    ("x-api-key".to_string(), self.key.clone()),
                    ("anthropic-version".to_string(), "2023-06-01".to_string()),
                ],
                json!({"model": self.model, "max_tokens": 4096, "system": system, "messages": turns}),
            ),
        };

        let url = format!("{}{path}", self.base);
        let payload = body.to_string();
        let mut last = String::new();
        for attempt in 1..=3 {
            match post(&url, &headers, &payload, self.flavor) {
                Ok(v) => return Ok(v),
                // 参数/鉴权错误重试没有意义,浪费时间和额度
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

fn post(url: &str, headers: &[(String, String)], body: &str, flavor: Flavor) -> Result<(String, u64), String> {
    let mut req = ureq::post(url).timeout(Duration::from_secs(300)).set("Content-Type", "application/json");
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
    let v: Value = serde_json::from_str(&text).map_err(|e| format!("响应不是 JSON: {e}"))?;
    let content = match flavor {
        Flavor::OpenAi => v["choices"][0]["message"]["content"].as_str().unwrap_or_default().to_string(),
        Flavor::Anthropic => v["content"]
            .as_array()
            .map(|blocks| blocks.iter().filter_map(|b| b["text"].as_str()).collect::<String>())
            .unwrap_or_default(),
    };
    if content.is_empty() {
        return Err(format!("模型返回空内容: {}", text.chars().take(400).collect::<String>()));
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
