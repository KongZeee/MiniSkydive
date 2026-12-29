"""Named Windows model connections. The active connection keeps the original flat schema."""

import base64
import ctypes as ct
import os
import uuid
from ctypes import wintypes as wt
from urllib.parse import urlsplit

from skydive_agent.config import openai_http_url
from skydive_agent.llm.effort import EFFORTS, parse

if __package__:
    from . import model_catalog
else:
    import model_catalog

_PUBLIC = ("id", "name", "dialect", "url", "model")


class _Blob(ct.Structure):
    _fields_ = [("size", wt.DWORD), ("data", ct.c_void_p)]


def _dpapi(raw, binding, protect):
    """Use Windows user-scoped DPAPI. Never fall back to a plaintext archive."""
    crypt = ct.WinDLL("crypt32", use_last_error=True)
    fn = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    fn.argtypes = [
        ct.POINTER(_Blob),
        ct.c_void_p,
        ct.POINTER(_Blob),
        ct.c_void_p,
        ct.c_void_p,
        wt.DWORD,
        ct.POINTER(_Blob),
    ]
    free = ct.WinDLL("kernel32").LocalFree
    free.argtypes = [ct.c_void_p]
    free.restype = ct.c_void_p
    src, extra = ct.create_string_buffer(raw), ct.create_string_buffer(binding)
    buf = _Blob(len(raw), ct.addressof(src))
    entropy = _Blob(len(binding), ct.addressof(extra))
    result = _Blob()
    if not fn(ct.byref(buf), None, ct.byref(entropy), None, None, 1, ct.byref(result)):
        raise ValueError("vault")
    try:
        return ct.string_at(result.data, result.size)
    finally:
        ct.memset(result.data, 0, result.size)
        free(result.data)


def _binding(item):
    return "\0".join(("MiniSkydive", item["id"], item["dialect"], item["url"])).encode()


def _archive(item):
    result = {k: item[k] for k in _PUBLIC}
    result["reasoning_effort"] = item.get("reasoning_effort", "auto")
    result["history_scope"] = item.get("history_scope", "")
    if item.get("inherit"):
        result["inherit"] = True
    elif item.get("protected_key"):
        result["protected_key"] = item["protected_key"]
    elif item.get("token"):
        raw = _dpapi(item["token"].encode("utf8"), _binding(item), True)
        result["protected_key"] = base64.b64encode(raw).decode("ascii")
    return result


def _from_config(item, llm):
    if item["url"].rstrip("/") == llm.base_url.rstrip("/") and item["dialect"] == llm.dialect:
        return llm.api_key() or ""
    return ""


def _key(item, llm):
    if item.get("inherit"):
        return _from_config(item, llm)
    if item.get("protected_key"):
        try:
            raw = base64.b64decode(item["protected_key"], validate=True)
            return _dpapi(raw, _binding(item), False).decode("utf8")
        except (ValueError, TypeError, OSError):
            raise ValueError("vault") from None
    return item.get("token") or ""


def _profiles(state, llm):
    url = state.get("url") or llm.base_url
    try:
        host = urlsplit(url).hostname
    except ValueError:
        host = None
    active = {
        "id": state.get("quick_profile_id") or "default",
        "name": state.get("quick_profile_name") or host or "Default",
        "history_scope": state.get("quick_history_scope", ""),
        "url": url,
        "dialect": state.get("dialect") or llm.dialect,
        "model": state.get("model") or llm.model,
        "reasoning_effort": state.get("reasoning_effort", getattr(llm, "reasoning_effort", "auto")),
        "token": state.get("token") or "",
        "protected_key": state.get("quick_protected_key", ""),
        "inherit": "token" not in state and not state.get("quick_protected_key"),
    }
    others = state.get("quick_profiles", [])
    return [
        active,
        *(
            item
            for item in others
            if isinstance(item, dict)
            and all(isinstance(item.get(k), str) for k in _PUBLIC)
            and item["id"] != active["id"]
        ),
    ]


def options(state, llm):
    """Only non-secret fields cross the Qt bridge. The first item is always active."""
    return [
        {
            **{k: item[k] for k in _PUBLIC},
            "reasoning_effort": item.get("reasoning_effort") if item.get("reasoning_effort") in EFFORTS else "auto",
            "hasKey": bool(
                item.get("token")
                or item.get("protected_key")
                or (item.get("inherit") and _from_config(item, llm))
            ),
        }
        for item in _profiles(state, llm)
    ]


