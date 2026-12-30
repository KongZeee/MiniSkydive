"""LLaDA3.0-Live session. This channel never receives desktop pixels or vision credentials."""

import asyncio
import base64
import binascii
import json
import logging
import threading
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import httpx
import websockets

WEB_URL = "ws://127.0.0.1:18884/api/conversation"
THINKER_URL = "ws://127.0.0.1:18777"
SAMPLES = 6400
FRAME_BYTES = SAMPLES * 4
GUI_PROMPT = (
    "你是一个全双工语音助手。倾听用户并自然交谈，普通问答、简短附和不需要操作电脑。"
    "仅当用户明确要求操作电脑时，用 <delegation>完整任务</delegation> 委派。"
    "改口时保留仍然有效的要求，给出修正后的完整目标，避免重复已完成的动作。"
    "要求停止电脑操作时委派“停止”。区分草稿与发送，不能替用户确认。没有执行回执时不要宣称任务成功。"
)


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
    start = {"type": "start"}
    if web:
        status = origin + addr.path.rsplit("/", 1)[0] + "/status"
        async with httpx.AsyncClient(trust_env=False, timeout=6) as client:
            response = await client.get(status)
            prompt = None
            if response.status_code != 404:
                response.raise_for_status()
                presets = response.json().get("system_prompt_presets") or {}
                prompt = presets.get("gui")
        start.update(
            system_prompt=prompt if isinstance(prompt, str) and prompt.strip() else GUI_PROMPT,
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


async def microphone():
    """PortAudio callback only enqueues PCM. Never block capture on network or UI work."""
    import numpy as np
    import sounddevice as sd

    loop = asyncio.get_running_loop()
    frames = asyncio.Queue(maxsize=5)
    overflow = asyncio.Event()

    def put(data, failed):
        if failed or frames.full():
            overflow.set()
        else:
            frames.put_nowait(data)

    def callback(data, count, timing, status):
        loop.call_soon_threadsafe(put, bytes(data), bool(status))

    for rate in (16000, 48000, 44100):
        try:
            device = sd.RawInputStream(
                channels=1, samplerate=rate, dtype="float32", blocksize=rate * 2 // 5, callback=callback,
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

    def __init__(self, emit, *, audible=True, speaker=None):
        self.emit = emit
        self.speaker = speaker or Speaker()
        self.audible = audible
        self.audio = asyncio.Queue(maxsize=32)
        self.seq = -1
        self.sent = 0
        self.epoch = 0
        self.caption = ""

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
            self.caption = (self.caption + delta)[-1800:]
            self.emit("caption", (self.caption, bool(event.get("turn_eos"))))
        if event.get("turn_eos"):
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
            if event.get("state") in ("listen", "silence"):
                if self.caption:
                    self.emit("caption", (self.caption, True))
                    self.caption = ""
                return
            if not web and not event.get("protocol_errors"):
                self.text(event)
            if goal := delegation(event):
                self.emit("goal", (seq, goal))
        elif web and kind == "text":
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
                self.audio.put_nowait(packet)
        # Gateway 'task' events mirror the decision and are deliberately ignored.

    async def receive(self, ws, web):
        async for wire in ws:
            self.receive_event(json.loads(wire), web)
        raise LiveError("network")

    async def play(self, ws):
        try:
            while True:
                packet = await self.audio.get()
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
                    if epoch < self.epoch:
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
        async with connection(url) as (ws, web):
            self.emit("ready", "web" if web else "thinker")
            jobs = [asyncio.create_task(coro) for coro in
                    (self.send(ws, source()), self.receive(ws, web), self.play(ws))]
            try:
                done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
                for job in done:
                    job.result()
            finally:
                for job in jobs:
                    job.cancel()
                await asyncio.gather(*jobs, return_exceptions=True)


class LiveCall:
    """One microphone owner. Late Qt events cannot escape the call that generated them."""

    def __init__(self, url, audible, signal):
        self.url, self.audible, self.signal = url, audible, signal
        self.closed = threading.Event()
        self.generation = 0
        self.loop = self.job = None
        self._lock = threading.Lock()
        self._ended = False
        self.thread = self._new_thread()

    def _new_thread(self):
        return threading.Thread(target=self.worker, name="LLaDA-Live", daemon=True)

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
                if not self.closed.is_set() and self.generation == token:
                    self.signal.emit("llada", (self, token, kind, data))

            async def run(token=generation, emit=notify):
                with self._lock:
                    self.loop, self.job = asyncio.get_running_loop(), asyncio.current_task()
                if not self.closed.is_set() and self.generation == token:
                    await Conversation(emit, audible=self.audible).run(self.url)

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
