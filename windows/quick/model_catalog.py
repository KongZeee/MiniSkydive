"""On-demand, read-only model discovery for the Windows settings panel."""

from __future__ import annotations

import asyncio
import json
import re
from urllib.parse import urlsplit, urlunsplit

import httpx

from skydive_agent.llm import openai_http

MAX_BYTES = 4 * 1024 * 1024
MAX_MODELS = 5000
DEADLINE = 10.0


class CatalogError(Exception):
    """Only stable, non-sensitive message identifiers may cross the QML bridge."""


def _address(value: str):
    value = value.strip()
    if not re.fullmatch(r"[!-~]+", value) or any(c in value for c in "\\?#"):
        raise CatalogError("url")
    try:
        parts = urlsplit(value)
        if (
            not parts.hostname
            or parts.username is not None
            or "%" in parts.netloc
            or parts.port == 0
            or parts.scheme not in {"http", "https", "ws", "wss"}
        ):
            raise CatalogError("url")
    except ValueError:
        raise CatalogError("url") from None
    return parts._replace(path=parts.path.rstrip("/"), netloc=parts.netloc.lower())


def saved_key(url: str, dialect: str, saved_url: str, saved_dialect: str, key: str) -> str:
    """Do not reuse credentials after editing the provider, protocol or path."""
    if key and (dialect != saved_dialect or _address(url) != _address(saved_url)):
        raise CatalogError("key")
    return key


def models_url(url: str, dialect: str) -> str:
    parts = _address(url)
    path = parts.path
    if dialect in {"deepseek", "qwen4"} and parts.scheme in {"https", "http"}:
        if openai_http.official(url):
            return openai_http.ROOT + "/models"
        path = path.removesuffix("/chat/completions")
    elif dialect == "openai_realtime" and parts.scheme in {"wss", "ws"}:
        path = path.removesuffix("/realtime")
    elif dialect == "gemini_live" and parts.scheme in {"wss", "ws"}:
        match = re.fullmatch(r"(.*)/ws/google\.ai\.generativelanguage\.(v1(?:beta|alpha)?)\..+", path)
        if not match:
            raise CatalogError("unsupported")
        path = f"{match[1]}/{match[2]}"
    else:
        raise CatalogError("url")
    scheme = {"ws": "http", "wss": "https"}.get(parts.scheme, parts.scheme)
    if not path.endswith("/models"):
        path = (path or "/v1") + "/models"
    return urlunsplit((scheme, parts.netloc, path, "", ""))


def _identifiers(payload, gemini: bool, key: str):
    if isinstance(payload, dict):
        if payload.get("error") is not None:
            raise CatalogError("provider")
        payload = payload.get("data", payload.get("models"))
    if not isinstance(payload, list):
        raise CatalogError("format")
    for item in payload:
        if isinstance(item, dict):
            item = item.get("id") or item.get("name")
        if not isinstance(item, str):
            continue
        name = item.removeprefix("models/") if gemini else item
        # Only accept IDs representable in the Windows client's ASCII settings.
        if (
            re.fullmatch(r"[!-~]{1,256}", name)
            and "<" not in name
            and ">" not in name
            and not (key and (name == key or len(key) >= 8 and key in name))
        ):
            yield name


async def _read(client, endpoint, headers, gemini, key):
    names = set()
    params = {"pageSize": 1000} if gemini else {}
    seen = set()
    remaining = MAX_BYTES
    while True:
        async with client.stream("GET", endpoint, headers=headers, params=params) as response:
            status = response.status_code
            if 300 <= status < 400:
                raise CatalogError("redirect")
            if status in (401, 403, 404, 405, 429):
                raise CatalogError(str(status))
            if not 200 <= status < 300:
                raise CatalogError("provider")
            data = bytearray()
            async for chunk in response.aiter_bytes():
                remaining -= len(chunk)
                if remaining < 0:
                    raise CatalogError("large")
                data.extend(chunk)
        try:
            payload = json.loads(data)
        except (ValueError, RecursionError):
            raise CatalogError("format") from None
        names.update(_identifiers(payload, gemini, key))
        if len(names) > MAX_MODELS:
            raise CatalogError("large")
        token = payload.get("nextPageToken") if gemini and isinstance(payload, dict) else None
        if not token:
            break
        if not isinstance(token, str) or len(token) > 2048 or token in seen or len(seen) >= 9:
            raise CatalogError("format")
        seen.add(token)
        params["pageToken"] = token
    if not names:
        raise CatalogError("empty")
    return sorted(names, key=lambda s: (s.casefold(), s))


async def fetch(url, dialect, key, *, transport=None):
    endpoint = models_url(url, dialect)
    gemini = dialect == "gemini_live"
    headers = {"Accept": "application/json", "Accept-Encoding": "identity"}
    if key:
        if not re.fullmatch(r"[!-~]+", key):
            raise CatalogError("invalid_key")
        if gemini:
            headers["x-goog-api-key"] = key
        else:
            headers["Authorization"] = f"Bearer {key}"
    try:
        async with asyncio.timeout(DEADLINE):
            async with httpx.AsyncClient(timeout=6, follow_redirects=False, transport=transport) as client:
                return await _read(client, endpoint, headers, gemini, key)
    except (TimeoutError, httpx.TimeoutException):
        raise CatalogError("timeout") from None
    except (httpx.HTTPError, httpx.InvalidURL, OSError):
        raise CatalogError("network") from None
