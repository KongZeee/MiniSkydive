"""Offline Windows Quick checks. Simulated screens and inputs, no service credentials."""

import asyncio
import io
import json
import time
from dataclasses import replace

import httpx
import pytest
from PIL import Image, ImageDraw

from skydive_agent.actions.executor import DryRunExecutor
from skydive_agent.agent.quick_canvas import CanvasParser, blank_paper
from skydive_agent.agent.quick_icons import tool_icons
from skydive_agent.agent.quick_palette import color_point, find_palette
from skydive_agent.agent.quick_plan import (
    QuickParser,
    canvas_task,
    literal_field,
    requested_tool,
    selection_targets,
    stated_number,
)
from skydive_agent.agent.reflector import (
    _change_matches,
    _field_matches,
    _selection_matches,
    _tool_matches,
    relative_change,
)
from skydive_agent.agent.runtime import SkyDiveRuntime
from skydive_agent.audio.asr import MockASR
from skydive_agent.config import AppConfig, LLMConfig, VADConfig
from skydive_agent.llm.client import UnifiedDualModeLLM
from skydive_agent.types import ActionResult, ScreenFrame


def config():
    return LLMConfig(
        base_url="https://example.invalid/v1", dialect="qwen4", model="test",
        api_key_cleared=True, timeout_s=1.0,
    )


def event(text):
    data = {"choices": [{"delta": {"content": text}}]}
    return ("data: " + json.dumps(data) + "\n\ndata: [DONE]\n\n").encode()


@pytest.mark.parametrize("tail", ["extra", "normal", "stalled", "broken", "cancel"])
def test_done_consumes_http_end_without_parsing_trailing_commands(tail):
    async def run():
        started = asyncio.Event()

        class Stream(httpx.AsyncByteStream):
            drained = False
            closed = False

            async def __aiter__(self):
                yield event("click 12 25")
                started.set()
                if tail == "extra":
                    yield event("click 999 999")
                elif tail == "broken":
                    raise httpx.RemoteProtocolError("late close")
                elif tail in ("stalled", "cancel"):
                    await asyncio.Event().wait()
                self.drained = True

            async def aclose(self):
                self.closed = True

        stream = Stream()
        transport = httpx.MockTransport(lambda req: httpx.Response(200, stream=stream))
        async with httpx.AsyncClient(transport=transport) as http:
            llm = UnifiedDualModeLLM(config(), http_client=http)
            assert llm.use_direct_qwen()

            async def read():
                return [s async for s in llm.stream_quick_action([])]

            task = asyncio.create_task(read())
            await asyncio.wait_for(started.wait(), 1)
            if tail == "cancel":
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            else:
                assert await asyncio.wait_for(task, 1) == ["click 12 25"]
            assert stream.closed
            assert stream.drained == (tail in {"extra", "normal"})

    asyncio.run(run())


@pytest.mark.parametrize("dialect,host", [
    ("deepseek", "example.invalid"), ("qwen4", "127.0.0.1"), ("qwen4", "localhost"), ("qwen4", "[::1]"),
])
def test_direct_profile_preserves_other_providers_and_local_proxy(dialect, host):
    async def run():
        cfg = replace(config(), dialect=dialect, base_url=f"http://{host}/v1")
        http_transport = httpx.MockTransport(lambda req: httpx.Response(200, json={"image_dedup": True}))
        async with httpx.AsyncClient(transport=http_transport) as http:
            llm = UnifiedDualModeLLM(cfg, http_client=http)
            assert not llm.use_direct_qwen()
            assert await llm._ensure_dedup_probe()
            assert not llm.use_direct_qwen()

    asyncio.run(run())


