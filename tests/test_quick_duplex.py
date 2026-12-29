"""Duplex interlocks use synthetic PCM, a fake slow model and dry-run input only."""

import asyncio
import io
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from PIL import Image

from skydive_agent.actions.executor import DryRunExecutor
from skydive_agent.agent.duplex import is_stop_request
from skydive_agent.agent.runtime import SkyDiveRuntime
from skydive_agent.api.skydive_session import MEDIA_HEADER, SkydiveAppSession
from skydive_agent.audio.asr import MockASR
from skydive_agent.audio.vad import SileroVAD
from skydive_agent.config import AppConfig, VADConfig
from skydive_agent.types import ScreenFrame

SILENCE = bytes(1024)
TONE = b"\x00\x15" * 512


@pytest.mark.parametrize(
    "text", ["停", "停一下。", "先别点了！", "暂停操作", "取消当前任务", "Stop!", "Please stop", "等一下"]
)
def test_stop(text):
    assert is_stop_request(text)


@pytest.mark.parametrize(
    "text",
    [
        "不要停",
        "停止播放音乐",
        "点击停止按钮",
        "我想取消订单",
        "说停一下",
        "停止，然后选择右边",
        "金?",
        "don't stop",
        "stop the video",
    ],
)
def test_not_a_stop(text):
    assert not is_stop_request(text)


def test_lookback_limits_and_reset():
    vad = SileroVAD(VADConfig(start_ms=64, hangover_ms=64), prob_fn=lambda x: float(x == TONE))
    vad.lookback_ms = 64
    marker = b"\x01\x00" * 512
    vad.feed(marker * 3)
    assert len(vad._pre_roll) == len(marker) * 2
    vad.reset()
    start, _, end = vad.feed(SILENCE + TONE * 2 + SILENCE * 2)
    assert start.kind == "speech_start" and start.duration_ms == 64
    assert start.pcm == SILENCE + TONE * 2
    assert end.kind == "speech_end" and end.duration_ms == 128
    assert end.pcm == start.pcm + SILENCE * 2
    assert vad.feed(TONE * 2)[0].pcm == TONE * 2
    vad.reset()
    assert not vad.in_speech and not vad._pre_roll and not vad._utterance


class SlowModel:
    last_ttft_ms = 0

    def __init__(self):
        self.last_usage = {}
        self.started = asyncio.Event()
        self.ready = asyncio.Event()
        self.released = asyncio.Event()
        self.closed = asyncio.Event()
        self.calls = []

    async def stream_fast_action(self, messages):
        self.calls.append(messages)
        self.started.set()
        try:
            await self.ready.wait()
            yield "click 12 34\n"
            self.released.set()
            await asyncio.Event().wait()
        finally:
            self.closed.set()

    async def aclose(self):
        pass


async def message(sess, kind, **data):
    await sess.handle_json(json.dumps({"type": kind, "data": data}))


def audio(payload):
    return MEDIA_HEADER.pack(2, 0.0, 1) + payload


@asynccontextmanager
async def session(tmp_path, *, duplex=True, live=True):
    cfg = AppConfig(vad=VADConfig(backend="energy", start_ms=40, hangover_ms=100))
    cfg.context.runs_dir = str(tmp_path)
    cfg.agent.auto_capture_screen = False
    cfg.agent.device_target = "windows"
    cfg.agent.dry_run = True
    cfg.agent.proactive_screen_watch = False
    blob = io.BytesIO()
    Image.new("RGB", (320, 180), "#125599").save(blob, "JPEG")
    frame = ScreenFrame(blob.getvalue(), 320, 180)
    model = SlowModel()
    base = SkyDiveRuntime(
        cfg, asr=MockASR(), llm=model, executor=DryRunExecutor(), frame_provider=lambda _: frame
    )
    sess = SkydiveAppSession(None, base)
    events = []

    async def collect(kind, **data):
        events.append((kind, data))

    sess.emit = collect
    caps = ["action_wait", "fresh_frame"]
    if duplex:
        caps.append("duplex_control")
    await message(sess, "session.create", mode="dry-run", live=live, capabilities=caps)
    sess.latest_app_frame = frame
    rt = sess.runtime
    rt.executor = DryRunExecutor()
    try:
        yield sess, rt, model, events
    finally:
        sess._discard_pending_speech()
        await rt.stop_current(reason="shutdown")
        await rt.aclose()
        await base.aclose()


async def busy(sess, model):
    await sess._start_task("choose the left item", source="text")
    await asyncio.wait_for(model.started.wait(), 2.0)


