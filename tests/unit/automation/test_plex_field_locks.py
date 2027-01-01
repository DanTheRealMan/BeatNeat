"""Only the exact changes confirmed and read back on this server belong to Undo."""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import text

from beatneat.application.plex_integration import PlexClient, PlexIntegrationError
from beatneat.db.engine import create_database, create_session_factory

OP = "a" * 32


class Library:
    def __init__(self, tmp: Path) -> None:
        self.factory = create_session_factory(create_database(tmp / "library.sqlite"))
        self.server = "machine"
        self.track: dict[str, Any] = {
            "ratingKey": "9",
            "librarySectionID": "3",
            "type": "track",
            "title": "Garden",
            "Media": [{"Part": [{"file": "/songs/Garden.flac"}]}],
            "originallyAvailableAt": "2000-01-02",
            "parentTitle": "Water",
            "grandparentTitle": "Cloud",
        }
        self.locked = {"originallyAvailableAt"}
        self.writes: list[dict[str, list[str]]] = []
        self.ignored = False
        self.offline = False
        self.client = PlexClient("http://localhost:32400", transport=self.request)

    def request(self, method: str, url: str, *_: Any) -> bytes:
        parsed = urlsplit(url)
        if parsed.path == "/":
            return json.dumps({"MediaContainer": {"machineIdentifier": self.server}}).encode()
        if method == "GET":
            assert parsed.path == "/library/metadata/9"
            if self.offline:
                raise PlexIntegrationError("Unavailable")
            item = dict(self.track, Field=[{"name": k, "locked": 1} for k in self.locked])
            return json.dumps({"MediaContainer": {"Metadata": [item]}}).encode()
        assert method == "PUT" and parsed.path == "/library/sections/3/all"
        params = parse_qs(parsed.query, keep_blank_values=True)
        # Even the very first PUT sees committed intent on another connection.
        with self.factory() as session:
            assert session.scalar(text("SELECT count(*) FROM plex_field_locks"))
        self.writes.append(params)
        for key, (value,) in params.items():
            if key.startswith("collection[") and key.endswith("].tag.tag"):
                index = int(key.split("[")[1].split("]")[0])
                if index == 0:
                    self.track["Collection"] = []
                self.track["Collection"].append({"tag": value})
            if key == "collection[].tag.tag-":
                self.track["Collection"] = [
                    row for row in self.track["Collection"] if row["tag"] not in value.split(",")
                ]
            if key.endswith(".value"):
                name = key.removesuffix(".value")
                self.track[
                    {"album.title": "parentTitle", "artist.title": "grandparentTitle"}.get(
                        name, name
                    )
                ] = value
            if key.endswith(".locked") and not self.ignored:
                (self.locked.add if value == "1" else self.locked.discard)(key[:-7])
        return b""

    def writer(self, operation: str = OP) -> PlexClient:
        from beatneat.application.plex_fields import recording

        return recording(self.client, self.factory, operation)

    def undo(self, operation: str = OP) -> dict[str, Any]:
        from beatneat.application.plex_fields import undo_fields

        return undo_fields(self.factory, self.client, "3", operation)


def test_scalar_round_trip_and_later_change(tmp_path: Path) -> None:
    lib = Library(tmp_path)
    lib.writer().update_track_metadata("3", "9", values={"title": "New", "artist": "Rain"})
    lib.writer().clear_track_metadata("3", "9", fields=["date"])
    lib.track["title"] = "My edit"
    result = lib.undo()
    assert lib.track["title"] == "My edit"
    assert lib.track["originalTitle"] == ""
    assert lib.track["originallyAvailableAt"] == "2000-01-02"
    assert lib.locked == {"title", "originallyAvailableAt"}
    assert [left["field"] for left in result["left"]] == ["title"]
    assert len(result["restored"]) == 2
    assert not lib.undo()["restored"] and len(lib.writes) == 3


