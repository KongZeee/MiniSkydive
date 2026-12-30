"""Local protocol fixtures. No model, desktop capture or audio device is required."""

import asyncio
import base64
import json
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import websockets

from windows.quick import llada_live as live

READY = {"type": "ready", "chunk_ms": 400, "sample_rate": 16000}
WEB = {**READY, "delegation_mode": "preview", "preview_only": True}


def test_local_detector_rejects_a_spike_and_holds_after_two_frames():
    import numpy as np

    detector = live.SpeechDetector()
    voiced = np.tile(np.array([-.04, .04], dtype="<f4"), 160)
    quiet = np.zeros_like(voiced)
    assert [detector.feed(f) for f in (voiced, quiet, voiced, voiced)] == [None, None, None, "on"]
    assert all(detector.feed(quiet) is None for _ in range(14))
    assert detector.feed(quiet) == "off"


@pytest.mark.parametrize("cancel", [True, False])
def test_onset_holds_a_local_worker_until_matching_release_or_stop(cancel):
    gate = live.SpeechGate()
    stop = live.LocalStop(gate)
    first = gate.hold()
    started = threading.Event()
    result = []

    def operation():
        started.set()
        result.append(stop.wait(.001))

    worker = threading.Thread(target=operation, daemon=True)
    worker.start()
    assert started.wait(1)
    second = gate.hold()
    assert not gate.release(first)
    assert not stop.is_set()  # Qt owner can still cancel.
    worker.join(.05)
    assert worker.is_alive() and gate.blocked and not result
    if cancel:
        stop.set()
    else:
        assert gate.release(second)
    worker.join(1)
    assert result == [cancel]


def test_live_call_freezes_before_notifying_qt_and_stamps_turns(monkeypatch):
    gate = live.SpeechGate()
    notifications = []

    async def speak(stream, url):
        stream.voice("on")
        stream.voice("off")
        stream.sent = 1
        stream.receive_event({"type": "chunk", "state": "response", "seq": 0, "delegations": ["go"]}, True)
        stream.voice("on")

    monkeypatch.setattr(live.Conversation, "run", speak)
    signal = SimpleNamespace(emit=lambda k, v: notifications.append((gate.blocked, v[2], v[-1])))
    call = live.LiveCall(live.WEB_URL, False, signal, gate)
    call.thread.start()
    call.thread.join(2)
    assert notifications[:3] == [(True, "onset", 1), (True, "goal", 1), (True, "onset", 2)]
    assert not gate.release(1) and gate.blocked


def test_voice_and_typing_both_supersede_buffered_goals_on_the_same_socket():
    out = []
    call = live.Conversation(lambda k, v: out.append((k, v)))
    call.sent = 4
    call.voice("on")
    msg = {"type": "chunk", "state": "response", "delegations": ["old"]}
    call.receive_event({**msg, "seq": 1}, True)
    call.voice("off")
    call.receive_event({**msg, "seq": 3}, True)
    call.receive_event({"type": "text", "text": "late", "turn_eos": True}, True)
    call.cut()
    call.sent = 5
    call.receive_event({**msg, "seq": 4}, True)
    call.voice("on")
    call.sent = 6
    call.voice("off")
    call.receive_event({**msg, "seq": 5, "delegations": ["new"]}, True)
    assert out == [("onset", None), ("onset", None), ("goal", (5, "new"))]


@pytest.mark.parametrize("finish", ["turn_eos", "listen", "timeout"])
def test_progressing_dialogue_can_outlast_the_no_decision_timeout(finish):
    events = []
    call = live.Conversation(lambda k, v: events.append(k))
    call.voice("on")
    call.voice("off")
    call.sent = 30
    for seq in range(20):
        state = "silence" if finish == "timeout" else "response"
        call.receive_event({"type": "chunk", "state": state, "seq": seq}, True)
        if state == "response":
            call.receive_event({"type": "text", "text": "字", "turn_eos": seq == 19 and finish == "turn_eos"}, True)
    call.receive_event({"type": "chunk", "state": "listen", "seq": 20}, True)
    if finish == "timeout":
        call.receive_event({"type": "chunk", "state": "response", "seq": 21, "delegations": ["stale"]}, True)
        assert events == ["onset", "unclear"]
    else:
        assert events.count("conversation") == 1 and events[-1] == "conversation"
        assert "unclear" not in events


