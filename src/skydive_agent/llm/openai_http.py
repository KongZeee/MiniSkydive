"""Translate Quick's messages only for the public OpenAI HTTP endpoints."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from ..config import openai_http_url

ROOT = "https://api.openai.com/v1"
CHAT = ROOT + "/chat/completions"
RESPONSES = ROOT + "/responses"


def official(url: str) -> str:
    """Strict host, protocol and path matching, also used to scope environment credentials."""
    if not openai_http_url(url):
        return ""
    parsed = urlsplit(url)
    return {"": ROOT, "/v1": ROOT, "/v1/chat/completions": CHAT, "/v1/responses": RESPONSES}.get(
        parsed.path.lower().rstrip("/"), ""
    )


def terra(model: str) -> bool:
    return bool(re.fullmatch(r"gpt-6\.1-terra(?:-\d{4}-\d{2}-\d{2})?", model))


def endpoint(cfg) -> str:
    if cfg.dialect in ("openai_realtime", "gemini_live"):
        return ""
    address = official(cfg.base_url)
    if address == ROOT:
        return RESPONSES if terra(cfg.model) else CHAT
    return address


def _input_item(message: dict) -> dict:
    role, content = message["role"], message["content"]
    if role not in {"developer", "system", "user", "assistant"}:
        raise ValueError("Unsupported Responses message role")
    if isinstance(content, str):
        return {"role": role, "content": content}
    parts = []
    for part in content:
        if part["type"] == "text":
            parts.append({"type": "input_text", "text": part["text"]})
        elif part["type"] == "image_url" and role == "user":
            image = part["image_url"]
            parts.append({"type": "input_image", "image_url": image["url"], "detail": image.get("detail", "auto")})
        else:
            raise ValueError("Unsupported Responses input")
    return {"role": role, "content": parts}


def prepare(body: dict, cfg, *, read_only=False) -> dict:
    """Honor an explicit endpoint. Terra on the standard base URL uses Responses."""
    url = endpoint(cfg)
    if not url:
        return body
    messages = body["messages"]
    json_mode = "response_format" in body
    if json_mode:
        # JSON mode requires a request for JSON in the context. Don't alter the shared history.
        messages = [{"role": "system", "content": "Return only a valid JSON object."}, *messages]
    level = body.get("reasoning_effort")
    if terra(cfg.model):
        if not level:
            level = "low" if json_mode and not read_only else "none"
        if level == "minimal":
            level = "low"
    limit = body.get("max_completion_tokens") or body["max_tokens"]
    if url == CHAT:
        # Chat and Responses use different limit and output-format parameters.
        result = {k: body[k] for k in ("model", "stream", "stream_options", "response_format") if k in body}
        result.update(messages=messages, max_completion_tokens=limit)
        if level:
            result["reasoning_effort"] = level
        return result
    result = {
        "model": body["model"],
        "input": [_input_item(m) for m in messages],
        "stream": body["stream"],
        "store": False,
        "max_output_tokens": max(16, limit),
    }
    if level:
        result["reasoning"] = {"effort": level}
    if json_mode:
        result["text"] = {"format": {"type": "json_object"}}
    return result


def usage(data: dict) -> dict:
    raw = data.get("usage") or {}
    return {**raw, "prompt_tokens": raw.get("input_tokens", 0), "completion_tokens": raw.get("output_tokens", 0)}


def output(data: dict) -> str:
    """Never forward reasoning, tool calls, refusals or incomplete observations to the action parser."""
    if data.get("status") != "completed" or data.get("error"):
        return ""
    fragments = []
    for item in data.get("output") or ():
        if item.get("type") == "reasoning":
            continue
        if (
            item.get("type") != "message"
            or item.get("role") != "assistant"
            or item.get("status", "completed") != "completed"
        ):
            return ""
        for part in item.get("content") or ():
            if part.get("type") != "output_text" or not isinstance(part.get("text"), str):
                return ""
            fragments.append(part["text"])
    return "".join(fragments)
