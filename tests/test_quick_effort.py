"""Capture requests at the HTTP boundary. No network service, keys or desktop required."""

import asyncio
import json

import httpx
import pytest
from starlette.testclient import TestClient

from skydive_agent.actions.executor import DryRunExecutor
from skydive_agent.agent.runtime import SkyDiveRuntime
from skydive_agent.api.server import create_app
from skydive_agent.audio.asr import MockASR
from skydive_agent.config import AppConfig, LLMConfig, VADConfig
from skydive_agent.llm.client import ModelResponseError, UnifiedDualModeLLM
from skydive_agent.llm.effort import EFFORTS
from windows.quick import model_profiles, task_status


async def capture(level, url, model, dialect, *, reject=False):
    requests = []

    def handle(req):
        if req.method == "GET":
            return httpx.Response(404)
        payload = json.loads(req.content)
        requests.append(payload)
        if reject:
            return httpx.Response(422, text="Unsupported reasoning_effort, private provider detail")
        if payload["stream"]:
            return httpx.Response(
                200, text='data: {"choices":[{"delta":{"content":"wait 80"}}]}\n\ndata: [DONE]\n\n'
            )
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        cfg = LLMConfig(base_url=url, model=model, dialect=dialect, reasoning_effort=level)
        llm = UnifiedDualModeLLM(cfg, http_client=http)
        messages = [{"role": "user", "content": "only synthetic input"}]
        if reject:
            for op in ("action", "reflect"):
                with pytest.raises(ModelResponseError) as error:
                    if op == "action":
                        _ = [s async for s in llm.stream_quick_action(messages)]
                    else:
                        await llm.reflect_low_thinking(messages)
                assert error.value.cause == "reasoning"
                assert "private provider detail" not in str(error.value)
            assert len(requests) == 2  # never silently spend another request on a different setting
        else:
            assert [s async for s in llm.stream_quick_action(messages)] == ["wait 80"]
            assert [s async for s in llm.for_session("question").stream_fast_action(messages)] == ["wait 80"]
            assert (await llm.reflect_low_thinking(messages)).content == "{}"
            assert (await llm.read_screen_json(messages)).content == "{}"
            assert len(requests) == 4
        return requests


@pytest.mark.parametrize("level", EFFORTS[1:])
@pytest.mark.parametrize("provider", ["openai", "deepseek", "relay", "dashscope", "qwen", "compatible"])
def test_explicit_strength_on_quick_aside_reflection_and_readback(level, provider):
    host = {"openai": "api.openai.com", "deepseek": "api.deepseek.com", "dashscope": "dashscope.aliyuncs.com"}.get(
        provider, "inference.invalid"
    )
    model = {
        "deepseek": "deepseek-v4-pro",
        "relay": "vendor/deepseek-v4-flash",
        "openai": "gpt-5",
        "dashscope": "qwen-test",
        "qwen": "local-vlm",
    }.get(provider, "vision")
    dialect = "qwen4" if provider == "qwen" else "deepseek"
    packets = asyncio.run(capture(level, f"https://{host}/v1", model, dialect))
    for body in packets:
        enabled = level != "none"
        assert ("max_tokens" in body) != ("max_completion_tokens" in body)
        if provider in ("deepseek", "relay"):
            assert body["thinking"]["type"] == ("enabled" if enabled else "disabled")
            expected = {
                "none": None,
                "low": "low",
                "minimal": "low",
                "medium": "high",
                "high": "high",
                "xhigh": "high",
                "max": "max",
            }
            assert body.get("reasoning_effort") == expected[level]
            assert "chat_template_kwargs" not in body
        elif provider == "dashscope":
            assert body["enable_thinking"] == enabled
            assert ("thinking_budget" in body) == enabled
            assert "reasoning_effort" not in body
        elif provider == "qwen":
            assert body["chat_template_kwargs"]["enable_thinking"] == enabled
            assert body.get("reasoning_effort") == (level if enabled else None)
        else:
            assert body["reasoning_effort"] == level and "thinking" not in body
            if provider == "openai":
                assert "temperature" not in body and "max_completion_tokens" in body


def test_auto_preserves_legacy_split():
    packets = asyncio.run(capture("auto", "https://api.deepseek.com/v1", "deepseek-v4-pro", "deepseek"))
    assert [p["thinking"]["type"] for p in packets] == ["disabled", "disabled", "enabled", "disabled"]
    assert packets[2]["reasoning_effort"] == "low" and packets[-1]["max_tokens"] == 96


def test_effort_rejection_does_not_switch_or_replay():
    asyncio.run(capture("max", "https://inference.invalid/v1", "deepseek-v4-pro", "deepseek", reject=True))
    hint = task_status.failure({"failure_cause": "reasoning", "provider_status": 422}, True, True)
    assert "思考强度" in hint["failureText"] and "自动" in hint["failureText"]


def test_settings_endpoint_validates_before_mutating_model(tmp_path):
    cfg = AppConfig(vad=VADConfig(backend="energy"))
    cfg.context.runs_dir = str(tmp_path)
    rt = SkyDiveRuntime(cfg, asr=MockASR(), executor=DryRunExecutor())
    with TestClient(create_app(runtime=rt)) as api:
        assert api.get("/v1/config").json()["llm"]["reasoning_effort"] == "auto"
        for level in EFFORTS:
            reply = api.post("/v1/config", json={"reasoning_effort": level})
            assert reply.status_code == 200 and reply.json()["llm"]["reasoning_effort"] == level
            assert rt.llm.cfg.reasoning_effort == level
        before = cfg.llm.model
        for invalid in ("highest", True, None, {"none": True}):
            assert (
                api.post("/v1/config", json={"model": "other", "llm": {"reasoning_effort": invalid}}).status_code
                == 400
            )
        assert cfg.llm.reasoning_effort == "max" and cfg.llm.model == before


def test_profiles_with_legacy_entries_and_no_keys():
    llm = LLMConfig()
    state = {
        "model": "first",
        "url": "https://host.invalid/v1",
        "token": "",
        "quick_profiles": [
            {"id": "b", "name": "Second", "model": "other", "dialect": "qwen4", "url": "https://second.invalid/v1"},
        ],
    }
    assert [p["reasoning_effort"] for p in model_profiles.options(state, llm)] == ["auto", "auto"]
    model_profiles.activate(state, llm, {"reasoning_effort": "max"}, "default")
    model_profiles.activate(state, llm, {"reasoning_effort": "none"}, "b")
    model_profiles.activate(state, llm, {}, "default")
    assert [p["reasoning_effort"] for p in model_profiles.options(state, llm)] == ["max", "none"]
    with pytest.raises(ValueError, match="reasoning_effort"):
        model_profiles.activate(state, llm, {"reasoning_effort": "bad"}, "default")
    assert state["reasoning_effort"] == "max"
