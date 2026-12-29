"""Local control phrases shared by the Quick text entry and the final ASR path."""

import asyncio
import re
import unicodedata

from ..audio.asr import LocalSenseVoiceASR
from ..audio.vad import SileroVAD, rms_dbfs

_STOP = re.compile(
    r"(?:请|麻烦)?先?(?:停(?:一?停|一下|下来|下)?|(?:暂停|停止)(?:一下|操作|执行|当前任务|任务)?|"
    r"取消(?:(?:当前)?任务)?|别(?:点|动|操作|执行)了?|不用继续了|等一下|等下|算了)"
    r"|(?:please\s+)?(?:stop(?:\s+(?:now|please|the task))?|pause|cancel(?:\s+(?:the )?task)?|hold on|no)",
    re.IGNORECASE,
)


def is_stop_request(text: str) -> bool:
    """Only whole utterances. '不要停', '停止播放' and '点击停止按钮' are tasks."""
    clean = unicodedata.normalize("NFKC", text).strip(" \r\n\t。,.、!?…~")
    return _STOP.fullmatch(clean) is not None


async def recheck_short_stop(asr, vad, pcm, result):
    """A second local pass may veto an action, never invent or substitute a new one."""
    if not isinstance(asr, LocalSenseVoiceASR) or not isinstance(vad, SileroVAD):
        return result
    if vad.cfg.hangover_ms < 224 or vad.cfg.sample_rate != 16000 or is_stop_request(result.text):
        return result
    compact = re.sub(r"\W+", "", result.text)
    if len(compact) > 2 or len(pcm) < 8000 or len(pcm) > 64000:
        return result
    try:
        # Keep at least 128 ms of real trailing silence, but move the decoder endpoint.
        alternate = await asr.transcribe(pcm[: -96 * 32], 16000)
        if is_stop_request(alternate.text):
            return alternate
    except (RuntimeError, ValueError, OSError):
        return result
    return result


class LocalEndpoint:
    """Overlap one on-device decode with trailing silence. Never dispatch from it directly."""

    def __init__(self):
        self.job = None
        self.length = self.suffix = 0

    def clear(self):
        if self.job is not None:
            self.job.cancel()
            self.job = None

    def prepare(self, vad, asr):
        if self.job is not None or not isinstance(asr, LocalSenseVoiceASR) or not isinstance(vad, SileroVAD):
            return
        candidate = vad.quiet_ending()
        if not candidate:
            return
        audio, self.suffix = candidate
        self.length = len(audio) + self.suffix

        async def decode():
            try:
                return await asr.transcribe(audio + bytes(self.suffix), 16000)
            except (RuntimeError, ValueError, OSError):
                return None  # Fall back to the original complete recording.

        self.job = asyncio.create_task(decode())

    def take(self, pcm):
        if self.job is None:
            return None
        # Additional speech extends the utterance. Even an unvoiced sound in the predicted
        # silence must force a complete decode. The session clears this object on every cut.
        if len(pcm) != self.length or rms_dbfs(pcm[-self.suffix :]) > -58:
            self.clear()
            return None
        job, self.job = self.job, None
        return job