async def final_jobs(sess):
    await asyncio.wait_for(asyncio.gather(*sess._asr_tasks, return_exceptions=True), 2.0)
    await asyncio.sleep(0)


def test_no_six_second_auto_resume_or_tts_while_talking(tmp_path, monkeypatch):
    async def run():
        async with session(tmp_path) as (sess, rt, model, events):
            await busy(sess, model)
            sess._tts_client_speaking = True
            original = sess.emit

            async def intercept(kind, **kw):
                if kind == "tts.stop":
                    assert not rt._resume_event.is_set()
                await original(kind, **kw)

            sess.emit = intercept
            await sess.handle_binary(audio(TONE * 6))
            assert not rt._resume_event.is_set()
            assert any(k == "tts.stop" for k, _ in events)
            # Fast-forward the former six-second timeout, leaving all other deadlines untouched.
            actual_wait = asyncio.wait_for

            async def fast_forward(aw, timeout):
                return await actual_wait(aw, 0.001 if timeout == 6.0 else timeout)

            monkeypatch.setattr(asyncio, "wait_for", fast_forward)
            model.ready.set()
            await actual_wait(model.released.wait(), 1.0)
            await asyncio.sleep(0.025)
            assert not rt._resume_event.is_set() and not rt.executor.executed
            await message(sess, "live.stop")
            assert rt.is_idle and model.closed.is_set() and not rt.executor.executed

    asyncio.run(run())


def test_pause_between_emit_and_executor(tmp_path):
    async def run():
        async with session(tmp_path) as (sess, rt, model, _):
            paused = asyncio.Event()

            async def hook(ev):
                if ev.type == "action.emit":
                    rt.set_soft_pause(True)
                    paused.set()

            rt.on_event(hook)
            await busy(sess, model)
            model.ready.set()
            await asyncio.wait_for(paused.wait(), 2.0)
            await asyncio.sleep(0)
            assert not rt.executor.executed
            await message(sess, "computer.input.nack", scope="replace", control_revision=7)
            assert not rt.executor.executed and model.closed.is_set()

    asyncio.run(run())


def test_newest_voice_wins_even_when_cancel_is_ignored(tmp_path):
    async def run():
        async with session(tmp_path) as (sess, rt, _model, events):
            started, release = asyncio.Event(), asyncio.Event()
            goals = []

            async def transcribe(pcm, rate):
                if pcm == b"old":
                    started.set()
                    try:
                        await release.wait()
                    except asyncio.CancelledError:
                        await release.wait()
                return SimpleNamespace(text="left" if pcm == b"old" else "right", elapsed_ms=1)

            async def record(goal, **kw):
                goals.append(goal)

            sess._start_task = record
            rt.asr.transcribe = transcribe
            sess._spawn_asr_job(b"old")
            await started.wait()
            sess._spawn_asr_job(b"new")
            await asyncio.sleep(0)
            release.set()
            await final_jobs(sess)
            assert goals == ["right"] and sess._asr_in_flight == 0
            assert [d["text"] for k, d in events if k == "live.transcript"] == goals

    asyncio.run(run())


def test_typed_replacement_cancels_asr_and_discards_utterance_tail(tmp_path):
    async def run():
        async with session(tmp_path) as (sess, rt, _model, _events):
            goals = []

            async def record(goal, **kw):
                goals.append(goal)
                rt.set_soft_pause(False)

            async def transcribe(pcm, rate):
                return SimpleNamespace(text="new voice", elapsed_ms=1)

            sess._start_task = record
            rt.asr.transcribe = transcribe
            await sess.handle_binary(audio(TONE * 6))
            assert rt.vad.in_speech
            await message(sess, "input.text.append", text="typed")
            assert sess._ignore_voice_tail
            await sess.handle_binary(audio(TONE * 6))
            await sess.handle_binary(audio(SILENCE * 10))
            await final_jobs(sess)
            assert goals == ["typed"] and not sess._ignore_voice_tail
            await sess.handle_binary(audio(TONE * 6))
            await sess.handle_binary(audio(SILENCE * 10))
            await final_jobs(sess)
            assert goals == ["typed", "new voice"]

    asyncio.run(run())


