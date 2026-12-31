"""LLaDA3.0-Live session. This channel never receives desktop pixels or vision credentials."""

import asyncio
import base64
import binascii
import json
import logging
import re
import threading
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import websockets

if __package__:
    from .speech_gate import LocalStop, SpeechDetector, SpeechGate
else:
    from speech_gate import LocalStop, SpeechDetector, SpeechGate

__all__ = ["Conversation", "LiveCall", "LiveError", "LocalStop", "SpeechGate", "endpoint", "message", "probe"]

WEB_URL = "ws://127.0.0.1:18884/api/conversation"
THINKER_URL = "ws://127.0.0.1:18777"
SAMPLES = 6400
FRAME_BYTES = SAMPLES * 4
_HALT_REPLY = re.compile(
    r"(?:好的?|明白|收到|可以)?[，, ]*(?:我会?|已(?:经)?)?先?(?:停下来|停下|停止|暂停|取消)"
    r"(?:了|一下)?(?:当前|正在进行的)?(?:电脑)?(?:操作|任务|执行)?(?:了)?[。！! ]*"
)
GUI_PROMPT = """你是一个实时全双工语音助手，能够在说话时持续聆听，区分用户的简短附和与真正打断，并在被打断时停止当前回答、听取新的要求。

你叫“LLaDA-Live”，也可以称为“LLaDA”，是蚂蚁集团打造的人工智能助手。

对于日常对话、讲故事和普通问答，直接回答。回复使用自然连贯的口语表达，不使用换行、编号列表、markdown 等特殊格式符号。

当用户请你操作电脑、手机和应用、查看屏幕、搜索资料或处理文件时，必须交给后台执行。用户可能临时改口。结合上下文保留原动作和有效的条件，只委派更正后的完整任务。准确还原位置、应用名、文件名和指定文字，区分草稿与发送。不要编造操作结果或声称已经完成。

用户接着操作时如果省略应用名、用“里面”“他”等指代，或询问刚才的操作，请把这句原话委派给桌面助手核对。不要猜测收件人，不要把之前的操作加回指令。只问结果时不要要求重新执行。

需要执行的操作，用与用户一致的语言向后台发出简明、可执行的自然语言指令。直接输出 <delegation>委派指令</delegation>，不加开场白、口头确认或其他说明。"""


class LiveError(Exception):
    """Only display local error codes, never remote response bodies or device details."""


def endpoint(value):
    try:
        addr = urlsplit(value)
        valid = (
            value and not any(c.isspace() or ord(c) < 32 for c in value)
            and addr.scheme in ("ws", "wss") and addr.hostname and addr.port != 0
            and addr.username is None and not addr.query and not addr.fragment and "\\" not in value
            and (addr.path in ("", "/") or addr.path.endswith("/api/conversation"))
        )
    except (ValueError, TypeError, AttributeError):
        valid = False
    if not valid:
        raise LiveError("address")
    return addr


def message(code, zh=True):
    messages = {
        "address": ("请填写 Live WebSocket 地址，使用 /api/conversation 或 Thinker 根路径。",
                    "Enter a Live WebSocket URL ending in /api/conversation or use the Thinker root."),
        "network": ("无法连接 LLaDA，请检查语音服务地址和端口转发。", "Check the Live address and port forwarding."),
        "protocol": ("服务未确认兼容的语音协议或预览模式。", "Incompatible Live protocol or missing preview mode."),
        "slow": ("语音处理跟不上，已断开以免重放旧指令。", "Live fell behind. Disconnected to discard stale input."),
        "mic": ("麦克风不可用，请检查输入设备。", "Microphone unavailable. Check the input device."),
        "speaker": ("播放设备不可用，可关闭 Live 播报后重试。", "Audio output failed. Try turning off Live playback."),
        "web": ("连接成功 · 支持语音对话和桌面委派", "Connected · speech and task delegation"),
        "thinker": ("连接成功 · Thinker 仅返回文字和委派", "Connected · Thinker text and delegation only"),
        "busy": ("请先关闭当前语音连接。", "End the current voice session first."),
    }
    return messages.get(code, messages["network"])[0 if zh else 1]


