"""0.9.10: what "Why this copy is kept" says, built from the facts of the decision."""

from __future__ import annotations

import copy as copies
import inspect
import re
from collections.abc import Callable
from dataclasses import replace
from typing import Any, get_args

import pytest
from tests.duplicate_group_fixtures import (
    CASES,
    DOWNLOAD,
    FLAC,
    HELD,
    SAMPLER,
    SETTINGS,
    STANDARD,
    UNDERTOW,
    audited,
    made_up_group,
)

from beatneat.domain import audio_quality as aq
from beatneat.domain import duplicate_albums as albums
from beatneat.domain import duplicate_copies as rules
from beatneat.messages import Message, load_catalog, using_catalog
from beatneat.ui import duplicate_why as why
from beatneat.ui import messages_duplicates as words
from beatneat.ui.duplicate_why import (
    Evidence,
    WhyCopy,
    WhyRound,
    WhyView,
    decided_words,
    why_view,
)


def _shown(case: str) -> WhyView:
    return why_view(CASES[case](), held=HELD if case == "blocked" else "")


def _step(steps: WhyRound, label: str) -> why.WhyStep:
    return next(step for step in steps.steps if step.label == label)


def _evidence(copy: WhyCopy) -> tuple[str, str, str, str]:
    picture = copy.evidence
    assert picture is not None
    return picture.kind, picture.this, picture.other, picture.other_note


def _said(view: WhyView) -> list[str]:
    said = [view.title, view.lead, view.steps_note, *view.captions]
    for copy in (*view.kept, *view.removed):
        said += [copy.badge, copy.reason, copy.spoken]
    return said


# -- the table ----------------------------------------------------------------------------------


def test_every_step_of_the_decision_has_its_plain_sentence_and_its_picture() -> None:
    """A new step in the rules has to say how the panel explains it."""

    decides = (
        set(aq.STAGE_LABELS)
        | set(aq.FACTOR_LABELS)
        | set(rules._CRITERIA_LABELS)
        | set(rules._STEP_LABELS)
        | set(rules.ORIGIN_STEPS)
    )
    assert decides <= set(why.STAGES)
    # The rows of the table of steps. "remaster" has no fact of its own: the plan's Yes or No.
    assert set(rules._STEP_LABELS) - set(why._ROW_VALUES) == {"remaster"}


def test_every_outcome_of_the_album_rule_has_a_sentence() -> None:
    source = inspect.getsource(why)
    # These three are explained by their ranking step, like a group without whole albums.
    by_step = {"per_track_kept", "per_track_removed", "format_class_kept"}
    assert {code for code in get_args(albums.CopyCode) if f'"{code}"' not in source} == by_step


def test_the_sentences_are_short_and_use_no_technical_word() -> None:
    texts = {
        message.text
        for name, message in vars(words).items()
        if isinstance(message, Message) and name.startswith("DUP_WHY_")
    }
    assert len(texts) > 100
    banned = r"tie-?break|format class|effective|verdict|criteri|codec|integrity|heuristic"
    assert [text for text in texts if re.search(banned, text, re.IGNORECASE)] == []
    assert [text for text in texts if len(text.split()) > 21] == []


# -- the cases of the design ----------------------------------------------------------------------


def test_the_best_lossless_and_the_best_lossy_copy_stay() -> None:
    view = _shown("owner")
    assert view.title == "Why these 2 copies are kept"
    assert view.lead == "Your settings keep the best lossless and the best lossy copy of a song."
    assert [(copy.badge, copy.title, copy.reason) for copy in view.kept] == [
        # The ranking can't prove that a lossless file sounds better: the person listens.
        ("Check by ear", "FLAC, CD quality", "The only lossless one."),
        ("Check by ear", "MP3, 128 kbps", ""),
    ]
    named, low = view.removed
    assert named.reason == "Same quality as the MP3 you keep. The file name decides."
    assert _evidence(named) == (
        "values",
        "Neon Atlas - Afterglow.mp3",
        "01 - Afterglow.mp3",
        "Matches your naming",
    )
    assert low.reason == "Lower bit rate than the MP3 you keep."
    assert _evidence(low) == ("bars", "64 kbps", "128 kbps", "")
    assert low.evidence is not None and low.evidence.this_share == pytest.approx(0.5)
    assert low.place == "Music / Downloads / afterglow.mp3"
    assert low.spoken == (
        "Remove: MP3, 64 kbps. Music / Downloads / afterglow.mp3. Lower bit rate than the MP3 "
        "you keep. This copy: 64 kbps. You keep: 128 kbps."
    )


