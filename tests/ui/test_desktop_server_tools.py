from __future__ import annotations

from pathlib import Path

import pytest

from beatneat.automation.desktop_server import (
    LONG_PREVIEW_TIMEOUT_SECONDS,
    DesktopServerUnavailable,
)
from beatneat.ui.folder_art_review import FolderPicture, FolderReview, _read_cover
from beatneat.ui.tool_adapters_folder_art import FolderArtworkTool
from beatneat.ui.tool_run import ToolRow
from beatneat.ui.tool_server_service import ToolServerService


def test_tool_frames_use_exact_server_preview_and_receipt():
    calls = []

    class Local:
        def derived_writes_allowed(self):
            return False

        def preview_comment_frames_repair(self, *, paths):
            raise AssertionError(
                "A read-only desktop must preview with the writer that will apply."
            )

        def execute_comment_frames_repair(self, *, paths, confirmation_id, progress=None):
            raise AssertionError("The local read-only service must not execute.")

        def undo_comment_frames_repair(self, operation_id):
            raise AssertionError("The local read-only service must not undo.")

    waited = []

    class Server:
        def call(self, operation, arguments, *, timeout=None):
            calls.append((operation, arguments))
            waited.append(timeout)
            return {"authority": "server"}

        def run_operation(self, operation, arguments, *, progress, control):
            runs.append((operation, arguments))
            return {"authority": "server"}

    runs = []
    tools = ToolServerService(Local(), Server())  # type: ignore[arg-type]
    path = Path("library") / "track.mp3"
    assert tools.preview_comment_frames_repair(paths=[path]) == {"authority": "server"}
    assert tools.execute_comment_frames_repair(paths=[path], confirmation_id="exact") == {
        "authority": "server"
    }
    assert tools.undo_comment_frames_repair("receipt") == {"authority": "server"}
    assert calls == [
        ("library.comment_frames.repair.preview", {"paths": [str(path)]}),
        (
            "library.comment_frames.repair.execute",
            {"paths": [str(path)], "confirmation_id": "exact"},
        ),
        ("library.comment_frames.repair.undo", {"operation_id": "receipt"}),
    ]
    # Reading or putting back 256 files takes longer than one answer usually may ...
    assert waited == [LONG_PREVIEW_TIMEOUT_SECONDS, None, LONG_PREVIEW_TIMEOUT_SECONDS]
    # ... and the page's write is a run with progress.
    tools.execute_comment_frames_repair(
        paths=[path], confirmation_id="exact", progress=lambda *_said: None
    )
    assert runs == [
        (
            "library.comment_frames.repair.execute",
            {"paths": [str(path)], "confirmation_id": "exact"},
        )
    ]
    assert not tools.derived_writes_allowed()


def test_conversion_routes_its_preview_and_run_through_the_same_client():
    calls = []

    class Server:
        def call(self, operation, arguments, *, timeout):
            assert timeout >= 600, "a plan reads every file"
            calls.append((operation, arguments))
            return {"confirmation_id": "held"}

        def submit(self, operation, arguments):
            calls.append((operation, arguments))
            return {"run_id": "operation"}

        def resume(self, run_id, arguments):
            calls.append(("resume", {"run_id": run_id, "arguments": arguments}))
            return {"run_id": run_id}

    tools = ToolServerService(object(), Server())  # type: ignore[arg-type]
    planned = tools.invoke("library.convert_formats.preview", {"request": {"scope": {}}})
    run = tools.submit_operation_run(
        "library.convert_formats.execute", planned, transport="desktop"
    )
    tools.resume_operation_run(run["run_id"])
    assert calls == [
        ("library.convert_formats.preview", {"request": {"scope": {}}}),
        ("library.convert_formats.execute", {"confirmation_id": "held"}),
        ("resume", {"run_id": "operation", "arguments": None}),
    ]


@pytest.mark.parametrize(
    ("suffix", "arguments", "timeout"),
    (
        ("audit", {}, None),
        ("audit", {"playlist_key": "123"}, 900.0),
        ("preview", {"playlist_key": "123"}, 900.0),
        ("prepare", {"playlist_key": "123", "plan_id": "plan"}, 900.0),
        ("execute", {"playlist_key": "123", "confirmation_id": "plan"}, 900.0),
        ("undo", {"change_id": "receipt"}, 900.0),
        ("verify.preview", {"playlist_key": "123"}, 900.0),
        ("verify.execute", {"playlist_key": "123", "confirmation_id": "plan"}, 900.0),
        ("history", {}, None),
    ),
)
def test_repeat_calls_allow_time_for_paging_and_verified_steps(suffix, arguments, timeout):
    calls = []

    class Server:
        def call(self, operation, arguments, *, timeout=None):
            calls.append((operation, arguments, timeout))
            return {"authority": "server"}

    tools = ToolServerService(object(), Server())  # type: ignore[arg-type]
    operation = f"plex.playlists.repeats.{suffix}"
    assert tools.invoke(operation, arguments) == {"authority": "server"}
    assert calls == [(operation, arguments, timeout)]


