"""Event-driven adapter for the upstream Windows WebSocket / media client."""

import asyncio
import json
import logging
import os
import socket
import subprocess
import threading
from pathlib import Path
from urllib.request import Request

import guarded_ui
import flow_desktop
import miniskydive_win as ms
import model_catalog
import model_profiles

from skydive_agent.actions.windows_executor import list_windows_displays
from skydive_agent.agent.quick_plan import navigation
from skydive_agent.config import load_config

log = logging.getLogger("quick")
ROOT = Path(ms.__file__).resolve().parents[1]
PROFILE = ROOT / "config.toml"
SETTINGS_LOCK = threading.RLock()


def preferences():
    # Only send non-secret fields to QML. Keep existing credentials in the original store.
    cfg = load_config(PROFILE)
    c = dict(
        dialect=cfg.llm.dialect,
        url=cfg.llm.base_url,
        model=cfg.llm.model,
        reasoning_effort=getattr(cfg.llm, "reasoning_effort", "auto"),
        asr_mode=cfg.asr.mode,
        asr_profile=cfg.asr.local_profile,
        asr_endpoint=cfg.asr.endpoint,
        asr_model=cfg.asr.model,
        tts_enabled=cfg.tts.enabled,
        tts_mode=cfg.tts.mode,
        tts_voice=cfg.tts.voice,
        tts_endpoint=cfg.tts.endpoint,
        tts_model=cfg.tts.model,
        virtual_cursor=True,
        local_app_commands=True,
        local_workflows=True,
        local_web_commands=True,
        guarded_navigation=True,
        display_target="auto",
        device_target="windows",
        capture_max_edge=cfg.agent.watch_max_edge,
        capture_jpeg_quality=cfg.agent.jpeg_quality,
        route_replies_to_captions=True,
        theme="glass",
        ui_language="auto",
    )
    s = ms._load_saved_win_settings()
    c.update({k: s[k] for k in c if k in s})
    c["modelProfiles"] = model_profiles.options(s, cfg.llm)
    c["reasoning_effort"] = c["modelProfiles"][0]["reasoning_effort"]
    c["hasKey"] = c["modelProfiles"][0]["hasKey"]
    c["hasAsrKey"] = bool(s.get("asr_api_key") or cfg.asr.api_key())
    c["zh"] = ms.resolve_language(c["ui_language"]) == "zh-CN"
    c["displays"] = [dict(id=str(d["id"]), name=d["name"]) for d in list_windows_displays()]
    return c


def list_models(url, dialect, typed_key, profile_id=None):
    """Read the credential in the worker, never expose it to the panel."""
    key = typed_key.strip()
    if not key:
        with SETTINGS_LOCK:
            saved = ms._load_saved_win_settings()
            llm = load_config(PROFILE).llm
            try:
                key = model_profiles.lookup_key(saved, llm, profile_id, url, dialect)
            except ValueError:
                raise model_catalog.CatalogError("key") from None
    return asyncio.run(model_catalog.fetch(url, dialect, key))


def _write_settings(state):
    path = ms._win_settings_path()
    path.parent.mkdir(exist_ok=True, parents=True)
    temp = path.with_name("settings-quick.tmp")
    try:
        temp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def delete_profile(profile_id):
    with SETTINGS_LOCK:
        state = ms._load_saved_win_settings()
        model_profiles.remove(state, load_config(PROFILE).llm, profile_id)
        _write_settings(state)
    return preferences()


def save_options(fields):
    p = preferences()
    allowed = (set(p) - {"zh", "displays", "hasKey", "hasAsrKey", "modelProfiles"}) | {"token", "asr_api_key"}
    record = {k: v.strip() if isinstance(v, str) else v for k, v in fields.items() if k in allowed}
    for key in ("token", "asr_api_key"):
        if not record.get(key):
            record.pop(key, None)
    for key, lo, hi in (("capture_max_edge", 640, 3840), ("capture_jpeg_quality", 30, 95)):
        if key in record:
            record[key] = int(record[key])
            if not lo <= record[key] <= hi:
                raise ValueError(key)
    for field in (
        "url",
        "model",
        "asr_endpoint",
        "asr_model",
        "token",
        "asr_api_key",
        "tts_endpoint",
        "tts_model",
    ):
        if field in record:
            record[field] = ms._clean_ascii_field(record[field])
    with SETTINGS_LOCK:
        state = ms._load_saved_win_settings()
        # Never silently send a previous provider's credential to a new endpoint.
        from urllib.parse import urlsplit

        if (
            "asr_endpoint" in record and urlsplit(record["asr_endpoint"])[:2] != urlsplit(p["asr_endpoint"])[:2]
            and p["hasAsrKey"] and not record.get("asr_api_key")
        ):
            raise ValueError("newkey")
        if record.get("url") and not record["url"].startswith(("https://", "http://", "ws://", "wss://")):
            raise ValueError("url")
        connection = {k: record.pop(k) for k in ("dialect", "model", "url", "token", "reasoning_effort") if k in record}
        if connection or "profileId" in fields:
            llm = load_config(PROFILE).llm
            model_profiles.activate(
                state, llm, connection, fields.get("profileId"), fields.get("profileName")
            )
            model_profiles.protect_active(state, llm)
        state.update(record)
        _write_settings(state)
    return preferences()


