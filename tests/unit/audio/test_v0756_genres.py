"""v0.7.56: several genres are kept by every write and restored by the credits repair.

Example (read-only audit): 150 written MP3s whose evidence (a retained backup)
held several genres in one ID3v2.4 genre frame, e.g. ["Art Pop", "Art Rock", "Pop Rock",
"Progressive Pop", "Rock Music", "Soft Rock"], hold them joined into one value "Art Pop/Art
Rock/..." since a pre-0.7.54 ID3v2.3 save; the credits repair named them ``genre_values_joined``
and left them. The cause was not only the old save: every managed write deleted the genre frame
and wrote the one managed genre (the reader's first value), so since 0.7.54 a write of a file
with several genres kept only the first, and the preservation invariant allowed it (the genre is
managed). Now a write keeps the genre frame exactly when the managed genre is unchanged, and the
repair restores joined genres exactly (``id3_writer.genre_values_refusal``, shared by the
planner and the writer). Synthetic fixtures only.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

import pytest
from mutagen.id3 import ID3, TCON

import beatneat.application.metadata_mutation as mutation_module
import beatneat.audio.id3_writer as id3_writer_module
import beatneat.audio.tag_preservation as preservation_module
import beatneat.automation.service as service_module
from beatneat.application import uat_seed
from beatneat.application.credits_audit import joined_frames, not_repaired_losses
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.id3_reader import read_id3_metadata
from beatneat.audio.id3_writer import (
    ExactCredits,
    ManagedID3Values,
    genre_values_refusal,
    rehearse_id3_write,
    stage_id3_copy,
)
from beatneat.audio.tag_preservation import TagItem, TagSnapshot
from beatneat.automation.service import AutomationService

GENRES = ["Art Pop", "Art Rock", "Soft Rock"]


def _genres(path: Path) -> list[str]:
    return [str(text) for text in ID3(path, translate=False).getall("TCON")[0].text]


def _source(tmp_path: Path, genres: list[str]) -> Path:
    path = tmp_path / "multi.mp3"
    uat_seed._SYNTHETIC_WRITERS["mp3"](path)
    tags = ID3(path)
    tags.delall("TCON")
    tags.add(cast(Any, TCON)(encoding=3, text=genres))
    tags.save(path, v2_version=4)
    return path


def _values(path: Path, **changes: Any) -> ManagedID3Values:
    metadata = read_id3_metadata(path)
    fields: dict[str, Any] = {
        "title": metadata.title,
        "artist": "; ".join(metadata.artists) or None,
        "album_artist": metadata.album_artist,
        "album": metadata.album,
        "track_number": metadata.track_number,
        "track_total": metadata.track_total,
        "disc_number": metadata.disc_number,
        "disc_total": metadata.disc_total,
        "date": metadata.date,
        "genre": metadata.genre,
    }
    fields.update(changes)
    return ManagedID3Values(**fields)


def test_a_write_keeps_every_genre_when_the_managed_genre_is_unchanged(tmp_path: Path) -> None:
    source = _source(tmp_path, GENRES)
    values = _values(source)
    assert values.genre == "Art Pop"  # the reader reads the first genre
    staged = tmp_path / ".multi.stage.mp3"

    stage_id3_copy(source, staged, values)

    assert _genres(staged) == GENRES  # 0.7.55 kept ["Art Pop"] only
    assert read_id3_metadata(staged).genre == "Art Pop"
    assert rehearse_id3_write(source, values) is True


def test_an_approved_genre_change_still_replaces_the_genres(tmp_path: Path) -> None:
    source = _source(tmp_path, GENRES)
    staged = tmp_path / ".multi.stage.mp3"

    stage_id3_copy(source, staged, _values(source, genre="New Wave"))

    assert _genres(staged) == ["New Wave"]


def test_a_numeric_genre_reference_is_kept_as_stored(tmp_path: Path) -> None:
    source = _source(tmp_path, ["(17)"])
    values = _values(source)
    assert values.genre == "Rock"  # the reader translates the ID3v1 genre reference
    staged = tmp_path / ".multi.stage.mp3"

    stage_id3_copy(source, staged, values)

    assert _genres(staged) == ["(17)"]
    assert read_id3_metadata(staged).genre == "Rock"


@pytest.mark.parametrize(
    ("values", "refusal"),
    [
        (("Art Pop", "Art Rock"), None),
        (("Rock", "(17)"), "genre_values_translated"),
        (("Rock", "17"), "genre_values_translated"),
        ((" Rock", "Pop"), "genre_values_translated"),
        (("Rock", ""), "genre_values_translated"),
        (("Rock",), "genre_values_not_writable"),
        (tuple(f"Genre {index}" for index in range(65)), "genre_values_not_writable"),
        (("Rock", "x" * 1025), "genre_values_not_writable"),
        (("Rock", "Po\x00p"), "genre_values_not_writable"),
    ],
)
def test_the_shared_genre_rule(values: tuple[str, ...], refusal: str | None) -> None:
    assert genre_values_refusal(values) == refusal


def _snapshot(genres: list[str]) -> TagSnapshot:
    return TagSnapshot("id3", (TagItem("ID3:TCON", json.dumps({"text": genres}), "genre"),))


def test_the_planner_restores_joined_genres_and_names_what_it_cannot() -> None:
    joined = _snapshot(["/".join(GENRES)])
    assert joined_frames(_snapshot(GENRES), joined) == (("TCON", tuple(GENRES)),)
    assert not_repaired_losses(_snapshot(GENRES), joined) == []

    numeric = ["(17)", "Pop"]
    assert joined_frames(_snapshot(numeric), _snapshot(["/".join(numeric)])) == ()
    assert not_repaired_losses(_snapshot(numeric), _snapshot(["/".join(numeric)])) == [
        "genre_values_translated"
    ]


def test_the_managed_genre_must_be_the_first_restored_genre() -> None:
    exact = ExactCredits(id3_frames=(("TCON", tuple(GENRES)),))
    with pytest.raises(ValueError, match="start with the managed genre"):
        ManagedID3Values(
            title="T",
            artist="A",
            album_artist=None,
            album=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            date=None,
            genre="Art Pop/Art Rock/Soft Rock",
            exact_credits=exact,
        )


@contextmanager
def _pre_0754(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A write as 0.7.53 saved ID3v2.3: the genres joined into one value with "/"."""

    replace = id3_writer_module._replace_managed_frames

    def lossy(tags: Any, values: Any) -> None:
        replace(tags, values)
        frame = tags.get("TCON")
        if frame is not None:
            frame.text = ["/".join(frame.text)]

    with monkeypatch.context() as patch:
        patch.setattr(id3_writer_module, "_replace_managed_frames", lossy)
        patch.setattr(preservation_module, "require_preserved", lambda *_a, **_k: None)
        patch.setattr(id3_writer_module, "_verify_managed_values", lambda *_a, **_k: None)
        patch.setattr(mutation_module, "journal_tag_before_state_enabled", lambda _s: True)
        patch.setattr(service_module, "apply_write_refusal", lambda *_a, **_k: None)
        yield


