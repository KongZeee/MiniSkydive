"""MiniSkydive Quick, Windows Qt Quick front end. Started from the installation's private venv."""

import asyncio
import ctypes
import json
import logging
import os
import statistics
import sys
import threading
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = (
    HERE.parents[1]
    if (HERE.parent / "miniskydive_win.py").is_file()
    else Path(os.environ["LOCALAPPDATA"]) / "Programs" / "MiniSkydive"
)
WIN = ROOT / "windows"
PACK = WIN / "quick-packages"
sys.path[:0] = list(map(str, [HERE, PACK, WIN, ROOT / "src"]))
os.environ.setdefault("QSG_RENDER_LOOP", "threaded")
os.environ.setdefault("QSG_RHI_BACKEND", "d3d11")
os.environ["QT_QUICK_CONTROLS_STYLE"] = "Basic"
os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
TEST = "--bench" in sys.argv or "--layout" in sys.argv or "--sample" in sys.argv
LOG = Path.cwd() if TEST else ROOT / "runs"
LOG.mkdir(exist_ok=True, parents=True)
if sys.stderr is None:
    sys.stderr = open(LOG / "quick-ui.log", "a", encoding="utf-8", buffering=1)
if sys.stdout is None:
    sys.stdout = sys.stderr
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
log = logging.getLogger("quick")
from PySide6.QtCore import QLockFile, QObject, QStandardPaths, Qt, QTimer, QUrl, Signal, Slot  # noqa: I001
from PySide6.QtGui import QDesktopServices, QIcon, QSurfaceFormat
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

import guarded_ui
import live_options
import llada_live
import local_apps
import local_receipts
import local_start
import local_tasks
import local_web
import model_catalog
import named_click
import task_status
import transport
from glass import Glass, RimProvider
from shortcuts import ToggleShortcut, offset_for_original
from skydive_agent.actions.windows_executor import recent_synthetic_esc
from skydive_agent.agent.duplex import is_stop_request
from skydive_agent.agent.quick_conversation import route
from skydive_agent.llm.effort import describe


