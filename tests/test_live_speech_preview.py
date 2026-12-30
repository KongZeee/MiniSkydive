"""Read-only vision and endpoint arbitration with generated screens and audio."""

import asyncio
import io
import time
from types import SimpleNamespace

import httpx
import pytest
from PIL import Image, ImageDraw

from skydive_agent.agent.live_intent import (
    adjustment,
    clear_goal,
    comparison,
    size_target,
    table_target,
    target,
    veto,
)
from skydive_agent.agent.live_vision import (
    CounterReadback,
    LivePreview,
    LiveVision,
    _signature,
    read_labels,
)
from skydive_agent.config import LLMConfig
from skydive_agent.llm.client import UnifiedDualModeLLM
from skydive_agent.types import ScreenFrame
from windows.quick import live_listener, llada_live


def panel(*, selected=False, popup=False, display=1, ts=1):
    image = Image.new("RGB", (720, 480), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((70, 95, 196, 150), fill="blue" if selected else "gray")
    draw.rectangle((340, 265, 540, 355), fill="orange" if popup else "black")
    data = io.BytesIO()
    image.save(data, format="JPEG")
    return ScreenFrame(data.getvalue(), 720, 480, ts=ts, display_id=display, display_bounds=(0, 0, 720, 480))


@pytest.mark.parametrize("request_text", [
    "点击确认付款", "选择接收者，然后发送文件", "选择产品，然后下单", "选择那个", "选中屏幕右侧的",
    "点击授权", "点一下重置", "点击确定", "如果出现提示就点击蓝色", "删除两条记录",
    "点击蓝色然后别动", "点击蓝色圆点，然后", "点击 purchase and pay", "点击退出登录",
    "帮我讲个故事", "怎么点击设置", "点击蓝色还是红色", "打开终端", "点击这个然后继续",
    "点击开启权限", "转发给朋友", "选择第二项，然后取消", "勾选同意协议", "选择邮件",
])
def test_wait_for_live_instead_of_committing_a_local_request(request_text):
    assert not clear_goal(request_text)


def test_local_recognition_preserves_actions_and_conditions():
    assert clear_goal("请在电脑上选择青岛，然后切换到明细。") == "选择青岛,然后切换到明细"
    assert clear_goal("不对，改成点击右侧的绿色圆点。") == "点击右侧的绿色圆点"
    assert veto("点击蓝色，算了，不要点。")
    assert not veto("点击暂停按钮")
    assert comparison("请帮我找到总分最高的队伍，打开它的详情") == "找到总分最高的队伍"
    assert not comparison("找到总分最高的")


def test_unique_names_direction_and_size():
    names = ((112, 80, "红色圆形"), (510, 120, "蓝色圆形"))
    assert target("点击右侧的蓝色圆点", names, 720, 480) == (510, 120)
    assert not target("点击右侧的红色圆点", names, 720, 480)
    assert not target("点击蓝色圆点", (*names, (315, 280, "蓝色圆形")), 720, 480)
    assert not target("点击绿色圆点", names, 720, 480)
    shapes = ((80, 120, "蓝色小星形"), (346, 120, "绿色大星形"))
    assert size_target("选择面积最大的星形", shapes) == (346, 120)
    assert not size_target("选中面积最大的星形", (*shapes, (478, 212, "黄色大星形")))


def test_table_ranking_requires_unique_values_and_a_matching_control_for_each_row():
    buttons = ((400, 110, "金鱼-查看详情"), (400, 170, "山谷-查看详情"), (400, 230, "雪松-查看详情"))
    table = "队伍|赛区|总分(分)\n金鱼|东部|38\n山谷|西部|97\n雪松|东部|51"
    clause = "找到东部总分最高的队伍"
    assert table_target(clause, buttons, table) == (400, 230)
    assert table_target("找到总分最高的队伍", buttons, table) == (400, 170)
    assert table_target("找到总分最低的队伍", buttons, table) == (400, 110)
    assert not table_target(clause, buttons, table.replace("51", "38"))
    assert not table_target(clause, buttons, table.replace("51", "?"))
    assert not table_target(clause, buttons[:-1], table)
    assert table_target(clause, buttons[::-1], table) == (400, 230)
    assert not table_target(clause, buttons, table.replace("金鱼", "占位").replace("雪松", "金鱼").replace("占位", "雪松"))
    assert not table_target(clause, buttons, table.rsplit("\n", 1)[0])
    assert not table_target(clause, buttons, table.replace("总分", "分数"))
    assert not table_target(clause, buttons, table.replace("雪松", "山谷"))


def test_prepared_target_requires_an_identical_current_display_and_matching_intent():
    f = panel()
    observation = LivePreview(3, time.monotonic(), _signature(f), ((132, 120, "本周"),))
    assert observation.first_click("选择本周", f) == (132, 120)
    assert not observation.first_click("选择下周", f)
    assert not observation.first_click("选择本周", panel(popup=True))
    assert not observation.first_click("选择本周", panel(display=2))
    assert read_labels("100 50 本周\n101 72 下周", f)
    for malformed in ("click 20 80", "720 1 open", "40 2 本周\nsend password", "1 580 明细"):
        assert not read_labels(malformed, f)
    observation.started -= 20
    assert not observation.first_click("选择本周", f)


def test_stable_panel_requires_expected_outcome_and_no_other_changes():
    f = panel()
    obs = LivePreview(1, time.monotonic(), _signature(f), ((132, 120, "本周"), (435, 310, "历史")))
    goal = "选择本周,然后点击历史"
    steps = [{"actions": [{"raw": "click 132 120", "ok": True}]}]
    trace = [(132, 120, f)]
    assert obs.next_click(goal, panel(selected=True, ts=2), trace, steps) == (435, 310)
    for other in (panel(ts=2), panel(selected=True), panel(selected=True, popup=True, ts=2),
                  panel(selected=True, display=9, ts=2)):
        assert not obs.next_click(goal, other, trace, steps)
    steps[0]["actions"][0]["ok"] = False
    assert not obs.next_click(goal, panel(selected=True, ts=2), trace, steps)


def test_relative_change_never_adds_twice_to_a_new_base():
    assert adjustment("点选项目,把它的份数增加两份,然后打开预览") == ("份数", 2, "预览")
    frame = panel()
    change = CounterReadback("份数", -2, "")
    assert change.read("份数|8|120 75|380,75|240 75", frame) == (120, 75)
    assert change.read("份数|7|120 75|380 75|240 75", frame) == (120, 75)
    assert change.read("份数|6|120 75|380 75|240 75", frame) is None
    assert change.verified and change.presses == 2 and change.initial == 8


def test_rejected_prepared_click_cannot_be_replayed_or_reported_as_done(tmp_path):
    from skydive_agent.actions.executor import DryRunExecutor
    from skydive_agent.agent.runtime import SkyDiveRuntime
    from skydive_agent.audio.asr import MockASR
    from skydive_agent.config import AppConfig, VADConfig
    from skydive_agent.types import ActionResult

    async def scenario():
        calls = []

        async def reject(cmd, frame):
            calls.append(cmd.raw)
            return ActionResult(command=cmd, ok=False, error="superseded")

        async def close():
            pass

        cfg = AppConfig(vad=VADConfig(backend="energy"))
        cfg.context.runs_dir = str(tmp_path)
        cfg.agent.coord_space = "pixel"
        cfg.agent.device_target = "windows"
        cfg.agent.dry_run = cfg.agent.auto_capture_screen = cfg.agent.proactive_screen_watch = False
        cfg.llm.model = "Agent-Venus-35BA3B"
        executor = DryRunExecutor()
        executor.execute = reject
        model = SimpleNamespace(aclose=close, last_usage={}, last_ttft_ms=None)
        runtime = SkyDiveRuntime(cfg, llm=model, asr=MockASR(), executor=executor,
                                 frame_provider=lambda seq: panel(ts=time.time()), pull_after_wait=lambda: True)
        runtime.duplex_control = runtime.track_action_wait = runtime.guarded_navigation = True
        preview = LivePreview(1, time.monotonic(), _signature(panel()), ((132, 120, "本周"),))
        try:
            result = await runtime.submit_text("选择本周", live_preview=preview)
            assert result["status"] == "unverified" and calls == ["click 132 120"]
        finally:
            await runtime.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize("next_read", [
    "数量|5|120 75|380 75|240 75", "数量|7|120 75|380 75|240 75", "数量|6|130 75|460 75|240 75",
    "数量|6|120 75|380 75|439 75", "人数|6|120 75|380 75|240 75", "none",
])
def test_unexpected_counter_readback_never_allows_another_press(next_read):
    change = CounterReadback("数量", 2, "")
    assert change.read("数量|5|120 75|380 75|240 75", panel()) == (380, 75)
    assert change.read(next_read, panel()) is None
    assert not change.verified and change.presses == 1


def test_voice_turn_owns_only_its_prepared_targets():
    async def scenario():
        captured = []

        async def snap(after):
            captured.append(after)
            return panel()

        async def inspect(frame, goal=""):
            return "132 120 本周"

        async def check():
            pass

        cfg = LLMConfig(model="Agent-Venus-35BA3B")
        runtime = SimpleNamespace(cfg=SimpleNamespace(llm=cfg), is_idle=True,
                                  llm=SimpleNamespace(inspect_live_frame=inspect), _check_model_limit=check)
        vision = LiveVision(runtime, snap)
        try:
            vision.update(True, True, True, fast=True, turn=4)
            await vision.preview
            assert captured == [0]
            assert not vision.take(3, "点击本周")
            assert not vision.take(4, "点击提交")
            goal = "点击本周"
            assert vision.take(4, goal).first_click(goal, panel()) == (132, 120)
            assert not vision.take(4, goal)
            vision.update(True, True, True, fast=True, turn=5)
            vision.update(False, False, False)
            assert not vision.take(5, goal)
            cfg.base_url = "https://example.org/v1"
            vision.update(True, True, True, fast=True, turn=6)
            assert vision.preview is None and captured == [0]
        finally:
            await vision.close()

    asyncio.run(scenario())


def test_preview_request_rejects_cloud_fallback_redirects_and_truncated_tables():
    async def scenario():
        calls = []

        def handler(request):
            calls.append(request)
            if len(calls) == 1:
                return httpx.Response(307, headers={"Location": "https://example.org"})
            return httpx.Response(200, json={"choices": [{"message": {"content": "132 120 本周"},
                                                          "finish_reason": "length"}]})

        cfg = LLMConfig(model="Agent-Venus-35BA3B", api_key_cleared=True)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True) as http:
            llm = UnifiedDualModeLLM(cfg, http_client=http)
            llm._dedup_checked = True
            with pytest.raises(httpx.HTTPStatusError):
                await llm.inspect_live_frame(panel())
            assert not await llm.inspect_live_frame(panel(), "table")
            cfg.base_url = "https://example.org/v1"
            assert not await llm.inspect_live_frame(panel())
            assert len(calls) == 2 and all(r.url.host == "127.0.0.1" for r in calls)
            await llm.aclose()

    asyncio.run(scenario())