def check_ready(event, web):
    if (not isinstance(event, dict) or event.get("type") != "ready"
            or event.get("chunk_ms") != 400 or event.get("sample_rate") != 16000):
        raise LiveError("protocol")
    mode = event.get("delegation_mode")
    if web and (mode not in (None, "preview") or event.get("preview_only", mode == "preview") is not True):
        raise LiveError("protocol")


class _Socket(websockets.connect):
    def process_redirect(self, exc):
        # A voice endpoint may not silently send the mic to a different server.
        return exc

    def handle_redirect(self, _uri):
        # websockets 12 and 13 use the legacy client.
        raise LiveError("address")


@asynccontextmanager
async def connection(url):
    addr = endpoint(url)
    web = addr.path.endswith("/api/conversation")
    origin = ("https://" if addr.scheme == "wss" else "http://") + addr.netloc
    start = {"type": "start", "system_prompt": GUI_PROMPT}
    if web:
        start.update(
            chunk_ms=400, delegation_mode="preview", input_mode="mic", capture_rate=16000,
            catch_up=False, silence_auto=True, silence_gate=True, silence_auto_min_db=-42,
        )
    options = {"origin": origin if web else None, "max_size": 4 << 20, "open_timeout": 8, "close_timeout": 1}
    if int(websockets.__version__.split(".")[0]) >= 15:
        options["proxy"] = None
    async with _Socket(url, **options) as ws:
        await ws.send(json.dumps(start, ensure_ascii=False))
        check_ready(json.loads(await asyncio.wait_for(ws.recv(), 45)), web)
        try:
            yield ws, web
        finally:
            try:
                await asyncio.wait_for(ws.send(json.dumps({"type": "stop" if web else "end"})), 1)
            except (TimeoutError, websockets.ConnectionClosed, OSError):
                pass


async def probe(url):
    """Handshake only, without creating a microphone, speaker or desktop session."""
    try:
        async with connection(url) as (_, web):
            return "web" if web else "thinker"
    except LiveError as exc:
        return str(exc)
    except Exception:  # noqa: BLE001 - keep transport details out of Qt and logs
        return "network"


def delegation(event):
    if event.get("state") not in ("response", "backchannel") or event.get("protocol_errors"):
        return ""
    items = event.get("delegations")
    if not isinstance(items, list) or not items:
        return ""
    goals = []
    for item in items:
        text = item.get("content") if isinstance(item, dict) else item
        if not isinstance(text, str) or not text.strip() or "\0" in text:
            return ""
        goals.append(text.strip())
    goal = "\n".join(goals)
    return goal if len(goal) <= 8192 else ""


async def microphone(on_edge=None, listener=None):
    """PortAudio callback only enqueues PCM. Never block capture on network or UI work."""
    import numpy as np
    import sounddevice as sd

    loop = asyncio.get_running_loop()
    frames = asyncio.Queue(maxsize=5)
    pending = bytearray()
    detector = SpeechDetector()
    overflow = asyncio.Event()

    def put(data, failed):
        if failed or frames.full() or len(data) != rate // 50 * 4:
            overflow.set()
            return
        if on_edge:
            edge = detector.feed(np.frombuffer(data, dtype="<f4"))
            if edge:
                on_edge(edge)
        if listener is not None:
            listener.feed(data, rate, quiet=detector.quiet if detector.talking else 0)
        pending.extend(data)
        if len(pending) == rate * 2 // 5 * 4:
            frames.put_nowait(bytes(pending))
            pending.clear()

    def callback(data, count, timing, status):
        loop.call_soon_threadsafe(put, bytes(data), bool(status))

    for rate in (16000, 48000, 44100):
        try:
            device = sd.RawInputStream(
                channels=1, samplerate=rate, dtype="float32", blocksize=rate // 50, latency="low", callback=callback,
            )
            break
        except sd.PortAudioError:
            continue
    else:
        raise LiveError("mic")
    try:
        with device:
            while True:
                block = await asyncio.wait_for(frames.get(), 5)
                if overflow.is_set() or len(block) != rate * 2 // 5 * 4:
                    raise LiveError("slow")
                if rate != 16000:
                    pcm = np.frombuffer(block, dtype="<f4")
                    block = np.interp(np.arange(SAMPLES) * rate / 16000, np.arange(pcm.size), pcm).astype("<f4").tobytes()
                yield block
    except (sd.PortAudioError, TimeoutError) as exc:
        raise LiveError("mic") from exc


