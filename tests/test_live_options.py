"""Voice plan binding, stale-turn rejection and readback without real devices or model calls."""

import asyncio
import time
from types import SimpleNamespace

import pytest
from test_live_speech_preview import panel

from skydive_agent.agent.live_intent import VisibleChoice, option_plan, read_choices
from skydive_agent.agent.live_vision import LivePreview, LiveVision, _signature
from skydive_agent.config import LLMConfig
from windows.quick import live_listener, live_options, llada_live

LINES = ["清晰度|高清|1", "清晰度|标清|0", "播放速度|正常|0", "播放速度|慢速|1"]
NAMES = ["高清", "标清", "正常", "慢速"]
OPTIONS = read_choices(LINES, NAMES)
GOAL = "把清晰度改为标清，速度设置成正常"


@pytest.mark.parametrize("goal", [
    GOAL, "请帮我操作电脑，把清晰度设成标清速度调到正常。",
    "将清晰度选择标清，并把速度切换到正常", "请把画质的清晰度改成标清，最后将播放速度改为正常",
])
def test_ground_all_values_and_recover_missing_asr_boundaries(goal):
    resolved, selections = option_plan(goal, OPTIONS, ("画质调整",))
    assert resolved and selections == (OPTIONS[1], OPTIONS[2])


@pytest.mark.parametrize("goal", [
    "把清晰度改为标清，然后帮我付款", "把清晰度改为标清，其他保持一样", "请把清晰度改为标清，速度设为最快",
    "请把清晰度改为标清，清晰度改成高清", "把另一个应用的清晰度改为标清", "把相机的清晰度改为标清",
    "把清晰度改为标清，然后取消", "不要把清晰度设为标清", "请问能把清晰度设置成标清吗",
    "把清晰度改为标清，如果合适", "请把清晰度改成标清并", "清晰度选择慢速", "清晰度设置成标清你觉得呢",
])
def test_no_prefix_commit_on_ambiguous_requests(goal):
    assert option_plan(goal, OPTIONS) == ("", ())


def test_no_duplicate_or_risky_group():
    assert not option_plan(GOAL, OPTIONS + (OPTIONS[1],))[1]
    assert not option_plan("把速度设置成正常", (VisibleChoice("支付速度", "正常", False),))[1]
    assert not option_plan("把隐私设置为公开", (VisibleChoice("隐私", "公开", False),))[1]


def test_one_homophone_can_only_preserve_an_existing_state(monkeypatch):
    sound = {"大图": "da4tu2", "大途": "da4tu2", "大涂": "da4tu2", "大土": "da4tu3"}
    monkeypatch.setattr(live_options, "_tones", sound.get)
    first = VisibleChoice("布局", "大图", True)
    view = live_options.Snapshot((42, 1), (first, *OPTIONS))
    goal = "请把布局改成大途清晰度改成标清"
    assert live_options.native_plan(goal, view)[1] == (first, OPTIONS[1])
    assert not live_options.native_plan(goal.replace("大途", "大土"), view)[1]
    assert not live_options.native_plan(goal + "然后支付", view)[1]
    tie = live_options.Snapshot((42, 1), (*view.options, VisibleChoice("布局", "大涂", False)))
    assert not live_options.native_plan(goal, tie)[1]
    different = live_options.Snapshot((42, 1), (VisibleChoice("布局", "大图", False), *OPTIONS))
    assert not live_options.native_plan(goal, different)[1]


def test_missing_names_duplicate_selections_or_partial_groups():
    assert not read_choices(LINES[:-1], NAMES)
    assert not read_choices(LINES, NAMES + ["标清"])
    assert not read_choices(LINES, NAMES[:-1])
    assert not read_choices([LINES[0], "清晰度|标清|1"], NAMES)
    assert not read_choices([*LINES, "click 123 456"], NAMES)


def test_visual_choices_also_require_fresh_frame_and_full_goal():
    f = panel()
    labels = tuple((60 + i * 150, 120, name) for i, name in enumerate(NAMES))
    p = LivePreview(4, time.monotonic(), _signature(f), labels, choices=OPTIONS)
    assert p.first_click(GOAL, f) == (210, 120)
    assert p.first_click("把清晰度改成高清，速度调成正常", f) == (360, 120)
    assert not p.first_click("把清晰度改成标清，速度设置为未知", f)
    assert not p.first_click(GOAL, panel(popup=True))
    assert not p.first_click(GOAL, panel(display=3))
    assert not p.first_click("把清晰度设置成高清", f)


