"""v0.7.8 Full Auto: cover-failure deferral, album-folder grouping and "verified as is"."""

from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import beatneat.automation.service as automation_module
from beatneat.application.release_policy import VERIFIED_AS_IS_REASON
from beatneat.automation.service import (
    AutomationService,
    _full_auto_repair_first_lanes,
    _FullAutoExpectedOutcome,
)


class _Sessions:
    """A session factory stand-in: repositories are replaced, so sessions are opaque."""

    def __call__(self) -> Any:
        return nullcontext(object())

    def begin(self) -> Any:
        return nullcontext(object())


def _service(**attributes: Any) -> Any:
    return SimpleNamespace(session_factory=_Sessions(), **attributes)


# ---- album change without a cover --------------------------------------------------------


def _repository_with_decision(decision: object | None) -> Any:
    return lambda _session: SimpleNamespace(get_approved_decision=lambda *_a: decision)


def test_automatic_album_change_without_a_cover_becomes_identity_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        automation_module,
        "IdentificationReviewRepository",
        _repository_with_decision(SimpleNamespace(origin="full_auto")),
    )
    approvals: list[dict[str, object]] = []
    refreshed = SimpleNamespace(top_candidate_id="candidate")
    service = _service(
        approve=lambda source, candidate_id, **locks: approvals.append(
            {"source": source, "candidate": candidate_id, **locks}
        ),
        _review_queue_item=lambda _source: refreshed,
    )

    result = AutomationService._full_auto_defer_album_change(
        service, Path("song.mp3"), "candidate", reason="HTTP 404"
    )

    assert result is refreshed
    assert approvals == [
        {
            "source": Path("song.mp3"),
            "candidate": "candidate",
            "lock_album": True,
            "lock_date": True,
            "lock_genre": True,
            "lock_producer": True,
            "lock_publisher": True,
            "decision_origin": "full_auto",
        }
    ]


@pytest.mark.parametrize("decision", [SimpleNamespace(origin="manual"), None])
def test_manual_album_change_without_a_cover_waits_for_a_later_pass(
    monkeypatch: pytest.MonkeyPatch, decision: object | None
) -> None:
    monkeypatch.setattr(
        automation_module, "IdentificationReviewRepository", _repository_with_decision(decision)
    )
    service = _service(approve=lambda *_a, **_k: pytest.fail("A manual approval is kept."))

    with pytest.raises(_FullAutoExpectedOutcome) as raised:
        AutomationService._full_auto_defer_album_change(
            service, Path("song.mp3"), "candidate", reason="HTTP 404"
        )

    assert raised.value.outcome == "manual_release_review"
    # 0.7.65: the hold names the approved values it did not write (none given here).
    assert raised.value.classification == {"reason": "album_cover_unavailable", "not_written": {}}


# ---- album-folder grouping ---------------------------------------------------------------


def _record(path: Path, **values: Any) -> Any:
    defaults = {
        "path": path,
        "status": "ok",
        "artist": "Flashpoint",
        "album_artist": "Flashpoint",
        "album": "Flashpoint",
    }
    return SimpleNamespace(**{**defaults, **values})


def _grouping(
    monkeypatch: pytest.MonkeyPatch, folder_rows: list[Any], sources: list[Any]
) -> set[Path]:
    monkeypatch.setattr(
        automation_module,
        "InventoryRepository",
        lambda _session: SimpleNamespace(list_by_directory=lambda _folder: folder_rows),
    )
    return AutomationService._full_auto_local_grouping_paths(
        _service(), [record.path for record in sources], {r.path: r for r in sources}
    )


def test_album_folder_that_agrees_on_its_act_is_a_grouping_repair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [_record(tmp_path / f"{number:02d}.mp3") for number in range(1, 4)]
    rows.append(_record(tmp_path / "bonus.mp3", album="Other Album", album_artist="Someone"))

    assert _grouping(monkeypatch, rows, rows[:1]) == {rows[0].path}


@pytest.mark.parametrize(
    ("source_values", "row_values"),
    [
        ({"album_artist": "Various Artists"}, {"album_artist": "Various Artists"}),
        (
            {
                "album": "Greatest Hits",
            },
            {"album": "Greatest Hits"},
        ),
        ({"artist": "Somebody Else"}, {}),  # a guest track on the act's album
        ({}, {"album_artist": "Flashpoint & Friends"}),  # the folder disagrees
    ],
)
def test_album_folder_grouping_needs_one_real_act(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    source_values: dict[str, str],
    row_values: dict[str, str],
) -> None:
    source = _record(tmp_path / "01.mp3", **source_values)
    rows = [
        source,
        *(_record(tmp_path / f"0{n}.mp3", **{**source_values, **row_values}) for n in (2, 3)),
    ]

    assert _grouping(monkeypatch, rows, [source]) == set()


def test_album_folder_grouping_needs_three_tracks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [_record(tmp_path / "01.mp3"), _record(tmp_path / "02.mp3")]

    assert _grouping(monkeypatch, rows, rows[:1]) == set()


def test_grouping_lane_is_disjoint_and_restricted() -> None:
    grouped, other = Path("grouped.mp3"), Path("other.mp3")

    lanes = _full_auto_repair_first_lanes(
        [grouped, other],
        source_recovery_preflight={},
        trusted_local_metadata={},
        inventory_by_path={},
        local_grouping={grouped},
    )

    assert lanes == {"local_grouping": ([grouped], {"artist", "album_artist", "album"})}


# ---- verified as is ----------------------------------------------------------------------


def test_verify_as_is_records_a_full_auto_keep(monkeypatch: pytest.MonkeyPatch) -> None:
    kept: list[tuple[object, str, str]] = []

    def keep(targets: tuple[Any, ...], *, reason: str, origin: str) -> int:
        kept.append((targets[0].candidate_id, reason, origin))
        return 1

    monkeypatch.setattr(
        automation_module,
        "IdentificationReviewRepository",
        lambda _session: SimpleNamespace(
            list_current_candidates=lambda _source, limit: [SimpleNamespace(id="candidate")],
            keep_unresolved_candidates=keep,
        ),
    )
    record = SimpleNamespace(album="Flashpoint", album_artist="Flashpoint")

    assert AutomationService._full_auto_verify_as_is(_service(), Path("01.mp3"), record)
    ((candidate, reason, origin),) = kept
    assert (candidate, origin) == ("candidate", "full_auto")
    assert reason.startswith(f'{VERIFIED_AS_IS_REASON}: "Flashpoint" by Flashpoint')


def test_verify_as_is_without_a_candidate_does_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        automation_module,
        "IdentificationReviewRepository",
        lambda _session: SimpleNamespace(list_current_candidates=lambda _source, limit: []),
    )

    assert not AutomationService._full_auto_verify_as_is(
        _service(), Path("01.mp3"), SimpleNamespace(album="A", album_artist="B")
    )