def test_the_credits_repair_restores_the_genres_exactly_and_undo_restores_the_join(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original_writer = uat_seed._SYNTHETIC_WRITERS["mp3"]

    def write(path: Path) -> None:
        original_writer(path)
        tags = ID3(path)
        tags.delall("TCON")
        tags.add(cast(Any, TCON)(encoding=3, text=["Synthetic", "Synth Pop"]))
        tags.save(path, v2_version=4)

    monkeypatch.setitem(uat_seed._SYNTHETIC_WRITERS, "mp3", write)
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-genres")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings({"backup_strategy": "database_history"})
        with _pre_0754(monkeypatch):
            service.approve(seeded.source_path, seeded.candidate_id)
            preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
            service.execute_review_apply(
                seeded.source_path,
                seeded.candidate_id,
                confirmation_id=str(preview["confirmation_id"]),
                source_removal_confirmation_id=preview.get("source_removal_confirmation_id"),
            )
        service.update_settings({"backup_strategy": "full_file"})
        item = service.audit_credits(statuses=["lost"])["items"][0]
        target = Path(str(item["path"]))
        assert _genres(target) == ["Synthetic/Synth Pop"]
        assert item["comparison"]["joined_frames"] == ["TCON"]
        assert item["not_repaired"] == []

        repair = service.preview_credits_repair(paths=[target])
        assert repair["file_count"] == 1 and repair["refused"] == [], repair
        result = service.execute_credits_repair(
            confirmation_id=str(repair["confirmation_id"]), paths=[target]
        )

        assert result["status"] == "completed", result
        assert _genres(target) == ["Synthetic", "Synth Pop"]
        assert read_id3_metadata(target).genre == "Synthetic"
        assert service.audit_credits(paths=[target], statuses=["ok"])["count"] == 1

        service.undo_credits_repair(str(result["undo"]["operation_id"]))
        assert _genres(target) == ["Synthetic/Synth Pop"]
    finally:
        service.close()