@pytest.mark.parametrize("utterance", ["停。", "先停一下", "STOP!", "", None])
def test_final_stop_or_failed_recognition_never_dispatches(tmp_path, utterance):
    async def run():
        async with session(tmp_path) as (sess, rt, model, events):
            await busy(sess, model)

            async def transcribe(pcm, rate):
                if utterance is None:
                    raise OSError("fixture")
                return SimpleNamespace(text=utterance, elapsed_ms=1)

            rt.asr.transcribe = transcribe
            await sess.handle_binary(audio(TONE * 6))
            assert not rt._resume_event.is_set()
            model.ready.set()
            await model.released.wait()
            await sess.handle_binary(audio(SILENCE * 10))
            await final_jobs(sess)
            assert rt.is_idle and not rt.executor.executed and model.closed.is_set()
            assert sess.live_on and sess._watch_paused_by_escape
            assert len(model.calls) == 1
            assert any(k == "live.unclear" for k, _ in events) == (not utterance)
            assert all(d.get("outcome") != "error" for k, d in events if k == "task.updated")

    asyncio.run(run())


def test_partial_never_acts_and_benign_filler_can_release(tmp_path):
    async def run():
        async with session(tmp_path) as (sess, rt, model, events):
            await busy(sess, model)
            attempts = []

            async def forbidden(prompt, **kw):
                attempts.append(prompt)

            async def transcribe(pcm, rate):
                return SimpleNamespace(text="打开计算器" if pcm == b"partial" else "嗯", elapsed_ms=1)

            rt.asr.transcribe = transcribe
            rt.submit_partial_speech = forbidden
            rt.cfg.agent.early_action_on_partial = True
            await sess.handle_binary(audio(TONE * 6))
            sess._spawn_partial_asr_job(b"partial", sess._utterance_gen)
            await sess._partial_asr_task
            await asyncio.sleep(0)
            assert any(k == "live.transcript" and not d["final"] for k, d in events)
            assert not attempts and not rt._resume_event.is_set()
            await sess.handle_binary(audio(SILENCE * 10))
            await final_jobs(sess)
            assert rt._resume_event.is_set() and not model.closed.is_set()

    asyncio.run(run())


def test_replacement_ack_is_a_barrier_not_a_failure(tmp_path):
    async def run():
        async with session(tmp_path) as (sess, rt, model, events):
            await busy(sess, model)
            await message(sess, "computer.input.nack", scope="replace", control_revision=3)
            assert events[-1] == ("input.interrupted", {"control_revision": 3})
            assert model.closed.is_set() and rt.is_idle and not rt.executor.executed
            last = [d for k, d in events if k == "task.updated"][-1]
            assert last["state"] == "stopped" and last["outcome"] == "superseded"
            assert "user_cancelled_notice" not in str(rt.memory.messages())

    asyncio.run(run())


def test_old_clients_do_not_opt_in(tmp_path):
    async def run():
        async with session(tmp_path, duplex=False) as (sess, rt, _model, events):
            assert not rt.duplex_control
            await message(sess, "computer.input.nack", scope="user")
            assert not any(k == "input.interrupted" for k, _ in events)

    asyncio.run(run())


@pytest.mark.parametrize("suffix", ["silence", "noise", "more", "stop"])
def test_speculative_local_decode_is_only_a_candidate(suffix):
    from skydive_agent.agent.duplex import LocalEndpoint
    from skydive_agent.audio.asr import LocalSenseVoiceASR

    async def run():
        calls = []

        class FakeLocal(LocalSenseVoiceASR):
            def __init__(self):
                pass

            async def transcribe(self, pcm, rate):
                calls.append(pcm)
                return SimpleNamespace(text="selection", elapsed_ms=42)

        vad = SileroVAD(VADConfig(start_ms=64, hangover_ms=300), prob_fn=lambda x: float(x == TONE))
        vad.feed(TONE * 4 + SILENCE * 6)
        endpoint = LocalEndpoint()
        endpoint.prepare(vad, MockASR())
        assert endpoint.job is None
        endpoint.prepare(vad, FakeLocal())
        endpoint.prepare(vad, FakeLocal())
        await asyncio.sleep(0)
        assert len(calls) == 1
        tail = SILENCE * 4
        if suffix == "more":
            tail = TONE * 2 + SILENCE * 10
        if suffix == "noise":
            tail = b"\xff\x07" * 512 + SILENCE * 3
        if suffix == "stop":
            endpoint.clear()
        full = vad.feed(tail)[-1]
        assert full.kind == "speech_end"
        task = endpoint.take(full.pcm)
        if suffix == "silence":
            assert (await task).text == "selection" and calls[0] == full.pcm
        else:
            assert task is None
        assert not endpoint.take(full.pcm)

    asyncio.run(run())


