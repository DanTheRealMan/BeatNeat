"""B08. Damage to the sound loses first. A fault that a repair fixes without touching the sound
(a short last frame, a wrong length in the header) is no damage: the quality decides."""

from collections import Counter
from dataclasses import replace
from itertools import combinations_with_replacement, permutations
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest
from tests.duplicate_group_fixtures import SETTINGS, Copy, _member, audited, whole_album
from tests.unit.application.test_v0910w_look_alikes import _copy, _shown
from tests.unit.test_v0910_dup_truth import BASIC, RATE_FIRST, Checked, _album, panel, ranked

from beatneat.application import duplicate_copies as copies
from beatneat.automation import duplicate_reaudit
from beatneat.domain import audio_quality as aq
from beatneat.domain import duplicate_albums as albums
from beatneat.domain import duplicate_copies as rules
from beatneat.ui.look_alikes_cards import fact_words

REPAIRABLE = ("truncated_final_frame", "duration_header_wrong")
# Every measured copy on a line must beat every measured copy on a later line.
KINDS = (
    ("intact", "outdated", "attention", "pass", *REPAIRABLE),
    ("1",),
    ("10",),
    ("35",),
    ("checksum",),
    ("unmeasured",),
)
ORDER = {kind: level for level, kinds in enumerate(KINDS) for kind in kinds}


def song(kind: str, favoured: bool = False, number: int = 0) -> Copy:
    copy = Copy(
        f"Neon Atlas/Afterglow/{number}.mp3" if favoured else f"Other/{number}.mp3",
        kbps=320 if favoured else 128,
        reviewed=favoured,
    )
    if kind in REPAIRABLE:
        return replace(copy, integrity="repairable")
    if kind.isdigit():
        return replace(copy, measured={"decode_errors": int(kind)})
    if kind == "checksum":
        return replace(copy, measured={"md5_ok": False})
    if kind == "unmeasured":
        return replace(copy, measured=None)
    return replace(copy, integrity="not_checked" if kind == "intact" else kind)


@pytest.mark.parametrize("settings", [SETTINGS, BASIC, RATE_FIRST], ids=["usual", "basic", "rate"])
def test_every_pair_in_both_orders(settings) -> None:
    for first, second in combinations_with_replacement(ORDER, 2):
        good, bad = song(first), song(second, True)
        for pair in ((good, bad), (bad, good)):
            item = ranked(pair, settings)
            if first == "unmeasured":
                assert not item.not_removable
            elif second == "unmeasured":
                assert "kept_copy_unmeasured" in item.not_removable, (first, second)
            elif ORDER[first] < ORDER[second]:
                assert item.kept.row.path == good.path, (first, second)
                assert not item.not_removable, (first, second)
            else:
                assert item.kept.row.path == bad.path, (first, second)


@pytest.mark.parametrize("verdict", ["pass", "not_checked", "attention", "outdated"])
@pytest.mark.parametrize("errors", [10, 35])
def test_three_copies_and_past_removals(verdict: str, errors: int) -> None:
    bad = replace(song(str(errors), True), integrity=verdict)
    repair = song("truncated_final_frame")
    whole = replace(song("pass", number=2), kbps=96)
    for group in permutations([bad, repair, whole]):
        # The best copy that plays without errors: its repair comes with the removal.
        item = ranked(group)
        assert item.kept.row.path == repair.path
        assert not item.not_removable
    for group in permutations([bad, repair, replace(whole, kbps=repair.kbps)]):
        assert ranked(group).kept.row.path == whole.path
    pair = [_member(copy, SETTINGS, i) for i, copy in enumerate([bad, repair], 1)]
    winner, loser = duplicate_reaudit._rank([m.facts() for m in pair], SETTINGS)
    assert winner.facts.path == repair.path and winner.repair_planned
    assert not duplicate_reaudit._truncated_frame_decides(pair, pair[1:], SETTINGS)
    assert f"{errors} errors while playing" in loser.quality_reason


def test_look_alikes_use_saved_measurements_even_with_a_pass(tmp_path: Path) -> None:
    bad, good = (
        _copy(
            tmp_path,
            name,
            i,
            quality=_member(copy, SETTINGS, i).profile,
            integrity=copy.integrity,
            bitrate=int(copy.kbps * 1000),
        )
        for i, (name, copy) in enumerate(
            [("a.mp3", song("10", True)), ("b.mp3", song("duration_header_wrong"))], 1
        )
    )
    found = _shown(bad, good)
    assert found.suggested == good.path
    assert fact_words(bad, "check", str) == "10 errors while playing"
    assert 1 not in found.differs["check"] and 1 not in found.differs["quality"]
    assert _shown(bad, replace(good, quality=bad.quality)).suggested is None
    unknown = replace(good, quality=None, integrity="pass")
    assert _shown(bad, unknown).held == "kept_copy_unmeasured"


def test_the_album_stays_whole_and_says_which_track_has_damage() -> None:
    bad, good = song("35", True), song("pass")
    report = audited([bad, good], whole_albums=[whole_album(bad)])
    assert "35 errors while playing" in report["kept_because"]
    assert any("35 errors while playing" in copy.reason for copy in panel(report).kept)