class Speaker:
    def __init__(self):
        self.stream = None

    def write(self, data):
        import numpy as np
        import sounddevice as sd

        if self.stream is None:
            for rate in (24000, 48000, 44100):
                try:
                    self.stream = sd.RawOutputStream(channels=1, samplerate=rate, dtype="float32", latency="low")
                    self.stream.start()
                    self.rate = rate
                    break
                except sd.PortAudioError:
                    self.close()
            else:
                raise LiveError("speaker")
        pcm = np.frombuffer(data, dtype="<f4")
        if not np.isfinite(pcm).all():
            raise LiveError("protocol")
        if self.rate != 24000:
            size = round(pcm.size * self.rate / 24000)
            pcm = np.interp(np.arange(size) * 24000 / self.rate, np.arange(pcm.size), pcm)
        self.stream.write(np.clip(pcm, -1, 1).astype("<f4").tobytes())

    def close(self):
        stream, self.stream = self.stream, None
        if stream is not None:
            try:
                stream.abort()
            finally:
                stream.close()


class Conversation:
    """Only complete, ordered decisions can request input. Speech is a separate stream."""

    def __init__(self, emit, *, audible=True, speaker=None, fast=False):
        self.emit = emit
        self.speaker = speaker or Speaker()
        self.audible = audible
        self.audio = asyncio.Queue(maxsize=32)
        self.seq = -1
        self.sent = 0
        self.epoch = 0
        self.caption = ""
        self.speaking = self.pending_speech = self.ignore = self.muted = False
        self.first_seq = 0
        self.last_seq = -1
        self.revision = 0
        self.decision_is_fresh = False
        self.socket = None
        self.fast = fast
        self.listener = None
        self.option_context = None

    def voice(self, edge):
        if edge == "on":
            continuing = self.pending_speech and not self.decision_is_fresh
            if not continuing:
                self.emit("onset", None)
            if self.listener:
                self.listener.start(continuing)
            self.speaking = self.pending_speech = True
            self.ignore = False
            self.first_seq = self.sent
            self.mute()
        else:
            self.speaking = False
            self.last_seq = max(self.first_seq, self.sent - 1)
            if self.listener:
                self.listener.finish()

    def accept_local(self, goal, *, plan=None):
        """A final local decision consumes this turn, including any late server delegation."""
        if not self.pending_speech or self.speaking or self.ignore:
            return
        self.ignore = True
        self.pending_speech = False
        self.mute()
        if self.listener:
            self.listener.reset()
        if goal:
            if plan is not None:
                self.emit("options", (goal, plan))
            self.emit("settled", goal)
            self.emit("goal", (max(self.sent - 1, self.first_seq), goal))
        else:
            self.emit("halt", None)

    def mute(self):
        self.caption = ""
        self.decision_is_fresh = False
        self.revision += 1
        self.muted = True

    def cut(self):
        """Keep the socket and caches, but accept no more replies until the next fresh utterance."""
        if self.listener:
            self.listener.reset()
        self.mute()
        self.ignore = True
        self.pending_speech = False
        if self.socket:
            asyncio.create_task(self._quiet_server(self.socket))

    @staticmethod
    async def _quiet_server(ws):
        try:
            await asyncio.wait_for(ws.send('{"type":"interrupt"}'), 1)
        except (TimeoutError, websockets.ConnectionClosed, OSError):
            pass

    def decide(self, event, seq, web):
        # A buffered result for the previous turn can arrive after a local onset.
        # Do not let it unpause anything, including the speaker.
        self.decision_is_fresh = False
        if self.ignore or self.speaking or seq < max(self.first_seq, self.last_seq):
            return
        if event.get("state") in ("listen", "silence"):
            if self.caption:
                self.emit("caption", (self.caption, True))
                self.text({"turn_eos": True})
            self.check_timeout(seq)
            return
        if event.get("protocol_errors") or event.get("state") not in ("response", "backchannel"):
            self.check_timeout(seq)
            return
        self.decision_is_fresh = True
        self.muted = False
        if goal := delegation(event):
            self.pending_speech = False
            self.emit("goal", (seq, goal))
        if not web:
            self.text(event)
        self.check_timeout(seq)

    def check_timeout(self, seq):
        if self.pending_speech and seq - self.last_seq > 13:
            self.pending_speech = False
            self.ignore = True
            self.emit("unclear", None)

    async def send(self, ws, source):
        try:
            async for frame in source:
                if len(frame) != FRAME_BYTES:
                    raise LiveError("mic")
                if self.sent - self.seq > 21:
                    raise LiveError("slow")
                self.sent += 1
                await asyncio.wait_for(ws.send(frame), 4)
        finally:
            await source.aclose()

    def text(self, event):
        delta = event.get("text")
        if isinstance(delta, str) and delta:
            if self.pending_speech:
                self.last_seq = self.seq
            self.caption = (self.caption + delta)[-1800:]
            self.emit("caption", (self.caption, bool(event.get("turn_eos"))))
        if event.get("turn_eos"):
            if self.pending_speech and self.caption:
                self.pending_speech = False
                # A spoken acknowledgement of stopping must never *resume* the
                # previous operation. Captions still cannot start any action.
                if _HALT_REPLY.fullmatch(self.caption.strip()):
                    self.ignore = True
                    self.emit("halt", None)
                else:
                    self.emit("conversation", None)
            self.caption = ""

    def receive_event(self, event, web):
        if not isinstance(event, dict):
            raise LiveError("protocol")
        kind = event.get("type", "chunk" if not web else None)
        if kind in ("error", "ended", "stopped", "input_skipped"):
            raise LiveError("slow" if kind == "input_skipped" else "network")
        if kind == "chunk":
            seq = event.get("seq")
            if type(seq) is not int or seq < 0 or seq >= self.sent:
                raise LiveError("protocol")
            if seq <= self.seq:
                return
            self.seq = seq
            self.decide(event, seq, web)
        elif web and kind == "text" and not self.ignore and (self.decision_is_fresh or not self.muted):
            self.text(event)
        elif web and kind == "cancel_audio":
            epoch = event.get("epoch")
            if type(epoch) is not int:
                raise LiveError("protocol")
            self.epoch = max(self.epoch, epoch)
            self.caption = ""
            self.emit("silence", None)
        elif web and kind == "audio_packet":
            packet = event.get("packet")
            if isinstance(packet, dict) and packet.get("type") == "audio":
                if self.audio.full():
                    raise LiveError("slow")
                self.audio.put_nowait((packet, self.revision, self.muted))
        # Gateway 'task' events mirror the decision and are deliberately ignored.

    async def receive(self, ws, web):
        async for wire in ws:
            self.receive_event(json.loads(wire), web)
        raise LiveError("network")

    async def play(self, ws):
        try:
            while True:
                packet, revision, muted = await self.audio.get()
                epoch = packet.get("epoch")
                if type(epoch) is not int:
                    raise LiveError("protocol")
                if epoch < self.epoch:
                    continue
                try:
                    data = base64.b64decode(packet["pcm_f32_base64"], validate=True)
                    if packet["sample_rate"] != 24000 or not 0 < len(data) == packet["samples"] * 4 <= 96000:
                        raise LiveError("protocol")
                    ack = {"type": "playback", "speech_id": packet["speech_id"], "epoch": epoch,
                           "played_samples": packet["audio_samples_end"]}
                except (KeyError, TypeError, binascii.Error) as exc:
                    raise LiveError("protocol") from exc
                for i in range(0, len(data), 1920):
                    if epoch < self.epoch or revision != self.revision or muted:
                        break
                    part = data[i:i+1920]
                    if self.audible:
                        write = asyncio.create_task(asyncio.to_thread(self.speaker.write, part))
                        try:
                            await asyncio.shield(write)
                        except asyncio.CancelledError:
                            await write
                            raise
                        except Exception as exc:
                            raise LiveError("speaker") from exc
                    else:
                        await asyncio.sleep(len(part) / 96000)
                if epoch >= self.epoch:
                    await ws.send(json.dumps(ack))
        finally:
            self.speaker.close()

    async def run(self, url, source=microphone):
        if self.fast and source is microphone:
            if __package__:
                from .live_listener import Listener
            else:
                from live_listener import Listener

            self.listener = Listener(self)
        try:
            await self._connected(url, source)
        finally:
            if self.listener:
                await self.listener.close()

    async def _connected(self, url, source):
        async with connection(url) as (ws, web):
            self.socket = ws if web else None
            self.emit("ready", "web" if web else "thinker")
            capture = microphone(self.voice, self.listener) if source is microphone else source()
            jobs = [asyncio.create_task(coro) for coro in
                    (self.send(ws, capture), self.receive(ws, web), self.play(ws))]
            try:
                done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
                for job in done:
                    job.result()
            finally:
                self.socket = None
                for job in jobs:
                    job.cancel()
                await asyncio.gather(*jobs, return_exceptions=True)


