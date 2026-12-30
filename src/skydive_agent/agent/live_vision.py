"""Speculative vision for a local Agent-Venus. No speculative desktop inputs."""

import asyncio
from urllib.parse import urlsplit


def local_venus(cfg):
    try:
        addr = urlsplit(cfg.base_url)
        return (
            cfg.model.lower() == "agent-venus-35ba3b"
            and addr.scheme in ("http", "https")
            and addr.hostname in ("127.0.0.1", "::1", "localhost")
            and not addr.username and not addr.password and not addr.query and not addr.fragment
            and addr.path.rstrip("/") in ("", "/v1")
        )
    except (ValueError, TypeError, AttributeError):
        return False


class LiveVision:
    """One connection warmer and at most one replaceable read-only frame per speech turn."""

    def __init__(self, runtime, capture):
        self.runtime = runtime
        self.capture = capture
        self.warm = self.preview = None
        self.closed = False

    async def _keep_warm(self):
        first = True
        while not self.closed and local_venus(self.runtime.cfg.llm):
            if first or self.runtime.is_idle:
                try:
                    if first:
                        await self.runtime._check_model_limit()
                        self.runtime._server_len_checked = True
                    else:
                        await self.runtime.llm.detect_max_model_len()
                except Exception:  # noqa: BLE001, S110 - optional discovery must not affect a live task
                    pass
            first = False
            await asyncio.sleep(32)

    async def _observe(self):
        try:
            # Give very brief clicks/noise a chance to subside, then overlap
            # vision encoding with the audio still arriving from the user.
            await asyncio.sleep(.12)
            if not self.runtime.is_idle:
                return
            frame = await self.capture(0)
            if frame is not None and not self.closed and self.runtime.is_idle and local_venus(self.runtime.cfg.llm):
                await asyncio.wait_for(self.runtime.llm.warm_live_frame(frame), 4)
        except Exception:  # noqa: BLE001, S110 - always take a new authoritative frame at dispatch
            pass

    def update(self, connected, speaking, observe):
        if self.preview is not None:
            self.preview.cancel()
            self.preview = None
        if self.closed or not connected or not local_venus(self.runtime.cfg.llm):
            if self.warm is not None:
                self.warm.cancel()
                self.warm = None
            return
        if self.warm is None or self.warm.done():
            self.warm = asyncio.create_task(self._keep_warm())
        # During a correction the active task already has a warm vision
        # connection. A second inference here can queue behind its request.
        if speaking and observe and self.runtime.is_idle and hasattr(self.runtime.llm, "warm_live_frame"):
            self.preview = asyncio.create_task(self._observe())

    async def close(self):
        self.closed = True
        jobs = [t for t in (self.preview, self.warm) if t is not None]
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