def test_local_short_veto_cannot_substitute_a_different_action():
    from skydive_agent.agent.duplex import recheck_short_stop
    from skydive_agent.audio.asr import LocalSenseVoiceASR

    async def run():
        calls = []

        class FakeLocal(LocalSenseVoiceASR):
            def __init__(self):
                pass

            async def transcribe(self, pcm, rate):
                calls.append(len(pcm))
                return SimpleNamespace(text=self.answer)

        fake = FakeLocal()
        vad = SileroVAD(VADConfig(hangover_ms=300), prob_fn=lambda x: 0)
        result = SimpleNamespace(text="庭下。")
        pcm = TONE * 10 + SILENCE * 10
        fake.answer = "打开信箱"
        assert (await recheck_short_stop(fake, vad, pcm, result)) is result
        fake.answer = "停下。"
        assert (await recheck_short_stop(fake, vad, pcm, result)).text == "停下。"
        assert calls == [len(pcm) - 3072] * 2
        assert (await recheck_short_stop(MockASR(), vad, pcm, result)) is result
        result.text = "停止播放"
        assert (await recheck_short_stop(fake, vad, pcm, result)) is result
        assert len(calls) == 2

    asyncio.run(run())


def test_interim_asr_cannot_start_a_model_after_text_override(tmp_path):
    async def run():
        async with session(tmp_path) as (sess, rt, model, events):
            await busy(sess, model)
            started = asyncio.Event()

            async def stale(_pcm, _rate):
                started.set()
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    return SimpleNamespace(text="stale instruction", elapsed_ms=50)

            rt.asr.transcribe = stale
            sess._spawn_asr_job(b"pending")
            await started.wait()
            await message(sess, "computer.input.nack", scope="replace", control_revision=4)
            await final_jobs(sess)
            assert not any(k == "live.transcript" for k, d in events)
            assert not rt.executor.executed and len(model.calls) == 1 and rt.is_idle

    asyncio.run(run())


@pytest.mark.parametrize(
    "goal,enabled,short",
    [
        ("打开浏览器", True, True),
        ("打开浏览器", False, False),
        ("改成打开右边的浏览器", True, False),
        ("再打开这个文档", True, False),
        ("对比刚才的窗口", True, False),
        ("删除记录", True, False),
    ],
)
def test_live_only_shortens_the_first_independent_request(tmp_path, goal, enabled, short):
    async def run():
        async with session(tmp_path) as (sess, rt, model, _events):
            calls = []

            async def quick(messages):
                calls.append("light")
                async for token in model.stream_fast_action(messages):
                    yield token

            model.stream_quick_action = quick
            for i in range(4):
                rt.memory.append_user(f"history item {i}", frame=sess.latest_app_frame)
                rt.memory.append_assistant("noop")
            await message(sess, "client.state", duplex_fast=enabled)
            await sess._start_task(goal, source="voice")
            await asyncio.wait_for(model.started.wait(), 2.0)
            assert bool(calls) == short
            sent = model.calls[0]

            def images(msgs):
                return sum(
                    1
                    for m in msgs
                    if isinstance(m["content"], list)
                    for p in m["content"]
                    if p.get("type") == "image_url"
                )

            assert images(sent) == (1 if short else 5)
            assert "history item 0" in str(sent)
            assert images(rt.memory.messages()) == 5
            assert "nav " not in str(sent[0]["content"]).lower()

    asyncio.run(run())


@pytest.mark.parametrize("verb", ["drag", "double_click", "hotkey", "type"])
def test_mid_command_cancellation_releases_keys_and_mouse(monkeypatch, verb):
    from skydive_agent.actions import windows_executor as w
    from skydive_agent.types import ActionCommand

    bounds = (0, 0, 640, 400)
    desktop = w.WindowsExecutor()
    captured = []
    monkeypatch.setattr(w, "enable_windows_dpi_awareness", lambda: None)
    monkeypatch.setattr(w, "check_windows_uipi_target", lambda *a: (True, ""))
    monkeypatch.setattr(w, "get_windows_virtual_bounds", lambda: bounds)
    monkeypatch.setattr(desktop, "_resolve_target_bounds", lambda frame: bounds)
    monkeypatch.setattr(desktop, "_send_inputs", lambda events: captured.append(events))
    monkeypatch.setattr(desktop, "_move_abs", lambda *a: None)
    desktop.input_cancelled = lambda: bool(captured)
    args = {
        "x1": 20,
        "y1": 22,
        "x2": 31,
        "y2": 36,
        "x": 20,
        "y": 22,
        "keys": ["ctrl", "v"],
        "text": "input" * 300,
    }
    with pytest.raises(InterruptedError, match="superseded"):
        desktop._exec_win32_sync(ActionCommand(verb=verb, args=args, raw=verb), None)
    if verb == "hotkey":
        assert len(captured) == 2
        original, released = captured[0][0].u.ki, captured[1][0].u.ki
        assert original.wVk == released.wVk and released.dwFlags & w.KEYEVENTF_KEYUP
    elif verb == "drag":
        assert [e[0].u.mi.dwFlags for e in captured] == [w.MOUSEEVENTF_LEFTDOWN, w.MOUSEEVENTF_LEFTUP]
    elif verb == "double_click":
        assert len(captured) == 1 and len(captured[0]) == 2
    else:
        assert len(captured) == 1 and len(captured[0]) == 64


