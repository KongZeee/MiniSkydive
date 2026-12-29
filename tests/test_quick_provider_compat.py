"""Regression coverage for relay padding and OpenAI visual instruction packets, without network."""

from __future__ import annotations

import asyncio
import copy
import json

import httpx
import pytest

from skydive_agent.agent.quick_flow import FlowParser
from skydive_agent.agent.quick_plan import QuickParser
from skydive_agent.config import LLMConfig, TTSConfig, load_config
from skydive_agent.llm.client import ModelResponseError, UnifiedDualModeLLM
from skydive_agent.llm.effort import EFFORTS
from skydive_agent.llm.openai_http import CHAT, RESPONSES, ROOT
from windows.quick import model_catalog, model_profiles

MODEL = "gpt-6.1-terra"
RELAY = "https://relay.invalid/v1"
DUMMY = "fake-openai-env-for-unit-tests"
PIXEL = "data:image/png;base64,AA=="
MESSAGES = [
    {"role": "system", "content": "Test"},
    {"role": "assistant", "content": "Previous action"},
    {
        "role": "user",
        "content": [
            {"type": "text", "text": "Find the blue square."},
            {"type": "image_url", "image_url": {"url": PIXEL}},
        ],
    },
]


def sse(*events):
    return httpx.Response(
        200,
        text="".join(
            f"data: {json.dumps(e, ensure_ascii=False) if isinstance(e, dict) else e}\n\n" for e in events
        ),
    )


def chat(*parts):
    return sse(*({"choices": [{"delta": {"content": part}}]} for part in parts), "[DONE]")


def completed(text):
    return {
        "status": "completed",
        "usage": {"input_tokens": 123, "output_tokens": 5},
        "output": [
            {"type": "reasoning", "summary": [{"text": "click 11 22"}]},
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]},
        ],
    }


def server(handler):
    def respond(req):
        if req.method == "GET":
            return httpx.Response(404)
        return handler(req)

    return httpx.AsyncClient(transport=httpx.MockTransport(respond))


@pytest.mark.parametrize("pad", [("\u200b",), ("\u200b\ufeff", "\t ", "\u200b"), ("\r\n \ufeff\u200b",), ()])
def test_stream_leading_padding_only(pad):
    async def verify():
        async with server(lambda r: chat(*pad, "cli", "ck 88 62\n")) as http:
            llm = UnifiedDualModeLLM(LLMConfig(base_url=RELAY), http_client=http)
            chunks = [c async for c in llm.stream_quick_action(MESSAGES)]
            assert chunks == ["cli", "ck 88 62\n"]
            parser = QuickParser("点击按钮", bounds=(400, 300), selection_only=True)
            assert [c.verb for c in parser.feed("".join(chunks))] == ["click"]
            assert not parser.blocked

    asyncio.run(verify())


@pytest.mark.parametrize("text", ["\u200b", "\ufeff\u200b\r\n", " \u200b  "])
def test_marker_does_not_count_as_visible_content(text):
    async def verify():
        async with server(lambda r: chat(text, text)) as http:
            llm = UnifiedDualModeLLM(LLMConfig(base_url=RELAY), http_client=http)
            assert [c async for c in llm.stream_fast_action([])] == []
            assert llm.last_ttft_ms is None

    asyncio.run(verify())


def test_quoted_zero_width_content_is_not_modified_and_verbs_cannot_be_spliced():
    async def verify():
        data = ['\u200bflow ["fill","代号","', "\u200b", '蓝色"]\n']
        async with server(lambda r: chat(*data)) as http:
            llm = UnifiedDualModeLLM(LLMConfig(base_url=RELAY), http_client=http)
            assert "".join([s async for s in llm.stream_fast_action([])]) == 'flow ["fill","代号","\u200b蓝色"]\n'
            data[:] = ["\u200bcli", "\u200b", "ck 80 42\n"]
            parser = QuickParser("点击", selection_only=True, bounds=(200, 200))
            async for s in llm.stream_fast_action([]):
                assert not parser.feed(s)
            assert parser.blocked
            data[:] = ["\u200b", 'flow ["check","自动换行",true]\n']
            flow = FlowParser("勾选「自动换行」", bounds=(400, 300))
            assert [c.verb for part in [s async for s in llm.stream_fast_action([])] for c in flow.feed(part)] == [
                "flow"
            ]

    asyncio.run(verify())


