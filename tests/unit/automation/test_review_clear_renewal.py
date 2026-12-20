"""Explicit clears survive a second approval, including the one made in Album mode."""

from __future__ import annotations

import shutil
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from mutagen.id3 import ID3, TCON, TDRC, TPOS, TRCK

from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.application.review_facets import BITS, changed_field_bits
from beatneat.application.review_queue_rows import read_queue_rows
from beatneat.application.review_rows import review_field_pairs, review_item_has_metadata_changes
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.review_repository import IdentificationReviewRepository

if TYPE_CHECKING:
    from collections.abc import Iterator


_CLEARS = ("date", "disc", "genre", "track")


@pytest.fixture
def tracks(tmp_path: Path) -> Iterator[tuple[AutomationService, Path, Path]]:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-clear-renewal")
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {
                "backup_strategy": "database_history",
                "review_album_mode": "on",
                "reviewer_values_clear": "allow",
            }
        )
        folder = seed.media_directory / "Album"
        folder.mkdir()
        first, second = folder / "First.mp3", folder / "Second.mp3"
        for number, path in enumerate((first, second), 1):
            shutil.copyfile(seed.source_path, path)
            tags = ID3(path)
            tags.add(TDRC(encoding=3, text=["2012-12-21"]))
            tags.add(TCON(encoding=3, text=["Jazz"]))
            tags.add(TRCK(encoding=3, text=[f"{number}/2"]))
            tags.add(TPOS(encoding=3, text=["1/3"]))
            tags.save(path)
            service.scan(selected_files=[path])
        yield service, first, second


def _clear(service: AutomationService, path: Path) -> tuple[str, str]:
    approval = service.approve_values(
        path,
        title="Reviewed first title",
        clear=_CLEARS,
        lock_filename=True,
        evidence_note="The disc label lists no date, genre or positions.",
    )
    return approval["candidate_id"], approval["decision_id"]


@pytest.mark.parametrize("keep", [None, "date", "genre", "track", "disc", "keep_genres"])
def test_reapprove_changes_only_the_explicit_keep(
    tracks: tuple[AutomationService, Path, Path], keep: str | None
) -> None:
    service, path, _ = tracks
    original = path.read_bytes()
    candidate, first_id = _clear(service, path)
    result = service.approve(
        path,
        candidate,
        lock_filename=True,
        lock_date=keep == "date",
        lock_genre=keep == "genre",
        keep_genres=[] if keep == "keep_genres" else None,
        lock_track=keep == "track",
        lock_disc=keep == "disc",
    )
    assert result["renewed"]
    if keep == "keep_genres":
        keep = "genre"
    expected = tuple(field for field in _CLEARS if field != keep)
    with service.session_factory() as session:
        reviews = IdentificationReviewRepository(session)
        renewed = reviews.get_approved_decision(path, candidate)
        assert renewed is not None and renewed.id != first_id
        assert reviews.decision_clears(first_id) == _CLEARS
        assert reviews.decision_clears(renewed.id) == expected
        assert renewed.proposed_date == ("2012-12-21" if keep == "date" else None)
        assert renewed.proposed_genre == ("Jazz" if keep == "genre" else None)

    preview = service.preview_review_apply(path, candidate, lock_filename=True)
    managed = preview["manifest"]["managed_values"]
    assert managed["cleared"] == list(expected)
    assert managed["date"] == ("2012-12-21" if keep == "date" else None)
    assert managed["genre"] == ("Jazz" if keep == "genre" else None)
    assert (managed["track_number"], managed["track_total"]) == (
        (1, 2) if keep == "track" else (None, None)
    )
    assert (managed["disc_number"], managed["disc_total"]) == (
        (1, 3) if keep == "disc" else (None, None)
    )
    assert preview["backup_retained"] is True
    assert path.read_bytes() == original


