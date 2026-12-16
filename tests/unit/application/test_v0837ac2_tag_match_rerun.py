"""0.8.37 part AC2: fingerprint matches that confirm the tags are researched
again once when the album-choice rules change version (``research_tag_match_rerun``)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from beatneat.application.album_rules_version import (
    ALBUM_CHOICE_RULES_REVISION,
    BEGINNING,
    album_rules_version,
    first_seen,
)
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import IdentificationRunModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import PROVIDER_MATCHES_CURRENT_TAGS_REASON
from beatneat.domain.pipeline import IdentificationState, ReviewState

_RUN_AT = datetime(2026, 11, 1, tzinfo=UTC)


def _library(tmp_path: Path) -> tuple[Any, int]:
    factory = create_session_factory(create_database(tmp_path / "library.sqlite3"))
    path = tmp_path / "Spooky Tooth - Waitin' for the Wind.mp3"
    with factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=path, size_bytes=1234, modified_time_ns=5678, status="ok"
        )
        fingerprint_id = IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=210.0,
            generated_at=_RUN_AT,
        )
        session.add(
            IdentificationRunModel(
                id="run-acoustid",
                inventory_record_id=inventory.id,
                fingerprint_id=getattr(fingerprint_id, "id", fingerprint_id),
                source_size_bytes=1234,
                source_modified_time_ns=5678,
                resolver_version="3-original-album-context",
                scoring_policy_version="test",
                status="completed",
                created_at=_RUN_AT,
            )
        )
        session.commit()
        record_id = inventory.id
    return factory, record_id


def _record(record_id: int, **values: Any) -> Any:
    fields: dict[str, Any] = {
        "id": record_id,
        "path": Path("M:/Music/Artist/Album/01 Title.mp3"),
        "identification_state": IdentificationState.IDENTIFIED,
        "review_state": ReviewState.NOT_READY,
        "unresolved_reason": PROVIDER_MATCHES_CURRENT_TAGS_REASON,
    }
    fields.update(values)
    return SimpleNamespace(**fields)


def _service(factory: Any, version: str | None) -> LibraryProcessingService:
    unused: Any = None
    return LibraryProcessingService(
        session_factory=factory,
        fingerprint=unused,
        identification_factory=lambda: unused,
        deep_research_factory=lambda: unused,
        album_rules_version=version,
    )


def test_the_rules_version_names_the_revision_and_the_changed_settings() -> None:
    assert album_rules_version(UserSettings()) == ALBUM_CHOICE_RULES_REVISION
    changed = album_rules_version(UserSettings(album_choice_single_later_album="original_single"))
    assert changed.startswith(ALBUM_CHOICE_RULES_REVISION + "-ac")


def test_the_first_version_counts_from_the_start_and_a_later_one_from_its_sighting(
    tmp_path: Path,
) -> None:
    factory, _record_id = _library(tmp_path)
    later = datetime(2026, 11, 22, tzinfo=UTC)
    # A planning read writes nothing.
    assert first_seen(factory, "1", record=False) == BEGINNING
    assert first_seen(factory, "1", record=True) == BEGINNING
    assert first_seen(factory, "2", record=False, now=lambda: later) == later
    assert first_seen(factory, "2", record=True, now=lambda: later) == later
    assert first_seen(factory, "2", record=True, now=lambda: later + timedelta(days=1)) == later
    assert first_seen(factory, "1", record=False) == BEGINNING


def test_a_tag_match_is_researched_once_after_the_rules_change(tmp_path: Path) -> None:
    factory, record_id = _library(tmp_path)
    service = _service(factory, "1")
    service._observe_album_rules()  # the first version ever seen counts from the start
    assert not service._tag_match_rerun_due(_record(record_id))

    first_seen(factory, "1-acdeadbeef", record=True, now=lambda: _RUN_AT + timedelta(days=5))
    changed = _service(factory, "1-acdeadbeef")
    assert changed._tag_match_rerun_due(_record(record_id))

    # Research under the new version settles it: its run is newer than the version.
    with factory.begin() as session:
        run = session.get(IdentificationRunModel, "run-acoustid")
        assert run is not None
        session.add(
            IdentificationRunModel(
                id="run-deep",
                inventory_record_id=record_id,
                fingerprint_id=run.fingerprint_id,
                source_size_bytes=1234,
                source_modified_time_ns=5678,
                resolver_version="42-identification-fixes",
                scoring_policy_version="test",
                status="completed",
                created_at=_RUN_AT + timedelta(days=6),
            )
        )
    assert not _service(factory, "1-acdeadbeef")._tag_match_rerun_due(_record(record_id))


def test_only_settled_tag_matches_qualify_and_never_turns_it_off(tmp_path: Path) -> None:
    factory, record_id = _library(tmp_path)
    first_seen(factory, "1", record=True)
    first_seen(factory, "2", record=True, now=lambda: _RUN_AT + timedelta(days=5))
    service = _service(factory, "2")
    assert service._tag_match_rerun_due(_record(record_id))
    assert not service._tag_match_rerun_due(_record(record_id, unresolved_reason="other"))
    assert not service._tag_match_rerun_due(_record(record_id, review_state=ReviewState.REQUIRED))
    assert not _service(factory, None)._tag_match_rerun_due(_record(record_id))