@pytest.mark.parametrize(
    "change", ["server", "section", "missing", "path", "lock", "later", "offline", "bad-media"]
)
def test_changed_or_unproven_is_never_written(tmp_path: Path, change: str) -> None:
    lib = Library(tmp_path)
    lib.writer().update_track_metadata("3", "9", values={"title": "New"})
    if change == "server":
        lib.server = "another"
    if change == "section":
        lib.track["librarySectionID"] = "4"
    if change == "missing":
        del lib.track["librarySectionID"]
    if change == "bad-media":
        lib.track["Media"] = None
    if change == "path":
        lib.track["Media"][0]["Part"][0]["file"] = "/songs/Other.flac"
    if change == "lock":
        lib.locked.clear()
    if change == "later":
        lib.writer("b" * 32).update_track_metadata("3", "9", values={"title": "New"})
    if change == "offline":
        lib.offline = True
    count = len(lib.writes)
    assert lib.undo()["left"]
    assert len(lib.writes) == count


def test_no_receipt_or_unconfirmed_lock(tmp_path: Path) -> None:
    lib = Library(tmp_path)
    assert lib.undo()["unknown"]
    assert not lib.writes
    lib.ignored = True
    with pytest.raises(PlexIntegrationError):
        lib.writer().update_track_metadata("3", "9", values={"title": "New"})
    lib.locked.add("title")
    assert lib.undo()["left"]
    assert len(lib.writes) == 1


def test_artist_and_album_fields(tmp_path: Path) -> None:
    lib = Library(tmp_path)
    lib.track.update(type="artist", guid="local://9")
    lib.locked = {"title"}
    lib.writer().edit_artist_title("3", "9", title="Rain", title_sort="Summer", lock=True)
    assert len(lib.undo()["restored"]) == 2
    assert lib.track["title"] == "Garden" and lib.locked == {"title"}
    lib.track.update(type="track")
    lib.writer("b" * 32).update_track_metadata(
        "3", "9", values={"album": "Earth", "album_artist": "Sun"}
    )
    assert not any(key.endswith(".locked") for key in lib.writes[-1])
    assert len(lib.undo("b" * 32)["restored"]) == 2
    assert lib.track["parentTitle"] == "Water"
    assert lib.track["grandparentTitle"] == "Cloud"


def test_sync_and_activity_undo_only_the_ticked_field(tmp_path: Path) -> None:
    from beatneat.application.activity_feed import _workflow_entries
    from beatneat.automation.plex_sync_notes import SyncNotes
    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths, UserSettings
    from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore

    lib = Library(tmp_path)
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    lib.factory = service.session_factory
    settings = UserSettings(plex_enabled=True, plex_library_key="3")
    service._configured_plex = lambda **kw: (settings, lib.client, None)
    activity = WorkflowActivityEventStore(service.session_factory)

    def note(phase: str) -> None:
        activity.append(
            operation_kind="plex_sync",
            operation_id=OP,
            event_type=phase,
            source_path="one song",
            message="Plex sync",
        )

    note("STARTED")
    item = {
        "source_path": str(tmp_path / "Garden.flac"),
        "plex_path": "/songs/Garden.flac",
        "rating_key": "9",
        "expected": {"title": "New", "artist": "Cloud"},
        "differences": {"title": ["New", "Garden"], "artist": ["Cloud", None]},
    }
    notes = SyncNotes(activity, OP)
    notes.seen([item])
    service._apply_plex_comparison_update(
        lib.client, "3", item, notes=notes, allowed_fields={"title"}
    )
    note("COMPLETED")

    def entry() -> Any:
        return next(row for row in _workflow_entries(lib.factory)[0] if row.operation_ids == (OP,))

    from beatneat.ui.activity_wiring import tool_undo_spec

    assert entry().undo_operation == "plex.sync.undo"
    question = tool_undo_spec(entry())
    assert "locks" in question.summary
    assert [(r.field, r.before, r.after) for r in question.rows] == [
        ("Title", "New · Locked", "Garden · Unlocked")
    ]
    assert "originalTitle" not in lib.track
    result = service.invoke("plex.sync.undo", {"operation_id": OP})
    assert len(result["restored"]) == 1 and not result["left"]
    assert lib.track["title"] == "Garden" and "title" not in lib.locked
    assert entry().undo_operation is None
    assert entry().description.fields_back
    service.close()