def test_the_steps_show_where_each_copy_left() -> None:
    view = _shown("owner")
    (steps,) = view.rounds
    assert steps.heading == "How the 3 MP3 files were compared, from the top"
    assert view.captions == ("The FLAC wasn't compared with them: it's the only lossless copy.",)
    rate = _step(steps, "Bit rate")
    assert (rate.result, rate.values, rate.out) == (
        "1 copy out",
        ("128 kbps", "128 kbps", "64 kbps"),
        {2},
    )
    # The copy that is out has no value in the later steps.
    name = _step(steps, "File name")
    assert (name.result, name.values, name.out) == (
        "Decides",
        ("Standard", "Not standard", ""),
        {1},
    )
    assert _step(steps, "Shorter path").result == "Not needed"
    assert _step(steps, "Damage").result == "Same"


def test_a_folder_that_fits_the_tags_decides() -> None:
    view = _shown("folder")
    assert (view.title, view.lead) == ("Why this copy is kept", "")
    assert view.kept[0].reason == "It's in the folder of its own album."
    assert view.removed[0].reason == "Same quality. The folder decides."
    assert _evidence(view.removed[0]) == (
        "values",
        "Neon Atlas / Lanterns",
        "Neon Atlas / Paper Moons",
        "Fits the tags",
    )


def test_a_persons_choice_says_what_beatneat_would_keep_and_why() -> None:
    view = _shown("chosen")
    assert [(copy.badge, copy.reason, copy.icon) for copy in view.kept] == [
        ("Your choice", "You chose this copy.", "yours")
    ]
    (best,) = view.removed
    assert best.reason == "BeatNeat would keep this one. It has the higher bit rate."
    assert _evidence(best) == ("bars", "320 kbps", "192 kbps", "")
    assert view.rounds[0].marks == ("You keep", "BeatNeat's pick")
    assert (
        view.steps_note == "You chose another copy. The steps show which one BeatNeat would keep."
    )


def test_a_choice_in_an_older_plan_credits_the_person_not_a_step() -> None:
    item = CASES["chosen"]()
    for step in item["ranking"]["rounds"][0]["steps"]:
        del step["out"]
    for member in item["members"]:
        member["successor_path"] = None
    view = why_view(item)
    assert view.kept[0].reason == "You chose this copy."
    assert view.removed[0].reason in {
        "You chose another copy.",
        "BeatNeat would keep this one.",
        "BeatNeat would keep this one. It has the higher bit rate.",
    }


def test_whole_albums_stay_together() -> None:
    view = _shown("album")
    assert view.lead == "Your settings keep whole albums together."
    assert [(copy.badge, copy.reason, copy.icon) for copy in view.kept] == [
        ("Whole album", "Part of a complete album. All 11 songs stay together.", "album")
    ]
    assert view.steps_note.startswith("Whole albums came first.")
    second = _shown("albums")
    assert (
        second.removed[0].reason == "Its whole album goes. The other copy of the album is better."
    )
    both = _shown("single")
    assert both.kept[0].reason == "Better than the MP3 on the album, so both stay."
    assert both.removed == ()


def test_a_flac_made_from_an_mp3_counts_as_one() -> None:
    (made,) = _shown("made_from").removed
    assert made.title == "FLAC"  # Never "CD quality".
    assert made.reason == (
        "Made from an MP3 file, so it counts as one. Lower bit rate than the MP3 you keep."
    )
    assert _evidence(made) == ("bars", "128 kbps", "320 kbps", "")