def test_padded_json_and_rescue_preserve_text_inside_the_result():
    async def verify():
        data = iter(["\ufeff \u200b", '\u200b{"key":"\u200b"}', "\u200b{}"])
        async with server(
            lambda r: httpx.Response(200, json={"choices": [{"message": {"content": next(data)}}]})
        ) as http:
            llm = UnifiedDualModeLLM(LLMConfig(base_url=RELAY), http_client=http)
            assert json.loads((await llm.reflect_low_thinking(MESSAGES)).content) == {"key": "\u200b"}
            assert (await llm.read_screen_json(MESSAGES)).content == "{}"

    asyncio.run(verify())


@pytest.mark.parametrize("level", EFFORTS)
@pytest.mark.parametrize("base", [ROOT, RESPONSES, CHAT])
def test_terra_packets_cover_actions_questions_readback_and_reflection(monkeypatch, level, base):
    monkeypatch.setenv("OPENAI_API_KEY", DUMMY)
    for name in ("SKYDIVE_API_TOKEN", "SKYDIVE_DS_LLM_API_KEY", "SKYDIVE_LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    before = copy.deepcopy(MESSAGES)
    sent = []

    def handle(req):
        assert req.method == "POST"
        assert req.headers["Authorization"] == "Bearer " + DUMMY
        assert str(req.url) == (CHAT if base == CHAT else RESPONSES)
        body = json.loads(req.content)
        sent.append(body)
        assert not (
            {"temperature", "top_p", "max_tokens", "chat_template_kwargs", "thinking", "tools"} & body.keys()
        )
        expected = (
            ("low" if len(sent) == 4 else "none") if level == "auto" else "low" if level == "minimal" else level
        )
        if base == CHAT:
            assert body["reasoning_effort"] == expected and body["max_completion_tokens"] > 0
            assert "input" not in body and "max_output_tokens" not in body
            if body["stream"]:
                return chat("\u200bwait 120")
            assert body["response_format"] == {"type": "json_object"}
            assert "JSON" in body["messages"][0]["content"]
            return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})
        assert "messages" not in body and "max_completion_tokens" not in body and "stream_options" not in body
        assert body["store"] is False and body["max_output_tokens"] > 0
        assert body["reasoning"] == {"effort": expected}
        assert body["input"][-1]["content"] == [
            {"type": "input_text", "text": "Find the blue square."},
            {"type": "input_image", "image_url": PIXEL, "detail": "auto"},
        ]
        if not body["stream"]:
            assert body["text"] == {"format": {"type": "json_object"}}
            assert "JSON" in body["input"][0]["content"]
            return httpx.Response(200, json=completed("\u200b{}"))
        return sse(
            {"type": "response.created"},
            {"type": "response.reasoning_text.delta", "delta": "click 55 66\n"},
            {"type": "response.output_text.delta", "delta": "\u200b"},
            {"type": "response.output_text.delta", "delta": "wait "},
            {"type": "response.output_text.delta", "delta": "120"},
            {"type": "response.output_text.done", "text": "wait 120"},
            {"type": "response.completed", "response": completed("wait 120")},
            {"type": "response.output_text.delta", "delta": "click 55 66\n"},
        )

    async def verify():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            cfg = LLMConfig(base_url=base, model=MODEL, reasoning_effort=level)
            llm = UnifiedDualModeLLM(cfg, http_client=http)
            assert await llm.detect_max_model_len() is None
            assert await llm.prefill_cache(MESSAGES) == 0
            assert "".join([s async for s in llm.stream_quick_action(MESSAGES)]) == "wait 120"
            if base != CHAT:
                assert llm.last_usage["prompt_tokens"] == 123 and llm.last_usage["completion_tokens"] == 5
            assert "".join([s async for s in llm.for_session("aside").stream_fast_action(MESSAGES)]) == "wait 120"
            assert (await llm.read_screen_json(MESSAGES)).content == "{}"
            assert (await llm.reflect_low_thinking(MESSAGES)).content == "{}"
            assert len(sent) == 4

    asyncio.run(verify())
    assert before == MESSAGES