@pytest.mark.parametrize(("goal", "wanted"), [
    ("请点击「概览」按钮", ("概览",)),
    ("先选择日历，再切换到邮件，最后选择待办", ("日历", "邮件", "待办")),
    ("Click the Tickets tab, then select Travel", ("Tickets", "Travel")),
    ("选中收件箱后，切换到草稿", ("收件箱", "草稿")),
    ("点击A，再选择B，只操作两次", ("A", "B")),
    ("点击A，再选择B，只操作三次", ()),
    ("点击A，点击A", ()),
    ("请点击确认付款", ()),
    ("选择任务并发送", ()),
    ("不要选择账户", ()),
    ("选中上一个", ()),
    ("点击「A」然后输入密码", ()),
    ("switch to it", ()),
    ("click A and delete B", ()),
    ("点击两次开关", ()),
    ("选择第三个", ()),
    ("点击刷新按钮", ()),
])
def test_whole_selection_only(goal, wanted):
    assert selection_targets(goal) == wanted


@pytest.mark.parametrize("coordinates", ["21,80", "21，80", "21, 80", "21 , 80"])
def test_split_comma_click_requires_a_complete_line_in_the_frame(coordinates):
    parser = QuickParser("click Ocean", bounds=(160, 90), selection_only=True)
    assert parser.feed("cli") == []
    assert parser.feed("ck " + coordinates) == []
    assert [cmd.raw for cmd in parser.flush()] == ["click 21 80"]


@pytest.mark.parametrize("coordinates", ["160,80", "0,90", "1,2,3", "1,2 press enter", "1.0,2", "-1,2", "1,2 right"])
def test_comma_cannot_extend_the_action_language(coordinates):
    parser = QuickParser("click Ocean", bounds=(160, 90))
    assert not parser.feed("click " + coordinates + "\n")
    assert parser.blocked


@pytest.mark.parametrize("line", [
    "click 20 90", "click (120, 25)", "click 121 40", "move 500 5", "double_click 200 1",
    "drag 1 2 500 4", "drag 3 4 5 200", "scroll 20 120 0 -3",
])
def test_prevent_clamped_clicks_at_screen_edge(line):
    parser = QuickParser("Find a control", bounds=(120, 90))
    assert parser.feed(line + "\nclick 5 8\n") + parser.flush() == []
    assert parser.blocked


@pytest.mark.parametrize(("goal", "expected"), [
    ("在标题输入框中输入「记录一」", ("标题", "记录一")),
    ('Type "A 2" into the Ticket field', ("Ticket", "A 2")),
    ('在账号输入框输入「姓名」', None),
    ('Enter "red" into the password field', None),
    ('Enter "red" in the title field and send', None),
    ('在标题输入框中输入「记录一」然后回车', None),
    ('在标题输入框中输入刚才的内容', None),
    ('填写表格', None),
])
def test_only_one_fully_specified_non_sensitive_field(goal, expected):
    assert literal_field(goal) == expected


def test_literal_field_is_never_a_submission_or_a_different_value():
    for text in ('type "altered"', "press enter", "click 1 2 right", "hotkey ctrl+s", 'nav "Save"'):
        parser = QuickParser("test", field_value="requested")
        assert not parser.feed(text + "\n") and parser.blocked
    parser = QuickParser("test", field_value="requested")
    results = parser.feed('type "requested"\npress enter\n')
    assert [cmd.verb for cmd in results] == ["type"] and parser.blocked
    expected = ("Ticket", "A 2")
    assert _field_matches('{"value":"A 2","label":"Ticket"}', expected)
    for text in ('{}', '{"value":"A 2","label":"Wrong"}', '{"label":"Ticket","value":"A"}',
                 '{"value":"A 2","label":"Ticket","submit":true}', '{"label":"Ticket","value":"B","value":"A 2"}'):
        assert not _field_matches(text, expected)


@pytest.mark.parametrize("raw", ['nav "Pilot"', 'type "Ocean"', 'open_app "edit"', "click 2 3 right", "press enter"])
def test_selection_reader_does_not_dispatch_other_actions(raw):
    parser = QuickParser("选中Ocean", selection_only=True)
    assert parser.feed(raw + "\nclick 3 4\n") + parser.flush() == []
    assert parser.blocked