class Bridge(QObject):
    changed = Signal(str, "QVariant")
    incoming = Signal(str, object)

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.fx = Glass(self)
        self.windows = {}
        self.live = False
        self.llada_call = None
        self.speech_gate = llada_live.SpeechGate()
        self.llada_owner = False
        self.local_turn = None
        self.option_plan = None
        self.llada_seq = -1
        self.probing_live = False
        self.live_escape = QTimer(self)
        self.live_escape.setInterval(20)
        self.live_escape.timeout.connect(self.stop_live_on_escape)
        self.client = None
        self.pending = None
        self.opening = None
        self.request_started = None
        self.local_job = None
        self.draining = None
        self.replacement = None
        self.recent_window = None
        self.recent_actions = local_receipts.RecentActions()
        self.pending_choices = None
        self.hidden = False
        self.tray = None
        self.shortcut = None
        self.tasks = []
        self.queue = []
        self.prior_window = None
        self.focus_timer = QTimer(self)
        self.focus_timer.timeout.connect(self.remember_focus)
        if not TEST and sys.platform == "win32":
            self.desktop = guarded_ui.Desktop()
            self.focus_timer.start(160)
        self.session = False
        self.config = transport.preferences()
        if TEST:
            self.config.update(
                url="http://127.0.0.1:8000/v1",
                model="your-vision-model",
                reasoning_effort="auto",
                dialect="deepseek",
                theme="glass",
                ui_language="zh-CN",
                zh=True,
                hasKey=False,
                hasAsrKey=False,
                asr_mode="local",
                tts_enabled=False,
                asr_profile="sensevoice-small",
                device_target="windows",
                virtual_cursor=True,
            )
            self.config["modelProfiles"] = [dict(
                id="default", name="Local", url=self.config["url"], model=self.config["model"],
                dialect=self.config["dialect"], reasoning_effort="auto", hasKey=False,
            )]
        self.fx.apply(self.config["theme"])
        self.incoming.connect(self.process, Qt.QueuedConnection)
        self.closed = False
        app.styleHints().colorSchemeChanged.connect(self.update_style)

    def update_style(self, *args):
        self.changed.emit("system_light", self.systemLight())

    def remember_focus(self):
        # Remember only the transient HWND/PID pair, never a background window's
        # name, contents or screenshot. Focus restoration checks both again.
        if not self.hidden and not self.closed:
            state = self.desktop.state()
            if state and state[1] != os.getpid():
                self.prior_window = state[:2]
                if self.client:
                    self.client.prior_window = self.prior_window

    @Slot(result=bool)
    def systemLight(self):
        return self.app.styleHints().colorScheme() == Qt.ColorScheme.Light

    @Slot(result=str)
    def chord(self):
        return self.shortcut.label if self.shortcut else ""

    @Slot(result="QVariantMap")
    def initial(self):
        return self.config

    @Slot(int, str)
    def probeLive(self, token, url):
        zh = self.config["zh"]
        if self.llada_call or self.probing_live or TEST:
            self.changed.emit("live_probe", {"id": token, "text": llada_live.message("busy", zh)})
            return
        self.probing_live = True

        def check():
            result = asyncio.run(llada_live.probe(url.strip()))
            if not self.closed:
                self.incoming.emit("live_probe", {"id": token, "text": llada_live.message(result, zh)})

        threading.Thread(target=check, name="Live handshake", daemon=True).start()

    def toggle_llada(self):
        if self.llada_call:
            self.close_llada()
            return
        if self.hidden or self.closed or TEST:
            return
        zh = self.config["zh"]
        if self.probing_live or self.live or (self.client and self.client.live_on):
            self.changed.emit("say", llada_live.message("busy", zh))
            return
        if self.config.get("device_target") != "windows":
            self.changed.emit("say", "请先选择 Windows 桌面" if zh else "Choose the Windows desktop first")
            return
        warm = (self.config.get("dialect") in ("deepseek", "qwen4")
                and self.config.get("model") not in (None, "", "your-vision-model"))
        fast = transport.local_speech_enabled(self.config)
        if warm and not self.client:
            self.client = transport.Client(self.incoming)
        if self.client:
            self.client.tts_player.stop()
            self.client.llada_active = True
            self.client.llada_fast = fast
            self.client.speech_gate = self.speech_gate
            if self.session:
                self.client.live_control(False)
            elif warm:
                self.client.start()
        self.llada_seq = -1
        self.llada_call = llada_live.LiveCall(self.config["llada_url"], self.config["llada_playback"], self.incoming,
                                              self.speech_gate, fast=fast)
        if fast and self.client:
            self.llada_call.option_context = self.client.option_context
        self.changed.emit("llada_state", "connecting")
        if sys.platform == "win32":
            self.live_escape.start()
        self.llada_call.thread.start()

    def stop_live_on_escape(self):
        # Live can run before the desktop backend (and its Esc handler) starts.
        if self.llada_call and self.desktop.key_down(0x1B) and not recent_synthetic_esc():
            self.action("stop")

    def close_llada(self, *, stopping=False):
        self.live_escape.stop()
        call, self.llada_call = self.llada_call, None
        if call:
            self.llada_owner = False
            self.local_turn = None
            self.option_plan = None
            call.cancel()
            if self.speech_gate.blocked and not stopping and not self.closed:
                self.interrupt()
            self.speech_gate.invalidate()
            if self.client:
                self.client.llada_active = False
                if self.session:
                    self.client.live_control(False)
            self.changed.emit("llada_state", "")

    def release_speech(self, turn):
        if self.speech_gate.release(turn):
            if self.client and self.session:
                self.client.live_control(False)
            self.changed.emit("speech_hold", False)
            self.retry_pending()

    def live_event(self, data):
        call, generation, kind, value, *stamp = data
        if self.hidden or call is not self.llada_call or generation != call.generation:
            return
        turn = stamp[0] if stamp else self.speech_gate.turn
        if turn != self.speech_gate.turn:
            return
        if kind == "ready":
            self.llada_seq = -1
            self.changed.emit("llada_state", value)
        elif kind == "onset":
            self.local_turn = None
            self.option_plan = None
            if self.client and self.session:
                self.client.live_control(True)
            self.changed.emit("speech_hold", True)
            self.changed.emit("llada_silence", True)
        elif kind == "preview":
            if self.client and self.session and self.client.llada_fast and self.speech_gate.blocked:
                self.client._post_net("json", {"type": "quick.preview", "data": {"turn": turn, "text": value}})
        elif kind == "options":
            self.option_plan = (turn, *value)
        elif kind == "settled":
            self.local_turn = (turn, value)
        elif kind == "conversation":
            self.release_speech(turn)
        elif kind in ("unclear", "halt"):
            if self.speech_gate.blocked:
                self.interrupt()
                self.release_speech(turn)
                if kind == "unclear":
                    self.process("unclear", True)
        elif kind == "caption":
            text, final = value
            self.changed.emit("say" if final else "answer_delta", text)
        elif kind == "silence":
            self.changed.emit("llada_silence", True)
        elif kind == "error":
            owned = self.llada_owner or self.speech_gate.blocked
            if owned and (self.local_job or self.pending or self.request_started or self.draining is not None
                          or any(t["state"] == "active" for t in self.tasks)):
                self.interrupt()
            self.close_llada(stopping=True)
            self.changed.emit("say", llada_live.message(value, self.config["zh"]))
        elif kind == "goal":
            seq, goal = value
            if seq <= self.llada_seq:
                return
            self.llada_seq = seq
            plan, self.option_plan = self.option_plan, None
            if plan and plan[:2] == (turn, goal):
                self.local_turn = None
                if (not TEST and self.client and self.client.option_context() is not None and not self.request_started
                        and not self.pending and not self.local_job and not self.opening and self.draining is None
                        and not any(row["state"] == "active" for row in self.tasks)):
                    self.llada_owner = True
                    self.open_local(goal, options=plan[2])
                else:
                    self.changed.emit("say", "任务状态已变化，未执行选择。" if self.config["zh"]
                                      else "Task changed. No selection made.")
            else:
                self.dispatch(goal, delegated=True)
            self.release_speech(turn)

    @Slot(str, str, str, str, bool, result=str)
    def effortHint(self, dialect, endpoint, model, choice, zh):
        return describe(dialect, endpoint.strip(), model.strip(), choice, zh)

    @Slot(str)
    def action(self, kind):
        if kind == "quit":
            for w in self.windows.values():
                w.hide()
            self.app.quit()
        elif kind == "stop":
            self.interrupt()
            self.close_llada(stopping=True)
        elif kind in ("pause", "resume") and self.client:
            self.client.pause_task(kind == "pause")
        elif kind == "mic":
            if self.llada_call or self.config.get("llada_enabled"):
                self.toggle_llada()
                return
            if self.local_job or self.opening or self.draining is not None:
                self.interrupt(("mic", "") if not self.live else None)
                return
            if self.pending:
                self.interrupt(("mic", "") if self.pending[0] != "mic" else None)
                return
            if self.live:
                if self.client:
                    self.client.toggle(False)
                self.process("live_state", dict(on=False, status_hint="Paused"))
            else:
                self.request("mic", "")
        elif kind == "clear":
            self.changed.emit("clear", True)
        elif kind == "toggle":
            w = self.windows["dock"]
            self.action("hide" if w.isVisible() and w.windowState() != Qt.WindowMinimized else "open")
        elif kind == "hide":
            if self.hidden:
                return
            self.hidden = True
            self.prior_window = None
            self.action("stop")
            if self.client and (self.live or self.client.live_on):
                self.client.toggle(False)
            self.process("live_state", dict(on=False, status_hint="Paused"))
            for w in self.windows.values():
                if w.isVisible():
                    w.hide()
        elif kind == "open":
            self.hidden = False
            w = self.windows["dock"]
            if w.windowState() == Qt.WindowMinimized:
                w.showNormal()
            elif not w.isVisible():
                w.show()
            w.raise_()
            w.requestActivate()
        elif kind == "settings":
            self.action("open")
            self.changed.emit("panel", 0)

    @Slot(str)
    def clipboard(self, txt):
        self.app.clipboard().setText(txt)

    @Slot(str)
    def showDocuments(self, task_id):
        # Only expose the fixed output folder. Never use a model-supplied path or launch a file.
        if any(t["id"] == task_id and t.get("artifact") for t in self.tasks):
            docs = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)
            if docs and (Path(docs) / "MiniSkydive").is_dir():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(docs) / "MiniSkydive")))

    @Slot(bool)
    def editing(self, active):
        if self.client and not self.hidden and not self.closed and self.draining is None:
            self.client.set_typing(active)

    @Slot(str, result=bool)
    def submit(self, text):
        return self.dispatch(text, delegated=False)

    def dispatch(self, text, *, delegated):
        text = text.strip()
        if not text or self.hidden or self.closed or TEST:
            return False
        intent, phrase = route(text)
        if intent in ("pause", "resume") and self.client and getattr(self.client, "flow", None):
            if self.client.pause_task(intent == "pause"):
                self.editing(False)
                return True
            return False
        if is_stop_request(text) or (delegated and text.strip(" 。.!！").casefold() in (
            "停止当前操作", "停止电脑操作", "暂停当前操作", "暂停电脑操作", "停止当前电脑操作", "取消当前操作",
        )):
            if delegated:
                self.interrupt()
            else:
                self.action("stop")
            return True
        running = any(row["state"] == "active" for row in self.tasks) or self.local_job or self.request_started
        if running and self.draining is None:
            if intent in ("ignore", "progress", "queue", "ask"):
                issued = self.aside(intent, phrase)
                if issued:
                    self.editing(False)
                return issued
            if intent == "replace" and phrase:
                text = phrase
        typed = not delegated and self.llada_call is not None
        if typed:
            self.local_turn = None
            self.llada_call.cut()
        self.llada_owner = delegated
        if (
            self.local_job or self.pending or self.draining is not None or self.request_started is not None
            or self.live or any(t["state"] == "active" for t in self.tasks)
        ):
            issued = self.interrupt(("text", text))
        else:
            issued = self.request("text", text)
        if typed:
            self.speech_gate.invalidate()
            self.changed.emit("speech_hold", False)
            self.changed.emit("llada_silence", True)
            if self.client and self.session:
                self.client.live_control(False)
        return issued

    def aside(self, intent, phrase):
        zh = self.config["zh"]
        if intent == "queue":
            if not phrase or len(self.queue) >= 6:
                self.changed.emit("say", "队列已满，未追加" if zh else "Queue full")
                return False
            self.queue.append(phrase)
            self.changed.emit("queued", len(self.queue))
            self.changed.emit("say", f"已排队 · {phrase[:76]}" if zh else f"Queued · {phrase[:76]}")
        elif intent == "progress":
            task = next((t for t in self.tasks if t["state"] == "active"), None)
            title = (task or {}).get("title") or "…"
            last = (task or {}).get("notes") or []
            note = last[-1] if last else title
            self.changed.emit("say", ("正在执行 · " if zh else "Working · ") + note[:140])
        elif intent == "ask":
            if not self.session or not self.client or not self.client._post_net(
                "json", {"type": "quick.ask", "data": {"text": phrase}}
            ):
                self.changed.emit("say", "当前仅在本机执行，问答连接尚未建立。" if zh else "Local task only. Chat is offline.")
                return False
            self.changed.emit("say", "任务继续，正在回答…" if zh else "Answering while the task continues…")
        return True

    def clear_queue(self):
        if self.queue:
            self.queue.clear()
            self.changed.emit("queued", 0)

    def run_queued(self, completed_id):
        if (
            self.hidden or self.closed or not self.queue or not self.tasks
            or self.tasks[0]["id"] != completed_id or self.tasks[0]["state"] != "done"
            or self.pending or self.request_started or self.draining is not None or self.local_job
        ):
            return
        phrase = self.queue.pop(0)
        self.changed.emit("queued", len(self.queue))
        if not self.request("text", phrase):
            self.clear_queue()
            self.changed.emit("restore", phrase)

    def interrupt(self, replacement=None):
        """Cancel first, then let only the newest request acquire the desktop."""
        if not replacement:
            self.llada_owner = False
        self.clear_queue()
        self.discard_choices()
        self.recent_window = None
        self.replacement = replacement
        waiting_for_service = self.pending is not None
        self.pending = None
        self.request_started = None
        if self.local_job:
            key, cancel = self.local_job
            self.local_job = None
            cancel.set()
            self.draining = key
        elif self.opening:
            opening, self.opening = self.opening, None
            opening.cancel.set()
            if not opening.anchor:
                self.draining = opening.cancel
        elif self.draining is None and self.client and not waiting_for_service:
            self.draining = self.client.interrupt() if replacement else self.client.stop()
            if replacement and self.draining is None:
                self.replacement = None
                self.changed.emit("say", "连接已断开，未切换任务" if self.config["zh"] else "Disconnected. Task not switched.")
                return False
        for task in self.tasks:
            if task["state"] == "active":
                task["state"] = "stopped"
        self.changed.emit("history", self.tasks)
        self.changed.emit("stop", True)
        if self.draining is None:
            return self.resume_latest()
        if replacement:
            self.changed.emit("handoff", True)
            token = self.draining
            QTimer.singleShot(4000, lambda: self.handoff_timeout(token, replacement))
        return True

    def handoff_timeout(self, token, replacement):
        if self.closed or self.draining != token or self.replacement is not replacement:
            return
        self.replacement = None
        self.changed.emit("stop", True)
        self.changed.emit("restore", replacement[1])
        self.changed.emit("say", "前一个操作还未退出，新指令已保留，请稍后重试。" if self.config["zh"]
                          else "Previous operation still exiting. Your new request was kept. Retry shortly.")

    def resume_latest(self):
        request, self.replacement = self.replacement, None
        self.draining = None
        self.changed.emit("handoff", False)
        if not request or self.hidden or self.closed:
            return True
        if not self.request(*request):
            self.changed.emit("restore", request[1])
            return False
        return True

    @Slot(result=float)
    def clockSeconds(self):
        return time.monotonic()

    @Slot(str, result=bool)
    def retry(self, task_id):
        if self.closed or self.hidden or self.pending or self.draining is not None or not self.tasks:
            return False
        row = self.tasks[0]
        if row["id"] != task_id or not row.get("retryable") or not row["title"].strip():
            return False
        return self.request("text", row["title"])

    def consume_retry(self):
        if self.tasks and self.tasks[0].get("retryable"):
            self.tasks[0]["retryable"] = False
            self.changed.emit("history", self.tasks)

    def discard_choices(self):
        if self.pending_choices:
            _, key, _, _ = self.pending_choices
            self.pending_choices = None
            self.process("task", dict(rowkey=key, state="stopped"))
            self.changed.emit("dismiss_choices", True)

    @Slot(str)
    def dismiss(self, token):
        if self.pending_choices and self.pending_choices[0] == token:
            self.discard_choices()

    @Slot(str, int, result=bool)
    def choose(self, token, index):
        if not self.pending_choices or self.pending_choices[0] != token:
            return False
        _, key, deadline, options = self.pending_choices
        if (
            self.closed or self.hidden or self.live or self.pending or self.local_job
            or (self.client and self.client.live_on) or self.config.get("device_target") != "windows"
            or not self.config.get("local_app_commands") or not self.config.get("local_workflows")
            or not self.tasks or self.tasks[0]["id"] != key or self.tasks[0]["state"] != "choice"
            or not 0 <= index < len(options.plans) or time.monotonic() >= deadline
        ):
            self.discard_choices()
            return False
        self.pending_choices = None
        return self.open_local(self.tasks[0]["title"], selections=options.plans[index], previous=key)

    def open_local(self, text, command=None, plan=None, other=None, route=None, selections=None, previous=None,
                   options=None, named=None):
        started = time.perf_counter_ns()
        description = local_receipts.describe(command, plan, other, route, selections, options, named)
        dock = int(self.windows["dock"].winId()) if selections or named else None
        prior = self.prior_window
        display = self.config.get("display_target", "auto")
        key = previous or f"local/{started}"
        cancel = llada_live.LocalStop(self.speech_gate)
        self.local_job = (key, cancel)
        if self.client:
            self.client.tts_player.stop()
        self.process("task", dict(rowkey=key, state="active", title=text))
        self.changed.emit("status", ["Working", "LocalWeb" if route else "Local"])
        zh = self.config["zh"]
        stop_on_takeover = self.config.get("stop_on_takeover") is not False

        def progress(phase):
            if not cancel.is_set():
                self.incoming.emit("local_progress", (key, phase))

        def clicked(bounds, x, y):
            if not cancel.is_set():
                self.incoming.emit("local_click", (key, bounds, x, y))

        def execute():
            output = ""
            recent = None
            try:
                if named:
                    result = named_click.run(named, dock, prior, display, cancel, clicked, stop_on_takeover)
                    if result == "named_defer":
                        output = text
                elif options:
                    result, output = live_options.apply(*options, cancel)
                elif isinstance(selections, local_start.Opening):
                    selections.stop_on_takeover = stop_on_takeover
                    result, output = selections.select(dock, cancel, progress, zh)
                elif selections:
                    result, output = guarded_ui.run(
                        selections, dock, cancel, progress, zh, stop_on_takeover=stop_on_takeover,
                    )
                elif route:
                    result, output = local_web.run(route, cancel, progress, zh)
                elif other:
                    result = local_apps.switch_other(other, cancel)
                elif plan:
                    result, output = local_tasks.run(plan, cancel, progress, zh)
                else:
                    result = local_apps.run(command, cancel)
                if result == "done" and not (route or selections or options or named) and not cancel.is_set():
                    app = other.app if other else (plan[-1].command if plan else command)[0]
                    recent = local_apps.remember(app)
            except Exception as exc:
                log.warning("Local app command: %s", type(exc).__name__)
                result = "named_changed" if named else ("unverified" if plan or route or selections or options else "error")
            elapsed = round((time.perf_counter_ns() - started) / 1e6)
            if not self.closed:
                self.incoming.emit("local_result", (key, result, elapsed, output, recent, description))

        threading.Thread(target=execute, name="Quick app command", daemon=True).start()
        return True

    def local_result(self, key, result, elapsed, output="", recent=None, description=None):
        if not self.local_job or self.local_job[0] != key:
            return
        if (not self.local_job[1].is_set() and self.config.get("device_target") == "windows"
                and self.config.get("local_app_commands")):
            self.recent_actions.record(description, result)
        self.local_job = None
        self.recent_window = recent
        zh = self.config["zh"]
        if result == "named_defer":
            # No matching native target and no input was attempted. A normal
            # page or application request can still go to the visual planner.
            self.tasks = [t for t in self.tasks if t["id"] != key]
            self.changed.emit("history", self.tasks)
            self.changed.emit("withdrawn", True)
            if not self.request("text", output, skip_named=True):
                self.changed.emit("restore", output)
            return
        if result == "choose":
            token = str(time.perf_counter_ns())
            self.pending_choices = (token, key, time.monotonic() + 30, output)
            self.process("task", dict(rowkey=key, state="choice"))
            self.changed.emit("choices", {"token": token, "names": list(output.names)})
            QTimer.singleShot(30000, lambda: self.dismiss(token))
            return
        if result in ("done", "dispatched", "partial"):
            note = f"本机 · {elapsed} 毫秒" if zh else f"Local · {elapsed} ms"
            self.process("task", dict(rowkey=key, state=result, note=note))
            if output:
                self.process("say", output)
            return
        messages = {
            "named_ambiguous": ("找到多个同名目标，未点击。请指定任务栏、开始菜单或收藏栏。",
                                "Several matches. Specify the taskbar, Start menu or bookmarks bar."),
            "named_missing": ("指定位置没有可核对的同名目标，未点击。", "No matching item at that location. Nothing clicked."),
            "named_changed": ("无法核对目标名称或位置，未继续点击。", "Could not verify the item or its position. Stopped."),
            "browser_missing": ("未识别默认浏览器，请指定浏览器名称。", "Default browser not recognized. Specify a browser."),
            "no_main": ("未找到唯一的微信主窗口，未新开微信或切换到登录窗。", "No unique WeChat main window. Nothing was opened."),
            "missing": ("未找到对应的应用，请检查开始菜单。", "No matching app in the Start menu."),
            "not_running": ("没有可以切换的窗口。", "No open window to switch to."),
            "no_other": ("没有找到这个应用的另一个窗口。", "No other window found for this app."),
            "no_target": ("未找到唯一可用窗口，请补充窗口名。", "Add more of the window title and try again."),
            "no_control": ("没有找到唯一可选的同名控件，已停止。", "No unique selectable item found. Stopped."),
            "unconfirmed": ("未确认目标窗口已在前台，请查看任务栏。", "Could not confirm focus. Check the taskbar."),
            "unverified": ("无法确认窗口或控件状态，已停止后续步骤。", "Could not verify the window or control. Stopped here."),
            "error": ("本机操作未完成，请检查应用。", "Local action failed. Check the app."),
        }
        note = messages.get(result, messages["error"])[0 if zh else 1]
        self.process("task", dict(rowkey=key, state="stopped", note=note))
        self.process("say", note)

    def request(self, kind, text, *, skip_named=False):
        if TEST:
            self.changed.emit("say", "预览模式 · 已停用桌面操作")
            return False
        if self.pending or self.local_job or self.draining is not None:
            return False
        self.discard_choices()
        recent, self.recent_window = self.recent_window, None
        opening = None
        if (
            kind == "text" and not skip_named and not self.request_started and not self.hidden
            and (not self.live or self.llada_call) and not (self.client and self.client.live_on)
            and self.config.get("device_target") == "windows"
            and all(self.config.get(k) is True for k in ("local_app_commands", "local_workflows", "guarded_navigation"))
            and not any(row["state"] == "active" for row in self.tasks)
            and (named := named_click.parse(text))
        ):
            return self.open_local(text, named=named)
        if (
            kind == "text"
            and not self.hidden and not self.live
            and not (self.client and self.client.live_on)
            and self.config.get("device_target") == "windows"
            and self.config.get("local_app_commands") is True
            and not any(row["state"] == "active" for row in self.tasks)
        ):
            if command := local_apps.match(text):
                return self.open_local(text, command)
            if other := local_apps.other_window(text, recent):
                return self.open_local(text, other=other)
            if self.config.get("local_web_commands") is True and (route := local_web.parse(text)):
                return self.open_local(text, route=route)
            if self.config.get("local_workflows") is True and (items := guarded_ui.parse(text)):
                return self.open_local(text, selections=items)
            if self.config.get("local_workflows") is True and (plan := local_tasks.parse(text)):
                return self.open_local(text, plan=plan)
            if (
                self.config.get("local_workflows") is True
                and self.config.get("guarded_navigation") is True
                and self.request_started is None
            ):
                opening = local_start.parse(text, websites=self.config.get("local_web_commands") is True)
                if opening:
                    opening.cancel = llada_live.LocalStop(self.speech_gate)
                    opening.stop_on_takeover = self.config.get("stop_on_takeover") is not False
                if opening and opening.labels:
                    return self.open_local(text, selections=opening)
        if not self.config.get("model") or self.config["model"] == "your-vision-model":
            self.action("settings")
            self.changed.emit(
                "say", "请先配置视觉模型" if self.config["zh"] else "Configure a vision model first"
            )
            return False
        if not self.client:
            self.client = transport.Client(self.incoming)
            self.client.llada_active = bool(self.llada_call)
            self.client.speech_gate = self.speech_gate
        self.client.recent_actions = self.recent_actions
        if "dock" in self.windows:
            self.client.dock_hwnd = int(self.windows["dock"].winId())
            self.client.prior_window = self.prior_window
        if opening:
            return self.start_opening(text, opening)
        if not self.session or self.client.out_queue is None:
            self.pending = (kind, text)
            if kind == "text":
                self.request_started = time.monotonic()
                self.consume_retry()
            self.changed.emit("pending", True)
            self.client.start()
            return True
        if kind == "mic":
            if self.client.toggle(True):
                self.process("live_state", dict(on=True, status_hint="Listening"))
                return True
        else:
            self.client.tts_player.stop()
            started = self.request_started or time.monotonic()
            data = {"text": text}
            if self.llada_call and self.llada_owner:
                data["live_delegated"] = True
            if self.llada_call and self.local_turn == (self.speech_gate.turn, text):
                data["live_turn"] = self.speech_gate.turn
                self.local_turn = None
            if self.client._post_net("json", {"type": "input.text.append", "data": data}):
                self.request_started = started
                self.consume_retry()
                self.changed.emit("started", text)
                return True
        self.changed.emit(
            "say", "连接已断开，请重试" if self.config["zh"] else "Disconnected. Retry when connected."
        )
        return False

    def start_opening(self, text, opening):
        self.request_started = time.monotonic()
        self.consume_retry()
        self.client.tts_player.stop()
        self.pending = ("text", text)
        self.opening = opening
        self.changed.emit("pending", True)
        self.changed.emit("opening", True)

        def execute():
            try:
                ready = opening.run()
            except Exception as exc:
                log.warning("First destination: %s", type(exc).__name__)
                ready = False
            if not self.closed:
                self.incoming.emit("opening_result", (opening, ready))

        threading.Thread(target=execute, name="Quick first destination", daemon=True).start()
        if not self.session or self.client.out_queue is None:
            self.client.start()
        return True

    def end_opening(self, sent):
        opening, self.opening = self.opening, None
        request, self.pending = self.pending, None
        opening.cancel.set()
        self.changed.emit("opening", False)
        if sent:
            self.changed.emit("started", request[1])
            self.changed.emit("pending", False)
            return
        self.changed.emit("pending", False)
        self.request_started = None
        note = (
            "未确认首步目标或连接，已停止。请检查窗口，后续操作未执行。"
            if self.config["zh"] else "Could not confirm the first target or connection. No further actions ran."
        )
        self.process("task", dict(rowkey=f"local/{time.perf_counter_ns()}", title=request[1], state="partial", note=note))
        self.process("say", note)

    def retry_pending(self):
        if self.speech_gate.blocked:
            return
        if self.opening:
            if not self.opening.anchor or not self.session or not self.client or self.client.out_queue is None:
                return
            allowed = (
                not self.live and not self.hidden and not self.client.live_on
                and self.config.get("device_target") == "windows" and self.config.get("guarded_navigation")
                and self.config.get("local_app_commands") and self.config.get("local_workflows")
                and (not self.opening.route or self.config.get("local_web_commands"))
            )
            data = {"text": self.pending[1], "local_opened": "site" if self.opening.route else "app"}
            try:
                sent = allowed and self.opening.current() and self.client._post_net(
                    "json", {"type": "input.text.append", "data": data}
                )
            except OSError:
                sent = False
            self.end_opening(sent)
            return
        if self.pending and self.session and self.client and self.client.out_queue is not None:
            kind, text = self.pending
            self.pending = None
            if not self.request(kind, text) and text:
                self.request_started = None
                self.changed.emit("restore", text)
            if not self.pending:
                self.changed.emit("pending", False)

    @Slot(str, object)
    def process(self, kind, data):
        if self.closed:
            return
        if kind == "llada":
            self.live_event(data)
            return
        if kind == "live_probe":
            self.probing_live = False
        if kind == "live_state" and self.llada_call:
            # The regular ASR channel stays off. Only Live owns the mic.
            if data.get("on") and self.client:
                self.client.toggle(False)
            return
        if kind == "manual_pause":
            if not self.hidden and self.tasks and self.tasks[0]["id"] == data["rowkey"] and self.tasks[0]["state"] == "active":
                self.tasks[0]["paused"] = data["active"]
                self.changed.emit("history", self.tasks)
                self.changed.emit("manual_pause", data["active"])
            return
        if kind == "flow_receipt":
            if self.hidden or not self.tasks or self.tasks[0]["id"] != data["rowkey"] or self.tasks[0]["state"] != "active":
                return
            row, op, detail = self.tasks[0], data["operation"], data["detail"]
            names = {
                "select": "已选择", "check": "已勾选", "uncheck": "已取消勾选", "fill": "已填写",
                "press": "已点击", "wait": "已出现", "track": "已核对点击次数", "read": "已读取当前网页",
                "link": "已打开链接", "export": "已保存并核对",
            }
            label = names.get(op, op) if self.config["zh"] else op.capitalize()
            if op == "export":
                row["artifact"] = detail
                detail = ("文档" if self.config["zh"] else "Documents") + "\\MiniSkydive\\" + detail
            note = label + (" · " + detail if detail else "")
            row.setdefault("verified", []).append("✓ " + note)
            row["notes"].append("✓ " + note)
            self.changed.emit("history", self.tasks)
            self.changed.emit("receipt", note)
            return
        if kind == "aside":
            if not self.hidden and self.tasks and self.tasks[0]["id"] == data["rowkey"] and self.tasks[0]["state"] == "active":
                self.aside(data["kind_name"], data["text"])
            return
        if kind == "aside_answer":
            if not self.hidden and not self.closed and self.draining is None:
                answer = data if isinstance(data, dict) else {"text": data}
                if answer.get("partial"):
                    if answer.get("text"):
                        self.changed.emit("answer_delta", answer["text"])
                else:
                    self.changed.emit("say", answer.get("text") or (
                        "问答超时或不可用，原任务不受影响。" if self.config["zh"]
                        else "Answer unavailable. Your task is unaffected."
                    ))
            return
        if kind == "interrupted":
            if self.draining == data:
                self.resume_latest()
            return
        if kind == "withdrawn":
            if self.client and self.client.control_revision == data and self.request_started is not None:
                self.request_started = None
                self.changed.emit("withdrawn", True)
            return
        if kind == "unclear":
            if not self.hidden:
                self.changed.emit("say", "没听清，操作已停止。请再说一次。" if self.config["zh"]
                                  else "I couldn't hear that. Stopped. Please repeat.")
            return
        if kind == "local_click":
            key, bounds, x, y = data
            if self.local_job and self.local_job[0] == key and not self.hidden:
                self.position_overlay(bounds)
                self.changed.emit("cursor", [x, y, "click"])
                self.changed.emit("ripple", [x, y])
            return
        if kind == "local_progress":
            if self.local_job and self.local_job[0] == data[0]:
                self.changed.emit("status", ["Working", data[1]])
            return
        if kind == "local_result":
            if self.draining == data[0]:
                self.resume_latest()
                return
            self.local_result(*data)
            return
        if kind == "opening_result":
            opening, ready = data
            if self.draining is opening.cancel:
                self.resume_latest()
                return
            if opening is self.opening:
                self.changed.emit("opening", False)
                if ready:
                    self.retry_pending()
                else:
                    self.end_opening(False)
            return
        if kind == "toggle_ui":
            self.action("toggle")
            return
        if self.hidden:
            if kind in ("cursor", "ink", "ripple", "say", "uipi_warn"):
                return
            if kind == "live_state" and data.get("on"):
                if self.client:
                    self.client.toggle(False)
                return
        if kind == "session_started":
            self.session = True
            for t in self.tasks:
                if t["state"] == "active" and not t["id"].startswith("local/"):
                    t["state"] = "stopped"
            self.changed.emit("history", self.tasks)
            QTimer.singleShot(10, self.retry_pending)
        elif kind == "live_state":
            self.live = bool(data["on"])
        elif kind == "status":
            name = data[0] if isinstance(data, list) else data
            if name in ("Offline", "Reconnecting"):
                self.clear_queue()
                if isinstance(self.draining, int):
                    if self.replacement:
                        self.changed.emit("restore", self.replacement[1])
                    self.draining = self.replacement = None
                if self.opening:
                    self.end_opening(False)
                self.request_started = None
                self.session = False
                self.live = False
                if self.client:
                    self.client.toggle(False)
                if self.pending:
                    self.changed.emit("restore", self.pending[1])
                    self.pending = None
                self.changed.emit("stop", True)
                if not self.llada_call:
                    self.changed.emit("live_state", {"on": False})
            if not isinstance(data, list):
                data = [name, name]
        elif kind == "task":
            key = data.get("rowkey") or str(time.perf_counter())
            row = next((t for t in self.tasks if t["id"] == key), None)
            if not row:
                self.consume_retry()
                if data.get("state") == "active" and not key.startswith("local/"):
                    # A task was accepted. Merely queueing it could still lose a turn to an interruption.
                    self.recent_actions.clear()
                row = dict(id=key, title="", time=time.strftime("%H:%M"), notes=[], state="active")
                if not key.startswith("local/"):
                    row["startedAt"] = self.request_started or time.monotonic()
                    self.request_started = None
                self.tasks.insert(0, row)
                del self.tasks[40:]
            row["title"] = str(data.get("title") or data.get("goal") or row["title"])
            row["state"] = str(data.get("state") or row["state"])
            row["canPause"] = bool(data.get("quick_flow") and row["state"] == "active")
            if data.get("outcome") in ("completed_unverified", "unverified", "partial", "waiting_user", "taken_over"):
                row["state"] = data["outcome"]
                row["retryable"] = False
            notes = data.get("notes", [])
            if notes:
                row["notes"] = [*row.get("verified", []), *(str(n) for n in notes)]
            elif data.get("note"):
                row["notes"].append(str(data.get("note")))
            if row["state"] == "taken_over":
                row["stopReason"] = task_status.stopped(data.get("stop_reason"), self.config["zh"])
                if row["stopReason"] not in row["notes"]:
                    row["notes"].append(row["stopReason"])
            if data.get("outcome") == "error":
                if "startedAt" in row:
                    data = dict(data, total_s=max(data.get("total_s", 0), time.monotonic() - row["startedAt"]))
                row.update(task_status.failure(data, self.config["zh"], not self.hidden and row is self.tasks[0]))
                if row["failureText"] not in row["notes"]:
                    row["notes"].append(row["failureText"])
            if row is self.tasks[0] and self.queue:
                if row["state"] == "done":
                    QTimer.singleShot(0, lambda: self.run_queued(key))
                elif row["state"] != "active":
                    self.clear_queue()
            self.changed.emit("history", self.tasks)
            data = row
        elif kind == "display_bounds":
            if self.client:
                self.client.origin_x, self.client.origin_y, self.client.screen_w, self.client.screen_h = (
                    data
                )
            self.position_overlay(data)
        elif kind == "ink":
            data = dict(data)
            shape = data.get("shape")
            if shape in ("label", "caption"):
                data["color"] = ink_text_color(data.get("color"), "#000000")
                if shape == "label":
                    params = dict(data.get("params") or {})
                    params["background"] = ink_text_color(params.get("background"), "#ffffff")
                    data["params"] = params
            else:
                data["color"] = transport.ms._resolve_hex_color(
                    data.get("color"), "#ffb23b" if shape == "marker" else "#ff625e"
                )
        self.changed.emit(kind, data)

    @Slot(int, str, str, str, str)
    def fetchModels(self, request_id, url, dialect, typed_key, profile_id):
        def run():
            result = dict(id=request_id, models=[], error="")
            try:
                if TEST:
                    raise model_catalog.CatalogError("preview")
                result["models"] = transport.list_models(url, dialect, typed_key, profile_id)
            except model_catalog.CatalogError as exc:
                result["error"] = str(exc)
            except Exception as exc:
                log.warning("Model list: %s", type(exc).__name__)
                result["error"] = "network"
            if not self.closed:
                try:
                    self.incoming.emit("models", result)
                except RuntimeError:
                    pass  # Qt may already have destroyed the bridge on exit.

        threading.Thread(target=run, daemon=True, name="model-list").start()

    @Slot(str, result=bool)
    def deleteProfile(self, profile_id):
        if TEST or not profile_id:
            return False
        try:
            self.config = transport.delete_profile(profile_id)
        except (ValueError, OSError):
            return False
        self.changed.emit("settings", self.config)
        return True

    def disconnect_model(self):
        """Start the next provider with fresh session context. Never block rendering on shutdown."""
        self.recent_actions.clear()
        self.recent_window = None
        self.clear_queue()
        old, self.client = self.client, None
        if old:
            old.ui_queue.signal = None
            threading.Thread(target=old.close, name="close-previous-model", daemon=False).start()
        self.session = False
        self.request_started = None
        self.consume_retry()
        self.changed.emit("reset_model", True)

    @Slot("QVariantMap", result=str)
    def save(self, record):
        try:
            if (self.llada_call or self.live or self.pending and self.pending[0] == "mic") and any(
                k in record and record[k] != self.config.get(k)
                for k in ("llada_enabled", "llada_url", "llada_playback", "llada_vision", "llada_fast", "device_target")
            ):
                return "busy"
            current = self.config["modelProfiles"][0]["id"]
            switching = (
                record.get("profileId", current) != current or bool(record.get("token"))
                or any(k in record and record[k] != self.config.get(k) for k in ("dialect", "url", "model", "reasoning_effort"))
            )
            if switching and (
                self.live or self.llada_call or self.pending or self.draining is not None or self.request_started is not None
                or (self.client and self.client.live_on) or any(t["state"] == "active" for t in self.tasks)
            ):
                return "busy"
            if TEST:
                self.config.update({k: v for k, v in record.items() if k not in ("token", "asr_api_key")})
                self.config["modelProfiles"] = [dict(
                    id="default", name=record.get("profileName", "Local"), url=self.config["url"],
                    model=self.config["model"], dialect=self.config["dialect"], hasKey=False,
                    reasoning_effort=self.config.get("reasoning_effort", "auto"),
                )]
                self.config["zh"] = transport.ms.resolve_language(self.config["ui_language"]) == "zh-CN"
            else:
                self.config = transport.save_options(record)
            if self.config.get("device_target") != "windows" or not self.config.get("local_app_commands"):
                self.recent_actions.clear()
                self.recent_window = None
            if switching:
                self.disconnect_model()
            elif self.client:
                self.client.options(self.config)
                self.client.apply()
            self.changed.emit("settings", self.config)
            self.fx.apply(self.config["theme"])
            return ""
        except ValueError as e:
            return {"newkey": "key", "name": "name", "duplicate": "duplicate", "vault": "vault",
                    "llada": "llada"}.get(str(e), "format")
        except OSError:
            return "write"

    @Slot(str)
    def drag(self, name):
        self.windows[name].startSystemMove()

    @Slot(result=bool)
    def glassMotion(self):
        import ui_glass

        return ui_glass.motion_enabled()

    @Slot(float, float)
    def tilt(self, x, y):
        self.fx.tilt(x, y)

    @Slot(str)
    def place(self, name):
        w = self.windows[name]
        dock = self.windows["dock"]
        rect = dock.screen().availableGeometry()
        if name == "reply":
            x = dock.x() + (dock.width() - w.width()) // 2
            y = dock.y() - w.height() - 12
            if y < rect.top() + 4:
                y = dock.y() + dock.height() + 12
        else:
            x = rect.center().x() - w.width() // 2
            y = rect.center().y() - w.height() // 2
        w.setPosition(
            max(rect.left(), min(x, rect.right() - w.width() + 1)),
            max(rect.top(), min(y, rect.bottom() - w.height() + 1)),
        )

    def position_overlay(self, bounds=None):
        w = self.windows["ink"]
        screens = self.app.screens()
        target = self.app.primaryScreen()
        if bounds:
            target = min(
                screens, key=lambda s: abs(s.geometry().x() - bounds[0]) + abs(s.geometry().y() - bounds[1])
            )
        if w.screen() != target:
            self.changed.emit("clear_overlay", True)
            w.setScreen(target)
            self.windows["overlay"].setScreen(target)
        if w.geometry() != target.geometry():
            w.setGeometry(target.geometry())

    def finish(self):
        if self.closed:
            return
        self.closed = True
        self.close_llada()
        self.focus_timer.stop()
        self.queue.clear()
        self.pending_choices = None
        if self.opening:
            self.opening.cancel.set()
        if self.local_job:
            self.local_job[1].set()
        if self.tray:
            self.tray.hide()
        if self.shortcut:
            self.shortcut.close()
        self.fx.close()
        if self.client:
            self.client.close()


