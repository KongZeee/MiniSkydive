"""Exercise the actual stream worker without a real model, microphone or desktop."""

import asyncio
import io
import json
import time
from types import SimpleNamespace

import pytest
from PIL import Image

from skydive_agent.actions.executor import DryRunExecutor
from skydive_agent.agent.quick_conversation import Aside, route
from skydive_agent.agent.quick_flow import (
    FlowParser,
    Receipts,
    allowed,
    direct_plan,
    eligible,
    office_kind,
    repeat_count,
    resolve_correction,
)
from skydive_agent.agent.runtime import SkyDiveRuntime
from skydive_agent.api.skydive_session import SkydiveAppSession
from skydive_agent.audio.asr import MockASR
from skydive_agent.config import AppConfig, VADConfig
from skydive_agent.types import ActionResult, ScreenFrame

GOAL = "请勾选「自动换行」，在「项目编号」里填入「BX-72」。"
FIRST = 'flow ["check","自动换行",true]\n'
SECOND = 'flow ["fill","项目编号","BX-72"]\n'


def test_partial_lines_and_seal():
    parser = FlowParser(GOAL, bounds=(400, 300))
    assert parser.feed(FIRST[:-1]) == []
    assert parser.feed("\n")[0].args["record"] == ["check", "自动换行", True]
    assert parser.feed(SECOND[:8]) == []
    assert len(parser.feed(SECOND[8:] + "done\n")) == 1
    assert parser.sealed
    assert not parser.feed("click 99 99\n")
    assert parser.blocked


@pytest.mark.parametrize(
    "value",
    [
        ["fill", "项目编号", "surprise"],
        ["fill", "项目编号", "BX-72\n"],
        ["check", "自动换行", 1],
        ["check", "其他", True],
        ["press", "删除", "成功"],
        ["track", 4, 4, 3],
        ["launch", "shell"],
        ["export", "xlsx", "x", [["a", "b"]], ""],
        ["read"],
        ["wait", ""],
        ["fill", {}, 0],
        {},
        None,
        [],
    ],
)
def test_locally_reject_unrelated_or_malformed_calls(value):
    assert not allowed(value, GOAL, (400, 300))


@pytest.mark.parametrize("end", ["click 42 43", "press enter", 'nav "hello"', SECOND[:-2], FIRST, "flow []"])
def test_do_not_mix_visual_input_and_local_steps(end):
    p = FlowParser(GOAL, bounds=(400, 300))
    assert len(p.feed(FIRST + end + "\n")) == 1
    assert p.blocked
    assert not p.feed(SECOND)


def test_lower_cap_no_email_or_new_prompt_authority():
    p = FlowParser("检查结果", bounds=(400, 300))
    assert len(p.feed("".join(f'flow ["wait","item{i}"]\n' for i in range(12)))) == 6
    assert p.blocked
    p = FlowParser(GOAL, bounds=(400, 300))
    assert p.feed("click 20 80\n")[0].verb == "click"
    assert not p.feed(FIRST)
    assert p.blocked


@pytest.mark.parametrize(
    "command,expected",
    [
        ("什么是屏幕识别", "ask"),
        ("做到哪了", "progress"),
        ("好的", "ignore"),
        ("请停止", "stop"),
        ("完成后再打开日历", "queue"),
        ("不对，蓝色", "amend"),
        ("改成三列", "amend"),
        ("查看剩余两条记录", "replace"),
        ("播放下一个", "replace"),
        ("请停止播放", "replace"),
        ("/now 切换页面", "replace"),
        ("/ask 解释这个词", "ask"),
        ("做完再打开画图", "queue"),
    ],
)
def test_input_routing(command, expected):
    assert route(command)[0] == expected