@pytest.mark.parametrize("operation", ["audio.trim.preview", "audio.trim.undo"])
def test_a_trim_of_many_songs_gets_the_time_it_needs(operation):
    """Each song is read, and an Undo copies it: 250 take longer than one answer usually may."""

    waited = []

    class Server:
        def call(self, _operation, _arguments, *, timeout=None):
            waited.append(timeout)
            return {}

    ToolServerService(object(), Server()).invoke(operation, {})  # type: ignore[arg-type]
    assert waited == [LONG_PREVIEW_TIMEOUT_SECONDS]


def test_repeat_undo_never_reissues_a_lost_request():
    calls = []

    class Server:
        def call(self, operation, arguments, *, timeout=None):
            calls.append((operation, arguments, timeout))
            raise DesktopServerUnavailable("Response lost.")

    tools = ToolServerService(object(), Server())  # type: ignore[arg-type]
    with pytest.raises(DesktopServerUnavailable, match="Response lost"):
        tools.invoke("plex.playlists.repeats.undo", {"change_id": "receipt"})
    assert calls == [("plex.playlists.repeats.undo", {"change_id": "receipt"}, 900.0)]


def test_duplicate_removal_preview_allows_time_for_plex_membership_checks():
    calls = []

    class Local:
        def preview_duplicate_copies_removal(self, *, paths, group_ids):
            raise AssertionError("Only the verified writer may preview this removal.")

    class Server:
        def call(self, operation, arguments, *, timeout=None):
            calls.append((operation, arguments, timeout))
            return {"confirmation_id": "exact-preview"}

    tools = ToolServerService(Local(), Server())  # type: ignore[arg-type]
    paths = [Path("library") / "track.mp3", Path("library") / "track.flac"]
    assert tools.preview_duplicate_copies_removal(paths=paths, group_ids=["group"]) == {
        "confirmation_id": "exact-preview"
    }
    assert calls == [
        (
            "library.duplicates.remove.preview",
            {"paths": [str(path) for path in paths], "group_ids": ["group"]},
            900.0,
        )
    ]


@pytest.mark.parametrize(
    ("method", "arguments", "operation"),
    [
        (
            "preview_artist_name_unify",
            {"identity_ids": ["k:act"]},
            "library.artist_names.unify.preview",
        ),
        ("undo_artist_name_unify", {"operation_id": "u"}, "library.artist_names.unify.undo"),
    ],
)
def test_an_artist_names_plan_and_undo_are_runs_that_are_followed(method, arguments, operation):
    """Both can take longer than one answer may: the whole library and Plex are read."""

    calls = []
    answers = [{"file_count": 2}, {"cancelled": True}]

    class Local:
        def preview_artist_name_unify(self, *, identity_ids):
            raise AssertionError("The writer that will apply plans the files.")

        def undo_artist_name_unify(self, operation_id):
            raise AssertionError("The local read-only service must not undo.")

    class Server:
        def run_operation(self, operation, arguments, *, progress):
            progress(1, 2, "")
            calls.append((operation, arguments))
            return answers.pop(0)

    tools = ToolServerService(Local(), Server())  # type: ignore[arg-type]
    assert getattr(tools, method)(**arguments) == {"file_count": 2}
    assert calls == [(operation, arguments)]
    # Cancelled in Activity: said as such, never taken for a plan with nothing in it.
    with pytest.raises(DesktopServerUnavailable, match="cancelled in Activity"):
        getattr(tools, method)(**arguments)


def approved_folder_row(track: Path, picture: FolderPicture) -> ToolRow:
    review = FolderReview(
        folder=track.parent,
        facts={
            "classification": "single_album",
            "album_count": 1,
            "manual_lane": False,
            "untitled_track_count": 0,
            "unread_track_count": 0,
        },
        paths=(track,),
        now=None,
        candidates=(picture,),
        counts=(),
        distinct_pictures=0,
        preferred_pixels=200,
        cap=1000,
        preserve_original=False,
        save_back=False,
        save_discs=False,
        plex_enabled=False,
        decision="approved",
        seen=(_read_cover(track, {})[0],),  # what the check finds in the track
    )
    return ToolRow(str(track.parent), (), "", payload=review)


@pytest.mark.parametrize("kind", ("embedded", "discovered", "stand_in"))
def test_remote_mixed_folder_covers_refuse_before_preparing_any_choice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind
) -> None:
    class Server:
        writes_via_server = True

    def forbidden(*_args, **_kwargs):
        pytest.fail("No cover in the mixed selection may be prepared.")

    monkeypatch.setattr("beatneat.ui.tool_adapters_folder_art._cover_choice", forbidden)
    facts = ("a" * 64, None, 600, 600, 500)
    file = FolderPicture(tmp_path / "One" / "Cover.jpg", "file", facts, b"")
    other = FolderPicture(tmp_path / "Two" / "Cover.mp3", kind, facts, b"")
    tool = FolderArtworkTool()
    plan = tool.preview(
        Server(),
        [
            approved_folder_row(tmp_path / "One" / "01 Track.mp3", file),
            approved_folder_row(tmp_path / "Two" / "01 Track.mp3", other),
        ],
    )
    assert plan.spec is None
    assert "Take over writing" in plan.message
