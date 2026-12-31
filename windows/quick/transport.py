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

import flow_desktop
import guarded_ui
import llada_live
import miniskydive_win as ms
import model_catalog
import model_profiles
import named_click

from skydive_agent.actions.windows_executor import list_windows_displays
from skydive_agent.agent.live_intent import read_choices
from skydive_agent.agent.live_vision import local_venus
from skydive_agent.agent.quick_plan import navigation
from skydive_agent.config import load_config

log = logging.getLogger("quick")
ROOT = Path(ms.__file__).resolve().parents[1]
PROFILE = ROOT / "config.toml"
SETTINGS_LOCK = threading.RLock()


def local_speech_enabled(config):
    from types import SimpleNamespace

    return (config.get("llada_fast") is True and config.get("llada_vision") is True
            and config.get("device_target") == "windows"
            and local_venus(SimpleNamespace(base_url=config.get("url"), model=config.get("model"))))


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
        llada_enabled=False,
        llada_url=llada_live.WEB_URL,
        llada_playback=True,
        llada_vision=False,
        llada_fast=False,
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
        stop_on_takeover=True,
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
    c["stop_on_takeover"] = c["stop_on_takeover"] is not False
    c["llada_enabled"] = c["llada_enabled"] is True
    c["llada_playback"] = c["llada_playback"] is True
    c["llada_vision"] = c["llada_vision"] is True
    c["llada_fast"] = c["llada_fast"] is True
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
    for flag in ("stop_on_takeover", "llada_enabled", "llada_playback", "llada_vision", "llada_fast"):
        if flag in record and type(record[flag]) is not bool:
            raise ValueError(flag)
    if record.get("llada_enabled", p.get("llada_enabled")) or record.get("llada_url"):
        try:
            llada_live.endpoint(record.get("llada_url", p.get("llada_url")))
        except llada_live.LiveError as exc:
            raise ValueError("llada") from exc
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

    @property
    def extra_capabilities(self):
        caps = ("action_wait", "guarded_navigation", "duplex_control", "quick_flow_v1")
        return (*caps, "quick_launch_ack_v1", "quick_caption_v1", "quick_live_v1",
                "quick_options_v1") if getattr(self, "owns_backend", False) else caps

    flow = None
    llada_active = False
    llada_vision = False
    llada_fast = False
    live_options = None
    speech_gate = None
    stop_on_takeover = True
    allow_flow = False
    allow_direct = False
    named_request = None
    recent_actions = None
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
        # Quick acknowledges launches on observed foreground readiness, so it
        # does not need the legacy executor's unconditional post-launch sleep.
        self.executor = ms.WindowsExecutor(coord_space="pixel", display_target="auto", app_open_wait_ms=0)
        self.executor.input_cancelled = self._input_cancelled
        self.executor.click_guard = self._check_named_click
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
        self.llada_vision = p.get("llada_vision") is True
        self.llada_fast = local_speech_enabled(p)
        self.virtual_cursor_enabled = p["virtual_cursor"]
        self.stop_on_takeover = p.get("stop_on_takeover") is not False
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

    def capture_foreground(self):
        # The first frame can precede task.updated, so record it even before Run exists.
        run = self.flow
        if getattr(run, "stop_on_takeover", self.stop_on_takeover):
            return None
        desktop = run.desktop if run else guarded_ui.Desktop()
        return desktop.identity(desktop.user.GetForegroundWindow())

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
        return (self.control_hold or self.voice_hold or self.manual_hold or bool(self.typing_task)
                or self.stop_flag.is_set() or self.speech_blocked())

    def speech_blocked(self):
        return self.speech_gate is not None and self.speech_gate.blocked

    def live_control(self, active):
        self.live_options = None
        run = self.flow
        if run:
            run.vision.invalidate()
        return self._post_net("json", {"type": "quick.speech", "data": {
            "active": active, "connected": self.llada_active, "observe": self.llada_vision,
            "fast": self.llada_fast, "turn": self.speech_gate.turn if self.speech_gate else 0,
        }})

    def option_context(self):
        state = self.live_options
        gate = self.speech_gate
        if (state and gate and gate.blocked and state[0] == gate.turn and self.owns_backend
                and self.llada_active and self.llada_fast and self.allow_flow and not self.stop_flag.is_set()
                and not (self.control_hold or self.manual_hold or self.typing_task or self.flow)):
            return state[1]
        return None

    def _input_cancelled(self):
        return self.input_blocked() or flow_desktop.dispatch_cancelled()

    def _check_named_click(self, verb, x, y):
        current = self.named_request
        return current is None or (
            named_click.guard_model(current[1], verb, x, y) and self.named_request is current
        )

    def _veto(self, run):
        # No input has been sent. An interjection during a capture or handoff
        # invalidates just that observation, not the user's desktop ownership.
        if run is not self.flow or run.stop.is_set() or self.control_hold or self.stop_flag.is_set():
            return False, "superseded"
        if self.voice_hold or self.manual_hold or self.typing_task or self.speech_blocked():
            return False, "visual_target_changed"
        if not run.stop_on_takeover and not run.revoked:
            return False, "foreground_changed"
        return False, "desktop_taken_over"

    def _post_net(self, kind, payload):
        if kind == "json" and payload.get("type") in ("input.text.append", "live.start") and self.recent_actions:
            # Piggyback on the next real request. No extra model turn, capture or replay.
            if context := self.recent_actions.snapshot():
                payload = {**payload, "data": {**payload.get("data", {}), "local_context": context}}
        if kind == "json" and payload.get("type") == "input.text.append":
            if self.control_hold:
                return False
            self._cancel_navigation()
            data = payload.get("data", {})
            if self.allow_navigation and not self.live_on:
                self.navigation = guarded_ui.Navigation(data.get("text", ""), stop_on_takeover=self.stop_on_takeover)
            payload = {**payload, "data": {
                **data, "guarded_navigation": self.navigation is not None, "control_revision": self.control_revision,
            }}
        return super()._post_net(kind, payload)

    def handle_control(self, kind, data):
        """Keep input blocked until this socket confirms the old task is quiescent."""
        if kind == "quick.options":
            gate, lines = self.speech_gate, data.get("lines")
            if (self.owns_backend and gate and gate.blocked and data.get("turn") == gate.turn
                    and isinstance(lines, list) and len(lines) <= 64
                    and all(isinstance(line, str) and len(line) <= 90 for line in lines)):
                choices = read_choices(lines, [line.split("|")[1] for line in lines if line.count("|") == 2])
                self.live_options = (gate.turn, choices)
            return True
        if kind == "tts.speak" and self.llada_active:
            self._post_net("json", {"type": "tts.state", "data": {"speaking": False}})
            return True
        if kind == "session.created":
            self.named_request = None
            self.voice_hold = self.control_hold = False
            self._end_flow()
            self._post_net("json", {"type": "client.state", "data": {
                "duplex_fast": self.allow_navigation, "quick_flow": self.allow_flow and self.owns_backend,
                "quick_direct": self.allow_direct and self.owns_backend,
            }})
            if self.llada_active:
                self.live_control(self.speech_blocked())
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
            if data.get("task_id") and (not self.flow or self.flow.task_id != data["task_id"] or self.input_blocked()):
                return True
            if not self.control_hold:
                self.ui_queue.put(("aside_answer", {
                    "text": str(data.get("text") or ""), "partial": bool(data.get("partial")),
                }))
            return True
        if kind == "quick.aside":
            if not self.control_hold:
                self.ui_queue.put(("aside", {**data, "rowkey": ms._session_task_id({**data, "session": self.session_id})}))
            return True
        if kind == "task.updated":
            tid = data.get("task_id")
            if data.get("state") == "active" and data.get("title"):
                target = named_click.parse(data["title"])
                self.named_request = (tid, target) if target else None
            elif self.named_request and self.named_request[0] == tid and data.get("state") != "active":
                self.named_request = None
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

    def owns_command(self, item):
        run = self.flow
        return bool(
            self.owns_backend and self.allow_flow and run and not run.closed and not run.stop.is_set()
            and item.get("flow_task") == run.task_id and item.get("mode") == "drive"
        )

    async def execute_launch(self, item):
        run = self.flow
        cid = item.get("cmd_id")
        if (
            not self.owns_command(item)
            or "flow" in item or "line" in item or not isinstance(cid, str) or not cid
            or cid in run.launch_ids or len(run.launch_ids) >= 24
        ):
            return False, "launch_unverified"
        action = flow_desktop.launch_command(item.get("launch"))
        if not action:
            return False, "launch_unverified"
        # A registered launch has no coordinates or text destination. In
        # follow mode only cancellation can veto it. Still verify the target.
        cancelled = run.lost if run.stop_on_takeover else run.is_set
        if cancelled():
            return self._veto(run)
        run.launch_ids.add(cid)
        if self.navigation:
            self.navigation.anchor = None
        # Recheck after resolving a name or shortcut, immediately before
        # handing it to Windows. An uncertain launch is never retried here.
        with flow_desktop.checked_dispatch(cancelled):
            result = await self.executor.execute(action, None)
        if run.is_set():
            return False, "superseded"
        if run.activity.intervened:
            run.stop_reason = "input"
            return False, "desktop_taken_over"
        if not result.ok:
            return False, "launch_unverified"
        run.after_launch(action)
        if await run.confirm_launch():
            return True, None
        if run.is_set():
            return False, "superseded"
        if run.stop_on_takeover and run.stop_reason in ("input", "window"):
            return False, "desktop_taken_over"
        return False, "launch_unverified"

    async def _execute_frame_action(self, parsed, target, frames, frame_seq):
        run = self.flow
        if self.input_blocked():
            return self._veto(run) if run else (False, "superseded")
        if self.named_request and (
            parsed.verb in ("double_click", "right_click", "drag", "mouse_down", "stroke", "circle", "ellipse")
            or (parsed.verb == "click" and parsed.args.get("button", "left") != "left")
        ):
            return False, "named_target_mismatch"
        if run and parsed.verb in (
            "click", "double_click", "right_click", "move", "drag", "mouse_down", "scroll",
            "type", "hotkey", "press", "nav",
        ):
            if not run.prepare_frame(frames, frame_seq):
                return self._veto(run)
            if run.before_launch_frame(frame_seq):
                return False, "visual_target_changed"
        if run and run.refresh_required and parsed.verb in ("click", "double_click", "right_click", "drag",
                                                           "hotkey", "type", "press", "scroll", "nav"):
            run.refresh_required = False
            # A buffered pixel/keyboard command is only valid before the pause.
            # Named commands instead query their target and state afresh on dispatch.
            return False, "visual_target_changed"
        if run and parsed.verb in ("click", "double_click", "right_click"):
            if run.lost():
                return self._veto(run)
            try:
                current = await asyncio.to_thread(
                    run.vision.target_current, frames.observed(frame_seq), parsed.args["x"], parsed.args["y"],
                )
            except Exception:  # noqa: BLE001 - any capture provider failure must veto the click
                current = False
            if run.lost():
                return self._veto(run)
            if not current or run.refresh_required:
                run.refresh_required = False
                return False, "visual_target_changed"
        if run and parsed.verb in ("type", "hotkey", "press") and not await asyncio.to_thread(run._bind):
            return self._veto(run)
        if run and run.refresh_required and parsed.verb in ("type", "hotkey", "press"):
            # A complete pause/resume can race the asynchronous foreground handoff.
            run.refresh_required = False
            return False, "visual_target_changed"
        chain = self.navigation
        if parsed.verb == "nav":
            if run and run.lost():
                return self._veto(run)
            if not chain or self.live_on or self.stop_flag.is_set() or not self.allow_navigation:
                return False, "nav_interrupted"
            return await asyncio.to_thread(chain.select, parsed.args["text"])
        destination = hwnd = expected = point = None
        shell = False
        if chain:
            chain.anchor = None
        if (run or chain) and parsed.verb in ("click", "double_click", "right_click", "mouse_down", "drag"):
            frame = frames.lookup(frame_seq)
            if frame and frame.display_bounds and frame.width > 0 and frame.height > 0:
                try:
                    desktop = run.desktop if run else guarded_ui.Desktop()
                    x, y = ("x1", "y1") if parsed.verb == "drag" else ("x", "y")
                    point = ms.map_windows_coords(
                        parsed.args[x], parsed.args[y], frame=frame, primary_bounds=frame.display_bounds,
                    )
                    clicked = desktop.point(*point)
                    if run:
                        destination = desktop.identity(clicked)
                        if not destination or destination[1] == os.getpid():
                            return False, "visual_target_changed"
                        if parsed.verb in ("click", "double_click") and parsed.args.get("button", "left") == "left":
                            if run.stop_on_takeover:
                                expected = run.launcher_target(destination)
                            else:
                                shell = flow_desktop.local_apps.Windows().is_launcher(destination)
                    if chain and parsed.verb == "click" and parsed.args.get("button", "left") == "left":
                        hwnd = clicked
                except (ValueError, OSError, TypeError):
                    if run:
                        return False, "visual_target_changed"
        if self.input_blocked():
            return self._veto(run) if run else (False, "superseded")
        if run and parsed.verb not in (
            "wait", "say", "done", "noop", "escalate", "pen", "marker", "label", "caption", "clear",
        ):
            if run.lost():
                return self._veto(run)
            origin = run.anchor[:2]
            with run.injecting(destination, launcher_point=point if expected or shell else None):
                commits = getattr(self.executor, "input_commits", None)
                result = await super()._execute_frame_action(parsed, target, frames, frame_seq)
                if result[1] == "named_target_mismatch":
                    return result
                if run.revoked:
                    return False, "desktop_taken_over"
                if run.dispatch_changed:
                    if run.is_set():
                        return False, "superseded"
                    if not result[0] and commits is not None and commits == self.executor.input_commits:
                        return False, "foreground_changed"
                    # A partial drag or text chunk must never be replayed.
                    run.closed = True
                    return False, "input_unverified"
                if not result[0]:
                    return result
                accepted = (
                    run.after_launcher_click(destination, expected) if expected else run.after_external_input(destination)
                )
                if not accepted:
                    # The OS may already have received the action. Never let
                    # a pause be mistaken for a retryable stale observation.
                    return False, "superseded" if run.is_set() else "desktop_taken_over"
            if shell:
                await run.follow_shell(origin, destination)
                if run.is_set():
                    return False, "superseded"
            if not run.stop_on_takeover and (shell or not run.anchor or origin != run.anchor[:2]):
                # Discard buffered navigation after activation. A successful
                # click has already been sent and must not be retried.
                run.launch_frame = frames.latest.seq if frames.latest else frame_seq
                frames.clear_visual()
                return result
            if expected:
                # Watch input again while the shell activates the application.
                # Do not ACK the click early or start a nav chain on Explorer.
                if not await run.confirm_launch():
                    run.revoked = True
                    if run.is_set():
                        return False, "superseded"
                    if run.stop_reason not in ("input", "window"):
                        run.stop_reason = "launch"
                    return False, "desktop_taken_over"
                latest = frames.latest
                if latest is None:
                    run.revoked = True
                    run.stop_reason = "focus"
                    return False, "desktop_taken_over"
                run.launch_frame = latest.seq
                frames.clear_visual()
                return result
        else:
            result = await super()._execute_frame_action(parsed, target, frames, frame_seq)
        if result[0] and hwnd and chain and chain is self.navigation:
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