@pytest.mark.parametrize(
    "terminal", ["response.failed", "response.incomplete", "error", "response.refusal.delta", "eof", "broken"]
)
def test_responses_never_flush_unfinished_action_or_retry(terminal):
    sent = []

    def handle(req):
        sent.append(req.method)
        events = [{"type": "response.output_text.delta", "delta": "click 50 60"}]
        if terminal != "eof":
            events.append("bad data" if terminal == "broken" else {"type": terminal})
        return sse(*events)

    async def verify():
        async with server(handle) as http:
            llm = UnifiedDualModeLLM(LLMConfig(base_url=ROOT, model=MODEL), http_client=http)
            parser = QuickParser("点击", selection_only=True, bounds=(200, 200))
            with pytest.raises(ModelResponseError):
                async for s in llm.stream_fast_action(MESSAGES):
                    assert not parser.feed(s)
                parser.flush()
            assert sent == ["POST"]

    asyncio.run(verify())


def test_private_profile_environment_is_late_bound_and_never_saved(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", DUMMY)
    monkeypatch.setattr(model_profiles, "_user_openai_key", lambda: "")
    llm = LLMConfig(base_url=RELAY)
    state = {}
    model_profiles.activate(state, llm, {"url": ROOT, "dialect": "deepseek", "model": MODEL}, "", "Terra")
    assert model_profiles.lookup_key(state, llm, "", ROOT, "deepseek") == DUMMY
    assert model_profiles.backend_settings(state, llm)["token"] == DUMMY
    assert DUMMY not in repr(model_profiles.options(state, llm)) + repr(state)
    assert model_catalog.models_url(RESPONSES, "deepseek") == ROOT + "/models"
    monkeypatch.delenv("OPENAI_API_KEY")
    assert model_profiles.backend_settings(state, llm)["token"] == ""
    monkeypatch.setattr(model_profiles, "_user_openai_key", lambda: DUMMY)
    assert model_profiles.backend_settings(state, llm)["token"] == DUMMY
    assert model_profiles.lookup_key(state, llm, "", ROOT, "deepseek") == DUMMY
    assert model_profiles.lookup_key(state, llm, "", RELAY, "deepseek") == ""
    assert DUMMY not in repr(state)


@pytest.mark.parametrize(
    "url",
    [
        RELAY,
        "https://api.openai.com.invalid/v1",
        "https://api.openai.com@invalid.test/v1",
        "http://api.openai.com/v1",
        "https://api.openai.com:8010/v1",
        "https://api.openai.com/v1/other",
        "https://api.openai.com/v1?foo=bar",
    ],
)
def test_openai_environment_key_stays_on_its_origin(monkeypatch, tmp_path, url):
    monkeypatch.setenv("OPENAI_API_KEY", DUMMY)
    for n in (
        "SKYDIVE_API_TOKEN",
        "SKYDIVE_LLM_API_KEY",
        "SKYDIVE_DS_LLM_API_KEY",
        "SKYDIVE_TTS_API_KEY",
        "SKYDIVE_TTS_TOKEN",
    ):
        monkeypatch.delenv(n, raising=False)
    assert LLMConfig(base_url=url).api_key() != DUMMY
    assert TTSConfig(endpoint=url).api_key() != DUMMY
    assert model_profiles.lookup_key({}, LLMConfig(), "", url, "deepseek") == ""
    assert model_profiles.backend_settings({"url": url, "dialect": "deepseek"}, LLMConfig()).get("token") != DUMMY
    config = tmp_path / "empty.toml"
    config.write_text("", encoding="utf8")
    assert load_config(config).llm.api_key_value != DUMMY


@pytest.mark.parametrize(
    "param,cause",
    [
        ("max_tokens", "output_limit"),
        ("temperature", "sampling"),
        ("reasoning.effort", "reasoning"),
        ("other", "http"),
    ],
)
def test_provider_failure_keeps_cause_only(param, cause):
    calls = []

    def reply(req):
        calls.append(req.method)
        return httpx.Response(400, json={"error": {"param": param, "message": "private server content"}})

    async def verify():
        async with server(reply) as http:
            llm = UnifiedDualModeLLM(LLMConfig(base_url=ROOT, model=MODEL, api_key_value=DUMMY), http_client=http)
            for kind in ("stream", "json"):
                with pytest.raises(ModelResponseError) as error:
                    if kind == "stream":
                        _ = [text async for text in llm.stream_fast_action(MESSAGES)]
                    else:
                        await llm.read_screen_json(MESSAGES)
                assert error.value.cause == cause and error.value.status == 400
                assert "private server content" not in str(error.value)
        assert calls == ["POST", "POST"]

    asyncio.run(verify())
