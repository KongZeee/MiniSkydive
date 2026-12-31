"""Label colors travel independently of the live reply and the background switch."""

import pytest

from skydive_agent.actions.parser import LineActionParser, parse_action_line
from skydive_agent.agent.prompts import build_system_prompt
from skydive_agent.api.skydive_session import _ink_payload, translate_command_to_skydive
from skydive_agent.types import ScreenFrame


def test_streamed_labels_keep_independent_colors_and_lifetimes():
    parser = LineActionParser()
    assert not parser.feed('label 100 80 "说明" color=#00cCfF backgr')
    first, second = parser.feed(
        'ound=Black ttl=0\nannotate 100 140 "备注" background=#FCDD22 color=BLACK ttl=1200\n'
    )
    frame = ScreenFrame(jpeg_bytes=b"", width=800, height=600)
    for command, fg, bg, y, ttl in (
        (first, "#00cCfF", "black", 80, 0),
        (second, "black", "#FCDD22", 140, 1200),
    ):
        payload = _ink_payload(command, frame, "pixel")
        assert payload["shape"] == "label"
        assert payload["color"] == fg
        assert payload["ttl_ms"] == ttl
        params = payload["params"]
        assert params["background"] == bg and params["bg"] is True
        assert (params["x"], params["y"]) == (100, y)
        assert (params["nx"], params["ny"]) == (100 / 800, y / 600)
        wire, target = translate_command_to_skydive(command, frame, coord_space="pixel")
        assert target is None and parse_action_line(wire).args == command.args


def test_label_background_preserves_legacy_switch_and_literal_text():
    legacy = parse_action_line('label 200 400 "background=red" bg=off')
    params = _ink_payload(legacy, None, "normalized")["params"]
    assert params["text"] == "background=red" and params["bg"] is False
    assert "background" not in params
    custom = parse_action_line('label 200 400 "title" background=Yellow bg=off')
    assert custom.args["bg"] is False and custom.args["background"] == "yellow"


@pytest.mark.parametrize(
    "options",
    [
        "background=#123",
        "background=unknown",
        "background=red background=blue",
        "background=on",
    ],
)
def test_invalid_label_background_is_rejected(options):
    assert parse_action_line(f'label 100 200 "title" {options}') is None


def test_json_label_uses_same_color_validation():
    label = parse_action_line(
        '{"verb":"label","x":1,"y":2,"text":"A","background":"YeLLoW"}'
    )
    assert label.args["background"] == "yellow"
    assert (
        parse_action_line('{"verb":"label","x":1,"y":2,"text":"A","background":false}')
        is None
    )


def test_label_background_hint_is_windows_only():
    prompt = build_system_prompt("windows")
    assert "[background=...]" in prompt and "ttl=0" in prompt
    for target in ("macos", "android", "linux"):
        other = build_system_prompt(target)
        assert "background=" not in other and "__LABEL_OPTIONS__" not in other
