"""Fast, conservative routing for input received *during* a Windows Quick operation."""

from __future__ import annotations

import asyncio
import re
from contextlib import suppress

from .duplex import is_stop_request

_QUEUE = re.compile(
    r"^(?:/next\s+|(?:等你|等|先等)?(?:这个|当前(?:任务)?|上一个|这件事|这步)?"
    r"(?:做完|结束|完成|执行完|弄完|处理完)(?:了|后|以后|之后)?[，,、\s]*(?:再|接着|然后)|"
    r"(?:排队|加入队列|下一项)[：:\s]+|(?:after (?:you finish|that|this)|when (?:done|finished))[,:\s]+)",
    re.IGNORECASE,
)
_PROGRESS = re.compile(
    r"(?:你)?(?:现在|目前|这次|当前|任务)?(?:做到哪(?:里|一步)?了?|进行到哪(?:里|一步)?了?|"
    r"进度(?:怎么样|如何|呢|多少|到哪了)?|完成了吗|还要多久|在做什么|到哪了|"
    r"status|progress(?: update)?|how(?:'s| is) it going|what are you doing)",
    re.IGNORECASE,
)
_ASK = re.compile(
    r"^(?:(?:顺便|另外|插一句|我)?(?:问(?:你|一下|个问题)?|请问)[，,：:\s]*|为什么|请解释|解释一下|"
    r"什么是|谁是|如何理解|what(?:'s| is| are) |why |who |explain |how does |tell me about )"
    r"|(?:是什么意思|是什么|怎么算|有什么区别|有什么用)[？?。]*$",
    re.IGNORECASE,
)
_AMEND = re.compile(
    r"^(?:不对|等等[，,]|等一下[，,]|改成|改为|换成|换到|应该是|我说的是|刚才说错|改一下|"
    r"actually\b|instead\b|change (?:it|that) to\b|i meant\b)",
    re.IGNORECASE,
)
_ACK = re.compile(r"(?:嗯+|哦+|好的?|行|知道了|明白了|谢谢|ok(?:ay)?|thanks?)", re.IGNORECASE)


def route(text: str) -> tuple[str, str]:
    text = text.strip()
    plain = text.strip("。，,！？!?… ")
    if re.fullmatch(r"(?:请)?先?暂停(?:任务|当前任务|一下|执行|操作)?|/?pause", plain, re.IGNORECASE):
        return "pause", ""
    if re.fullmatch(r"(?:请)?(?:继续|恢复)(?:任务|当前任务|执行|操作)?|接着做|/?resume", plain, re.IGNORECASE):
        return "resume", ""
    if is_stop_request(text):
        return "stop", ""
    if text.lower().startswith("/now "):
        return "replace", text[5:].strip()
    if text.lower().startswith("/ask "):
        return "ask", text[5:].strip()
    if match := _QUEUE.match(text):
        queued = text[match.end() :].strip("，, ：:")
        if queued:
            return "queue", queued
    if _PROGRESS.fullmatch(plain):
        return "progress", text
    if _ACK.fullmatch(plain):
        return "ignore", ""
    if _AMEND.search(text):
        return "amend", text
    if _ASK.search(text):
        return "ask", text
    # No extra model turn or screen capture to decide whether a new order
    # should preempt. Unknown imperatives always replace, never silently queue.
    return "replace", text


class Aside:
    """An independent, text-only response with no action parser, desktop tools, history or TTS."""

    def __init__(self):
        self.generation = 0
        self.job = None

    def cancel(self):
        self.generation += 1
        job, self.job = self.job, None
        if job and not job.done():
            job.cancel()
        return job

    def ask(self, llm, question, send, progress=None):
        self.cancel()
        token = self.generation

        async def answer():
            worker = None
            try:
                worker = llm.for_session(f"aside-{id(self)}-{token}")
                prompt = [
                    {
                        "role": "system",
                        "content": (
                            "Answer the independent question briefly in the user's language. Plain text only. "
                            "You cannot see, operate or change the desktop. Do not output commands or claim actions."
                        ),
                    },
                    {"role": "user", "content": question[:2000]},
                ]
                text = ""
                loop = asyncio.get_running_loop()
                next_update = 0.0
                async with asyncio.timeout(20):
                    async for delta in worker.stream_fast_action(prompt):
                        if token != self.generation:
                            return
                        text += delta
                        if len(text) >= 1600:
                            break
                        if progress and text.strip() and loop.time() >= next_update:
                            await progress(text.strip())
                            next_update = loop.time() + 0.12
                if token == self.generation:
                    await send(text[:1600].strip() or None)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - provider failures must not interrupt a desktop task
                if token == self.generation:
                    await send(None)
            finally:
                if worker is not None and worker is not llm and hasattr(worker, "aclose"):
                    with suppress(Exception):
                        await worker.aclose()

        self.job = asyncio.create_task(answer())