@pytest.mark.parametrize("final_first", [False, True])
def test_voice_after_enter_wins_even_if_screenshot_finishes_last(tmp_path, final_first):
    async def run():
        async with session(tmp_path) as (sess, rt, _, events):
            goals = []

            async def start(goal, **_):
                goals.append(goal)

            async def decode(*_):
                return SimpleNamespace(text="new voice", elapsed_ms=6)

            rt.asr.transcribe = decode
            sess._start_task = start
            await message(sess, "computer.input.nack", scope="replace", control_revision=5)
            await sess.handle_binary(audio(TONE * 6))
            await sess.set_label("Working", "Waiting")
            assert sess.status_label == "Hearing"
            if final_first:
                await sess.handle_binary(audio(SILENCE * 10))
                await final_jobs(sess)
            await message(sess, "input.text.append", text="old typed", control_revision=5)
            if not final_first:
                await sess.handle_binary(audio(SILENCE * 10))
                await final_jobs(sess)
            assert goals == ["new voice"]
            assert ("input.withdrawn", {"control_revision": 5}) in events

    asyncio.run(run())


def test_socket_keeps_receiving_voice_during_win32_input(monkeypatch):
    import queue
    import sys
    import threading
    from pathlib import Path
    from unittest.mock import Mock

    import websockets

    win_dir = Path(__file__).resolve().parents[1] / "windows"
    monkeypatch.syspath_prepend(str(win_dir))
    monkeypatch.syspath_prepend(str(win_dir / "quick"))
    import transport

    win = transport.ms
    client = transport.Client.__new__(transport.Client)
    client.ws_url = "ws://test.invalid/v1/session"
    client.ui_queue, client.stop_flag = queue.Queue(), threading.Event()
    client.screen_w, client.screen_h = 640, 400
    client.display_target = "auto"
    client.control_hold = client.voice_hold = client.live_on = False
    client.control_revision = 0
    client.navigation = None
    client.tts_player = Mock()
    client._hydrate_saved_settings_to_backend = client._sync_runtime_config_from_backend = Mock()
    client.max_edge, client.jpeg_quality = 680, 60
    client.allow_navigation = False
    received = []

    async def run():
        started = asyncio.Event()
        finished = asyncio.Event()

        async def execute(cmd, frame):
            started.set()
            for _ in range(30):
                if client.input_blocked():
                    break
                await asyncio.sleep(0.005)
            return SimpleNamespace(
                ok=not client.input_blocked(), error="superseded" if client.input_blocked() else None
            )

        client.executor = SimpleNamespace(execute=execute)

        class Socket:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                client.stop_flag.set()

            async def send(self, s):
                ev = json.loads(s)
                if ev["type"] == "computer.command.results":
                    received.extend(ev["data"]["results"])
                    finished.set()

            async def __aiter__(self):
                yield json.dumps(
                    {
                        "type": "computer.commands",
                        "data": {
                            "cmds": [
                                {"cmd_id": "1", "line": 'type "synthetic"'},
                                {"cmd_id": "2", "line": 'type "do not dispatch"'},
                            ]
                        },
                    }
                )
                await started.wait()
                yield json.dumps({"type": "live.activity", "data": {"who": "user", "active": True}})
                await finished.wait()
                yield json.dumps({"type": "live.activity", "data": {"who": "user", "active": False}})

        monkeypatch.setattr(websockets, "connect", lambda *a, **kw: Socket())
        monkeypatch.setitem(sys.modules, "sounddevice", None)
        monkeypatch.setattr(win, "_ensure_loopback_no_proxy", lambda: None)
        monkeypatch.setattr(
            win, "capture_windows_screen", Mock(side_effect=AssertionError("real screens disabled"))
        )
        await asyncio.wait_for(client._network_main(), timeout=2.0)

    asyncio.run(run())
    assert [(r["cmd_id"], r["error"]) for r in received] == [("1", "superseded"), ("2", "superseded")]
    assert not client.voice_hold
    client.tts_player.stop.assert_called_once()
