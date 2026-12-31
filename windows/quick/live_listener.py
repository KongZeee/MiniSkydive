"""Local speech endpoints for the Windows Live conversation. No second microphone."""

import asyncio
import time
from collections import deque

from skydive_agent.agent.live_intent import (
    assignments,
    clear_goal,
    comparison,
    option_plan,
    veto,
)

if __package__:
    from . import live_options
else:
    import live_options


_FIRST_PARTIAL = 104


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
        self.next_partial = _FIRST_PARTIAL
        self.scene = self.observer = self.draft = None
        self.tail = self.decoder = None
        self.turn_started = 0
        self.jobs = set()
        self.recognizer = None
        self._spawn(self._prepare())

    def _spawn(self, job):
        task = asyncio.create_task(job)
        self.jobs.add(task)
        task.add_done_callback(self.jobs.discard)
        return task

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
        self.next_partial = _FIRST_PARTIAL
        self.scene = self.draft = None
        self.tail = None
        self.turn_started = 0

    async def _observe(self, started):
        try:
            # Let the owned backend check standing rules and authorize this turn.
            while self.active and self.turn_started == started and time.monotonic() - started < 2:
                if self.live.option_context() is not None:
                    scene = await asyncio.to_thread(live_options.snapshot)
                    if self.turn_started == started:
                        self.scene = scene
                    return
                await asyncio.sleep(.04)
        except Exception:  # noqa: BLE001 - optional UI Automation is not needed for normal Live
            return

    def _choices(self, text, final):
        if not self.live.option_context or time.monotonic() - self.turn_started > 16:
            return False
        choices = self.live.option_context()
        if choices is None:
            return False
        if not final and not self.scene and not choices and assignments(text.split("，")[0].split(",")[0]):
            self.live.emit("preview", "options")
        options = self.scene.options if self.scene else choices
        if not options:
            return False
        if self.draft and self.draft[0] == text and self.draft[1] is options:
            goal, matched = self.draft[2]
        elif self.scene:
            goal, matched = live_options.native_plan(text, self.scene)
        else:
            goal, matched = option_plan(text, choices)
        if not final:
            self.draft = (text, options, (goal, matched)) if matched else None
            return False
        if not matched:
            return False
        if self.scene:
            self.live.accept_local(goal, plan=(self.scene, matched))
        elif any(not option.selected for option in matched):
            self.live.accept_local(goal)
        else:
            return False
        return True

    def start(self, continuing):
        self.version += 1
        self.tail = None
        if not continuing:
            self.audio = list(self.before)
            self.next_partial = _FIRST_PARTIAL
            self.turn_started = time.monotonic()
            self.scene = self.draft = None
            if self.live.option_context and (self.observer is None or self.observer.done()):
                self.observer = self._spawn(self._observe(self.turn_started))
        self.before.clear()
        self.active = True

    def feed(self, data, rate, *, quiet=0):
        if not self.active:
            self.before.append(data)
            return
        self.rate = rate
        if len(self.audio) <= 1000:
            self.audio.append(data)
        # Start the CPU work after 80 ms of silence. Only the original endpoint
        # can use it, and only if every subsequent block was also quiet.
        if not quiet:
            self.tail = None
        elif (quiet == 4 and self.live.speaking and self.recognizer and 28 <= len(self.audio) <= 990
              and (self.decoder is None or self.decoder.done())):
            self.decoder = self.tail = self._spawn(self._tail_decode(tuple(self.audio), rate))
        if (not quiet and self.recognizer and self.live.speaking and self.next_partial <= len(self.audio) <= 600
                and not self.busy and (self.decoder is None or self.decoder.done())):
            self.next_partial = len(self.audio) + 42
            self.busy = True
            self._spawn(self._recognize(self.version, tuple(self.audio), False))

    async def _tail_decode(self, blocks, rate):
        try:
            return await asyncio.to_thread(_decode, self.recognizer, blocks, rate)
        except Exception:  # noqa: BLE001 - the full utterance can still be decoded on endpoint
            return ""

    def finish(self):
        if self.active and self.recognizer and 28 <= len(self.audio) <= 1000:
            self._spawn(self._recognize(self.version, tuple(self.audio), True, self.tail))
        self.tail = None

    async def _recognize(self, version, blocks, final, tail=None):
        loop = asyncio.get_running_loop()
        ready = loop.time() + .34  # plus 300 ms of quiet from the local voice detector
        try:
            text = await tail if tail is not None else ""
            if not text:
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
            self._choices(text, False)
            return
        if self.live.speaking or self.live.caption:
            return
        if veto(text):
            self.live.accept_local("")
        elif self._choices(text, True):
            return
        elif goal := clear_goal(text):
            self.live.accept_local(goal)

    async def close(self):
        self.reset()
        for job in self.jobs:
            job.cancel()
        await asyncio.gather(*self.jobs, return_exceptions=True)