@pytest.mark.parametrize("response", [
    '{"active":"B"}', '{"active":""}', '{"active":"B","active":"A"}',
    '{"active":"A","next_action_plan":"click 1 2"}', '["A"]', '{"active":["A"]}', 'not json',
])
def test_no_acceptance_of_wrong_ambiguous_or_executable_text(response):
    assert not _selection_matches(response, ("A",))
    assert _selection_matches('{"active":"A"}', ("A",))
    assert not _selection_matches('{"active":["B","A"]}', ("A", "B"))
    assert _selection_matches('{"active":["A","B"]}', ("A", "B"))


def picture(which, paper=False):
    canvas = Image.new("RGB", (480, 270), "#444444" if paper else "white")
    draw = ImageDraw.Draw(canvas)
    if paper:
        draw.rectangle((40, 16, 444, 230), fill="white")
        if which:
            draw.ellipse((200, 90, 240, 130), outline="black", width=2)
    else:
        for i, x in enumerate((120, 360), 1):
            draw.rectangle((x - 60, 90, x + 60, 165), fill="#146641" if which == i else "#eeeeee")
    data = io.BytesIO()
    canvas.save(data, "JPEG", quality=84)
    return ScreenFrame(data.getvalue(), 480, 270, seq=0, ts=time.time(), display_id="one")


class Board(DryRunExecutor):
    def __init__(self, mode):
        super().__init__()
        self.mode = mode
        self.frames = [picture(i, paper=mode == "canvas") for i in range(3)]
        self.current = 0

    async def execute(self, cmd, frame):
        self.executed.append(cmd)
        if self.mode != "unchanged":
            self.current = 1 if cmd.verb == "click" and cmd.args["x"] == 120 else 2
        return ActionResult(command=cmd, ok=True, simulated=True)

    def frame(self, seq):
        old = self.mode == "stale" and self.executed
        return replace(self.frames[self.current], seq=seq, ts=1.0 if old else time.time())

    async def fresh(self, seq):
        await asyncio.sleep(0.002)
        return self.frame(seq)