def ink_text_color(value, default):
    """Resolve ink text colors independently of the pen and marker palette."""
    from PySide6.QtGui import QColor

    colors = {"white": "#ffffff", "black": "#000000", "cyan": "#3bb5de", "yellow": "#f6d305",
              "peach": "#ffdab9", "cream": "#fffdd0"}
    name = str(value or "").strip().lower()
    color = QColor(colors.get(name) or transport.ms._resolve_hex_color(name, name))
    return color.name() if color.isValid() else default


def measure(app, bridge):
    from PySide6.QtCore import QMetaObject

    overlay = bridge.windows["overlay"]
    dock = bridge.windows["dock"]
    panel = bridge.windows["panel"]
    frames = {x: [] for x in ["dock", "overlay"]}
    for key in frames if "--bench" in sys.argv else ():
        bridge.windows[key].frameSwapped.connect(
            lambda k=key: frames[k].append(time.perf_counter()), Qt.DirectConnection
        )

    def invoke(name):
        QMetaObject.invokeMethod(dock, name, Qt.DirectConnection)

    def sample():
        invoke("sample")

    def animate():
        invoke("bench")

    def snap(k, name=None):
        w = bridge.windows[k]
        if w.isVisible():
            w.grabWindow().save(str(LOG / ("qa-" + (name or k) + ".png")))

    def final():
        screen = dock.screen()
        size = screen.geometry().size() * screen.devicePixelRatio()
        report = {
            "native": len(bridge.fx.fx),
            "lens": bool(getattr(bridge.fx.fx.get(dock), "lens", None)),
            "frost": bool(getattr(bridge.fx.fx.get(dock), "frost_enabled", False)),
            "clearMaterial": bool(dock.property("clearMaterial")),
            "renderer": str(dock.rendererInterface().graphicsApi()),
            "screenHz": screen.refreshRate(),
            "resolution": [size.width(), size.height()],
            "metric": "Qt frameSwapped, continuous synthetic motion",
        }
        for k, ts in frames.items():
            if len(ts) < 4:
                continue
            a = ts[0] + 0.6
            t = [x for x in ts if a < x < a + 4]
            if len(t) < 3:
                continue
            ms = [1000 * (b - a) for a, b in zip(t, t[1:])]
            report[k] = dict(
                frames=len(t),
                span=round(t[-1] - t[0], 2),
                fps=round(1000 / statistics.mean(ms), 1),
                p50=round(statistics.median(ms), 2),
                p95=round(statistics.quantiles(ms, n=20)[18], 2),
                p99=round(statistics.quantiles(ms, n=100)[98], 2),
                above16=sum(m > 16.67 for m in ms),
            )
        report["viewport"] = [overlay.x(), overlay.y(), overlay.width(), overlay.height()]
        print("MEASURE", json.dumps(report))
        (LOG / "perf.json").write_text(json.dumps(report, indent=2))
        app.quit()

    if "--bench" in sys.argv:
        QTimer.singleShot(300, animate)
        QTimer.singleShot(5650, final)
    elif "--layout" in sys.argv:
        QTimer.singleShot(450, lambda: snap("dock"))
        for i in range(5):
            QTimer.singleShot(650 + 630 * i, lambda k=i: bridge.changed.emit("panel", k))
            QTimer.singleShot(1150 + 630 * i, lambda k=i: snap("panel", f"panel{k}"))

        def drawtest():
            panel.hide()
            sample()
            bridge.process("ink", dict(shape="label", params=dict(text="MiniSkydive", nx=0.42, ny=0.39)))
            bridge.process(
                "ink",
                dict(shape="pen", params=dict(norm_points=[[0.42, 0.45], [0.48, 0.45], [0.50, 0.43]])),
            )
            bridge.process("cursor", [940, 320, "click"])
            bridge.process("ripple", [940, 320])

        QTimer.singleShot(
            2900,
            lambda: bridge.process(
                "task", dict(rowkey="qa", title="查看文档标题", state="done", notes=["已读取测试文档。"])
            ),
        )
        QTimer.singleShot(3830, drawtest)
        QTimer.singleShot(4100, lambda: snap("reply"))
        QTimer.singleShot(4400, lambda: snap("overlay"))
        QTimer.singleShot(4800, lambda: snap("dock", "active"))
        QTimer.singleShot(5050, app.quit)
    else:
        QTimer.singleShot(250, sample)
        QTimer.singleShot(7000, app.quit)


