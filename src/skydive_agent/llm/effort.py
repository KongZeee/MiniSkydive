"""Explicit Chat Completions reasoning settings. Auto leaves the original two modes intact."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from . import openai_http

EFFORTS = ("auto", "none", "minimal", "low", "medium", "high", "xhigh", "max")
_BUDGET = {"minimal": 512, "low": 1024, "medium": 2048, "high": 4096, "xhigh": 8192, "max": 16384}
_DEEPSEEK = {"minimal": "low", "low": "low", "medium": "high", "high": "high", "xhigh": "high", "max": "max"}


def parse(value) -> str:
    if not isinstance(value, str) or value.strip().lower() not in EFFORTS:
        raise ValueError("reasoning_effort")
    return value.strip().lower()


def family(dialect: str, url: str, model: str):
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        host = ""
    dialect, model = dialect.lower(), model.lower().split("/")[-1]
    if dialect in ("openai_realtime", "gemini_live"):
        return "live"
    if host == "api.openai.com" or dialect == "openai":
        return "openai"
    if host == "api.deepseek.com" or model.startswith("deepseek-"):
        return "deepseek"
    if host.startswith("dashscope") and host.endswith((".aliyuncs.com", ".alibabacloud.com")):
        return "dashscope"
    if dialect == "qwen4" or model.startswith("qwen"):
        return "qwen"
    return "compatible"


def describe(dialect, url, model, choice, zh):
    def t(cn, en):
        return cn if zh else en

    kind = family(dialect, url, model)
    if kind == "live":
        return t("实时语音由服务端控制思考模式。", "The realtime provider controls reasoning.")
    if openai_http.official(url) and openai_http.terra(model):
        if choice == "auto":
            return t("Terra 快速操作不思考，复杂复核用 Low。", "Terra uses None for actions and Low for reflection.")
        if choice == "minimal":
            return t("Terra 不支持 Minimal，将使用 Low。", "Terra uses Low in place of Minimal.")
    if choice == "auto":
        return t(
            "沿用原策略，优先快速操作，必要时再复核。", "Use the original fast action and verification settings."
        )
    if choice == "none":
        return t("请求关闭思考。部分模型只支持开启思考。", "Request no reasoning. Some models require it.")
    if kind == "deepseek":
        level = _DEEPSEEK[choice]
        return t(
            f"按 DeepSeek 规则请求 {level}。强度越高，耗时和费用可能越高。",
            f"DeepSeek mapping: {level}. Higher effort may take longer and cost more.",
        )
    if kind == "dashscope":
        return t(
            f"请求最多 {_BUDGET[choice]} 个思考 token，可能增加耗时和费用。",
            f"Request up to {_BUDGET[choice]} reasoning tokens. This may increase cost and latency.",
        )
    if kind == "qwen":
        return t(
            "请求开启思考和所选强度。仅支持开关的部署可能忽略档位。",
            "Ask for reasoning at this level. Some Qwen servers only support on/off.",
        )
    return t(
        "支持的档位取决于接口。高强度可能增加耗时和费用。",
        "Supported levels vary by model. Higher effort may take longer and cost more.",
    )


def apply(payload, cfg, *, read_only=False):
    """Use one explicit policy on actions, observations and reflection, including every retry."""
    choice = parse(getattr(cfg, "reasoning_effort", "auto"))
    if choice == "auto":
        return openai_http.prepare(payload, cfg, read_only=read_only)
    if choice == "minimal" and openai_http.official(cfg.base_url) and openai_http.terra(cfg.model):
        choice = "low"
    kind = family(cfg.dialect, cfg.base_url, cfg.model)
    if kind == "live":
        return payload
    for field in ("thinking", "reasoning_effort", "chat_template_kwargs", "enable_thinking", "thinking_budget"):
        payload.pop(field, None)
    enabled = choice != "none"
    if enabled:
        # Reasoning and visible output share a completion limit. Reserve room
        # for the user's selected mode, including on short JSON observations.
        size = _BUDGET[choice] + (96 if read_only else 768)
        payload["max_tokens"] = max(payload["max_tokens"], size)
    if kind == "deepseek":
        payload["thinking"] = {"type": "enabled" if enabled else "disabled"}
        if enabled:
            payload["reasoning_effort"] = _DEEPSEEK[choice]
    elif kind == "dashscope":
        payload["enable_thinking"] = enabled
        if enabled:
            payload["thinking_budget"] = _BUDGET[choice]
    elif kind == "qwen":
        payload["chat_template_kwargs"] = {"enable_thinking": enabled}
        if enabled:
            payload["reasoning_effort"] = choice
    else:
        payload["reasoning_effort"] = choice
        if kind == "openai" or cfg.model.lower().split("/")[-1].startswith(("gpt-5", "o1", "o3", "o4")):
            payload.pop("temperature", None)
            payload["max_completion_tokens"] = payload.pop("max_tokens")
    return openai_http.prepare(payload, cfg, read_only=read_only)


def rejected(cfg, status, body):
    """Provider text is for classification only. Never surface it or auto-retry a different level."""
    return (
        getattr(cfg, "reasoning_effort", "auto") != "auto"
        and status in (400, 422)
        and bool(
            re.search(r"reasoning[_ .-]?effort|thinking|思考强度|推理强度|思考模式", body[:2048], re.IGNORECASE)
        )
    )