@pytest.mark.parametrize(("text", "decision"), [
    ("好的，先停下来。", "halt"), ("已停止当前操作。", "halt"), ("停止播放这首歌。", "conversation"),
    ("不要停止", "conversation"), ("我明白了。", "conversation"),
])
def test_spoken_stop_acknowledgement_must_not_resume_old_input(text, decision):
    events = []
    call = live.Conversation(lambda k, v: events.append(k))
    call.voice("on")
    call.voice("off")
    call.sent = 1
    call.receive_event({"seq": 0, "state": "response", "text": text, "turn_eos": True}, False)
    assert events == ["onset", "caption", decision]


def test_speech_time_vision_is_one_token_local_only_and_never_follows_redirects():
    import httpx

    from skydive_agent.config import LLMConfig
    from skydive_agent.llm.client import UnifiedDualModeLLM

    async def scenario():
        sent = []

        def handle(req):
            assert req.url.host == "127.0.0.1"
            if req.method == "GET":
                return httpx.Response(404)
            sent.append(json.loads(req.content))
            return httpx.Response(307, headers={"location": "https://invalid.example/v1"})

        cfg = LLMConfig(model="Agent-Venus-35BA3B", api_key_cleared=True)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle), follow_redirects=True) as http:
            client = UnifiedDualModeLLM(cfg, http_client=http)
            frame = SimpleNamespace(data_url=Mock(return_value="data:image/png;base64,AAAA"))
            for cfg.base_url in ("https://example.org/v1", "http://localhost@outside.example/v1",
                                 "http://127.0.0.1.example/v1", "http://localhost/other"):
                await client.warm_live_frame(frame)
            cfg.base_url = "http://127.0.0.1:8000/v1"
            cfg.model = "other"
            await client.warm_live_frame(frame)
            frame.data_url.assert_not_called()
            cfg.model = "Agent-Venus-35BA3B"
            with pytest.raises(httpx.HTTPStatusError):
                await client.warm_live_frame(frame)
            assert len(sent) == 1 and sent[0]["max_tokens"] == 1 and not sent[0]["stream"]
            await client.aclose()

    asyncio.run(scenario())


def test_speech_time_capture_requires_opt_in_and_is_cancelled_on_turn_change():
    from skydive_agent.agent.live_vision import LiveVision
    from skydive_agent.config import LLMConfig

    async def scenario():
        frames = []
        ready = asyncio.Event()

        async def warm(frame):
            frames.append(frame)
            ready.set()
            await asyncio.Event().wait()

        async def capture(_):
            return "fixture"

        async def check():
            pass

        runtime = SimpleNamespace(cfg=SimpleNamespace(llm=LLMConfig(model="Agent-Venus-35BA3B")), is_idle=False,
                                  _check_model_limit=check, llm=SimpleNamespace(warm_live_frame=warm))
        vision = LiveVision(runtime, capture)
        vision.update(True, True, True)
        assert vision.preview is None
        runtime.is_idle = True
        vision.update(True, True, False)
        assert vision.preview is None
        vision.update(True, True, True)
        vision.update(True, False, True)
        assert not frames
        vision.update(True, True, True)
        await asyncio.wait_for(ready.wait(), 2)
        job = vision.preview
        vision.update(False, False, True)
        await asyncio.gather(job, return_exceptions=True)
        assert job.cancelled() and frames == ["fixture"]
        await vision.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("url", [
    "", "https://example.org/v1", "ws://user:pw@localhost", "ws://localhost:0", "ws://example.org:xyz",
    "ws://localhost/v1/chat/completions", "ws://localhost/?token=secret", "ws://[::1", "wss://host/#secret",
])
def test_invalid_voice_endpoint(url):
    with pytest.raises(live.LiveError, match="address"):
        live.endpoint(url)


@pytest.mark.parametrize("url", [live.WEB_URL, live.THINKER_URL, "wss://host.example/a/api/conversation"])
def test_supported_voice_endpoints(url):
    assert live.endpoint(url).hostname


@pytest.mark.parametrize("bad", [
    {}, READY, {**WEB, "preview_only": False}, {**WEB, "delegation_mode": "execute"},
    {**WEB, "sample_rate": 8000}, {**WEB, "chunk_ms": 200},
])
def test_gateway_must_guarantee_no_second_agent(bad):
    with pytest.raises(live.LiveError, match="protocol"):
        live.check_ready(bad, True)


