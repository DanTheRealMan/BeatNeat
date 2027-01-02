"""0.9.9: a write that could not put a file back never calls that file unchanged.

One table over every tool that writes: the same end of a write (one file that failed and needs
recovery, nothing written), and what the tool then says. Each says that the file may have changed,
or keeps the writer's own words, and none says "unchanged" or "Nothing was written". A tool that
is new in the catalog has to join the table. Synthetic names only.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from beatneat.application.artwork_mutation import ArtworkMutationError
from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationError
from beatneat.automation.cover_only_runs import CoverOnlyRuns, _CoverBatch
from beatneat.automation.isolated_writes import stop_document
from beatneat.ui import (
    genre_repair_text,
    lossless_repair_flow,
    measuring_page,
    mixed_covers_flow,
)
from beatneat.ui.artist_names_tool import ArtistNamesTool
from beatneat.ui.backup_compare_tool import BackupCompareTool
from beatneat.ui.content_mismatch_tool import ContentMismatchTool
from beatneat.ui.earlier_writes_tools import CommentFramesTool, CreditsTool
from beatneat.ui.messages_tools_split import SPLIT_INTERRUPTED
from beatneat.ui.release_ids_tool import ReleaseIdsTool
from beatneat.ui.repair_files_tool import RepairFilesTool, _Plan
from beatneat.ui.tool_catalog import TOOLS_BY_KEY
from beatneat.ui.tool_model import ApplyOutcome, PreviewOutcome
from beatneat.ui.write_results import failed_unchanged, files_in_doubt, write_problems

_SONG = "M:/Music/Harbor Lights/01 Cinder.mp3"
_FINE = "M:/Music/Harbor Lights/02 Ember.mp3"
_WHY = "The disk is full."
_DOUBT = "1 file may have changed and could not be put back. Look in Activity."
# What no page may say of a file in doubt.
_FALSE = re.compile(
    r"unchanged|nothing was written|no track was changed|no file was changed|not changed"
    r"|kept (its|their) cover|as it was|left out|refused",
    re.IGNORECASE,
)

_BROKEN = {
    "path": _SONG,
    "reason": "write_failed",
    "message": _WHY,
    "round": 0,
    "recovery_required": True,
}
_RESULT: dict[str, Any] = {
    "operation_id": "op",
    "status": "failed",
    "file_count": 0,
    "files": [],
    "failed_files": [_BROKEN],
    "failed_count": 1,
    "isolated_failures": [{**_BROKEN, "files_restored": 0}],
    "not_written": [],
    "recovery_required": True,
    "undo": {"available": False},
}


class _Answers:
    """A service that gives every operation the same answer."""

    def __init__(self, result: Mapping[str, Any]) -> None:
        self._result = result

    def __getattr__(self, _name: str) -> Callable[..., Any]:
        return lambda *_args, **_kwargs: self._result


def _all_of(outcome: ApplyOutcome) -> str:
    said = (outcome.message, *outcome.problems, *outcome.lines, *outcome.left_out.values())
    return "\n".join(said)


def _repaired_by(tool: Any, **context: Any) -> str:
    bound = {"confirmation_id": "c", "paths": [_SONG], "keys": [_SONG], **context}
    preview = PreviewOutcome(None, 1, "", context=bound)
    return _all_of(tool.apply(_Answers(_RESULT), preview, lambda *_: None))


def _artist_names() -> str:
    return _repaired_by(ArtistNamesTool(), request={}, artists={"mb-1": (frozenset({_SONG}), 1)})


def _genres() -> str:
    outcomes = {"written": 0, "failed": 1}
    stopped = {"stop_reason": "write_failed", "remaining": 0, "written": 0, "outcomes": outcomes}
    return genre_repair_text.result_text({**_RESULT, **stopped, "status": "stopped"})


def _covers() -> str:
    """Folder artwork and Write a cover show the sentences of the run as they are."""

    class Service:
        def _execute_confirmed_artwork_plan(self, _plan: Any, **_options: Any) -> dict[str, Any]:
            return {
                "receipts": [],
                "backup_retained": True,
                "failed_paths": [_SONG],
                "recovery_paths": [_SONG],
            }

        def _inventory_paths_for(self, paths: list[Path]) -> list[Path]:
            return paths

        def _automatic_plex_after_apply(self, *_args: Any, **_options: Any) -> None:
            return None

    batch = _CoverBatch.__new__(_CoverBatch)
    batch.receipts, batch.problems, batch.posters, batch.refused = [], [], [], []
    batch.synchronize_plex, batch.room = False, None
    runs = CoverOnlyRuns.__new__(CoverOnlyRuns)
    runs._service = Service()  # type: ignore[assignment]
    runs._write_album(batch, SimpleNamespace(source=Path(_SONG)))  # type: ignore[arg-type]
    return "\n".join(batch.problems)


def _measured(item: Mapping[str, Any]) -> str:
    """What the page of a measuring tool says of a file that broke off. The journal can't be read,
    so all it has is the answer of the run."""

    run = {"result": {"items": [measuring_page._as_told({"message": _WHY, **item})]}}
    assert measuring_page.run_items(run) == []  # neither written nor left out
    (doubt,) = measuring_page.run_items(run, in_doubt=True)
    return measuring_page._doubt_words({doubt["scope"]: doubt["message"]})


def _tagged() -> str:
    return _measured({"path": _SONG, "status": "blocked", "recovery_required": True})


def _settled(kind: str) -> str:
    """A repair that stopped half-way; one that failed was seen to be as it was."""

    result = {"repaired_count": 0, "failed_count": 0, "kept_in_recovery_count": 1}
    said = lossless_repair_flow.outcome_text(kind, result)
    return said + " ".join(lossless_repair_flow.completion(kind, {**result, "repaired_count": 1}))


def _repaired_file() -> str:
    """Repair files, with a repair that began and is still open."""

    tool = RepairFilesTool(
        (Path(_SONG),),
        1,
        service_factory=lambda: _Answers({}),  # type: ignore[arg-type,return-value]
        blocker=lambda _fresh: None,
    )
    open_one = {"path": _SONG, "state": "unfinished", "error": _WHY, "repairs": []}
    plan = _Plan({Path(_SONG): {}}, (), ("final_frames",), "c", {})
    return _all_of(tool._applied({"results": [open_one]}, plan))


def _restored() -> str:
    failed = {"path": _SONG, "message": _WHY}
    preview = PreviewOutcome(None, 1, "", context={"confirmation_id": "c"})
    answer = {"restored": [], "restored_count": 0, "failed": [failed]}
    done = BackupCompareTool().apply(_Answers(answer), preview, lambda *_: None)
    return "\n".join(done.problems)


# What a tool says after that write. The first group has the shared sentence.
_SHARED: dict[str, Callable[[], str]] = {
    "artist_names": _artist_names,
    "release_ids": lambda: _repaired_by(ReleaseIdsTool()),
    "credits": lambda: _repaired_by(CreditsTool()),
    "comment_frames": lambda: _repaired_by(CommentFramesTool()),
    "content_mismatch": lambda: _repaired_by(ContentMismatchTool()),
    "genres": _genres,
}
_COVER = "01 Cinder.mp3 may have changed and could not be put back. Look in Activity."
_OPEN = f"1 in doubt: 01 Cinder.mp3. {_WHY}"
_OWN: dict[str, tuple[Callable[[], str], str]] = {
    "folder_art": (_covers, _COVER),
    "cover_only": (_covers, _COVER),
    "audio_leveling": (lambda: _measured({"scope": _SONG, "state": "RECOVERY_REQUIRED"}), _OPEN),
    "sound_workshop": (lambda: _measured({"path": _SONG, "state": "RECOVERY_REQUIRED"}), _OPEN),
    "tempo_key": (_tagged, _OPEN),
    "mood": (_tagged, _OPEN),
    "repair_files": (_repaired_file, "a repair that did not finish. Activity says why."),
    # Full decode check replaces a damaged song's audio from a backup copy.
    "decode_verify": (lambda: _settled("backup_replacement"), "the reason is in Activity"),
    "backup_compare": (_restored, _WHY),
    # The writer says itself what became of each song; this is for a run that ended without that.
    "split_album": (SPLIT_INTERRUPTED, "Activity shows how far it got."),
}
# These say nothing of their own: the error of the writer is all they show.
# Media servers writes cover files for Kodi.
_THE_WRITERS_WORDS = {"plex_sidecars", "media_servers"}
# Their results read the journal (tests/ui/test_audio_trim_page.py, test_v0910v_conversion_ends.py),
# and look-alikes only moves files, each with its own answer.
_ELSEWHERE = {"audio_trim", "lossless", "look_alikes"}
# They write no file of the music: Plex, Kodi, JRiver, another server, or BeatNeat's own records.
_NO_MUSIC_FILE = {
    "plex_sync",
    "plex_artists",
    "album_duplicates",
    # It writes playlist files, never a song; its writer says what became of one that stopped.
    "playlists",
    "rolled_back_approvals",
}


def test_every_tool_that_writes_is_in_the_table() -> None:
    writes = {tool.key for tool in TOOLS_BY_KEY.values() if tool.writes}
    assert writes == {*_SHARED, *_OWN, *_THE_WRITERS_WORDS, *_ELSEWHERE, *_NO_MUSIC_FILE}


@pytest.mark.parametrize("tool", list(_SHARED))
def test_a_file_that_could_not_be_put_back_is_said(tool: str) -> None:
    said = _SHARED[tool]()
    assert _DOUBT in said
    assert _FALSE.search(said.replace("0 left out", "")) is None, said


@pytest.mark.parametrize("tool", list(_OWN))
def test_a_tool_with_its_own_words_makes_no_claim_either(tool: str) -> None:
    says, expected = _OWN[tool]
    said = says()
    assert expected in said
    assert _FALSE.search(said) is None, said


@pytest.mark.parametrize("kind", ["duration_header", "flac_rebuild", "mp4_container"])
def test_the_repairs_of_the_library_page_make_no_claim_either(kind: str) -> None:
    said = _settled(kind)
    assert "the reason is in Activity" in said
    assert _FALSE.search(said) is None, said


def test_a_file_that_failed_and_is_as_it_was_is_still_said_to_be() -> None:
    fine = {"path": _FINE, "message": "It is in use.", "recovery_required": False}
    both = {**_RESULT, "failed_files": [*_RESULT["failed_files"], fine], "failed_count": 2}
    assert (files_in_doubt(both), failed_unchanged(both)) == (1, 1)
    assert write_problems(both)[:2] == (_DOUBT, "1 file failed and was left unchanged.")
    lines = "\n".join(
        ArtistNamesTool()
        .apply(
            _Answers(both),
            PreviewOutcome(None, 2, "", context={"confirmation_id": "c"}),
            lambda *_: None,
        )
        .lines
    )
    assert f"failed, left unchanged: {_FINE}" in lines
    assert f"failed, may have changed: {_SONG}" in lines


def test_the_main_cover_of_an_album_does_not_say_that_the_file_kept_its_cover() -> None:
    lines = mixed_covers_flow.not_written_lines(
        {"failed_paths": [_SONG, _FINE], "recovery_paths": [_SONG], "albums": []}
    )
    assert lines == [_DOUBT, "1 file could not be written and kept its cover."]


# The services ---------------------------------------------------------------------------------


def test_a_batch_that_broke_off_carries_its_own_flag() -> None:
    broken = BulkMetadataMutationError("Stopped.", compensated=False)
    assert stop_document(broken, recovery_required=False)["recovery_required"] is True
    whole = BulkMetadataMutationError("Stopped.", compensated=True)
    assert stop_document(whole, recovery_required=False)["recovery_required"] is False


def test_a_cover_that_could_not_be_put_back_says_so() -> None:
    assert ArtworkMutationError("Stopped.").recovery_required is False
    assert ArtworkMutationError("Stopped.", recovery_required=True).recovery_required is True
