"""Isolated local model settings and task feedback. All values here are fixtures."""

import copy
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from skydive_agent.context.history_store import HistoryStore

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from windows.quick import model_catalog, model_profiles, task_status

FIRST = "https://first.invalid/v1"
SECOND = "https://other.invalid/v1"
LLM = SimpleNamespace(base_url=FIRST, dialect="deepseek", model="vision", api_key=lambda: "config-key")


@pytest.fixture
def state(monkeypatch):
    # Exercise archiving without platform dependencies. Actual DPAPI has a separate Windows test below.
    blobs = {}

    def vault(raw, binding, protect):
        if protect:
            code = str(len(blobs)).encode()
            blobs[code, binding] = raw
            return code
        if (raw, binding) not in blobs:
            raise ValueError("vault")
        return blobs[raw, binding]

    monkeypatch.setattr(model_profiles, "_dpapi", vault)
    return {"url": FIRST, "dialect": "deepseek", "model": "vision", "token": "old-key", "theme": "glass"}


def add(state, name="Second", url=SECOND, token="new-key"):
    model_profiles.activate(
        state, LLM, {"url": url, "dialect": "deepseek", "model": "demo", "token": token}, "", name
    )


def test_original_settings_are_the_first_profile_without_writing(state):
    before = state.copy()
    (active,) = model_profiles.options(state, LLM)
    assert active["name"] == "first.invalid" and active["hasKey"]
    assert active["model"] == "vision" and "token" not in active and state == before
    assert model_profiles.lookup_key(state, LLM, "", FIRST, "deepseek") == ""
    assert model_profiles.lookup_key(state, LLM, "default", FIRST, "deepseek") == "old-key"
    model_profiles.activate(state, LLM, {"model": "other"}, "default", "Renamed")
    assert state["token"] == "old-key" and state["quick_profile_name"] == "Renamed"
    assert state["theme"] == "glass" and state["quick_profiles"] == []


def test_switch_round_trip_no_token_in_list_and_no_overlap_across_profiles(state):
    add(state)
    current, first = model_profiles.options(state, LLM)
    assert current["id"] != first["id"] and first["hasKey"]
    assert "old-key" not in json.dumps(state) and state["token"] == "new-key"
    ui = json.dumps(model_profiles.options(state, LLM))
    assert "old-key" not in ui and "new-key" not in ui and "protected_key" not in ui
    assert model_profiles.lookup_key(state, LLM, first["id"], FIRST, "deepseek") == "old-key"
    with pytest.raises(model_catalog.CatalogError, match="key"):
        model_profiles.lookup_key(state, LLM, first["id"], SECOND, "deepseek")
    model_profiles.activate(state, LLM, {}, first["id"])
    assert state["token"] == "old-key" and state["url"] == FIRST
    assert model_profiles.lookup_key(state, LLM, current["id"], SECOND, "deepseek") == "new-key"
    assert "new-key" not in json.dumps(state)


def test_qwen_http_profile_persists_only_bound_credentials_and_separate_history(state):
    url = f"{SECOND}/models"
    assert model_catalog.models_url(SECOND, "qwen4") == url
    model_profiles.activate(
        state, LLM, {"url": SECOND, "dialect": "qwen4", "model": "vision", "token": "test-secret"}, "", "Second",
    )
    model_profiles.protect_active(state, LLM)
    original = json.dumps(state)
    assert "test-secret" not in original and "old-key" not in original
    assert state["token"] == "" and state["quick_protected_key"]
    current, first = model_profiles.options(state, LLM)
    assert current["hasKey"] and current["dialect"] == "qwen4"
    scope = state["quick_history_scope"]
    assert scope and not first.get("history_scope")
    assert model_profiles.backend_settings(state, LLM)["token"] == "test-secret"
    assert json.dumps(state) == original
    with pytest.raises(ValueError, match="vault"):
        model_profiles.backend_settings({**state, "url": FIRST}, LLM)
    with pytest.raises(model_catalog.CatalogError, match="key"):
        model_profiles.lookup_key(state, LLM, current["id"], SECOND, "deepseek")
    model_profiles.activate(state, LLM, {}, first["id"])
    model_profiles.protect_active(state, LLM)
    assert state["quick_history_scope"] == ""
    assert model_profiles.backend_settings(state, LLM)["token"] == "old-key"
    assert "test-secret" not in json.dumps(state)
    model_profiles.activate(state, LLM, {}, current["id"])
    model_profiles.protect_active(state, LLM)
    assert state["quick_history_scope"] == scope
    assert model_profiles.backend_settings(state, LLM)["token"] == "test-secret"
    record = {"url": SECOND, "dialect": "qwen4", "model": "free"}
    model_profiles.activate(state, LLM, record, "", "No key")
    model_profiles.protect_active(state, LLM)
    assert "quick_protected_key" not in state and model_profiles.backend_settings(state, LLM)["token"] == ""