def test_export_and_tracking_are_explicit():
    assert not office_kind("打开我的 Excel")
    assert office_kind("请生成一份 Excel 文件") == "xlsx"
    assert not office_kind("将刚才的资料覆盖保存为 Word 文档")
    assert allowed(["export", "xlsx", "统计", [["x", "y"], ["二月", 8]], "line"], "请生成一份Excel表格")
    for body in [
        [["1", "=1+1"]],
        [["x", "y"], [True, 4]],
        [["x", "y"], ["a", float("nan")]],
        [["x", "y"], ["a", "hello"]],
        [["x", "y"], ["a", -1e200]],
    ]:
        assert not allowed(["export", "xlsx", "统计", body, "line"], "请生成一份Excel表格")
    goal = "追踪这个目标，连续点击4次"
    assert repeat_count(goal) == 4
    assert allowed(["track", 1, 1, 4], goal, (20, 20))
    assert not allowed(["track", 1, 1, 3], goal, (20, 20))
    assert not allowed(["track", 1, 20, 4], goal, (20, 20))
    assert not allowed(["track", 1, 1, 4], goal + "并支付", (20, 20))


class Stream:
    last_ttft_ms = 20

    def __init__(self, case="pass"):
        self.case = case
        self.last_usage = {}
        self.prompts = []
        self.first = asyncio.Event()
        self.remainder = asyncio.Event()
        self.closed = asyncio.Event()
        self.last = asyncio.Event()

    async def stream_fast_action(self, messages):
        self.prompts.append(messages)
        assert "flow [" in messages[0]["content"]
        try:
            if self.case == "page":
                if len(self.prompts) == 1:
                    yield 'flow ["read"]\n'
                else:
                    assert "July 42" in json.dumps(messages[-1])
                    yield 'flow ["export","docx","资料",[["月份","July 42"]],""]\ndone\n'
                return
            yield FIRST[:-1]
            await asyncio.sleep(0)
            assert not self.first.is_set()
            yield "\n"
            # This handshake deadlocks if inference and execution are serialized.
            await asyncio.wait_for(self.first.wait(), 0.8)
            if self.case == "timeout":
                raise TimeoutError
            if self.case == "missing":
                await self.last.wait()  # A negative receipt must close this socket without another token.
            if self.case == "hold":
                await self.remainder.wait()
            if self.case == "short":
                yield "done\n"
            elif self.case == "no_trailer":
                yield SECOND
            else:
                yield SECOND + "done\n"
            await self.last.wait()  # Synthetic slow SSE trailer must not block.
        finally:
            self.closed.set()

    async def reflect_low_thinking(self, messages):
        raise AssertionError("No model verification needed for a complete, verified burst")

    async def aclose(self):
        pass


def make_rt(tmp_path, case="pass", source="text"):
    cfg = AppConfig(vad=VADConfig(backend="energy"))
    cfg.context.runs_dir = str(tmp_path)
    cfg.agent.device_target = "windows"
    cfg.agent.dry_run = cfg.agent.auto_capture_screen = cfg.agent.proactive_screen_watch = False
    cfg.agent.post_action_settle_ms = 1
    cfg.agent.coord_space = "pixel"
    buf = io.BytesIO()
    Image.new("RGB", (400, 300), "#e9f4fa").save(buf, "JPEG")

    def shot(seq):
        return ScreenFrame(buf.getvalue(), 400, 300, seq=seq, ts=time.time() + 0.005)

    model = Stream(case)
    calls = []

    async def execute(cmd, frame):
        assert cmd.verb == "flow"
        calls.append(cmd.args["record"][0])
        model.first.set()
        status = case if case in ("takeover", "missing", "unknown", "waiting") else "verified"
        reply = {"status": status, "sent": status in ("verified", "unknown")}
        if calls[-1] == "read":
            reply.update(page="July 42", sent=False)
        if calls[-1] == "export":
            reply.update(artifact="summary.docx")
        return ActionResult(cmd, ok=status == "verified", receipt=reply)

    executor = DryRunExecutor()
    executor.execute = execute
    rt = SkyDiveRuntime(
        cfg,
        llm=model,
        executor=executor,
        asr=MockASR(),
        frame_provider=shot,
        fresh_frame_provider=shot,
        pull_after_wait=lambda: source == "text",
    )
    rt.track_action_wait = rt.duplex_control = rt.quick_flow = rt.guarded_navigation = True
    rt.live_fast_action = source == "voice"
    return rt, model, calls, shot