def test_undo_question_counts_and_lists_every_verified_field(tmp_path: Path) -> None:
    from beatneat.application.activity_feed import _workflow_entries
    from beatneat.db.plex_fields import Target, observe, start
    from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
    from beatneat.ui.activity_wiring import tool_undo_spec

    lib = Library(tmp_path)
    activity = WorkflowActivityEventStore(lib.factory)

    def note(phase: str) -> None:
        activity.append(
            operation_kind="plex_sync",
            operation_id=OP,
            event_type=phase,
            source_path="songs",
            message="Plex sync",
        )

    note("STARTED")
    for key in range(101, 152):
        target = Target(lib.server, "3", "track", str(key), f"/songs/{key}.flac")
        before = {"title": (f"Before {key}", False)}
        after = {"title": (f"After {key}", True)}
        ids = start(lib.factory, OP, "", target, before, after)
        observe(lib.factory, ids, "read", after)
    note("COMPLETED")
    entry = next(e for e in _workflow_entries(lib.factory)[0] if e.operation_ids == (OP,))
    question = tool_undo_spec(entry)
    assert len(question.rows) == 51
    assert "51 fields" in question.scope
    assert "Before 151" in question.plain_text()
    assert "After 151" in question.plain_text()


def test_file_undo_leaves_a_separate_sync_and_its_lock_alone(tmp_path: Path) -> None:
    from mutagen.id3 import ID3
    from tests.naming_fixtures import named_library
    from tests.unit.automation.test_v0930_release_folders import researched

    from beatneat.automation.plex_sync_notes import SyncNotes
    from beatneat.config import UserSettings

    with named_library(tmp_path, path_update_mode="keep_current") as library:
        service = library.service
        song = library.song("Incoming/01 - Shore.mp3", title="Shore", year="1999")
        candidate = researched(library, song, secondary=(), duration=0.7)
        followup: dict[str, Any] = {}
        service._automatic_plex_after_apply = lambda paths, **kw: followup.update(kw)
        change = library.apply(song, candidate)
        assert str(ID3(song)["TIT2"]) == "Shore"
        lib = Library(tmp_path)
        lib.factory = service.session_factory
        lib.track["title"] = "Personal title"

        def sync(batch: str, field: str, value: str, before: str, **options: Any) -> None:
            notes = SyncNotes(batch=batch, **options)
            item = {
                "source_path": str(song),
                "plex_path": "/songs/Garden.flac",
                "rating_key": "9",
                "expected": {field: value},
                "differences": {field: [value, before]},
            }
            notes.seen([item])
            service._apply_plex_comparison_update(lib.client, "3", item, notes=notes)

        assert followup["apply_ids"] == {song: change["operation_id"]}
        sync(OP, "date", "1969", "2000-01-02", apply_ids=followup["apply_ids"])
        sync("b" * 32, "title", "Shore", "Personal title")
        assert lib.track["title"] == "Shore" and "title" in lib.locked
        service.undo_review_apply(change["operation_id"])
        service._configured_plex = lambda **kw: (
            UserSettings(plex_enabled=True, plex_library_key="3", plex_sync_mode="automatic"),
            lib.client,
            SimpleNamespace(to_plex=lambda p: "/songs/Garden.flac"),
        )
        restored = service.undo_plex_file_fields([(song, song)])
        assert lib.track["title"] == "Shore" and "title" in lib.locked
        assert [r["field"] for r in restored["restored"]] == ["originallyAvailableAt"]
        assert str(ID3(song)["TIT2"]) == "Shore"
        assert lib.undo("b" * 32)["restored"]
        assert lib.track["title"] == "Personal title" and "title" not in lib.locked


def test_accepted_without_an_answer_is_not_a_lock_receipt(tmp_path: Path) -> None:
    lib = Library(tmp_path)

    def interrupt(method: str, url: str, *args: Any) -> bytes:
        result = lib.request(method, url, *args)
        if method == "PUT":
            lib.offline = True
        return result

    lib.client = PlexClient("http://localhost:32400", transport=interrupt)
    with pytest.raises(PlexIntegrationError):
        lib.writer().update_track_metadata("3", "9", values={"title": "Rain"})
    lib.offline = False
    assert lib.undo()["left"]
    assert len(lib.writes) == 1