def main():
    QQuickWindow.setDefaultAlphaBuffer(True)
    fmt = QSurfaceFormat()
    fmt.setAlphaBufferSize(8)
    fmt.setSwapInterval(1)
    QSurfaceFormat.setDefaultFormat(fmt)
    if not TEST:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MiniSkydive.Quick.Windows")
    app = QApplication([sys.argv[0]])
    app.setApplicationName("MiniSkydive Quick")
    app.setQuitOnLastWindowClosed(False)
    # The installer includes an ICO, while a source checkout ships the PNG.
    icon = ROOT / "assets/MiniSkydive.ico"
    app.setWindowIcon(QIcon(str(icon if icon.is_file() else ROOT / "assets/logo.png")))
    server = QLocalServer()
    if not TEST:
        name = "MiniSkydive-Quick-" + os.environ.get("USERNAME", "user")
        server.setSocketOptions(QLocalServer.UserAccessOption)
        lock = QLockFile(str(LOG / "quick-ui.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            for _ in range(15):
                client = QLocalSocket()
                client.connectToServer(name)
                if client.waitForConnected(160):
                    client.disconnectFromServer()
                    return 0
                time.sleep(0.08)
            return 1
        if not server.listen(name):
            raise RuntimeError(server.errorString())
    bridge = Bridge(app)
    if not TEST:
        bridge.shortcut = ToggleShortcut(bridge.incoming)
        log.info("Show/hide shortcut %s", bridge.chord() or "unavailable")
        # Prepare pinyin only from the shipped app names, outside the Qt event loop.
        threading.Thread(target=local_apps.app_spellings, name="Quick names", daemon=True).start()
    engine = QQmlApplicationEngine()
    engine.addImageProvider("quickrim", RimProvider())
    engine.rootContext().setContextProperty("bridge", bridge)
    engine.load(QUrl.fromLocalFile(str(HERE / "Dock.qml")))
    if not engine.rootObjects():
        return 2
    dock = engine.rootObjects()[0]
    bridge.windows["dock"] = dock
    for name in ("reply", "panel", "overlay", "ink"):
        w = dock.findChild(QQuickWindow, name)
        if not w:
            raise RuntimeError(name)
        bridge.windows[name] = w
    for w in bridge.windows.values():
        bridge.fx.register(w)
    bridge.position_overlay()
    r = dock.screen().availableGeometry()
    dock.setPosition(r.center().x() - dock.width() // 2, r.bottom() - dock.height() - 24)
    if not TEST:
        offset_for_original(dock)
    if "--start-hidden" in sys.argv and not TEST and QSystemTrayIcon.isSystemTrayAvailable():
        bridge.hidden = True
    else:
        dock.show()

    def activate():
        while server.hasPendingConnections():
            server.nextPendingConnection().deleteLater()
        bridge.action("open")

    server.newConnection.connect(activate)
    app.aboutToQuit.connect(bridge.finish)
    if TEST:
        measure(app, bridge)
    else:
        tray = QSystemTrayIcon(app.windowIcon(), app)
        bridge.tray = tray
        tray.setToolTip("MiniSkydive 流畅版  " + bridge.chord())
        menu = QMenu()
        for label, action in [
            ("显示悬浮条", "open"),
            ("隐藏并暂停", "hide"),
            ("停止任务", "stop"),
            ("设置", "settings"),
            ("退出 MiniSkydive", "quit"),
        ]:
            if action == "quit":
                menu.addSeparator()
            item = menu.addAction(label)
            item.setData(action)
            item.triggered.connect(lambda _=False, k=action: bridge.action(k))
        tray.setContextMenu(menu)
        tray.activated.connect(
            lambda why: bridge.action("open") if why == QSystemTrayIcon.Trigger else None
        )
        tray.show()
        log.info(
            "Tray available=%s visible=%s icon=%s",
            tray.isSystemTrayAvailable(),
            tray.isVisible(),
            not tray.icon().isNull(),
        )
    exitcode = app.exec()
    bridge.finish()
    return exitcode


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        if not TEST:
            import ctypes

            ctypes.windll.user32.MessageBoxW(
                None, "启动失败。请查看 runs\\quick-ui.log。原版仍可使用。", "MiniSkydive Quick", 16
            )
        raise