class EventQueue:
    def __init__(self, signal):
        self.signal = signal

    def put(self, item):
        signal = self.signal
        if signal is None:
            return
        kind, data = item
        if kind == "task":
            data = dict(data, rowkey=ms._session_task_id(data))
        if kind == "status" and isinstance(data, tuple):
            data = list(data)
        if isinstance(data, tuple):
            data = list(data)
        try:
            signal.emit(kind, data)
        except RuntimeError:
            pass


class Client(ms.MiniSkydiveWindowsClient):
    """Use the upstream commands, frame mapping, screen capture, ASR, mic, TTS and settings protocol.
    No Tk window / Tk timer is constructed. Connect only on a user request.
    """

    extra_capabilities = ("action_wait", "guarded_navigation", "duplex_control", "quick_flow_v1")
    flow = None
    allow_flow = False
    allow_direct = False
    typing_task = None
    manual_hold = False
    visual_publisher = None
    audio_block_s = 0.020
    parse_navigation = staticmethod(navigation)

    def __init__(self, signal):
        self.ui_queue = EventQueue(signal)
        self.out_queue = None
        self.net_loop = self._live_state_event = None
        self.stop_flag = threading.Event()
        self.live_on = False
        self.control_revision = 0
        self.control_hold = False
        self.voice_hold = False
        self.owns_backend = False
        self.ws_url = ""
        self.tts_player = ms.LocalDesktopTTSPlayer()
        self.session_id = ""
        self.navigation = None
        self.flow = self.prior_window = None
        self.dock_hwnd = 0
        self.origin_x, self.origin_y, self.screen_w, self.screen_h = ms.get_windows_primary_bounds()
        self.executor = ms.WindowsExecutor(coord_space="pixel", display_target="auto")
        self.executor.input_cancelled = self.input_blocked
        self.options(preferences())
        self.proc = None
        self.runner = None
        self.thread = None
        self.asr_selected = None

    def options(self, p):
        self.max_edge = p["capture_max_edge"]
        self.jpeg_quality = p["capture_jpeg_quality"]
        self.ui_language_pref = p["ui_language"]
        self.display_target = self.executor.display_target = p["display_target"]
        self.tts_enabled = p["tts_enabled"]
        self.virtual_cursor_enabled = p["virtual_cursor"]
        self.allow_navigation = p.get("guarded_navigation", True) is True and p["device_target"] == "windows"
        self.allow_flow = (
            self.allow_navigation and p.get("local_workflows", True) is True and p.get("local_app_commands", True) is True
        )
        self.allow_direct = self.allow_flow and p.get("local_app_commands") is True
        self.allow_web = p.get("local_web_commands", True) is True
        if not self.allow_flow:
            self._end_flow()
            if self.visual_publisher:
                self.visual_publisher.clear_visual()
        if not self.allow_navigation:
            self._cancel_navigation()

    def _cancel_navigation(self):
        if self.navigation:
            self.navigation.cancel.set()
            self.navigation = None

    def _end_flow(self):
        self.manual_hold = False
        self.typing_task = None
        current, self.flow = self.flow, None
        if current:
            current.close()
            publisher = self.visual_publisher
            if publisher:
                publisher.clear_visual()

    def retain_visual(self):
        return self.allow_flow and self.owns_backend and not self.control_hold and not self.stop_flag.is_set()

    def _capture_flow(self):
        return ms.capture_windows_screen(max_edge=self.max_edge, jpeg_quality=self.jpeg_quality,
                                         seq=0, display_target=self.display_target)

    async def execute_flow(self, item, frames):
        run = self.flow
        if run and run.task_id == item.get("flow_task") and not self.control_hold and self.input_blocked():
            return {"status": "held", "sent": False}
        if not self.owns_backend or not self.allow_flow or not run or self.input_blocked():
            return {"status": "waiting"}
        if not self.allow_web and isinstance(item.get("flow"), list) and item["flow"][:1] in (["link"], ["read"]):
            return {"status": "waiting"}
        result = await run.execute(item, frames)
        if result.get("status") == "verified" and self.flow is run:
            record = item["flow"]
            op = record[0]
            detail = result.get("artifact") or result.get("count") or (record[1] if len(record) > 1 else "")
            self.ui_queue.put(("flow_receipt", {
                "rowkey": ms._session_task_id({"session": self.session_id, "task_id": run.task_id}),
                "operation": "uncheck" if op == "check" and not record[2] else op,
                "detail": str(detail),
            }))
        return result

    def set_typing(self, active):
        run = self.flow
        if not run or self.control_hold or active == bool(self.typing_task):
            return False
        if not active and self.typing_task != run.task_id:
            return False
        if not active:
            run.return_from_editor()
        self.typing_task = run.task_id if active else None
        run.vision.invalidate()
        return self._post_net("json", {"type": "quick.typing", "data": {
            "task_id": run.task_id, "active": active,
        }})

    def pause_task(self, active):
        run = self.flow
        if not run or self.control_hold:
            return False
        previous = self.manual_hold
        if active:
            self.manual_hold = True
        if self._post_net("json", {"type": "quick.pause", "data": {"task_id": run.task_id, "active": active}}):
            return True
        self.manual_hold = previous
        return False

    def input_blocked(self):
        return self.control_hold or self.voice_hold or self.manual_hold or bool(self.typing_task) or self.stop_flag.is_set()

    def _post_net(self, kind, payload):
        if kind == "json" and payload.get("type") == "input.text.append":
            if self.control_hold:
                return False
            self._cancel_navigation()
            data = payload.get("data", {})
            if self.allow_navigation and not self.live_on:
                self.navigation = guarded_ui.Navigation(data.get("text", ""))
            payload = {**payload, "data": {
                **data, "guarded_navigation": self.navigation is not None, "control_revision": self.control_revision,
            }}
        return super()._post_net(kind, payload)

    def handle_control(self, kind, data):
        """Keep input blocked until this socket confirms the old task is quiescent."""
        if kind == "session.created":
            self.voice_hold = self.control_hold = False
            self._end_flow()
            self._post_net("json", {"type": "client.state", "data": {
                "duplex_fast": self.allow_navigation, "quick_flow": self.allow_flow and self.owns_backend,
                "quick_direct": self.allow_direct and self.owns_backend,
            }})
        if kind == "input.interrupted":
            if data.get("control_revision") == self.control_revision and self.control_hold:
                self.voice_hold = self.control_hold = False
                self.ui_queue.put(("interrupted", self.control_revision))
            return True
        if kind == "input.withdrawn":
            if data.get("control_revision") == self.control_revision:
                self.ui_queue.put(("withdrawn", self.control_revision))
            return True
        if self.control_hold and kind in (
            "tts.speak", "say", "ink.draw", "live.transcript", "live.activity", "live.unclear",
            "computer.label.updated", "task.updated", "cursor.move", "touch.ripple", "error",
        ):
            return True
        if kind == "quick.paused":
            run = self.flow
            if run and run.task_id == data.get("task_id") and not self.control_hold:
                if not data["active"] and self.manual_hold:
                    run.return_from_editor()
                    run.refresh_required = True
                self.manual_hold = bool(data["active"])
                run.vision.invalidate()
                self.ui_queue.put(("manual_pause", {
                    "rowkey": ms._session_task_id({**data, "session": self.session_id}),
                    "active": self.manual_hold,
                }))
            return True
        if kind == "quick.answer":
            if not self.control_hold:
                self.ui_queue.put(("aside_answer", str(data.get("text") or "")))
            return True
        if kind == "quick.aside":
            if not self.control_hold:
                self.ui_queue.put(("aside", {**data, "rowkey": ms._session_task_id({**data, "session": self.session_id})}))
            return True
        if kind == "task.updated":
            tid = data.get("task_id")
            if (self.allow_flow and self.owns_backend and data.get("quick_flow") and data.get("state") == "active"
                    and (self.flow is None or self.flow.task_id != tid)):
                self._end_flow()
                self.flow = flow_desktop.Run(self, tid, str(data.get("title", "")), self._capture_flow)
                self.flow.start()
            elif self.flow and self.flow.task_id == tid and data.get("state") != "active":
                if data.get("outcome") == "taken_over":
                    data["stop_reason"] = self.flow.stop_reason or "target"
                self._end_flow()
        if kind == "live.activity" and data.get("who") == "user":
            self.voice_hold = bool(data.get("active"))
            if self.flow:
                self.flow.vision.invalidate()
            if self.voice_hold:
                self._cancel_navigation()
                self.tts_player.stop()
        if kind == "live.state" and not data.get("on"):
            self.voice_hold = False
        if kind == "live.unclear":
            self.ui_queue.put(("unclear", True))
            return True
        if kind == "live.transcript" and data.get("role") == "user":
            self.ui_queue.put(("draft", "" if data.get("final") else str(data.get("text") or "").strip()))
            return True
        return False

    async def _execute_frame_action(self, parsed, target, frames, frame_seq):
        if self.input_blocked():
            return False, "superseded"
        run = self.flow
        if run and run.refresh_required and parsed.verb in ("click", "double_click", "right_click", "drag",
                                                           "hotkey", "type", "press", "scroll", "nav"):
            run.refresh_required = False
            # A buffered pixel/keyboard command is only valid before the pause.
            # Named commands instead query their target and state afresh on dispatch.
            return False, "visual_target_changed"
        if run and parsed.verb in ("click", "double_click", "right_click"):
            if run.lost():
                return False, "desktop_taken_over"
            try:
                current = await asyncio.to_thread(
                    run.vision.target_current, frames.observed(frame_seq), parsed.args["x"], parsed.args["y"],
                )
            except Exception:  # noqa: BLE001 - any capture provider failure must veto the click
                current = False
            if run.lost():
                return False, "desktop_taken_over"
            if not current:
                return False, "visual_target_changed"
        if run and parsed.verb in ("type", "hotkey", "press") and not await asyncio.to_thread(run._bind):
            return False, "desktop_taken_over"
        chain = self.navigation
        if parsed.verb == "nav":
            if not chain or self.live_on or self.stop_flag.is_set() or not self.allow_navigation:
                return False, "nav_interrupted"
            return await asyncio.to_thread(chain.select, parsed.args["text"])
        hwnd = None
        if chain:
            chain.anchor = None
            if parsed.verb == "click" and parsed.args.get("button", "left") == "left":
                frame = frames.lookup(frame_seq)
                if frame and frame.display_bounds and frame.width > 0 and frame.height > 0:
                    try:
                        desktop = guarded_ui.Desktop()
                        point = ms.map_windows_coords(
                            parsed.args["x"], parsed.args["y"], frame=frame, primary_bounds=frame.display_bounds,
                        )
                        hwnd = desktop.point(*point)
                    except (ValueError, OSError, TypeError):
                        pass  # Optional targeting cannot fail the primary click.
        if self.input_blocked():
            return False, "superseded"
        if run and parsed.verb in ("open_app", "open_url"):
            if run.lost():
                return False, "desktop_taken_over"
            result = await super()._execute_frame_action(parsed, target, frames, frame_seq)
            if result[0] and run is self.flow:
                run.after_launch(parsed)
        elif run and parsed.verb not in (
            "wait", "say", "done", "noop", "escalate", "pen", "marker", "label", "caption", "clear",
        ):
            if run.lost():
                return False, "desktop_taken_over"
            with run.injecting():
                result = await super()._execute_frame_action(parsed, target, frames, frame_seq)
                if result[0] and run is self.flow:
                    run.after_external_input()
        else:
            result = await super()._execute_frame_action(parsed, target, frames, frame_seq)
        if result[0] and hwnd and chain is self.navigation:
            try:
                chain.begin(desktop, hwnd)
            except OSError:
                chain.anchor = None
        return result

    def _hydrate_saved_settings_to_backend(self):
        saved = ms._load_saved_win_settings()
        self._apply_saved_win_settings(model_profiles.backend_settings(saved, load_config(PROFILE).llm))
        profile = saved.get("asr_profile")
        if saved.get("asr_mode") != "local" or not profile or profile == "sensevoice-small":
            self.asr_selected = None
            return
        if self.asr_selected == profile:
            return
        payload = json.dumps({"profile": profile, "download_async": True}).encode("utf8")
        req = Request(
            self._http_base() + "/v1/asr/models/select",
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        try:
            with ms._NO_PROXY_OPENER.open(req, timeout=3) as response:
                if response.status == 200:
                    self.asr_selected = profile
        except OSError:
            log.warning("ASR selection pending")

    def apply(self):
        if self.ws_url and self.out_queue is not None:
            self._post_net("json", {"type": "client.state", "data": {
                "duplex_fast": self.allow_navigation, "quick_flow": self.allow_flow and self.owns_backend,
                "quick_direct": self.allow_direct and self.owns_backend,
            }})

            def later():
                self._hydrate_saved_settings_to_backend()
                self._sync_runtime_config_from_backend()

            threading.Thread(target=later, daemon=True).start()

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop_flag.clear()
        self.thread = threading.Thread(target=self._worker, daemon=True, name="MiniSkydive transport")
        self.thread.start()

    def _launch(self):
        # Start our own instance of the unmodified server. Never forward saved tokens to
        # another process if the default loopback port is already in use.
        self.asr_selected = None
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", 8790))
            except OSError:
                sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        base = f"127.0.0.1:{port}"
        (ROOT / "runs").mkdir(exist_ok=True)
        env = dict(
            os.environ,
            PYTHONPATH=str(ROOT / "src"),
            PYTHONUTF8="1",
            PYTHONUNBUFFERED="1",
            SKYDIVE_QUICK_HISTORY_SCOPE=ms._load_saved_win_settings().get("quick_history_scope", ""),
            NO_PROXY="127.0.0.1,localhost,::1",
            no_proxy="127.0.0.1,localhost,::1",
        )
        args = [
            str(ROOT / ".venv/Scripts/python.exe"),
            "-m",
            "skydive_agent.cli",
            "serve",
            "--config",
            str(PROFILE),
            "--target",
            "windows",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--live",
        ]
        with (ROOT / "runs" / "quick-backend.log").open("wb") as out:
            self.proc = subprocess.Popen(
                args,
                env=env,
                cwd=ROOT,
                stdout=out,
                stderr=out,
                stdin=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        for _ in range(180):
            if self.stop_flag.is_set():
                return
            if self.proc.poll() is not None:
                raise RuntimeError("Server stopped during startup")
            try:
                with ms._NO_PROXY_OPENER.open("http://" + base + "/health", timeout=0.4) as r:
                    if "state" in json.load(r) and self.proc.poll() is None:
                        self.ws_url = "ws://" + base + "/v1/session"
                        self.owns_backend = True
                        return
            except OSError:
                pass
            self.stop_flag.wait(0.2)
        raise TimeoutError("Server startup timeout")

    def _worker(self):
        try:
            self.ui_queue.put(("status", "Connecting"))
            self._launch()
            if not self.stop_flag.is_set():
                asyncio.run(self._listen())
        except Exception as exc:
            if not self.stop_flag.is_set():
                log.error("Startup: %s", type(exc).__name__)
                self.ui_queue.put(("status", "Offline"))
        finally:
            self._end_flow()
            if self.proc and self.proc.poll() is None and not self.stop_flag.is_set():
                self.proc.terminate()
            self.owns_backend = False

    async def _listen(self):
        self.runner = asyncio.create_task(self._network_main())
        try:
            while not self.stop_flag.is_set() and self.proc.poll() is None and not self.runner.done():
                await asyncio.sleep(0.2)
            if not self.stop_flag.is_set():
                raise RuntimeError("Backend exited")
        finally:
            self.runner.cancel()
            await asyncio.gather(self.runner, return_exceptions=True)

    def toggle(self, value):
        self._cancel_navigation()
        self.live_on = value
        self._wake_live_event()
        return self._post_net("json", {"type": "live.start" if value else "live.stop", "data": {}})

    def interrupt(self, scope="replace"):
        self.control_hold = True
        self._end_flow()
        self.control_revision += 1
        self._cancel_navigation()
        self.tts_player.stop()
        revision = self.control_revision
        if self._post_net("json", {"type": "computer.input.nack", "data": {
            "scope": scope, "control_revision": revision,
        }}):
            return revision
        self.control_hold = False
        return None

    def stop(self):
        return self.interrupt("user")

    def close(self):
        self._end_flow()
        self._cancel_navigation()
        if not self.thread:
            return
        self.stop()
        self.toggle(False)
        self.stop_flag.set()
        if self.owns_backend:
            self._request_owned_backend_shutdown()
        self.thread.join(1.6)
        proc = self.proc
        if proc and proc.poll() is None:
            try:
                proc.wait(6.0)
            except subprocess.TimeoutExpired:
                proc.terminate()