@pytest.mark.parametrize("source", ["text", "voice"])
@pytest.mark.parametrize(
    "case,status",
    [
        ("pass", "completed"),
        ("takeover", "taken_over"),
        ("missing", "waiting_user"),
        ("unknown", "unverified"),
        ("short", "partial"),
        ("timeout", "partial"),
    ],
)
def test_actual_line_worker(tmp_path, case, status, source):
    async def run():
        rt, model, calls, _ = make_rt(tmp_path, case, source)
        events = []
        rt.on_event(lambda ev: events.append(ev.type))
        try:
            result = await asyncio.wait_for(rt.submit_text(GOAL, source=source), 2)
            assert result["status"] == status, result
            assert calls == (["check", "fill"] if case == "pass" else ["check"])
            assert model.closed.is_set() and len(model.prompts) == 1
            assert events.count("task.completed") == 1 and "error" not in events
        finally:
            await rt.aclose()

    asyncio.run(run())


@pytest.mark.parametrize("source", ["text", "voice"])
def test_window_changes_discard_unsent_suffix_without_replaying_verified_work(tmp_path, source):
    async def run():
        rt, model, calls, _ = make_rt(tmp_path, source=source)
        writes = []
        seen = []

        async def stream(messages):
            seen.append(messages)
            # Only the first proposal includes the already verified checkbox.
            yield (FIRST if len(seen) == 1 else "") + SECOND + "done\n"

        async def execute(cmd, frame):
            op = cmd.args["record"][0]
            calls.append((op, frame.ts))
            if op == "fill" and len(seen) <= 3:
                return ActionResult(cmd, ok=False, receipt={"status": "refresh", "sent": False})
            writes.append(op)
            return ActionResult(cmd, ok=True, receipt={"status": "verified", "sent": True})

        rt.executor.execute = execute
        model.stream_fast_action = stream
        try:
            result = await asyncio.wait_for(rt.submit_text(GOAL, source=source), 3)
            assert result["status"] == "completed", result
            assert writes == ["check", "fill"]
            assert len(seen) == 4 and len({ts for _, ts in calls}) == 4
            assert "check" in json.dumps(seen[1], ensure_ascii=False)
        finally:
            await rt.aclose()

    asyncio.run(run())


def test_verified_end_state_does_not_wait_for_another_token(tmp_path):
    async def run():
        rt, model, calls, _ = make_rt(tmp_path, "no_trailer")
        try:
            result = await asyncio.wait_for(rt.submit_text(GOAL), 1)
            assert result["status"] == "completed"
            assert model.closed.is_set() and calls == ["check", "fill"]
        finally:
            await rt.aclose()

    asyncio.run(run())


def test_verified_button_result_covers_only_the_exact_remaining_goal():
    receipts = Receipts()
    prefix = "勾选「自动折行」，在「项目代号」填入「SEA-62」"
    tail = "点击「显示概览」并等待「预览就绪」"
    goal = prefix + "，" + tail
    assert direct_plan(goal) == []
    for command in (["check", "自动折行", True], ["fill", "项目代号", "SEA-62"]):
        receipts.accept(command, {"status": "verified", "sent": True})
        assert not receipts.covered(goal)
    receipts.accept(["press", "显示概览", "预览就绪"], {"status": "verified", "sent": True})
    assert receipts.covered(goal)
    assert not receipts.covered(tail)
    assert not receipts.covered(goal + "，然后选择「导出」")
    assert not receipts.covered(goal.replace("预览就绪", "已完成"))
    assert not receipts.covered(goal.replace("SEA-62", "SEA-42"))
    only = Receipts()
    only.accept(["press", "显示概览", "预览就绪"], {"status": "verified", "sent": True})
    assert only.covered(tail)
    assert not only.covered(goal)
    assert not only.covered("先核对数值，再" + tail)
    assert not only.covered("不要" + tail)


def test_link_readback_only_finishes_single_goal():
    receipts = Receipts()
    receipts.accept(["link", "项目明细"], {"status": "verified", "sent": True})
    assert receipts.covered("打开「项目明细」链接")
    assert not receipts.covered("打开「项目明细」链接，再概括所有项目")


def test_stopped_mid_stream_drops_all_followups(tmp_path):
    async def run():
        rt, model, calls, _ = make_rt(tmp_path, "hold")
        try:
            await rt.submit_text(GOAL, wait=False)
            await asyncio.wait_for(model.first.wait(), 1)
            rt.set_soft_pause(True)
            model.remainder.set()
            await asyncio.sleep(0.01)
            await asyncio.wait_for(rt.stop_current(), 0.8)
            assert calls == ["check"] and model.closed.is_set()
        finally:
            await rt.aclose()

    asyncio.run(run())