async def exercise(
    tmp_path, *, actions=None, mode="", pair=False, voice=False, first_empty=False, form=False, request=None,
):
    """Run real parsing, stream handling, execution and reflection against an in-memory provider."""
    cfg = AppConfig(vad=VADConfig(backend="energy"))
    cfg.context.runs_dir = str(tmp_path)
    cfg.context.persistent_desktop_memory = cfg.context.restore_recent_memory = False
    cfg.context.prefill_on_rollover = False
    cfg.llm = config()
    cfg.agent.device_target = "windows"
    cfg.agent.coord_space = "pixel"
    cfg.agent.auto_capture_screen = cfg.agent.proactive_screen_watch = False
    cfg.agent.allow_slow_bash = False
    cfg.agent.dry_run = True
    cfg.agent.post_action_fresh_timeout_ms = 0
    cfg.agent.post_action_settle_ms = 5
    cfg.agent.max_steps_per_task = 4
    board = Board(mode)
    actions = list(actions or ["click 120 125\n"])
    if first_empty:
        actions.insert(0, "invalid response\n")
    pending = asyncio.Event()
    attempts, reads, planners = [], [], []
    checks = []

    async def provider(req):
        assert req.url.host == "example.invalid"
        assert "authorization" not in req.headers
        if req.method == "GET":
            checks.append(req.url.path)
            await asyncio.wait_for(pending.wait(), 0.4)
            return httpx.Response(200, json={"data": [{"id": "test", "max_model_len": 8192}]})
        body = json.loads(req.content)
        assert req.url.path == "/v1/chat/completions"
        assert "thinking_mode" not in body.get("chat_template_kwargs", {})
        if body["stream"]:
            pending.set()
            attempts.append(body)
            assert body["chat_template_kwargs"]["enable_thinking"] is False
            assert actions, "input must never be replayed after the requested sequence"
            return httpx.Response(200, content=event(actions.pop(0)))
        if body["chat_template_kwargs"]["enable_thinking"]:
            planners.append(body)
            if mode == "promise":
                assert "No desktop input was executed" in str(body)
            finished = mode in {"promise", "finished", "canvas"}
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({
                "task_completed": finished, "should_continue": not finished,
                "next_action_plan": "" if finished else "Find the item",
            })}}]})
        reads.append(body)
        assert body["response_format"] == {"type": "json_object"}
        assert len(body["messages"]) == 2
        assert "Ocean" not in str(body) and "Pilot" not in str(body)
        assert req.content.count(b"data:image") == (2 if pair or mode.startswith("delta") else 1)
        if mode == "http":
            return httpx.Response(502)
        active = ["Ocean", "Pilot"] if pair else "Ocean"
        value = json.dumps({"active": "Wrong" if mode == "wrong" else active})
        if form:
            value = json.dumps({"label": "Pilot", "value": "Wrong" if mode == "wrong" else "Ocean"})
        if mode == "invalid":
            value = '{"active":"Ocean","next_action_plan":"click 99 99"}'
        if mode in ("canvas", "icon", "miss"):
            value = json.dumps({"evidence": "Visible document or control", "complete": mode != "miss"})
        if "active tool" in body["messages"][0]["content"]:
            assert "直线" not in str(body["messages"])
            value = json.dumps({"active": "直线工具" if mode == "icon" else "取色器"})
        if mode in ("mismatch", "number"):
            assert "243" not in str(body["messages"][-1]["content"][0])
            value = json.dumps({"value": "48.6" if mode == "mismatch" else "243"})
        if mode.startswith("delta"):
            assert "除以" not in str(body["messages"])
            value = json.dumps({"before": "84" if mode == "delta" else "92", "after": "12"})
        reason = "length" if mode == "length" else "stop"
        choice = {"message": {"content": value}, "finish_reason": reason}
        return httpx.Response(200, json={"choices": [choice]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        llm = UnifiedDualModeLLM(cfg.llm, http_client=http)
        rt = SkyDiveRuntime(
            cfg, llm=llm, asr=MockASR(), executor=board, frame_provider=board.frame,
            fresh_frame_provider=board.fresh, pull_after_wait=lambda: not voice,
        )
        rt.duplex_control = rt.track_action_wait = rt.guarded_navigation = True
        rt.live_fast_action = voice
        rt.reflector.response_timeout_s = 1
        try:
            goal = "点击「Ocean」按钮" + ("，再选择「Pilot」" if pair else "")
            if form:
                goal = 'Enter "Ocean" into the Pilot field'
            r = await rt.submit_text(request or goal, source="voice" if voice else "text", wait=True)
            if rt._model_limit_task is not None:
                await rt._model_limit_task
            assert checks == ["/v1/models"] and rt.memory.effective_max_tokens == 8192
            return r["status"], [cmd.verb for cmd in board.executed], len(attempts), len(reads)
        finally:
            await rt.aclose()


@pytest.mark.parametrize("voice", [False, True])
def test_direct_qwen_action_with_one_independent_check(tmp_path, voice):
    result = asyncio.run(exercise(tmp_path, voice=voice))
    assert result == ("completed", ["click"], 1, 1)


@pytest.mark.parametrize("reply", [
    """say "I'll draw the scene!"\ndone "Starting to draw"\n""",
    'say "我马上画好。"\ndone "开始绘制"\n',
])
def test_promising_work_does_not_complete_it_even_if_review_agrees(tmp_path, reply):
    result = asyncio.run(exercise(tmp_path, request="画一片树林", mode="promise", actions=[reply]))
    assert result == ("unverified", ["say", "done"], 1, 0)


def test_chat_and_real_work_may_still_finish(tmp_path):
    reply = 'say "我会画图。"\ndone "Answered"\n'
    answer = asyncio.run(exercise(tmp_path, request="你会画图吗？", actions=[reply]))
    assert answer == ("completed", ["say", "done"], 1, 0)
    actual = asyncio.run(exercise(
        tmp_path, request="搜索办公用品", mode="finished", actions=["click 10 20\n", reply],
    ))
    assert actual == ("completed", ["click", "say", "done"], 2, 0)


def test_icons_are_not_literal_labels():
    assert not selection_targets("选中曲线工具。")
    assert not selection_targets("Click the print icon")
    assert selection_targets("选中「曲线工具」") == ("曲线工具",)


@pytest.mark.parametrize("goal", [
    "选中画图工具的铅笔", "不要在画布上画", "在画布上绘制以后保存", "怎么画画布上的内容？",
    "圈出画布", "继续在画板画图", "draw a box on the screenshot", "draw on the screen over the canvas",
])
def test_no_document_mode_when_ambiguous_or_restricted(goal):
    assert not canvas_task(goal)
    assert not canvas_task("在画布上画一株树", ["以后要先问我"])


@pytest.mark.parametrize("bad", [
    "click 10 20", "type 12", "hotkey CTRL+S", "open_url https://example.invalid",
    "drag 1 2 3 4 5", "stroke 2 3 1", "stroke 1 2 3 4 5", "drag 1 2 120 2",
    "circle 5 5 6", "ellipse 35 40 9 60", "stroke 2 2 2 2", "stroke 1 2 3 4 width=5",
    'done "finished"', "drag 1 2 3 4", "click 1 2; press a", "nav B",
])
def test_ink_may_not_chain_arbitrary_input_or_leave_frame(bad):
    parser = CanvasParser(120, 80)
    assert not parser.feed("drag 1 2")
    commands = parser.feed(f" 3 4\n{bad}\ncircle 30 30 3") + parser.flush()
    assert [cmd.raw for cmd in commands] == ["drag 1 2 3 4"]


def test_ink_respects_batch_limit_and_tool_boundary():
    parser = CanvasParser(120, 80)
    assert len(parser.feed("click 13 13\ndrag 1 2 3 4\n")) == 1
    parser = CanvasParser(120, 80)
    assert len(parser.feed("".join(f"drag 1 2 3 {y}\n" for y in range(40)))) == 24
    assert parser.truncated


def test_drawing_keeps_actual_result_separate_from_generated_ink(tmp_path):
    actions = [
        'click 10 15\ndrag 1 2 3 4\n',
        'stroke 15 25 30 45 60 30\ncircle 80 90 10\nellipse 90 70 10 20\ndone "premature"\n',
        'done "Drawing visible"\n',
    ]
    status, sent, attempts, _ = asyncio.run(exercise(
        tmp_path, request="Draw an abstract picture on the canvas", mode="canvas", actions=actions,
    ))
    assert (status, sent, attempts) == ("completed", ["click", "stroke", "circle", "ellipse"], 2)


def test_no_claim_on_tool_selection_without_ink(tmp_path):
    status, sent, *_ = asyncio.run(exercise(
        tmp_path, request="在画布上画一片森林", mode="finished", actions=['click 30 20\n', 'done "OK"\n'],
    ))
    assert status == "unverified" and sent == ["click", "done"]


def test_limited_paper_from_capture():
    original = picture(0, paper=True)
    paper = blank_paper(original)
    assert paper is not None and paper.visible(picture(2, paper=True))
    assert not paper.marked(original, original)
    assert paper.marked(original, picture(2, paper=True))
    assert not paper.visible(picture(0))
    assert not blank_paper(picture(0))
    assert not blank_paper(replace(original, jpeg_bytes=b"not an image"))
    parser = CanvasParser(480, 270, paper)
    commands = parser.feed("drag 0 0 1000 1000\ncircle 500 500 500\nstroke 900 950 1001 1000\n")
    line, circle = commands
    assert 40 < line.args["x1"] < line.args["x2"] < 444
    assert 16 < line.args["y1"] < line.args["y2"] < 230
    assert 50 < circle.args["r"] < 110
    guard = CanvasParser(480, 270, paper, previous=parser.seen)
    assert not guard.feed("circle 500 500 500\n")


def palette_frame(*, second=False, plain=False):
    image = Image.new("RGB", (660, 440), "#293748")
    draw = ImageDraw.Draw(image)
    draw.rectangle((30, 75, 530, 340), fill="white")
    colors = (
        "#000000", "#ffffff", "#f50305", "#04fd0a", "#0707ee", "#ffae06", "#a60d55", "#0966e0",
        "#ff33ee", "#35a35a", "#220020", "#77af04", "#5800bd", "#00efff", "#306000", "#3b11ac",
    )
    for top in ([15, 365] if second else [365]):
        for i, color in enumerate(colors):
            x, y = 90 + i % 8 * 20, top + i // 8 * 20
            draw.rectangle((x, y, x + 15, y + 15), fill="gray" if plain else color)
    data = io.BytesIO()
    image.save(data, "JPEG", quality=90)
    return ScreenFrame(data.getvalue(), *image.size, seq=1, ts=time.time())


def test_grid_matches_and_ambiguity():
    frame = palette_frame()
    paper = blank_paper(frame)
    assert paper
    palette = find_palette(frame, paper)
    x, y = color_point(palette, "ff0000")
    assert 130 < x < 145 and 365 < y < 380
    assert not find_palette(palette_frame(second=True), paper)
    assert not find_palette(palette_frame(plain=True), paper)
    assert not find_palette(picture(0), None)
    assert not find_palette(replace(frame, jpeg_bytes=b"bad"), None)
    assert not color_point({(10, 20): (2, 0, 0), (70, 70): (0, 1, 1)}, "000000")
    assert not color_point({(10, 20): (255, 255, 255)}, "000000")


def test_palette_does_not_enable_click_chains_or_unrecognized_colors():
    frame = palette_frame()
    paper = blank_paper(frame)
    palette = find_palette(frame, paper)
    parser = CanvasParser(660, 440, paper, palette=palette)
    cmds = parser.feed("color #ff0000\ndrag 40 40 90 90\ncolor #000000\nellipse 500 500 60 80\nclick 11 22\n")
    assert [c.verb for c in cmds] == ["click", "drag", "click", "ellipse"]
    assert cmds[0].args["_document_swatch"] and cmds[-1].args["_document_ink"]
    for line in ["click 1 2", "type A", "color red", "color #ff0000; click 12 13"]:
        selector = QuickParser("Pick a color", selection_only=True, bounds=(660, 440), palette=palette)
        assert selector.feed(line + "\ncolor #000000\n") == []
    selector = QuickParser("Pick a color", selection_only=True, bounds=(660, 440), palette=palette)
    assert [c.verb for c in selector.feed("color #ff0000\ncolor #000000\n")] == ["click"]
    assert CanvasParser(660, 440, paper).feed("color #ff0000\ndrag 1 2 5 8\n") == []


def test_real_document_ink_does_not_create_an_overlay_or_duplicate_input():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from skydive_agent.api.skydive_session import _SkydiveWireExecutor

    cfg = AppConfig()
    frame = palette_frame()
    rt = SimpleNamespace(cfg=cfg, wait_for_dispatch=AsyncMock())
    session = SimpleNamespace(
        runtime=rt, base_runtime=rt, mode="drive", latest_app_frame=frame,
        _resolved_target=lambda: "windows", emit=AsyncMock(),
    )
    executor = _SkydiveWireExecutor(session)
    local = DryRunExecutor()
    executor._local_executor = lambda: local
    cmd, = CanvasParser(660, 440, blank_paper(frame)).feed("circle 500 500 150\n")
    assert asyncio.run(executor.execute(cmd, frame)).ok
    rt.wait_for_dispatch.assert_awaited_once()
    session.emit.assert_not_called()
    assert local.executed == [cmd]


@pytest.mark.parametrize("mode", ["mismatch", "number"])
def test_announce_only_a_verified_numeric_result(tmp_path, mode):
    status, sent, n, reads = asyncio.run(exercise(
        tmp_path, request="算出这次的结果", mode=mode, actions=['type "81*3"\n', 'say "结果是243。"\n'],
    ))
    assert (status, n, reads) == ("completed" if mode == "number" else "unverified", 2, 1)
    assert sent == ["type", "done"] + (["say"] if mode == "number" else [])


@pytest.mark.parametrize(("phrase", "value"), [
    ("当前数值为101。", "101"), ("结果为-2.5", "-2.5"), ("42", "42"),
    ("算式 1+2=3。", "3"), ("结果为8秒", ""), ("结果为6，还需复核", ""),
])
def test_read_display_claims_with_unambiguous_endings(phrase, value):
    from skydive_agent.actions.parser import parse_action_line

    assert stated_number(parse_action_line(f'done "{phrase}"')) == value


def test_untrusted_tool_identity():
    assert requested_tool("切换到喷枪工具") == "喷枪"
    assert requested_tool("Select the Pencil tool.") == "Pencil"
    assert not requested_tool("select eraser and brush tool")
    assert not requested_tool("切换到套索工具并删除选区")
    assert _tool_matches('{"active":"Pencil Tool"}', "pencil")
    assert not _tool_matches('{"active":"笔","active":"笔"}', "笔")
    assert not _tool_matches('{"active":["笔"]}', "笔")
    assert not _tool_matches('{"active":"铅笔"}', "笔")


def toolbar_picture(*, right=False, ambiguous=False):
    image = Image.new("L", (512, 280), 215)
    draw = ImageDraw.Draw(image)
    for x in ([0, 452] if ambiguous else [452 if right else 0]):
        draw.line((x if x else 59, 0, x if x else 59, 279), fill=20)
        for row in range(8):
            y = 21 + row * 28
            draw.line((x + 1, y, x + 58, y), fill=20)
            if row < 7:
                for off in (2, 30):
                    draw.ellipse((x + off + 6, y + 6, x + off + 20, y + 20), outline=0, width=2)
    data = io.BytesIO()
    image.save(data, "JPEG", quality=81)
    return ScreenFrame(data.getvalue(), *image.size)


@pytest.mark.parametrize("right", [True, False])
def test_magnification_preserves_screen_space_and_allows_one_valid_button(right):
    frame = toolbar_picture(right=right)
    zoom, points = tool_icons(frame)
    assert zoom and zoom.ts == frame.ts and len(points) == 14
    assert abs(points[4][0] - (468 if right else 16)) < 3 and abs(points[4][1] - 91) < 3
    parser = QuickParser("Select Cutter tool", selection_only=True, bounds=(512, 280), icons=points)
    assert not parser.feed("ico")
    cmd, = parser.feed("n 5\nicon 9\n")
    assert cmd.verb == "click" and (cmd.args["x"], cmd.args["y"]) == points[4]
    assert parser.blocked
    for value in ["icon 15", "icon -1", "icon 0", "icon 4 then click", "click 20 90", "icon 2.0"]:
        parser = QuickParser("Select Cutter tool", selection_only=True, bounds=(512, 280), icons=points)
        assert parser.feed(value + "\n") == [] and parser.blocked


def test_no_tool_grid_guesses():
    for frame in [picture(1), toolbar_picture(ambiguous=True), replace(toolbar_picture(), jpeg_bytes=b"bad")]:
        assert tool_icons(frame) == (None, ())


@pytest.mark.parametrize("mode", ["delta", "delta_wrong"])
def test_previous_display_is_verified_independently(tmp_path, mode):
    result = asyncio.run(exercise(
        tmp_path, request="将上一个结果除以7。", mode=mode, actions=['type "/7"', 'done "结果为12。"'],
    ))
    assert result == ("completed" if mode == "delta" else "unverified", ["type", "done"], 2, 1)


def test_account_for_displayed_value_and_requested_change():
    assert not relative_change("如果结果加上7")
    assert not relative_change("将当前结果乘3再除以2")
    assert not relative_change("把数值加上10%")
    assert not _change_matches('{"before":"5","after":"1"}', "1", relative_change("将结果除以0"))
    assert not _change_matches('{"before":"5","after":"2","after":"2"}', "2", relative_change("结果减去3"))
    assert not _change_matches('{"before":"5","after":"4"}', "4", relative_change("将结果加上3"))
    assert not _change_matches('{"before":"5","after":"8"}', "7", relative_change("将结果加上3"))
    assert _change_matches('{"after":"2.50","before":"5"}', "2.5", relative_change("把数值乘以0.5"))


@pytest.mark.parametrize("request_text", ["选中直线工具。", "把前景色改成蓝色。"])
@pytest.mark.parametrize("mode", ["icon", "miss"])
def test_read_visual_setting_after_one_input(tmp_path, mode, request_text):
    result = asyncio.run(exercise(tmp_path, request=request_text, mode=mode))
    assert result == ("completed" if mode == "icon" else "unverified", ["click"], 1, 1)


@pytest.mark.parametrize("mode", ["icon", "miss"])
def test_look_again_when_an_editor_is_claimed_empty(tmp_path, mode):
    result = asyncio.run(exercise(
        tmp_path, request="清空所有表达式。", mode=mode, actions=["click 120 125", 'done "已清空。"'],
    ))
    assert result == ("completed" if mode == "icon" else "unverified", ["click", "done"], 2, 1)


@pytest.mark.parametrize("mode", ["wrong", "length", "invalid", "unchanged", "stale", "http"])
def test_inconclusive_input_is_never_replayed_or_claimed_complete(tmp_path, mode):
    result = asyncio.run(exercise(tmp_path, mode=mode))
    assert result == ("unverified", ["click"], 1, int(mode not in {"unchanged", "stale"}))


@pytest.mark.parametrize("chain", [True, False])
def test_ordered_evidence_prevents_a_b_a_b(tmp_path, chain):
    actions = ['click 120 125\nnav "Pilot"\n'] if chain else ["click 120 125", "click 360 125"]
    result = asyncio.run(exercise(tmp_path, pair=True, actions=actions))
    assert result == ("completed", ["click", "nav" if chain else "click"], len(actions), 1)


def test_initial_parse_failure_keeps_avoid_replay_guard(tmp_path):
    result = asyncio.run(exercise(tmp_path, mode="wrong", first_empty=True))
    assert result == ("unverified", ["click"], 2, 1)


@pytest.mark.parametrize("mode", ["", "wrong", "http", "length"])
def test_read_back_one_field_without_retyping_or_pressing_enter(tmp_path, mode):
    actions = ['click 120 125\ntype "Ocean"', 'type "Ocean"\npress enter']
    result = asyncio.run(exercise(tmp_path, form=True, actions=actions, mode=mode))
    assert result == ("unverified" if mode else "completed", ["click", "type"], 2, 1)


@pytest.mark.parametrize("mode", ["stale", "unchanged"])
def test_unconfirmed_intermediate_frame_withholds_second_selection(tmp_path, mode):
    result = asyncio.run(exercise(tmp_path, pair=True, actions=['click 120 125\nnav "Pilot"\n'], mode=mode))
    assert result == ("unverified", ["click"], 1, 0)