def test_decisions_are_ordered_and_only_complete_goals_are_routed():
    out = []
    call = live.Conversation(lambda *event: out.append(event))
    call.sent = 10
    decision = {"type": "chunk", "seq": 0, "state": "response", "delegations": ["查找周五", "整理成表格"]}
    call.receive_event({"type": "text", "text": "停止", "turn_eos": True}, True)
    call.receive_event({"type": "task", "content": "停止"}, True)
    call.receive_event(decision, True)
    call.receive_event(decision, True)
    call.receive_event({**decision, "seq": 2, "state": "listen"}, True)
    call.receive_event({**decision, "seq": 1}, True)
    call.receive_event({**decision, "seq": 3, "protocol_errors": ["unclosed_delegation_at_turn_end"]}, True)
    call.receive_event({**decision, "seq": 4, "delegations": [{"content": "new"}, None]}, True)
    call.receive_event({**decision, "seq": 5, "delegations": [], "raw": "<delegation>never run"}, True)
    call.receive_event({**decision, "seq": 6, "state": "backchannel", "delegations": []}, True)
    call.receive_event({**decision, "seq": 7, "delegations": [{"content": "改查周六"}]}, False)
    assert out == [
        ("caption", ("停止", True)), ("goal", (0, "查找周五\n整理成表格")), ("goal", (7, "改查周六")),
    ]
    for seq in (True, -1, 10):
        with pytest.raises(live.LiveError, match="protocol"):
            call.receive_event({**decision, "seq": seq}, True)


@pytest.mark.parametrize("web", [True, False])
def test_loopback_handshake_voice_correction_and_shutdown(web):
    async def scenario():
        events, reads, outgoing = [], [], []
        first = asyncio.Event()
        finished = asyncio.Event()
        errors = []

        async def samples():
            yield bytes(live.FRAME_BYTES)
            await asyncio.wait_for(first.wait(), 2)
            yield bytes(live.FRAME_BYTES)
            await asyncio.Event().wait()

        async def gateway(ws):
            try:
                start = json.loads(await ws.recv())
                assert start["type"] == "start"
                if web:
                    assert start["delegation_mode"] == "preview" and start["system_prompt"] == live.GUI_PROMPT
                    assert start["capture_rate"] == 16000 and start["catch_up"] is False
                else:
                    assert start == {"type": "start", "system_prompt": live.GUI_PROMPT}
                await ws.send(json.dumps(WEB if web else READY))
                for seq, text in enumerate(("原任务", "新任务")):
                    frame = await ws.recv()
                    reads.append(len(frame))
                    assert isinstance(frame, bytes) and len(frame) == 25600
                    msg = {"seq": seq, "state": "response", "turn_eos": True}
                    if web:
                        msg.update(type="chunk", delegations=[text])
                    else:
                        msg.update(text="好", delegations=[{"content": text}])
                    await ws.send(json.dumps(msg))
                if web:
                    await ws.send(json.dumps({"type": "text", "text": "收到", "turn_eos": True}))
                    await ws.send(json.dumps(packet(0, 1)))
                    outgoing.append(json.loads(await ws.recv()))
                finished.set()
                outgoing.append(json.loads(await ws.recv()))
            except (AssertionError, ValueError, websockets.ConnectionClosed) as exc:
                errors.append(exc)
                finished.set()

        def emit(kind, value):
            events.append((kind, value))
            if kind == "goal":
                first.set()

        async with websockets.serve(gateway, "127.0.0.1", 0) as service:
            url = f"ws://127.0.0.1:{service.sockets[0].getsockname()[1]}" + ("/api/conversation" if web else "")
            job = asyncio.create_task(live.Conversation(emit, audible=False).run(url, samples))
            try:
                received = asyncio.create_task(finished.wait())
                await asyncio.wait((job, received), timeout=4, return_when=asyncio.FIRST_COMPLETED)
                if job.done():
                    job.result()
                assert received.done(), events
                for _ in range(100):
                    if ("goal", (1, "新任务")) in events:
                        break
                    await asyncio.sleep(.005)
                if job.done():
                    job.result()
            finally:
                job.cancel()
                await asyncio.gather(job, return_exceptions=True)
        assert not errors, errors
        assert reads == [25600, 25600]
        assert [v for kind, v in events if kind == "goal"] == [(0, "原任务"), (1, "新任务")]
        assert ("caption", ("收到" if web else "好", True)) in events
        if web:
            assert outgoing[0] == {"type": "playback", "speech_id": 1, "epoch": 0, "played_samples": 1920}
        assert outgoing[-1] == {"type": "stop" if web else "end"}

    asyncio.run(scenario())


