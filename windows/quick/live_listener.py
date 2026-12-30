"""Local speech endpoints for the Windows Live conversation. No second microphone."""

import asyncio
from collections import deque

from skydive_agent.agent.live_intent import clear_goal, comparison, veto


def _load():
    from skydive_agent.audio.asr import LocalSenseVoiceASR
    from skydive_agent.config import ASRConfig

    recognizer = LocalSenseVoiceASR(ASRConfig(local_profile="sensevoice-small"), auto_download=False)
    recognizer._ensure_loaded_sync()
    return recognizer


def _decode(recognizer, blocks, rate):
    import numpy as np

    pcm = np.frombuffer(b"".join(blocks), dtype="<f4")
    if rate != 16000:
        pcm = np.interp(np.arange(len(blocks) * 320) * rate / 16000, np.arange(pcm.size), pcm)
    data = (np.clip(pcm, -1, 1) * 32767).astype("<i2").tobytes()
    return recognizer._transcribe_sync(data, 16000)


class Listener:
    """One bounded CPU recognition worker. Only the endpoint can confirm a goal."""

    def __init__(self, conversation):
        self.live = conversation
        self.before = deque(maxlen=10)
        self.audio = []
        self.version = 0
        self.active = False
        self.busy = False
        self.next_partial = 160
        self.jobs = set()
        self.recognizer = None
        self._spawn(self._prepare())

    def _spawn(self, job):
        task = asyncio.create_task(job)
        self.jobs.add(task)
        task.add_done_callback(self.jobs.discard)

    async def _prepare(self):
        try:
            self.recognizer = await asyncio.to_thread(_load)
        except Exception:  # noqa: BLE001, S110 - Live remains authoritative if local ASR is unavailable
            pass

    def reset(self):
        self.version += 1
        self.active = False
        self.audio.clear()
        self.before.clear()
        self.next_partial = 160

    def start(self, continuing):
        self.version += 1
        if not continuing:
            self.audio = list(self.before)
            self.next_partial = 160
        self.before.clear()
        self.active = True

    def feed(self, data, rate):
        if not self.active:
            self.before.append(data)
            return
        self.rate = rate
        if len(self.audio) <= 1000:
            self.audio.append(data)
        if self.recognizer and self.live.speaking and self.next_partial <= len(self.audio) <= 600 and not self.busy:
            self.next_partial = len(self.audio) + 56
            self.busy = True
            self._spawn(self._recognize(self.version, tuple(self.audio), False))

    def finish(self):
        if self.active and self.recognizer and 28 <= len(self.audio) <= 1000:
            self._spawn(self._recognize(self.version, tuple(self.audio), True))

    async def _recognize(self, version, blocks, final):
        loop = asyncio.get_running_loop()
        ready = loop.time() + .34  # plus 300 ms of quiet from the local voice detector
        try:
            text = await asyncio.to_thread(_decode, self.recognizer, blocks, self.rate)
            if (version == self.version and self.live.pending_speech and not self.live.ignore
                    and (clause := comparison(text))):
                self.live.emit("preview", clause)
            if final:
                await asyncio.sleep(max(0, ready - loop.time()))
        except Exception:  # noqa: BLE001 - preserve the normal Live decision
            return
        finally:
            if not final:
                self.busy = False
        if version != self.version or not self.live.pending_speech or self.live.ignore:
            return
        if not final:
            return
        if self.live.speaking or self.live.caption:
            return
        if veto(text):
            self.live.accept_local("")
        elif goal := clear_goal(text):
            self.live.accept_local(goal)

    async def close(self):
        self.reset()
        for job in self.jobs:
            job.cancel()
        await asyncio.gather(*self.jobs, return_exceptions=True)