def test_an_interrupted_undo_is_not_sent_twice(tmp_path: Path) -> None:
    lib = Library(tmp_path)
    lib.writer().update_track_metadata("3", "9", values={"artist": "Rain"})
    lib.ignored = True
    assert lib.undo()["left"]
    lib.track["originalTitle"] = "Rain"
    lib.ignored = False
    assert lib.undo()["left"] and len(lib.writes) == 2


def test_changed_album_artist_holds_both_parents(tmp_path: Path) -> None:
    lib = Library(tmp_path)
    lib.writer().update_track_metadata("3", "9", values={"album": "Spring", "album_artist": "Snow"})
    lib.track["grandparentTitle"] = "Rain"
    assert len(lib.undo()["left"]) == 2 and len(lib.writes) == 1


@pytest.mark.parametrize(
    ("difference", "edited"),
    [("album", "grandparentTitle"), ("album_artist", "parentTitle")],
)
def test_album_move_rechecks_even_the_matching_parent(
    tmp_path: Path, difference: str, edited: str
) -> None:
    from beatneat.automation.plex_sync_notes import SyncNotes
    from beatneat.automation.service import AutomationService

    lib = Library(tmp_path)
    service = object.__new__(AutomationService)
    service.session_factory = lib.factory
    notes = SyncNotes(batch=OP)
    before = {"album": "Water", "album_artist": "Cloud"}
    item = {
        "source_path": str(tmp_path / "Garden.flac"),
        "plex_path": "/songs/Garden.flac",
        "rating_key": "9",
        "expected": {**before, difference: "New"},
        "differences": {difference: ["New", before[difference]]},
        "plex_parents": before,
    }
    notes.seen([item])
    lib.track[edited] = "Personal"
    # A later poll cannot grant permission to overwrite the new value.
    other = "album_artist" if difference == "album" else "album"
    polled = {**item, "plex_parents": {**before, other: "Personal"}}
    with pytest.raises(PlexIntegrationError):
        service._apply_plex_comparison_update(lib.client, "3", polled, notes=notes)
    assert not lib.writes
    assert lib.track[edited] == "Personal"

    lib.track[edited] = before[other]
    assert service._apply_plex_comparison_update(lib.client, "3", item, notes=notes) == (1, 0)
    assert len(lib.writes) == 1


def test_date_changed_since_confirmation_gets_no_write(tmp_path: Path) -> None:
    from beatneat.automation.plex_sync_notes import SyncNotes
    from beatneat.automation.service import AutomationService

    lib = Library(tmp_path)
    service = object.__new__(AutomationService)
    service.session_factory = lib.factory
    notes = SyncNotes(batch=OP)
    item = {
        "source_path": str(tmp_path / "Garden.flac"),
        "plex_path": "/songs/Garden.flac",
        "rating_key": "9",
        "expected": {"date": "2020"},
        "differences": {"date": ["2020", "1999-01-02"]},
    }
    notes.seen([item])
    with pytest.raises(PlexIntegrationError):
        service._apply_plex_comparison_update(lib.client, "3", item, notes=notes)
    assert not lib.writes


@pytest.mark.parametrize("edited", [False, True])
def test_a_carried_collection_preserves_the_existing_list_and_lock(
    tmp_path: Path, edited: bool
) -> None:
    lib = Library(tmp_path)
    lib.track["Collection"] = [{"tag": "Green"}]
    lib.locked.add("collection")
    lib.writer().add_item_tags("3", "9", "collection", ["Blue"], existing=["Green"])
    if edited:
        lib.track["Collection"].append({"tag": "Red"})
    outcome = lib.undo()
    assert bool(outcome["left"]) == edited
    assert "collection" in lib.locked
    names = [item["tag"] for item in lib.track["Collection"]]
    assert names == (["Green", "Blue", "Red"] if edited else ["Green"])