def test_index_before_or_after_partial_is_reused_only_by_this_turn():
    async def run():
        calls, posted = [], []

        async def inspect(frame, goal=""):
            calls.append(goal)
            if goal == "options":
                return "\n".join(LINES)
            return "\n".join(f"{i*100+50} 120 {name}" for i, name in enumerate(NAMES))

        async def capture(_):
            return panel()

        async def publish(turn, lines):
            posted.append((turn, lines))

        async def check():
            pass

        cfg = LLMConfig(model="Agent-Venus-35BA3B")
        rt = SimpleNamespace(cfg=SimpleNamespace(llm=cfg), llm=SimpleNamespace(inspect_live_frame=inspect),
                             is_idle=True, _check_model_limit=check)
        v = LiveVision(rt, capture, publish)
        try:
            v.update(True, True, True, fast=True, turn=3)
            v.partial(3, "options")
            await v.preview
            v.partial(3, "options")
            await v.lookup
            assert calls == ["", "options"] and posted == [(3, LINES)]
            assert not v.take(2, GOAL)
            assert v.take(3, GOAL).first_click(GOAL, panel()) == (150, 120)
            assert not v.take(3, GOAL)
        finally:
            await v.close()

    asyncio.run(run())


def test_draft_requires_final_confirmation_and_rejects_late_delegation(monkeypatch):
    async def run():
        events = []
        session = llada_live.Conversation(lambda k, v: events.append((k, v)))
        session.option_context = lambda: ()
        monkeypatch.setattr(live_listener, "_load", object)
        snapshot = live_options.Snapshot((1, 312), OPTIONS)
        monkeypatch.setattr(live_options, "snapshot", lambda: snapshot)
        session.listener = worker = live_listener.Listener(session)
        try:
            session.voice("on")
            session.sent = 8
            await asyncio.sleep(.05)
            assert worker.scene is snapshot
            assert not worker._choices(GOAL, False)
            assert worker.draft and events == [("onset", None)]
            session.voice("off")
            assert not worker._choices(GOAL + "，不要点", True)
            assert events == [("onset", None)]
            assert worker._choices("把清晰度改为标清", True)
            session.receive_event({"type": "chunk", "seq": 7, "state": "response", "delegations": ["late"]}, True)
            assert [k for k, _ in events] == ["onset", "options", "settled", "goal"]
            assert events[1][1][1] == (snapshot, (OPTIONS[1],))
            assert not worker.draft and not worker.scene
        finally:
            await worker.close()

    asyncio.run(run())


@pytest.mark.parametrize("resumed", [False, True])
def test_endpoint_predecode_never_dispatches_early_or_reuses_a_continued_phrase(monkeypatch, resumed):
    async def run():
        events, lengths = [], []
        session = llada_live.Conversation(lambda key, data: events.append((key, data)))

        def decode(recognizer, blocks, rate):
            lengths.append(len(blocks))
            return "点击详情" if len(blocks) == 44 else "点击详情，算了不要点"

        monkeypatch.setattr(live_listener, "_decode", decode)
        monkeypatch.setattr(live_listener, "_load", object)
        session.listener = worker = live_listener.Listener(session)
        worker.recognizer = object()
        try:
            session.voice("on")
            for _ in range(40):
                worker.feed(b"", 16000)
            for n in range(1, 15):
                worker.feed(b"", 16000, quiet=n)
            await worker.decoder
            assert lengths == [44] and events == [("onset", None)]
            if resumed:
                worker.feed(b"", 16000)
                for n in range(1, 15):
                    worker.feed(b"", 16000, quiet=n)
            session.voice("off")
            await asyncio.sleep(.1)
            assert events == [("onset", None)]
            await asyncio.gather(*worker.jobs)
            assert lengths == ([44, 59] if resumed else [44])
            assert events[-1][0] == ("halt" if resumed else "goal")
        finally:
            await worker.close()

    asyncio.run(run())
