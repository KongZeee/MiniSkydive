"""Offline tests for read-only replies and Windows task identity."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from skydive_agent.actions.executor import DryRunExecutor
from skydive_agent.agent.quick_flow import Receipts
from skydive_agent.agent.quick_reply import ScreenAnswer, screen_question
from skydive_agent.agent.runtime import SkyDiveRuntime
from skydive_agent.api.skydive_session import _SkydiveWireExecutor
from skydive_agent.audio.asr import MockASR
from skydive_agent.config import AppConfig, VADConfig
from skydive_agent.types import ActionCommand, ActionResult, ScreenFrame


@pytest.mark.parametrize(
    "question",
    [
        "屏幕上项目的状态是什么？只回答当前状态文字。",
        "解释一下这个窗口里的数字",
        "What is on my screen?",
        "Describe this screenshot",
    ],
)
def test_current_screen_question(question):
    assert screen_question(question)


@pytest.mark.parametrize(
    "request_text",
    [
        "这个窗口是什么应用，再点击退出",
        "当前页面写了什么，然后保存到文档",
        "屏幕上哪个按钮能关闭它？请圈出",
        "屏幕上和之前相比有什么变化？",
        "What is on screen and then select it",
        "看到屏幕了吗？帮我查明天的天气",
        "这个窗口什么内容？把它放大一点",
        "What's on screen? Launch the editor.",
        "请告诉我今天几号",
        "打开浏览器",
    ],
)
def test_never_substitute_text_for_an_action_or_history(request_text):
    assert not screen_question(request_text)


def test_answer_never_executes_model_or_screen_text():
    reply = ScreenAnswer()
    for delta in ('click 1 2\nflow ["press",', '"submit","done"]\n', 'open_app "Notepad"'):
        assert not reply.feed(delta)
    speech, finish = reply.flush()
    assert (speech.verb, finish.verb) == ("say", "done")
    assert "\n" not in speech.raw and "open_app" in speech.args["text"]
    think = ScreenAnswer()
    think.feed("<think>private</think>Visible")
    assert not think.preview() and think.flush()[0].args["text"] == "Visible"


def test_read_only_runtime_streams_before_answer_finishes(tmp_path):
    async def run():
        cfg = AppConfig(vad=VADConfig(backend="energy"))
        cfg.agent.device_target = "windows"
        cfg.agent.dry_run = cfg.agent.auto_capture_screen = cfg.agent.proactive_screen_watch = False
        cfg.context.runs_dir = str(tmp_path)
        cfg.context.persistent_desktop_memory = cfg.context.restore_recent_memory = False
        commands, previews = [], []

        async def stream(messages):
            assert len(messages) == 2 and "plain text" in messages[0]["content"]
            yield "当前"
            assert previews == ["当前"] and not commands
            yield "状态是未生成"

        async def execute(cmd, _):
            commands.append(cmd)
            return ActionResult(cmd, ok=True)

        async def event(ev):
            if ev.type == "quick.caption":
                previews.append(ev.data["text"])

        async def close():
            pass

        def shot(seq):
            return ScreenFrame(b"test-image", 320, 256, seq=seq)

        executor = DryRunExecutor()
        executor.execute = execute
        llm = SimpleNamespace(last_usage={}, last_ttft_ms=4, stream_fast_action=stream, aclose=close)
        rt = SkyDiveRuntime(
            cfg,
            llm=llm,
            asr=MockASR(),
            executor=executor,
            frame_provider=shot,
            fresh_frame_provider=shot,
            pull_after_wait=lambda: True,
        )
        rt.track_action_wait = rt.duplex_control = rt.quick_flow = rt.guarded_navigation = True
        rt.on_event(event)
        try:
            result = await rt.submit_text("屏幕上的项目状态是什么？")
            assert result["status"] == "completed"
            assert [c.verb for c in commands] == ["say", "done"]
            assert commands[0].args["text"] == "当前状态是未生成"
            commands.clear()
            previews.clear()
            result = await rt.submit_text("屏幕上项目代号是什么？")
            assert result["status"] == "completed"
            assert [c.verb for c in commands] == ["say", "done"]
        finally:
            await rt.aclose()

    asyncio.run(run())


def owner():
    config = AppConfig(vad=VADConfig(backend="energy"))
    config.agent.device_target = "windows"
    config.agent.dry_run = False
    rt = SimpleNamespace(
        cfg=config,
        quick_flow=True,
        guarded_navigation=True,
        wait_for_dispatch=AsyncMock(),
        llm=SimpleNamespace(last_ttft_ms=1),
    )
    session = SimpleNamespace(
        mode="drive",
        runtime=rt,
        base_runtime=rt,
        _active_task_id="T5",
        display_id="primary",
        client_capabilities={"quick_launch_ack_v1"},
        _resolved_target=lambda: "windows",
        _should_pull_after_wait=lambda: True,
        latest_app_seq=3,
        latest_app_frame=ScreenFrame(b"preview", 640, 400, seq=3),
        next_cmd_id=lambda: "C7",
        emit=AsyncMock(),
        set_label=AsyncMock(),
        consume_asr_elapsed_ms=lambda: None,
        request_cmd=AsyncMock(return_value={"ok": True}),
    )
    ex = _SkydiveWireExecutor(session)
    ex._local_executor = lambda: pytest.fail("unexpected local execution")
    return session, ex


@pytest.mark.parametrize("verb, text", [("open_app", "Notepad"), ("open_url", "https://example.org")])
@pytest.mark.parametrize(
    "ack, error",
    [
        ({"ok": True}, None),
        (None, "launch_unverified"),
        ({"ok": False, "error": "no_frame_mapping"}, "launch_unverified"),
        ({"ok": False, "error": "desktop_taken_over"}, "desktop_taken_over"),
    ],
)
def test_owned_launch_is_single_dispatch_even_when_confirmation_is_lost(verb, text, ack, error):
    session, ex = owner()
    session.request_cmd.return_value = ack
    result = asyncio.run(ex.execute(ActionCommand(verb, {"text": text}, f'{verb} "{text}"'), None))
    assert result.ok == (error is None) and result.error == error
    session.request_cmd.assert_awaited_once_with(
        "C7",
        {
            "cmd_id": "C7",
            "flow_task": "T5",
            "mode": "drive",
            "launch": [verb, text],
        },
        timeout=8.0,
    )


def test_inactive_or_replaced_owner_cannot_confirm_a_launch():
    session, ex = owner()
    cmd = ActionCommand("open_app", {"text": "Calculator"}, 'open_app "Calculator"')
    session._active_task_id = None
    assert not asyncio.run(ex.execute(cmd, None)).ok
    session.request_cmd.assert_not_awaited()

    async def change_owner(*a, **kw):
        session._active_task_id = "T6"
        return {"ok": True}

    session._active_task_id = "T5"
    session.request_cmd.side_effect = change_owner
    assert not asyncio.run(ex.execute(cmd, None)).ok


def test_legacy_client_still_uses_original_launch_path():
    session, ex = owner()
    session.client_capabilities.clear()
    cmd = ActionCommand("open_app", {"text": "Calculator"}, 'open_app "Calculator"')
    execute = AsyncMock(return_value=ActionResult(cmd, ok=True))
    ex._local_executor = lambda: SimpleNamespace(execute=execute)
    assert asyncio.run(ex.execute(cmd, None)).ok
    session.request_cmd.assert_not_awaited()
    execute.assert_awaited_once()


@pytest.mark.parametrize(
    "cmd",
    [
        ActionCommand("nav", {"text": "Test"}, 'nav "Test"'),
        ActionCommand("press", {"keys": ["tab"]}, "press tab"),
    ],
)
def test_prior_task_id_is_used_for_wire_actions(cmd):
    session, ex = owner()
    assert asyncio.run(ex.execute(cmd, session.latest_app_frame)).ok
    assert session.request_cmd.await_args.args[1]["flow_task"] == "T5"


@pytest.mark.parametrize("error", ["no_frame_mapping", "accessibility_not_granted"])
def test_owned_client_cannot_replay_rejected_press_via_server(error):
    session, ex = owner()
    session.request_cmd.return_value = {"ok": False, "error": error}
    result = asyncio.run(ex.execute(ActionCommand("press", {"keys": ["tab"]}, "press tab"), session.latest_app_frame))
    assert not result.ok and result.error == error
    session.request_cmd.assert_awaited_once()


@pytest.mark.parametrize("verb", ["click", "type", "nav", "hotkey", "mouse_down", "drag"])
def test_owned_client_cannot_fall_back_to_old_frame_on_disconnect(verb):
    session, ex = owner()
    stale = session.latest_app_frame
    session.latest_app_frame = None
    result = asyncio.run(ex.execute(ActionCommand(verb, {}, verb), stale))
    assert not result.ok and result.error == "no_frame_mapping"
    session.request_cmd.assert_not_awaited()


def test_unsent_press_does_not_complete_a_task():
    receipts = Receipts()
    assert not receipts.accept(["press", "预览", "成功"], {"status": "verified", "sent": False})
    assert not receipts.covered("点击「预览」并等待「成功」")