def packet(epoch, speech):
    return {"type": "audio_packet", "packet": {
        "type": "audio", "sample_rate": 24000, "samples": 1920, "epoch": epoch, "speech_id": speech,
        "audio_samples_end": 1920, "pcm_f32_base64": base64.b64encode(bytes(7680)).decode(),
    }}


def test_barge_in_drops_old_audio_and_keeps_desktop_task():
    async def scenario():
        sent, calls = [], []
        started = threading.Event()
        played = asyncio.Event()

        def write(part):
            calls.append(len(part))
            started.set()
            time.sleep(.02)

        async def send(text):
            sent.append(json.loads(text))
            played.set()

        emit = Mock()
        speaker = SimpleNamespace(write=write, close=Mock())
        call = live.Conversation(emit, speaker=speaker)
        call.receive_event(packet(1, 1), True)
        player = asyncio.create_task(call.play(SimpleNamespace(send=send)))
        assert await asyncio.to_thread(started.wait, 1)
        call.receive_event({"type": "cancel_audio", "epoch": 2}, True)
        call.receive_event(packet(1, 2), True)
        call.receive_event(packet(2, 3), True)
        await asyncio.wait_for(played.wait(), 2)
        player.cancel()
        await asyncio.gather(player, return_exceptions=True)
        assert calls == [1920] * 5 and [m["speech_id"] for m in sent] == [3]
        speaker.close.assert_called_once()
        emit.assert_called_once_with("silence", None)

    asyncio.run(scenario())


def test_probe_sends_no_recording_or_task():
    async def scenario():
        messages = []

        async def gateway(ws):
            messages.append(json.loads(await ws.recv()))
            await ws.send(json.dumps(READY))
            messages.append(json.loads(await ws.recv()))

        async with websockets.serve(gateway, "127.0.0.1", 0) as service:
            url = f"ws://127.0.0.1:{service.sockets[0].getsockname()[1]}"
            assert await live.probe(url) == "thinker"
        assert messages == [{"type": "start", "system_prompt": live.GUI_PROMPT}, {"type": "end"}]

    asyncio.run(scenario())


def test_typed_request_while_disconnection_is_still_in_qt_queue(monkeypatch):
    received = []
    connected = threading.Event()

    async def run(self, _url):
        if not received:
            raise live.LiveError("network")
        self.emit("ready", "thinker")
        connected.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(live.Conversation, "run", run)
    signal = SimpleNamespace(emit=lambda kind, event: received.append((kind, *event[1:])))
    call = live.LiveCall(live.THINKER_URL, False, signal)
    call.thread.start()
    call.thread.join(2)
    assert received == [("llada", 0, "error", "network")]
    call.cancel(restart=True)
    try:
        assert connected.wait(2)
        assert received[-1] == ("llada", 1, "ready", "thinker")
    finally:
        call.cancel()
        call.thread.join(2)
    assert not call.thread.is_alive()
    call.cancel(restart=True)
    assert not call.thread.is_alive()


@pytest.mark.parametrize("rate", [16000, 44100, 48000])
def test_audio_frames_and_device_release(monkeypatch, rate):
    import numpy as np

    closed = []

    class Input:
        def __init__(self, *, samplerate, blocksize, callback, **options):
            if samplerate != rate:
                raise OSError
            self.callback = callback
            self.count = blocksize

        def __enter__(self):
            assert self.count == rate // 50
            for _ in range(20):
                self.callback(np.full(self.count, .25, dtype="<f4").tobytes(), self.count, None, False)
            return self

        def __exit__(self, *args):
            closed.append(True)

    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(RawInputStream=Input, PortAudioError=OSError))

    async def scenario():
        source = live.microphone()
        try:
            frame = await anext(source)
            assert len(frame) == live.FRAME_BYTES
            assert np.all(np.frombuffer(frame, dtype="<f4") == .25)
        finally:
            await source.aclose()
        assert closed == [True]

    asyncio.run(scenario())