def test_beside_a_real_lossless_copy_the_origin_is_a_step_of_its_own() -> None:
    made = replace(
        SAMPLER,
        place="Downloads/afterglow.flac",
        origin=aq.LossyOrigin(codec="mp3", bitrate_kbps=320),
    )
    second = replace(FLAC, place="Downloads/01 - Afterglow (2).flac")
    one = replace(SETTINGS, keep_per_format_class=False)
    view = why_view(audited([FLAC, made, STANDARD, second], settings=one))
    gone = {copy.title: copy.reason for copy in view.removed}
    assert gone["FLAC"] == (
        "Made from an MP3 file, so it counts as one. The FLAC you keep is truly lossless."
    )
    (steps,) = view.rounds
    at = {path: number for number, path in enumerate(steps.paths)}
    labels = [step.label for step in steps.steps]
    assert labels.index("Truly lossless") == labels.index("Lossless") + 1
    assert _step(steps, "Lossless").out == {at[STANDARD.path]}
    truly = _step(steps, "Truly lossless")
    assert (truly.out, truly.result) == ({at[made.path]}, "1 copy out")
    assert truly.values[at[made.path]] == "Made from an MP3 file"
    assert truly.values[at[FLAC.path]] == truly.values[at[second.path]] == "Yes"
    # The high tones come later, for the copies that are still there.
    assert _step(steps, "High tones up to").values[at[made.path]] == ""


def test_a_small_fault_in_the_best_copy_gets_repaired() -> None:
    view = _shown("repair")
    assert view.kept[0].reason == (
        "It has the higher bit rate. BeatNeat repairs a small fault in this file when it removes "
        "the others. The sound stays the same."
    )
    assert _step(view.rounds[0], "Damage").values == ("Small fault, counts as repaired", "None")


def test_a_bit_rate_that_promises_too_much() -> None:
    view = _shown("transcode")
    assert view.removed[0].reason == "Says 320 kbps, but sounds like about 128."
    # The bars show what counted, not what the file promises.
    assert view.removed[0].evidence == Evidence(
        "bars", "320 kbps, counts as 128", "256 kbps", 0.5, 1.0
    )
    assert view.kept[0].reason == "It sounds better."


def test_nothing_is_claimed_about_audio_that_nobody_analysed() -> None:
    view = _shown("not_analysed")
    assert view.removed[0].reason == "No difference in quality found yet. The file name decides."
    (steps,) = view.rounds
    assert _step(steps, "Loudness") == why.WhyStep("Loudness", "Not measured", state="open")


def test_a_group_that_may_not_be_changed_removes_nothing() -> None:
    view = _shown("blocked")
    assert view.lead == HELD
    assert view.removed == ()
    assert [copy.icon for copy in view.kept] == ["keep", "keep"]
    assert view.rounds[0].marks == ("", "")


def test_a_cleared_box_keeps_the_copy() -> None:
    view = why_view(CASES["owner"](), unchecked=frozenset({DOWNLOAD.path}))
    # 0.9.13: it stays in its place below, without a tick. The title heads the cards above.
    assert view.title == "Why these 2 copies are kept"
    assert DOWNLOAD.path not in {copy.path for copy in view.kept}
    below = {copy.path: copy for copy in view.removed}
    assert set(below) == {DOWNLOAD.path, SAMPLER.path}
    assert (below[DOWNLOAD.path].icon, below[DOWNLOAD.path].reason) == (
        "yours",
        "You keep it. Its places in playlists stay.",
    )
    assert below[SAMPLER.path].icon == "remove"


# -- the truth ------------------------------------------------------------------------------------


def test_the_kept_copy_in_a_picture_is_the_one_the_copy_loses_to() -> None:
    better = replace(STANDARD, place="Neon Atlas/Lanterns/01 - Afterglow.mp3", kbps=192)
    item = audited([FLAC, better, DOWNLOAD])
    (low,) = why_view(item).removed
    member = next(entry for entry in item["members"] if entry["path"] == DOWNLOAD.path)
    assert member["successor_path"] == better.path  # Not the FLAC, the group's best copy.
    assert _evidence(low) == ("bars", "64 kbps", "192 kbps", "")


_SOUND = {"drm", "lossless", "integrity", "completeness", "authenticity", "resolution"}
_SOUND |= {"bitrate", "encoding", "level"}