def test_verified_page_is_temporary_and_used_once(tmp_path):
    async def run():
        rt, model, calls, _ = make_rt(tmp_path, "page")
        try:
            result = await asyncio.wait_for(rt.submit_text("读取网页正文并生成Word文档"), 2)
            assert result["status"] == "completed", result
            assert calls == ["read", "export"]
            assert "July 42" not in str(result["steps"][0])
            assert len(model.prompts) == 2
        finally:
            await rt.aclose()

    asyncio.run(run())


def test_parallel_question_is_text_only_and_cancellable():
    async def run():
        sent = []
        partial = []

        async def progress(text):
            partial.append(text)

        jobs = Aside()
        release = asyncio.Event()

        async def send(text):
            sent.append(text)

        async def stream(messages):
            assert len(messages) == 2 and all(isinstance(m["content"], str) for m in messages)
            if messages[1]["content"] == "stale":
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    yield "obsolete"
            else:
                yield "click 12 34"

        llm = SimpleNamespace(for_session=lambda _: SimpleNamespace(stream_fast_action=stream))
        jobs.ask(llm, "stale", send)
        await asyncio.sleep(0)
        jobs.ask(llm, "new", send, progress)
        await jobs.job
        assert partial == ["click 12 34"]
        assert sent == ["click 12 34"]  # Plain chat. Never parsed as an action.

    asyncio.run(run())


def test_active_voice_questions_do_not_preempt_the_writer(tmp_path):
    async def run():
        base, model, _, frame = make_rt(tmp_path)
        sess = SkydiveAppSession(None, base)
        events = []

        async def send(kind, **data):
            events.append((kind, data))

        sess.emit = send
        try:
            await sess.handle_json(
                json.dumps(
                    {
                        "type": "session.create",
                        "data": {
                            "mode": "drive",
                            "drive_consent": True,
                            "capabilities": ["action_wait", "duplex_control", "quick_flow_v1"],
                        },
                    }
                )
            )
            sess.latest_app_frame = frame(1)
            sess.runtime.quick_flow = True
            sess._active_task_id = "3"
            sess._tasks["3"] = {"title": GOAL, "state": "active", "notes": []}

            async def typing(tid, active):
                await sess.handle_json(
                    json.dumps({"type": "quick.typing", "data": {"task_id": tid, "active": active}})
                )

            await sess._start_task("暂停任务", source="voice")
            assert sess.runtime.dispatch_paused()
            await typing("3", True)
            for question in ("现在做到哪了", "做完再打开图表"):
                sess.runtime.set_soft_pause(True)
                await sess._start_task(question, source="voice")
                assert sess.runtime._resume_event.is_set()
                assert sess._active_task_id == "3"
                assert not sess.runtime._typing_clear.is_set()
            await typing("2", False)
            assert not sess.runtime._typing_clear.is_set()
            await typing("3", False)
            assert sess.runtime._typing_clear.is_set()
            assert sess.runtime.dispatch_paused()
            await sess.handle_json(json.dumps({"type": "quick.pause", "data": {"task_id": "2", "active": False}}))
            assert sess.runtime.dispatch_paused()
            await sess._start_task("继续。", source="voice")
            assert not sess.runtime.dispatch_paused()
            assert [d["kind_name"] for ev, d in events if ev == "quick.aside"] == ["progress", "queue"]
            assert not model.prompts
        finally:
            await sess.runtime.aclose()
            await base.aclose()

    asyncio.run(run())


@pytest.mark.parametrize(
    "request_text,expected",
    [
        (
            "我想要自动折行ABC处于启用状态，项目代号X设为SEA-62",
            [["check", "自动折行ABC", True], ["fill", "项目代号X", "SEA-62"]],
        ),
        ("取消勾选「自动折行」，并启用「自动补全」", [["check", "自动折行", False], ["check", "自动补全", True]]),
        (
            'uncheck "Wrap" and set "Title" to "Work Item"',
            [["check", "Wrap", False], ["fill", "Title", "Work Item"]],
        ),
        ("请在「名称」里填写「方舟」", [["fill", "名称", "方舟"]]),
        ("启用「通知」，切换到「主页」", [["check", "通知", True], ["select", "主页"]]),
    ],
)
def test_direct_end_states(request_text, expected):
    assert eligible(request_text)
    assert direct_plan(request_text) == expected
    assert not allowed(["check", expected[0][1], 0], request_text)