def test_album_approval_renews_a_used_clear_without_refilling_the_tags(
    tracks: tuple[AutomationService, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, first, second = tracks
    originals = [path.read_bytes() for path in (first, second)]
    candidate, first_id = _clear(service, first)
    other = service.approve_values(
        second,
        title="Reviewed second title",
        clear=["date"],
        lock_filename=True,
        evidence_note="No date on the album.",
    )
    # An interrupted Apply has already consumed the authority of the first approval.
    preview = service.preview_review_apply(first, candidate, lock_filename=True)

    def interrupt(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("Stopped after binding the execution snapshot")

    with monkeypatch.context() as patch:
        patch.setattr(MetadataMutationExecutor, "apply", interrupt)
        with pytest.raises(RuntimeError, match="Stopped after binding"):
            service.execute_review_apply(
                first,
                candidate,
                confirmation_id=preview["confirmation_id"],
                lock_filename=True,
                synchronize_plex=False,
            )

    scope = service.invoke("review.album.inspect", {"path": str(first)})
    assert [row["state"] for row in scope["tracks"]] == ["approved", "approved"]
    approved = service.invoke(
        "review.album.approve", {"path": str(first), "review_id": scope["review_id"]}
    )
    with service.session_factory() as session:
        reviews = IdentificationReviewRepository(session)
        renewed = reviews.get_approved_decision(first, candidate)
        assert renewed is not None and renewed.id != first_id
        assert reviews.decision_clears(first_id) == _CLEARS
        assert reviews.decision_clears(renewed.id) == _CLEARS
        assert renewed.proposed_date is None and renewed.proposed_genre is None

    plan = service.invoke(
        "review.album.apply.preview", {"path": str(first), "review_id": approved["review_id"]}
    )
    members = plan["plan"]["members"]
    values = {m["review_candidate_id"]: m["manifest"]["managed_values"] for m in members}
    assert values[candidate]["cleared"] == list(_CLEARS)
    assert values[other["candidate_id"]]["cleared"] == ["date"]
    assert plan["backup_retained"] is True
    assert [path.read_bytes() for path in (first, second)] == originals


@pytest.mark.parametrize("renew", [False, True], ids=["original", "renewed"])
def test_mixed_bulk_apply_keeps_only_the_clear_backup_in_history_only_mode(
    tracks: tuple[AutomationService, Path, Path], renew: bool
) -> None:
    service, first, second = tracks
    original = first.read_bytes()
    candidate, _ = _clear(service, first)
    if renew:
        service.approve(first, candidate, lock_filename=True)
    ordinary = service.approve_values(
        second,
        title="Reviewed second title",
        lock_filename=True,
        evidence_note="The sleeve confirms the second title.",
    )
    selections = [
        {"path": str(first), "candidate_id": candidate},
        {"path": str(second), "candidate_id": ordinary["candidate_id"]},
    ]
    preview = service.preview_bulk_review_apply(selections)
    result = service.execute_bulk_review_apply(
        selections, confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    copies = {
        Path(item["source_path"]): Path(item["backup_path"]) for item in result["member_receipts"]
    }
    assert copies[first].is_file()
    assert copies[first].read_bytes() == original
    assert not copies[second].exists()
    written = ID3(first)
    assert str(written["TIT2"]) == "Reviewed first title"
    assert not {"TDRC", "TCON", "TRCK", "TPOS"}.intersection(written)
    assert str(ID3(second)["TIT2"]) == "Reviewed second title"


@pytest.mark.parametrize("clear", [("track",), ("disc",), _CLEARS])
def test_review_queue_and_row_refresh_distinguish_cleared_and_omitted_fields(
    tracks: tuple[AutomationService, Path, Path], clear: tuple[str, ...]
) -> None:
    service, path, _ = tracks
    original = path.read_bytes()
    approval = service.approve_values(
        path, clear=clear, evidence_note="Only the marked tags are incorrect.", lock_filename=True
    )
    with service.session_factory() as session:
        queue = IdentificationReviewRepository(session).list_full_queue(processes=1)
        full = next(row for row in queue if row.top_candidate_id == approval["candidate_id"])
        (refreshed,) = read_queue_rows(session, paths=[path]).rows

    before = {"date": "2012-12-21", "genre": "Jazz", "track": "1/2", "disc": "1/3"}
    for item in (full, refreshed):
        assert item.cleared_fields == clear
        assert item.proposed_date == (None if "date" in clear else before["date"])
        assert item.proposed_genre == (None if "genre" in clear else before["genre"])
        assert item.proposed_positions == (
            None if "track" in clear else 1,
            None if "track" in clear else 2,
            None if "disc" in clear else 1,
            None if "disc" in clear else 3,
        )
        pairs = {name: (old, new) for name, old, new in review_field_pairs(item)}
        mask = changed_field_bits(item)
        for name, value in before.items():
            assert pairs[name] == (value, None if name in clear else value)
            assert bool(mask & (1 << BITS[f"change:{name}"])) == (name in clear)
        assert item.effective_change_state == "metadata_changes"
        assert review_item_has_metadata_changes(item)
    assert path.read_bytes() == original