@pytest.mark.parametrize("settings", [BASIC, RATE_FIRST, SETTINGS])
def test_albums_keep_their_one_track_margin_but_compare_playback_first(settings) -> None:
    damaged = _album("A", {"decode_errors": 10})
    repaired = _album("B", {})
    intact = _album("C", {})
    repaired = replace(
        repaired, copies=tuple(replace(track, integrity="repairable") for track in repaired.copies)
    )
    for order in permutations([damaged, repaired, intact]):
        result = albums.rank_albums(order, quality=settings.quality)
        assert result.order == (intact.unit.unit_id, repaired.unit.unit_id, damaged.unit.unit_id)
    one = replace(damaged, copies=(damaged.copies[0], *intact.copies[1:]))
    assert albums.rank_albums([one, intact], quality=settings.quality).order[0] == one.unit.unit_id


def test_a_failed_decode_and_lost_audio_cannot_win_by_format_or_rate() -> None:
    for measured in ({"decoded_seconds": 0}, {"decoded_seconds": 180}, {"decode_errors": 10}):
        group = [Copy("a.flac", kbps=950, measured=measured), song("pass")]
        item = ranked(group, replace(SETTINGS, keep_per_format_class=False))
        assert item.kept.row.path == group[1].path
        assert "kept_copy_lossy" in item.not_removable


def test_a_quick_pass_without_audio_is_never_proof() -> None:
    facts = _member(song("unmeasured"), SETTINGS, 1).facts()
    assert not aq.whole_known(rules.quality_view(facts))


def test_basic_reads_the_saved_mp3_measurement_without_decoding(monkeypatch) -> None:
    member = _member(song("10"), BASIC, 1)
    measured, member.profile = member.profile, None
    origins = Mock()
    origins.of.return_value = origins.sound_of.return_value = None
    auditor = copies.DuplicateCopiesAuditor(MagicMock(), BASIC, folders=Mock(), origins=origins)
    read = Mock(return_value=measured)
    monkeypatch.setattr(copies.QualityProfiles, "profile", read)
    auditor.copy_facts(member)
    assert member.profile is measured
    assert auditor._measured_profiles.settings.on_preview == "off"
    assert (
        member.document(BASIC.location_priority)["quality"]["profile"]["decoded"]["decode_errors"]
        == 10
    )


@pytest.mark.parametrize(
    "kind,words",
    [
        ("truncated_final_frame", "last frame cut short"),
        ("duration_header_wrong", "wrong length in the header"),
    ],
)
def test_the_reason_table_and_receipt_name_the_actual_fault(kind: str, words: str) -> None:
    repair = replace(song(kind), integrity="not_checked")
    item = ranked([song("10", True), repair], checks={"0.mp3": kind})
    report = item.document(SETTINGS.location_priority)
    report["ranking"] = item.ranking_document(SETTINGS)
    view = panel(report)
    table = next(step for step in view.rounds[0].steps if step.label == "Damage")
    receipt = item.removed[0].ranked.quality_reason
    for text in (
        receipt,
        item.kept_because,
        view.kept[0].reason,
        view.removed[0].reason,
        " ".join(table.values),
    ):
        assert "10 errors while playing" in text
        assert words in text and "repair" in text


def test_the_report_does_not_claim_an_unmeasured_copy_has_fewer_errors() -> None:
    item = ranked([song("10", True), song("unmeasured")])
    assert item.kept_because == copies.REASON_MESSAGES["kept_copy_unmeasured"]
    assert "fewer" not in (item.removed[0].ranked.quality_reason or "")


def test_a_checksum_failure_is_not_described_as_an_error_count() -> None:
    item = ranked([song("checksum", True), song("10")])
    reason = item.removed[0].ranked.quality_reason
    assert "built-in check failed" in reason and "10 errors while playing" in reason
    assert "fewer decoder errors" not in reason


def test_even_a_payload_match_does_not_clear_a_conflicting_decode() -> None:
    item = ranked([song("10", True), song("unmeasured")])
    item.proofs[0]["kind"] = "identical_audio"
    Checked(SETTINGS).conclude(item)
    assert "kept_copy_unmeasured" in item.not_removable


def test_five_thousand_synthetic_groups() -> None:
    cases = (
        ("truncated_final_frame", "10"),
        ("duration_header_wrong", "35"),
        ("truncated_final_frame", "checksum"),
        ("duration_header_wrong", "1"),
        ("truncated_final_frame", "pass"),
        ("pass", "10"),
        ("10", "35"),
        ("pass", "pass"),
        ("10", "unmeasured"),
        ("pass", "unmeasured"),
    )
    results: Counter[tuple[str, str, str]] = Counter()
    for number in range(5_000):
        first, second = cases[number % len(cases)]
        a, b = song(first, number=number), song(second, True, number)
        if second.isdigit():
            b = replace(
                b, integrity=("pass", "attention", "not_checked", "outdated")[number // 10 % 4]
            )
        item = ranked([a, b] if number // 10 % 2 else [b, a])
        decision = "wait" if item.not_removable else "A" if item.kept.row.path == a.path else "B"
        results[first, second, decision] += 1
    assert results == Counter(
        {
            (a, b, "wait" if b == "unmeasured" else "B" if b == "pass" else "A"): 500
            for a, b in cases
        }
    ), dict(results)