def test_keyless_profile_does_not_inherit_even_at_the_same_host(state):
    add(state, "Local", FIRST, "")
    local, original = model_profiles.options(state, LLM)
    assert not local["hasKey"] and original["hasKey"]
    assert (
        state["token"] == "" and model_profiles.lookup_key(state, LLM, local["id"], FIRST, "deepseek") == ""
    )
    model_profiles.activate(state, LLM, {}, original["id"])
    model_profiles.activate(state, LLM, {}, local["id"])
    assert state["token"] == ""


def test_profile_scope_separates_persistent_and_legacy_recall(monkeypatch, tmp_path, state):
    def history():
        monkeypatch.setenv("SKYDIVE_QUICK_HISTORY_SCOPE", state.get("quick_history_scope", ""))
        return HistoryStore(tmp_path, session_id="desktop", include_legacy_sessions=True)

    previous = history()
    previous.history_path.write_text("ALPHA-PRIVATE" * 20, encoding="utf8")
    add(state)
    second = history()
    assert previous.runs_root != second.runs_root
    assert "ALPHA-PRIVATE" not in second.read_tail()
    scoped = state["quick_history_scope"]
    second_id = state["quick_profile_id"]
    add(state, "Other account", SECOND)
    assert state["quick_history_scope"] != scoped
    model_profiles.activate(state, LLM, {}, second_id)
    assert history().runs_root == second.runs_root
    model_profiles.activate(state, LLM, {}, "default")
    assert history().runs_root == previous.runs_root and "ALPHA-PRIVATE" in history().read_tail()
    model_profiles.activate(state, LLM, {"url": SECOND, "token": "replacement"})
    assert history().runs_root not in (previous.runs_root, second.runs_root)
    monkeypatch.setenv("SKYDIVE_QUICK_HISTORY_SCOPE", "../escape")
    with pytest.raises(ValueError):
        HistoryStore(tmp_path)


def test_config_secret_remains_in_config_only():
    state = {}
    add(state)
    model_profiles.activate(state, LLM, {}, "default")
    assert "config-key" not in json.dumps(state) and "token" not in state
    assert model_profiles.lookup_key(state, LLM, "default", FIRST, "deepseek") == "config-key"


def test_delete_only_inactive_and_reject_stale_ids(state):
    add(state)
    active, old = model_profiles.options(state, LLM)
    with pytest.raises(ValueError, match="active"):
        model_profiles.remove(state, LLM, active["id"])
    model_profiles.remove(state, LLM, old["id"])
    assert len(model_profiles.options(state, LLM)) == 1
    with pytest.raises(ValueError, match="profile"):
        model_profiles.activate(state, LLM, {}, old["id"])
    assert state["token"] == "new-key"


def test_failed_edit_does_not_modify_saved_settings(state):
    add(state)
    before = copy.deepcopy(state)
    with pytest.raises(ValueError, match="duplicate"):
        add(state, "second")
    with pytest.raises(ValueError, match="name"):
        add(state, " ")
    with pytest.raises(ValueError, match="newkey"):
        model_profiles.activate(state, LLM, {"url": SECOND}, "default")
    assert state == before
    state["quick_profiles"][0]["url"] = SECOND
    with pytest.raises(ValueError, match="vault"):
        model_profiles.activate(state, LLM, {}, "default")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows user vault")
def test_windows_archive_is_bound_to_the_connection():
    raw = b"only a fixture"
    data = model_profiles._dpapi(raw, b"connection", True)
    assert raw not in data
    assert model_profiles._dpapi(data, b"connection", False) == raw
    with pytest.raises(ValueError, match="vault"):
        model_profiles._dpapi(data, b"another", False)


def test_interrupted_step_does_not_claim_failure_or_success():
    data = {
        "failure": "error",
        "failure_cause": "stream",
        "failure_step": 5,
        "inputs_completed": 1,
        "tools_ran": True,
        "total_s": 75.354,
        "wait_s": 11.18,
        "retryable": True,
    }
    result = task_status.failure(data, True, True)
    assert result["state"] == "interrupted" and not result["retryable"]
    for text in ("模型响应中断", "第 5 步", "总耗时 75 秒", "本步等待 11 秒", "已执行 1 个桌面操作"):
        assert text in result["failureText"]
    data.update(inputs_completed=0, failure_cause="http", provider_status=429)
    result = task_status.failure(data, False, True)
    assert not result["retryable"] and "rate limit" in result["failureText"]
    assert "System commands ran" in result["failureText"]


def test_retry_disabled_when_obsolete_or_hidden():
    data = {"failure": "timeout", "failure_step": 1, "retryable": True}
    assert task_status.failure(data, False, True)["retryable"]
    assert not task_status.failure(data, False, False)["retryable"]