def _find(items, profile_id):
    if profile_id is None:
        return items[0]
    if profile_id == "":
        return None  # New connection, even if the host matches an existing one.
    for item in items:
        if item["id"] == profile_id:
            return item
    raise ValueError("profile")


def _user_openai_key():
    """An already-running Windows shell can predate a newly set per-user variable."""
    if os.name != "nt":
        return ""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as variables:
            value, kind = winreg.QueryValueEx(variables, "OPENAI_API_KEY")
        return value.strip() if kind == winreg.REG_SZ and isinstance(value, str) else ""
    except OSError:
        return ""


def environment_key(url, dialect):
    if dialect not in ("deepseek", "openai") or not openai_http_url(url):
        return ""
    return os.environ.get("OPENAI_API_KEY", "").strip() or _user_openai_key()


def lookup_key(state, llm, profile_id, url, dialect):
    item = _find(_profiles(state, llm), profile_id)
    if not item:
        return environment_key(url, dialect)
    key = model_catalog.saved_key(url, dialect, item["url"], item["dialect"], _key(item, llm))
    return key or environment_key(url, dialect)


def protect_active(state, llm):
    """Seal a newly selected key before Windows Quick persists the settings."""
    if state.get("token"):
        active = _profiles(state, llm)[0]
        state["quick_protected_key"] = _archive(active)["protected_key"]
        state["token"] = ""  # Legacy clients must not inherit an unrelated config key.


def backend_settings(state, llm):
    """Only the local backend needs the decrypted credential. Do not mutate saved state."""
    if state.get("quick_protected_key"):
        return {**state, "token": _key(_profiles(state, llm)[0], llm)}
    if not state.get("token") and (key := environment_key(state.get("url", ""), state.get("dialect", ""))):
        return {**state, "token": key}
    return state


def activate(state, llm, record, profile_id=None, name=None):
    """Prepare the whole switch in memory. Callers atomically persist the result."""
    items = _profiles(state, llm)
    active = items[0]
    selected = _find(items, profile_id)
    name = (name if name is not None else (selected or {}).get("name", "")).strip()
    if not name or len(name) > 64 or not name.isprintable():
        raise ValueError("name")
    if any(i is not selected and i["name"].casefold() == name.casefold() for i in items):
        raise ValueError("duplicate")
    target = {k: record.get(k) or (selected or {}).get(k) for k in ("dialect", "url", "model")}
    if not all(target.values()) or target["dialect"] not in {"deepseek", "qwen4", "openai_realtime", "gemini_live"}:
        raise ValueError("profile")
    key = record.get("token", "")
    target["reasoning_effort"] = parse(record.get("reasoning_effort", (selected or {}).get("reasoning_effort", "auto")))
    if target["dialect"] in ("openai_realtime", "gemini_live"):
        target["reasoning_effort"] = "auto"
    inherit = False
    if selected and not key:
        key = _key(selected, llm)
        try:
            model_catalog.saved_key(
                target["url"], target["dialect"], selected["url"], selected["dialect"], key
            )
        except model_catalog.CatalogError:
            raise ValueError("newkey") from None
        inherit = bool(
            selected.get("inherit")
            and target["url"] == selected["url"]
            and target["dialect"] == selected["dialect"]
            and _from_config(target, llm)
        )
    archived = [item for item in items[1:] if item is not selected]
    if selected is not active:
        archived.insert(0, _archive(active))
    # Keep the original profile's history where it was. New connections, changed
    # providers and newly entered credentials start with an empty timeline.
    new_context = (
        not selected
        or bool(record.get("token"))
        or selected["url"].rstrip("/") != target["url"].rstrip("/")
        or selected["dialect"] != target["dialect"]
    )
    scope = uuid.uuid4().hex if new_context else selected.get("history_scope", "")
    state.update(
        **target,
        quick_profile_id=selected["id"] if selected else uuid.uuid4().hex,
        quick_profile_name=name,
        quick_history_scope=scope,
        quick_profiles=archived,
    )
    state.pop("quick_protected_key", None)
    if inherit:
        state.pop("token", None)
    else:
        state["token"] = key


def remove(state, llm, profile_id):
    items = _profiles(state, llm)
    target = _find(items, profile_id)
    if not target or target is items[0]:
        raise ValueError("active")
    state["quick_profiles"] = [item for item in items[1:] if item is not target]