class LiveCall:
    """One microphone owner. Late Qt events cannot escape the call that generated them."""

    def __init__(self, url, audible, signal, gate=None, *, fast=False):
        self.url, self.audible, self.signal = url, audible, signal
        self.closed = threading.Event()
        self.generation = 0
        self.gate = gate
        self.fast = fast
        self.option_context = None
        self.stream = None
        self.cutting = False
        self.loop = self.job = None
        self._lock = threading.Lock()
        self._ended = False
        self.thread = self._new_thread()

    def _new_thread(self):
        return threading.Thread(target=self.worker, name="LLaDA-Live", daemon=True)

    def cut(self):
        """Invalidate queued replies immediately. Keep the warmed-up Thinker and Talker."""
        with self._lock:
            if self.closed.is_set() or self._ended or self.stream is None:
                return
            self.cutting = True
            stream = self.stream

            def interrupt():
                stream.cut()
                self.cutting = False

            try:
                self.loop.call_soon_threadsafe(interrupt)
            except RuntimeError:
                self.cutting = False

    def cancel(self, *, restart=False):
        with self._lock:
            if self.closed.is_set():
                return
            if not restart:
                self.closed.set()
            self.generation += 1
            if restart and self._ended:
                # A typed replacement may invalidate a queued Qt error after
                # its worker already exited. Give that generation a new owner.
                self._ended = False
                self.thread = self._new_thread()
                self.thread.start()
            elif self.loop and self.job:
                try:
                    self.loop.call_soon_threadsafe(self.job.cancel)
                except RuntimeError:
                    pass

    def worker(self):
        while not self.closed.is_set():
            generation = self.generation

            def notify(kind, data, token=generation):
                with self._lock:
                    if self.closed.is_set() or self.generation != token:
                        return
                    event = (self, token, kind, data)
                    if self.gate and kind not in ("ready", "error"):
                        if self.cutting:
                            return
                        turn = self.gate.hold() if kind == "onset" else self.gate.turn
                        event += (turn,)
                self.signal.emit("llada", event)

            async def run(token=generation, emit=notify):
                with self._lock:
                    self.loop, self.job = asyncio.get_running_loop(), asyncio.current_task()
                    self.stream = Conversation(emit, audible=self.audible, fast=self.fast)
                    self.stream.option_context = self.option_context
                if not self.closed.is_set() and self.generation == token:
                    await self.stream.run(self.url)

            try:
                asyncio.run(run())
                error = "network"
            except asyncio.CancelledError:
                continue
            except LiveError as exc:
                error = str(exc)
            except Exception as exc:  # noqa: BLE001 - isolate failed transports and audio drivers from Qt
                logging.getLogger("quick").warning("Live session ended (%s)", type(exc).__name__)
                error = "network"
            with self._lock:
                if generation != self.generation:
                    continue
                self._ended = True
            notify("error", error)
            return