@pytest.mark.parametrize(
    "command",
    [
        "不要勾选「重复」",
        "勾选「一」，取消勾选「一」",
        "如果可用就勾选「备用」",
        "在「地址栏」键入「资料」",
        "勾选「文字」，等10秒",
        "请填写「重置密码」",
        "把「密钥」设为「foo」",
        "勾选「所有账号」",
        "勾选「自动换行」，再发送邮件",
        'check "Primary" unless disabled',
        "选择「颜色」",
    ],
)
def test_reject_partial_or_unsafe_template(command):
    assert direct_plan(command) == []


def test_cannot_cross_assign_or_invert_checkbox():
    goal = "取消勾选「消息」，启用「通知」，项目编号设为ABC，项目名称设为XYZ"
    assert allowed(["check", "消息", False], goal)
    assert not allowed(["check", "消息", True], goal)
    assert not allowed(["check", "通知", False], goal)
    assert not allowed(["fill", "项目编号", "XYZ"], goal)
    assert not allowed(["fill", "项目", "ABC"], goal)
    assert not allowed(["check", "Wrap", True], "uncheck Wrap")


def test_short_amendment_binds_only_a_single_explicit_field():
    assert resolve_correction("启用「通知」，项目代号设为红色", "改成蓝色。") == "在「项目代号」填入「蓝色」"
    assert not resolve_correction("城市设为广州，天气设为晴天", "改成上海")
    assert not resolve_correction("在「主题」填入「测试」", "改成打开网页")
    assert not resolve_correction("启用「自动补全」", "改成蓝色")
    assert not resolve_correction("在「主题」填入「测试」", "改成测试")


def test_early_done_cannot_skip_a_field_without_quotes():
    goal = "启用换行，标题设为ABC"
    parser = FlowParser(goal, bounds=(500, 400))
    assert len(parser.feed('flow ["check","换行",true]\ndone "OK"\n')) == 1 and parser.sealed
    receipts = Receipts()
    receipts.accept(["check", "换行", True], {"status": "verified"})
    assert not receipts.complete(goal, parser)


@pytest.mark.parametrize("source", ["text", "voice"])
def test_direct_mode_uses_same_executor_without_calling_model(tmp_path, source):
    async def run():
        rt, model, calls, _ = make_rt(tmp_path, source=source)
        rt.quick_direct = True
        try:
            result = await rt.submit_text(GOAL, source=source)
            assert result["status"] == "completed"
            assert not model.prompts and calls == ["check", "fill"]
        finally:
            await rt.aclose()

    asyncio.run(run())


def test_interleaved_typing_and_speech_holds(tmp_path):
    async def run():
        rt, model, calls, _ = make_rt(tmp_path, "hold")
        try:
            task = asyncio.create_task(rt.submit_text(GOAL))
            await asyncio.wait_for(model.first.wait(), 1)
            rt.hold_for_typing(True)
            rt.set_soft_pause(True)
            model.remainder.set()
            rt.set_soft_pause(False)
            await asyncio.sleep(0.025)
            assert calls == ["check"]
            rt.hold_for_typing(False)
            assert (await asyncio.wait_for(task, 1))["status"] == "completed"
            assert calls == ["check", "fill"]
        finally:
            await rt.aclose()

    asyncio.run(run())


def test_correction_survives_short_prompt_and_does_not_start_old_task(tmp_path):
    async def run():
        rt, model, calls, _ = make_rt(tmp_path)
        rt.quick_direct = True
        rt.quick_correction = "选择之前的测试组，不要重放"
        try:
            result = await rt.submit_text(GOAL)
            assert result["status"] == "completed" and calls == ["check", "fill"]
            assert rt.quick_correction in json.dumps(model.prompts[-1][-1], ensure_ascii=False)
            assert rt.quick_correction not in str(rt.memory.messages(recent_visual_turns=0))
        finally:
            await rt.aclose()

    asyncio.run(run())