@pytest.mark.parametrize("start", range(0, 300, 50))
def test_made_up_groups_never_get_a_sentence_that_the_facts_deny(start: int) -> None:
    for seed in range(start, start + 50):
        item = made_up_group(seed)
        before = copies.deepcopy(item)
        view = why_view(item)
        assert item == before  # The panel only reads.
        kept = {entry["path"] for entry in item["members"] if entry["kept"]}
        assert {copy.path for copy in view.kept} == kept
        assert {copy.path for copy in view.removed} == {
            entry["path"] for entry in item["members"] if not entry["kept"]
        }
        by_path = {entry["path"]: entry for entry in item["members"]}
        for copy in view.removed:
            assert copy.reason, (seed, copy.path)
            assert not re.search(r"[_{}]|None", copy.reason), copy.reason
            picture = copy.evidence
            if picture is not None and picture.kind == "bars":
                assert min(picture.this_share, picture.other_share) >= 0
                assert max(picture.this_share, picture.other_share) == 1.0
                assert picture.this != picture.other
            if not copy.reason.startswith("Same quality"):
                continue
            lost = by_path[copy.path]
            both = {copy.path, lost["successor_path"]}
            found = next(
                entry for entry in item["ranking"]["rounds"] if both <= set(entry["paths"])
            )
            for step in found["steps"]:
                if step["id"] in _SOUND:
                    assert step["state"] in {"tie", "decides"}, (seed, step)
                    assert not both & set(step["out"]), (seed, step)
        for steps in view.rounds:
            left: set[int] = set()
            for step in steps.steps:
                assert not left & step.out
                if step.values:
                    assert all(step.values[number] == "" for number in left), (seed, step)
                left |= step.out
                assert (step.state == "out") == bool(step.out)
        assert decided_words(item)


def test_a_measured_value_missing_from_an_older_plan_is_left_out() -> None:
    item = CASES["owner"]()
    for member in item["members"]:
        member.pop("quality", None)
    for found in item["ranking"]["rounds"]:
        for step in found["steps"]:
            del step["out"]
            if step["id"] == "level":
                step.update(state="not_needed", values=[None] * len(found["paths"]))
    view = why_view(item)
    assert [copy.badge for copy in view.kept] == ["Check by ear"] * 2
    named, low = view.removed
    # Not every step about the sound was compared: "Same quality" would be a guess.
    assert named.reason == "No difference in quality found yet. The file name decides."
    assert low.reason == "Lower bit rate than the MP3 you keep."


@pytest.mark.parametrize(
    "bare",
    [
        lambda item: item.pop("ranking"),
        lambda item: item.update(ranking={}),
        lambda item: [member.pop("deciding_stage", None) for member in item["members"]],
        lambda item: [member.pop("successor_path", None) for member in item["members"]],
    ],
    ids=["no ranking", "empty ranking", "no deciding step", "no successor"],
)
@pytest.mark.parametrize("case", CASES)
def test_a_missing_fact_makes_the_panel_say_less(
    case: str, bare: Callable[[dict[str, Any]], Any]
) -> None:
    item = CASES[case]()
    bare(item)
    view = why_view(item)
    assert view.title and view.kept
    for text in _said(view):
        assert not re.search(r"[{}]|None\b", text), text


def test_no_facts_at_all_still_names_the_copies() -> None:
    item = {
        "members": [
            {"path": UNDERTOW.path, "kept": True, "format": "mp3"},
            {"path": DOWNLOAD.path, "kept": False, "format": "mp3"},
        ]
    }
    view = why_view(item)
    assert [copy.title for copy in (*view.kept, *view.removed)] == ["MP3", "MP3"]
    assert view.removed[0].reason == "" and view.rounds == ()


def test_the_damage_check_says_what_it_found() -> None:
    reasons = {}
    for state in ("damaged", "fail", "repairable", "attention"):
        view = why_view(audited([STANDARD, replace(SAMPLER, integrity=state)]))
        reasons[state] = view.removed[0].reason
    for state, found in {
        "damaged": "Damaged",
        "fail": "Check failed",
    }.items():
        assert reasons[state] == (
            f"This copy ({found}) ranks below the copy you keep (no errors while playing)."
        )
    assert reasons["repairable"] == "Has a small fault that the MP3 you keep doesn't have."


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_the_panel_follows_the_readers_language_without_losing_a_fact(language: str) -> None:
    with using_catalog(load_catalog(language)):
        view = _shown("owner")
    (steps,) = view.rounds
    assert steps.paths[0] == STANDARD.path
    assert "01 - Afterglow.mp3" in view.removed[0].spoken
