"""Declarative tag batch actions and their exact, non-executable preview."""

from __future__ import annotations

import pytest
from pydantic import TypeAdapter, ValidationError

from beatneat.domain.tag_editor import TagAction, TagChange, plan_tag_changes

_ACTION = TypeAdapter(TagAction)


def plan(current: dict[str, tuple[str, ...]], *actions: dict[str, object]) -> tuple[TagChange, ...]:
    return plan_tag_changes(current, tuple(_ACTION.validate_python(action) for action in actions))


def test_preview_keeps_exact_original_and_final_values_in_action_order() -> None:
    current = {"artist": ("June & The Waves",), "title": ("ALBUM MIX",)}
    changes = plan(
        current,
        {"action": "replace", "field": "title", "find": "MIX", "replacement": "Live"},
        {"action": "case", "field": "title", "mode": "title"},
        {"action": "template", "field": "album", "template": "{artist} - {title}"},
    )
    assert [(item.field, item.before, item.after) for item in changes] == [
        ("title", ("ALBUM MIX",), ("Album Live",)),
        ("album", (), ("June & The Waves - Album Live",)),
    ]
    assert current == {"artist": ("June & The Waves",), "title": ("ALBUM MIX",)}


def test_split_and_join_keep_order_and_exact_value_boundaries() -> None:
    current = {"genre": ("Rock / Roots", "Acoustic")}
    split = {"action": "split", "field": "genre", "separator": "/"}
    joined = {"action": "join", "field": "genre", "separator": " / "}
    assert plan(current, split)[0].after == ("Rock", "Roots", "Acoustic")
    assert plan(current, split, joined)[0].after == ("Rock / Roots / Acoustic",)


def test_explicit_clear_and_unchanged_are_distinct() -> None:
    current = {"title": ("Stay",), "date": ("2012",)}
    assert plan(current, {"action": "set", "field": "title", "value": "Stay"}) == ()
    assert plan(current, {"action": "set", "field": "date", "value": None})[0].after == ()


@pytest.mark.parametrize(
    "template",
    ["{}", "{path}", "{title[0]}", "{title.__class__}", "{title!r}", "{title:>20}", "{title"],
)
def test_closed_template_refuses_unknown_and_general_format_syntax(template: str) -> None:
    with pytest.raises(ValueError, match="template"):
        plan(
            {"title": ("Example",)},
            {"action": "template", "field": "album", "template": template},
        )


def test_template_literals_remain_text_and_missing_values_are_refused() -> None:
    assert plan(
        {"title": ("{artist}",)},
        {"action": "template", "field": "album", "template": "{{mix}} {title}"},
    )[0].after == ("{mix} {artist}",)
    with pytest.raises(ValueError, match=r"Artist.*empty"):
        plan({}, {"action": "template", "field": "title", "template": "{artist}"})


@pytest.mark.parametrize(
    "action",
    [
        {"action": "code", "field": "title", "value": "print(1)"},
        {"action": "set", "field": "path", "value": "x"},
        {"action": "set", "field": "title", "value": 32},
        {"action": "set", "field": "title", "value": "x", "unreviewed": "y"},
        {"action": "replace", "field": "title", "find": "", "replacement": "x"},
        {"action": "split", "field": "title", "separator": ","},
        {"action": "join", "field": "genre", "separator": ""},
    ],
)
def test_action_input_rejects_extra_and_incompatible_arguments(action: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        _ACTION.validate_python(action)


def test_replacement_that_would_drop_value_requires_explicit_clear() -> None:
    with pytest.raises(ValueError, match="empty"):
        plan(
            {"title": ("x",)},
            {"action": "replace", "field": "title", "find": "x", "replacement": ""},
        )


def test_replacement_refuses_oversize_preview_before_expanding() -> None:
    with pytest.raises(ValueError, match="too long"):
        plan(
            {"title": ("a" * 4096,)},
            {"action": "replace", "field": "title", "find": "a", "replacement": "b" * 4096},
        )


def test_template_expansion_refuses_oversize_output() -> None:
    with pytest.raises(ValueError, match="too long"):
        plan(
            {"title": ("a" * 4096,)},
            {"action": "template", "field": "album", "template": "{title}{title}"},
        )
