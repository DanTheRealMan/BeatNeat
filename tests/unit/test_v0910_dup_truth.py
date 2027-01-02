"""0.9.10: the right copy stays whatever a third copy, the order of the list or a missing
measurement says, and the panel says why truthfully. Every copy here is made up."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from itertools import permutations
from threading import Lock
from types import SimpleNamespace
from typing import Any, cast, get_args

import pytest
from tests.duplicate_group_fixtures import SETTINGS, Copy, _member, audited, whole_album

from beatneat.application import duplicate_copies as copies_of
from beatneat.automation import duplicate_reaudit
from beatneat.domain import audio_quality as aq
from beatneat.domain import duplicate_albums as albums
from beatneat.domain import duplicate_copies as rules
from beatneat.ui.duplicate_refusals import display_reasons
from beatneat.ui.duplicate_why import WhyCopy, WhyView
from beatneat.ui.duplicates_presenter import group_view

BASIC = replace(SETTINGS, quality=replace(SETTINGS.quality, model="basic"))
RATE_FIRST = replace(
    SETTINGS,
    quality=replace(
        SETTINGS.quality,
        factors=(
            "bitrate",
            *(name for name in SETTINGS.quality.factors if name != "bitrate"),
        ),
    ),
)
ONE_COPY = replace(SETTINGS, keep_per_format_class=False)
DAMAGE: tuple[dict[str, Any], ...] = (
    {"decode_errors": 40},
    {"md5_ok": False},
    {"decoded_seconds": 170.0},
)


class Checked(copies_of.DuplicateCopiesAuditor):
    """The real ranking and its holds; ``checks`` is what the damage check finds in a file."""

    def __init__(
        self, settings: copies_of.AuditSettings, checks: Mapping[str, str] | None = None
    ) -> None:
        self.settings = settings
        self.checks = checks or {}
        self.incomplete_code = None
        self.measurements = None
        self.reader = cast(Any, SimpleNamespace())
        self.asked: list[str] = []
        self._measured, self._checks, self._lock = {}, {}, Lock()
        self.integrity_checks = self.integrity_reused = 0

    def copy_facts(self, member: copies_of.Member) -> None:
        """Every fact is stated in the test."""

    def _read_note(self, kept: copies_of.Member) -> None:
        """These synthetic copies have no workshop tags or files on disk."""

    def _integrity_check(self, path: str) -> copies_of.IntegrityCheck | None:
        name = path.rpartition("\\")[2]
        self.asked.append(name)
        code = self.checks.get(name, "pass")
        found = [] if code == "pass" else [{"code": code, "severity": "fail"}]
        state = "pass" if code == "pass" else "fail"
        return copies_of.IntegrityCheck(state, json.dumps(found), "2026-01-01T12:00:00Z")


def ranked(
    group: Sequence[Copy],
    settings: copies_of.AuditSettings = SETTINGS,
    *,
    checks: Mapping[str, str] | None = None,
    auditor: Checked | None = None,
) -> copies_of.GroupItem:
    members = [_member(copy, settings, number) for number, copy in enumerate(group, start=1)]
    item = copies_of.GroupItem(
        "copies",
        members,
        proof_kind="same_fingerprint",
        proofs=[
            {"kind": "same_fingerprint", "paths": [members[0].row.path, other.row.path]}
            for other in members[1:]
        ],
        album_rule="per_track" if settings.keep_whole_albums else None,
    )
    (auditor or Checked(settings, checks))._rank(item)
    return item


def kept(item: copies_of.GroupItem) -> set[str]:
    return {member.row.name for member in item.kept_members}


def panel(
    item: Mapping[str, Any], preview: Mapping[str, Any] | None = None, **more: Any
) -> WhyView:
    return group_view(
        item,
        preview_group=preview,
        format_duration=str,
        refusal_messages=display_reasons,
        **more,
    ).why


def removed(view: WhyView, name: str) -> WhyCopy:
    return next(copy for copy in view.removed if copy.path.endswith(name))


A, B, C = (Copy(f"{name}.flac", kbps=900) for name in "abc")
SONG = Copy("x.mp3", kbps=192)


# -- the choice -----------------------------------------------------------------------------------


@pytest.mark.parametrize("damage", DAMAGE)
def test_a_copy_nobody_measured_never_hides_the_damage_of_another_one(
    damage: dict[str, Any],
) -> None:
    broken, unknown = replace(A, measured=damage), replace(C, measured=None)
    assert kept(ranked([broken, B])) == {"b.flac"}
    for group in permutations([broken, B, unknown]):
        item = ranked(group)
        assert kept(item) == {"b.flac"}
        assert item.not_removable == []
        gone = next(member for member in item.removed if member.row.name == "a.flac")
        assert aq.factor_of(cast(Any, gone.ranked).deciding_stage) in {"integrity", "completeness"}


def test_a_copy_nobody_measured_is_no_reason_to_remove_a_whole_one() -> None:
    first = replace(A, measured=None)  # It would stay by its name alone.
    item = ranked([first, B])
    assert kept(item) == {"a.flac"} and item.not_removable == ["kept_copy_unmeasured"]
    # Two copies that nobody measured, or two that somebody did, are decided as before.
    assert ranked([first, replace(B, measured=None)]).not_removable == []
    assert ranked([A, B]).not_removable == []
    # A pass on the header does not settle playback against known damage.
    assert ranked([first, replace(B, measured=DAMAGE[0])]).not_removable == ["kept_copy_unmeasured"]


def test_a_whole_copy_never_goes_for_a_damaged_one_by_itself() -> None:
    loud, whole = Copy("a.mp3", kbps=320, integrity="fail"), Copy("b.mp3", kbps=128)
    assert kept(ranked([loud, whole])) == {"b.mp3"}
    for settings in (RATE_FIRST, BASIC):
        item = ranked([loud, whole], settings)
        # Playback damage comes before the configurable factors in both models.
        assert kept(item) == {"b.mp3"} and item.not_removable == []
        assert ranked([replace(loud, integrity="pass"), whole], settings).not_removable == []
        assert ranked([loud, replace(whole, integrity="fail")], settings).not_removable == []


@pytest.mark.parametrize("code", ["unavailable", "truncated_final_frame"])
def test_every_copy_that_would_stay_is_checked_whatever_the_order(code: str) -> None:
    group = [SONG, replace(A, integrity="not_checked"), B]
    for order in permutations(group):
        item = ranked(order, checks={"a.flac": code})
        assert kept(item) == {"b.flac", "x.mp3"}
        assert all(member.integrity == "pass" for member in item.kept_members)


def test_the_check_of_the_copies_that_stay_ends() -> None:
    letters = "abcdefgh"
    group = [Copy(f"{name}.flac", kbps=900, integrity="not_checked") for name in letters]
    auditor = Checked(SETTINGS, {f"{name}.flac": "unavailable" for name in letters})
    item = ranked(group, auditor=auditor)
    assert sorted(auditor.asked) == [f"{name}.flac" for name in letters]
    assert kept(item) == {"a.flac"}


@pytest.mark.parametrize("settings", [SETTINGS, BASIC], ids=["detailed", "basic"])
def test_two_names_that_python_folds_into_one_never_tie(settings: copies_of.AuditSettings) -> None:
    group = [Copy("ßss.mp3"), Copy("ssß.mp3")]
    assert kept(ranked(group, settings)) == kept(ranked(group[::-1], settings))


def _album(folder: str, measured: dict[str, Any] | None) -> albums.AlbumFacts:
    songs = [
        Copy(f"{folder}/{number:02d} - Song {number}.mp3", track=number, measured=measured)
        for number in range(1, 5)
    ]
    return albums.AlbumFacts(
        unit=whole_album(songs[0], tracks=4),
        copies=tuple(_member(song, SETTINGS, number).facts() for number, song in enumerate(songs)),
    )


def test_an_album_nobody_measured_never_hides_the_damage_of_another_one() -> None:
    whole = _album("Second", {})
    group = [_album("A", {"decode_errors": 40}), whole, _album("Third one", None)]
    orders = {
        albums.rank_albums(order, priority=("*",), quality=SETTINGS.quality).order
        for order in permutations(group)
    }
    (order,) = orders
    assert order[0] == whole.unit.unit_id


# -- one choice everywhere ------------------------------------------------------------------------


def test_every_reason_to_hold_a_group_has_its_words_everywhere() -> None:
    codes = set(get_args(rules.UnprovenCode))
    assert codes <= set(copies_of.REASON_MESSAGES)
    assert codes <= set(display_reasons)
    assert codes <= set(duplicate_reaudit._UNPROVEN_SWAPS)


def test_the_check_of_past_removals_never_swaps_a_whole_copy_for_a_damaged_one() -> None:
    loud, whole = (
        _member(copy, RATE_FIRST, number)
        for number, copy in enumerate(
            [Copy("a.mp3", kbps=320, integrity="fail"), Copy("b.mp3", kbps=128)], start=1
        )
    )
    assert duplicate_reaudit._rank([loud.facts(), whole.facts()], RATE_FIRST)[0].facts.path == (
        whole.row.path
    )
    code = rules.unproven_replacement(
        loud.facts(),
        whole.facts(),
        order=RATE_FIRST.quality_order,
        priority=RATE_FIRST.location_priority,
        prefer_fitting_folders=RATE_FIRST.prefer_fitting_folders,
        quality=RATE_FIRST.quality,
    )
    assert code == "kept_copy_flawed"


# -- the panel ------------------------------------------------------------------------------------


def test_masse_and_masse_with_a_sharp_s_are_two_files() -> None:
    best, cleared, goes = (
        Copy("a.mp3", kbps=320),
        Copy("Maße.mp3", kbps=192),
        Copy("Masse.mp3", kbps=128),
    )
    item = audited([best, cleared, goes])
    plan = audited([best, goes])
    view = panel(item, {**plan, "removable": True}, unchecked=frozenset({cleared.path}))
    # A copy whose tick is off keeps its place in the list and says that it stays.
    assert [(copy.path, copy.icon) for copy in view.removed] == [
        (cleared.path, "yours"),
        (goes.path, "remove"),
    ]
    assert [copy.path for copy in view.kept] == [best.path]
    # Each copy has its own reason.
    low, lower = panel(item).removed
    assert low.evidence is not None and lower.evidence is not None
    assert (low.evidence.this, lower.evidence.this) == ("192 kbps", "128 kbps")


def _rates(*rates: float) -> list[Copy]:
    return [
        Copy(f"{name}.mp3", kbps=rate, measured={"cutoff_hz": 19_000.0}, size=5_000_000)
        for name, rate in zip("abc", rates, strict=False)
    ]


def test_after_a_cleared_box_the_steps_are_those_of_the_new_choice() -> None:
    a, b, c = _rates(162, 177, 195)
    item, plan = audited([a, b, c]), audited([a, b])
    # Together, 195 kbps rules 162 out and the name decides between the others.
    assert item["kept_path"] == b.path and plan["kept_path"] == a.path
    cleared = frozenset({c.path})
    view = panel(item, {**plan, "removable": True}, unchecked=cleared)
    (steps,) = view.rounds
    assert set(steps.paths) == {a.path, b.path} and steps.paths[steps.kept] == a.path
    # Until the new plan is there, and with one that says no steps, none are shown.
    assert panel(item, unchecked=cleared).rounds == ()
    silent = {name: value for name, value in plan.items() if name != "ranking"}
    assert panel(item, {**silent, "removable": True}, unchecked=cleared).rounds == ()


def test_a_copy_that_a_third_one_ruled_out_says_so() -> None:
    a, b, c = _rates(162, 177, 195)
    view = panel(audited([a, b, c]))
    gone = removed(view, "a.mp3")
    assert gone.reason == "Its bit rate is too far below the highest one here, 195 kbps."
    assert gone.evidence is None  # 162 against 177 kbps isn't what decided.
    # Loudness: the kept copy was never measured, a third one is louder.
    quiet = replace(A, measured={"loudness_lufs": -30.0})
    group = [replace(A, place="0.flac", measured=None), quiet, B, C]
    gone = removed(panel(audited(group)), "a.flac")
    assert gone.reason == "Another copy here is better at this step: Loudness."


def test_the_bars_show_the_bit_rates_that_counted() -> None:
    steady = SONG
    varying = Copy("b.mp3", kbps=192, header={"bitrate_mode": "vbr"})
    view = panel(audited([steady, varying]))
    (gone,) = view.removed
    assert gone.path == steady.path and gone.evidence is not None
    assert (gone.evidence.this, gone.evidence.other) == ("192 kbps", "192 kbps, counts as 240")
    assert gone.evidence.this_share == pytest.approx(0.8)
    assert gone.reason == "The MP3 you keep makes better use of its size."
    # What was measured of one copy counts though the other one was never measured.
    fake = Copy("a.mp3", kbps=320, measured={"cutoff_hz": 15_000.0, "cutoff_sharpness_db": 48.0})
    item = audited([fake, replace(steady, measured=None)])
    (gone,) = panel(item).removed
    assert gone.path == fake.path and gone.evidence is not None
    assert (gone.evidence.this, gone.evidence.other) == ("320 kbps, counts as 112", "192 kbps")
    reason = next(member["quality_reason"] for member in item["members"] if not member["kept"])
    assert "112" in reason and "counts 320" not in reason


@pytest.mark.parametrize(
    ("found", "reason", "values"),
    [
        (
            {"decode_errors": 40},
            "This copy (40 errors while playing) ranks below the copy you keep "
            "(1 error while playing).",
            ("40 errors", "1 error"),
        ),
        (
            {"md5_ok": False},
            "This copy (Built-in check failed) ranks below the copy you keep "
            "(1 error while playing).",
            None,
        ),
        (
            {"decode_errors": 1, "decode_warnings": 300},
            "More irregular spots than the FLAC you keep.",
            ("300 irregular spots", "None"),
        ),
    ],
)
def test_each_fault_has_its_own_words(
    found: dict[str, Any], reason: str, values: tuple[str, str] | None
) -> None:
    group = [replace(A, measured=found), replace(B, measured={"decode_errors": 1})]
    (gone,) = panel(audited(group)).removed
    assert gone.path == A.path and gone.reason == reason
    shown = None if gone.evidence is None else (gone.evidence.this, gone.evidence.other)
    assert shown == values


def test_the_damage_step_names_a_wrong_built_in_check() -> None:
    view = panel(audited([replace(A, measured={"md5_ok": False}), B]))
    damage = next(step for step in view.rounds[0].steps if step.label == "Damage")
    assert "Built-in check failed" in damage.values


def test_a_step_after_the_deciding_one_was_not_compared() -> None:
    view = panel(audited([replace(A, measured={"decode_errors": 40}), B]))
    labels = [step.label for step in view.rounds[0].steps]
    after = view.rounds[0].steps[labels.index("Damage") + 1 :]
    assert {step.result for step in after} == {"Not needed"}


def test_the_panel_does_not_attribute_mandatory_damage_checks_to_settings() -> None:
    loud, whole = Copy("a.mp3", kbps=320, integrity="fail"), Copy("b.mp3", kbps=128)
    for settings in (SETTINGS, RATE_FIRST, BASIC):
        for rate in (96, 320):
            (gone,) = panel(audited([replace(loud, kbps=rate), whole], settings=settings)).removed
            assert gone.path == loud.path
            assert "settings" not in gone.reason
            assert "no errors while playing" in gone.reason


def test_the_flac_that_goes_for_a_persons_mp3_says_whose_choice_it_was() -> None:
    item = audited([A, SONG], settings=ONE_COPY, choose=SONG.place)
    (gone,) = panel(item, item).removed
    assert gone.path == A.path
    assert gone.reason.startswith("BeatNeat would keep this one.")
    # An older plan names no steps: the person's choice is said all the same.
    silent = {name: value for name, value in item.items() if name != "ranking"}
    for member in silent["members"]:
        member["successor_path"] = SONG.path if not member["kept"] else None
    (gone,) = panel(silent, silent).removed
    assert gone.reason