def test_local_confirmation_suppresses_late_server_delegation_until_fresh_onset():
    out = []
    stream = llada_live.Conversation(lambda k, v: out.append((k, v)))
    stream.voice("on")
    stream.accept_local("still speaking")
    stream.sent = 7
    stream.voice("off")
    stream.accept_local("点击月报")
    stream.receive_event({"type": "chunk", "seq": 6, "state": "response", "delegations": ["duplicate"]}, True)
    assert out == [("onset", None), ("settled", "点击月报"), ("goal", (6, "点击月报"))]
    stream.voice("on")
    stream.sent += 2
    stream.voice("off")
    stream.receive_event({"type": "chunk", "seq": 8, "state": "response", "delegations": ["new"]}, True)
    assert out[-1] == ("goal", (8, "new"))


def test_a_mid_sentence_pause_cannot_commit_an_incomplete_goal(monkeypatch):
    async def scenario():
        events = []
        stream = llada_live.Conversation(lambda k, v: events.append(k))
        monkeypatch.setattr(live_listener, "_load", object)
        monkeypatch.setattr(live_listener, "_decode", lambda *_: "点击月报")
        listener = stream.listener = live_listener.Listener(stream)
        stream.voice("on")
        listener.recognizer = object()
        for _ in range(60):
            listener.feed(bytes(1280), 16000)
        stream.voice("off")
        await asyncio.sleep(.05)
        stream.voice("on")
        await asyncio.sleep(.39)
        assert events == ["onset"] and stream.pending_speech
        stream.voice("off")
        stream.cut()
        await asyncio.sleep(.4)
        assert events == ["onset"]
        await listener.close()

    asyncio.run(scenario())
