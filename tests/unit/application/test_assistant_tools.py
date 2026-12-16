"""The Assistant's authority: an allow-list of read-only operations plus the propose path, and
the privacy filter on everything it reads. The UAT sandbox only; no network."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from beatneat.application.assistant_tools import (
    ASSISTANT_READ_OPERATIONS,
    MAXIMUM_PROPOSAL_TRACKS,
    OFFERED_NOT_STARTED,
    PROPOSE_TOOL,
    TOOL_SPECS,
    AssistantContext,
    AssistantRefusal,
    AssistantToolbox,
    ContextTrack,
    ProposalCheck,
    ProposalRequest,
    bounded_json,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.domain.assistant import ToolCall

CATALOG = {item.name: item for item in _CAPABILITIES}


class RecordingInvoke:
    def __init__(self, answer: dict[str, Any] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.answer = answer or {}

    def __call__(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((operation, arguments))
        return dict(self.answer)


class FakeProposals:
    """A host that answers whether research could start; it has nothing that starts it."""

    def __init__(self, *, allowed: bool = True) -> None:
        self.requests: list[ProposalRequest] = []
        self.allowed = allowed

    def check(self, request: ProposalRequest) -> ProposalCheck:
        self.requests.append(request)
        if self.allowed:
            return ProposalCheck(True, "", len(request.paths))
        return ProposalCheck(False, "Another job is running in the window.")


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-assistant-tools")
    opened = AutomationService.open(seeded.app_paths)
    try:
        yield opened
    finally:
        opened.close()


def call(name: str, **arguments: Any) -> ToolCall:
    return ToolCall(f"call-{name}", name, arguments)


# ---- the allow-list -----------------------------------------------------------------------------


def test_review_apply_preview_keeps_confirmation_and_paths_in_the_window() -> None:
    def invoke(operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        assert operation == "review.candidates.list"
        assert arguments == {"path": "C:/Music/private.mp3"}
        return {"items": [{"id": "candidate-private", "status": "selected"}]}

    needs_rename = False

    def preview(path: Path, candidate_id: str) -> dict[str, Any]:
        assert path == Path("C:/Music/private.mp3")
        assert candidate_id == "candidate-private"
        return {
            "writable": True,
            "requires_source_removal": needs_rename,
            "path_change_kind": "rename" if needs_rename else "none",
            "confirmation_id": "confirmation-private",
            "manifest": {"managed_values": {"genre": "Jazz"}, "backup_path": "C:/Backup/private"},
        }

    toolbox = AssistantToolbox(invoke, preview_apply=preview)
    track = toolbox.track_reference("C:/Music/private.mp3")
    result = toolbox.run(call("prepare_apply_preview", track=track))
    assert not result.result.is_error
    assert result.apply_preview is not None
    assert result.apply_preview.confirmation_id == "confirmation-private"
    for private in ("confirmation-private", "candidate-private", "private.mp3"):
        assert private not in result.result.content
    assert toolbox.run(call("prepare_apply_preview", track="C:/Music/private.mp3")).result.is_error
    forged = call("prepare_apply_preview", track=track, lock_filename=False)
    assert toolbox.run(forged).result.is_error
    assert toolbox.run(call("review.apply.execute", track=track)).result.is_error
    needs_rename = True
    blocked = toolbox.run(call("prepare_apply_preview", track=track))
    assert blocked.result.is_error and blocked.apply_preview is None


def test_every_allowed_operation_is_a_read_only_catalogue_operation() -> None:
    for name in ASSISTANT_READ_OPERATIONS:
        capability = CATALOG[name]
        assert not capability.mutates_media, name
        assert not capability.mutates_database, name
        assert not capability.uses_network, name
        assert not capability.controls_server, name
        assert not capability.changes_system, name
        assert capability.confirmation == "none", name
        assert not name.endswith((".preview", ".execute", ".undo")), name


def test_every_other_operation_is_refused_without_reaching_the_service() -> None:
    invoke = RecordingInvoke()
    toolbox = AssistantToolbox(invoke)
    refused = [name for name in CATALOG if name not in ASSISTANT_READ_OPERATIONS]
    assert len(refused) > 200
    for name in refused:
        with pytest.raises(AssistantRefusal):
            toolbox.call_operation(name, {})
    assert invoke.calls == []


def test_every_write_operation_is_refused() -> None:
    writes = [
        item.name
        for item in _CAPABILITIES
        if item.mutates_media
        or item.mutates_database
        or item.controls_server
        or item.changes_system
    ]
    assert writes
    invoke = RecordingInvoke()
    toolbox = AssistantToolbox(invoke)
    for name in writes:
        assert name not in ASSISTANT_READ_OPERATIONS
        with pytest.raises(AssistantRefusal, match="only reads"):
            toolbox.call_operation(name, {"paths": ["C:/x.mp3"], "confirmation_id": "x"})
    # Unknown names too.
    for name in ("review.apply.execute", "settings.update", "made.up", ""):
        with pytest.raises(AssistantRefusal):
            toolbox.call_operation(name, {})
    assert invoke.calls == []


def test_the_tools_offer_no_write_and_take_no_path() -> None:
    names = {spec.name for spec in TOOL_SPECS}
    assert PROPOSE_TOOL in names
    for spec in TOOL_SPECS:
        properties = spec.parameters["properties"]
        assert "path" not in properties and "paths" not in properties, spec.name
        assert spec.parameters["additionalProperties"] is False
        text = spec.description.casefold()
        assert "(bt)" not in text and "(cg)" not in text


def test_an_unknown_tool_and_bad_arguments_become_error_results() -> None:
    toolbox = AssistantToolbox(RecordingInvoke())
    outcome = toolbox.run(call("review_apply"))
    assert outcome.result.is_error
    outcome = toolbox.run(call("library_search", limit=500))
    assert outcome.result.is_error and "limit" in outcome.result.content
    outcome = toolbox.run(call("track_details", track="C:/Music/a.mp3"))
    assert outcome.result.is_error and "Unknown track reference" in outcome.result.content
    outcome = toolbox.run(ToolCall("x", "library_search", {"_invalid_arguments": "{"}))
    assert outcome.result.is_error


# ---- reading the sandbox ------------------------------------------------------------------------


def test_library_search_hides_paths_and_fingerprints_by_default(service: AutomationService) -> None:
    toolbox = AssistantToolbox(service.invoke)
    outcome = toolbox.run(call("library_search", text="synthetic"))

    assert not outcome.result.is_error
    document = json.loads(outcome.result.content)
    assert document["total"] == 1
    track = document["tracks"][0]
    assert track["track"] == "t1"
    assert track["title"] == "Synthetic Source"
    assert track["has_cover"] is True
    assert track["format"] == "mp3"
    text = outcome.result.content
    assert "path" not in track
    assert "Synthetic Source.mp3" not in text
    assert "media" not in text.casefold() or "\\" not in text
    assert "AQAD" not in text
    assert outcome.activity == "library search"
    assert outcome.links[0].kind == "library_search"
    assert outcome.links[0].text == "synthetic"


def test_existing_opt_in_sends_names_and_full_paths_require_separate_consent(
    service: AutomationService,
) -> None:
    toolbox = AssistantToolbox(service.invoke, privacy="tags_and_paths")
    document = json.loads(toolbox.run(call("library_search")).result.content)
    track = document["tracks"][0]
    assert track["filename"] == "Synthetic Source.mp3"
    assert track["folder"]
    assert "path" not in track

    allowed = AssistantToolbox(service.invoke, privacy="tags_and_full_paths")
    paths = json.loads(allowed.run(call("library_search")).result.content)
    assert paths["tracks"][0]["path"].endswith("Synthetic Source.mp3")


def test_names_only_strips_windows_unc_posix_and_file_urls() -> None:
    toolbox = AssistantToolbox(RecordingInvoke(), privacy="tags_and_paths")
    document = toolbox.redacted(
        {
            "path": r"\\fileserver\private\Album\Song.mp3",
            "root": "/private/music/Album",
            "filename": r"M:\very-private\Song.mp3",
            "notes": [
                "Read '/private/music/Album/Song.mp3'",
                "Source file:///private/music/Album/Song.mp3",
                r"Looked under M:\very-private\Album",
                "Bare Song.mp3",
                "https://example.org/music",
            ],
        }
    )
    assert document["track"] == "t1"
    assert document["filename"] == "Song.mp3"
    assert document["folder"] == document["root"] == "Album"
    assert "private" not in json.dumps(document) and "fileserver" not in json.dumps(document)
    assert document["notes"][-2:] == ["Bare Song.mp3", "https://example.org/music"]


def test_a_library_read_error_keeps_its_path_private() -> None:
    def fail(operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        raise LookupError("Could not read /private/music/Album/Song.mp3")

    toolbox = AssistantToolbox(fail, privacy="tags_and_full_paths")
    outcome = toolbox.run(call("library_search"))
    assert outcome.result.is_error
    assert "[path hidden]" in outcome.result.content
    assert "private" not in outcome.result.content


def test_track_details_and_proposals_by_reference(service: AutomationService) -> None:
    toolbox = AssistantToolbox(service.invoke)
    toolbox.run(call("library_search"))

    details = json.loads(toolbox.run(call("track_details", track="t1")).result.content)
    assert details["album"] == "Synthetic Source Album"
    assert "path" not in details

    proposals = toolbox.run(call("track_proposals", track="t1"))
    document = json.loads(proposals.result.content)
    assert document["proposals"][0]["title"] == "Synthetic Verified Title"
    assert "provider_recording_id" not in proposals.result.content
    assert proposals.links[0].kind == "review_tracks"


def test_albums_review_queue_and_progress(service: AutomationService) -> None:
    toolbox = AssistantToolbox(service.invoke)

    albums = json.loads(toolbox.run(call("library_albums")).result.content)
    assert albums["total"] == 1
    assert albums["albums"][0]["title"] == "Synthetic Source Album"
    assert albums["albums"][0]["album"] == "a1"
    assert albums["albums"][0]["with_cover"] == 1
    missing = json.loads(toolbox.run(call("library_albums", covers="missing")).result.content)
    assert missing["total"] == 0

    queue = toolbox.run(call("review_queue"))
    rows = json.loads(queue.result.content)["proposals"]
    assert rows[0]["proposed"]["title"] == "Synthetic Verified Title"
    assert rows[0]["track"] == "t1"
    assert "\\" not in queue.result.content

    progress = json.loads(toolbox.run(call("library_progress")).result.content)
    assert progress["review"] == 1


def test_settings_never_include_credentials_or_paths(service: AutomationService) -> None:
    toolbox = AssistantToolbox(
        service.invoke, setting_labels={"album_choice_single_later_album": "A single on an album"}
    )
    outcome = toolbox.run(call("settings_read"))
    document = json.loads(outcome.result.content)["settings"]
    assert not any(key.endswith("_credential_ref") for key in document)
    assert "backup_directory" not in json.dumps(document) or "\\" not in json.dumps(document)
    albums = json.loads(toolbox.run(call("settings_read", contains="album_choice")).result.content)
    entry = albums["settings"]["album_choice_single_later_album"]
    assert entry == {"value": "later_album", "label": "A single on an album"}


def test_statistics_without_a_snapshot_say_so(service: AutomationService) -> None:
    toolbox = AssistantToolbox(service.invoke)
    document = json.loads(toolbox.run(call("library_statistics")).result.content)
    assert document["snapshot"] is None


# ---- the propose path ---------------------------------------------------------------------------


def test_prepare_proposals_only_offers_and_starts_nothing(service: AutomationService) -> None:
    proposals = FakeProposals()
    toolbox = AssistantToolbox(service.invoke, proposals=proposals)
    toolbox.run(call("library_albums"))

    outcome = toolbox.run(call(PROPOSE_TOOL, albums=["a1"], reason="Find the original album."))

    assert not outcome.result.is_error
    # The host was only asked whether it could start; the offer goes to the user.
    assert len(proposals.requests) == 1
    request = outcome.proposal
    assert request is not None and request == proposals.requests[0]
    assert request.reason == "Find the original album."
    assert len(request.paths) == 1 and request.paths[0].endswith("Synthetic Source.mp3")
    document = json.loads(outcome.result.content)
    assert document["status"] == "offered_not_started"
    assert document["message"] == OFFERED_NOT_STARTED
    assert "not started yet" in document["message"]
    assert "no proposals exist" in document["message"]
    assert outcome.links == ()
    # The sink offers no way to start research: the tool cannot start it.
    assert not hasattr(proposals, "prepare") and not hasattr(proposals, "start")


def test_prepare_proposals_is_bounded_and_needs_known_references() -> None:
    invoke = RecordingInvoke(
        {
            "items": [
                {"path": f"C:/Music/{index}.mp3", "title": str(index)}
                for index in range(MAXIMUM_PROPOSAL_TRACKS + 1)
            ],
            "total": MAXIMUM_PROPOSAL_TRACKS + 1,
        }
    )
    proposals = FakeProposals()
    toolbox = AssistantToolbox(invoke, proposals=proposals)
    toolbox.run(call("library_search", limit=100))
    for _ in range(2):
        toolbox.run(call("library_search", limit=100, offset=100))
    many = [f"t{index}" for index in range(1, MAXIMUM_PROPOSAL_TRACKS + 2)]
    toolbox.run(call("library_search"))  # registers the remaining references

    assert toolbox.run(call(PROPOSE_TOOL, tracks=many, reason="x")).result.is_error
    assert toolbox.run(call(PROPOSE_TOOL, tracks=["t999999"], reason="x")).result.is_error
    assert toolbox.run(call(PROPOSE_TOOL, tracks=["t1"], reason="")).result.is_error
    assert toolbox.run(call(PROPOSE_TOOL, reason="x")).result.is_error
    assert proposals.requests == []
    assert (
        not AssistantToolbox(invoke)
        .run(call(PROPOSE_TOOL, tracks=["t1"], reason="x"))
        .result.content.startswith("{")
    )


def test_a_busy_host_refuses_the_offer_plainly() -> None:
    invoke = RecordingInvoke({"items": [{"path": "C:/Music/a.mp3"}], "total": 1})
    toolbox = AssistantToolbox(invoke, proposals=FakeProposals(allowed=False))
    toolbox.run(call("library_search"))
    outcome = toolbox.run(call(PROPOSE_TOOL, tracks=["t1"], reason="x"))
    assert outcome.result.is_error
    assert json.loads(outcome.result.content) == {
        "tracks": 1,
        "status": "not_offered",
        "message": "Another job is running in the window.",
    }
    assert outcome.proposal is None
    assert outcome.links == ()


# ---- privacy ------------------------------------------------------------------------------------


def test_redaction_removes_credentials_ids_and_paths_inside_text() -> None:
    toolbox = AssistantToolbox(RecordingInvoke())
    clean = toolbox.redacted(
        {
            "plex_token": "secret",
            "api_key": "secret",
            "github_credential_ref": "keyring:mp3-cleaner/github",
            "fingerprint": "AQAD",
            "message": "Could not read C:\\Users\\me\\Music\\Song.mp3",
            "share": "Copied from \\\\nas\\music\\a.mp3",
            "path": "C:\\Users\\me\\Music\\Song.mp3",
            "source": "musicbrainz",
            "nested": [{"target_path": "D:\\x.mp3", "title": "Song"}],
        }
    )
    text = json.dumps(clean)
    assert "secret" not in text and "keyring" not in text and "AQAD" not in text
    assert "Users" not in text and "nas" not in text and "D:" not in text
    assert clean["path" if "path" in clean else "track"] == "t1"
    assert clean["source"] == "musicbrainz"
    assert clean["nested"] == [{"title": "Song"}]
    assert "[path hidden]" in clean["message"]


def test_file_names_inside_texts_are_hidden_too() -> None:
    toolbox = AssistantToolbox(RecordingInvoke())
    clean = toolbox.redacted(
        {
            "evidence": "The file name 'Neon Atlas - Afterglow (128k).mp3' names the act.",
            "note": "Read track01.FLAC and kept Song.mp3x as it is.",
            "url": "https://musicbrainz.org/recording/x",
        }
    )
    assert clean["evidence"] == "The file name '[file name hidden]' names the act."
    assert "track01" not in clean["note"] and "[file name hidden]" in clean["note"]
    assert "Song.mp3x" in clean["note"]
    assert clean["url"] == "https://musicbrainz.org/recording/x"
    shown = AssistantToolbox(RecordingInvoke(), privacy="tags_and_paths").redacted(
        {"evidence": "'a.mp3'"}
    )
    assert shown == {"evidence": "'a.mp3'"}


def test_recent_changes_and_settings_leave_this_computers_details_out() -> None:
    answers = {
        "history.recent_changes": {
            "changes": [{"title": "Tags written", "name": "a.mp3", "path": "C:\\M\\a.mp3"}]
        },
        "settings.get": {
            "backup_directory": "D:\\Backups",
            "plex_server_url": "http://192.0.2.10:32400",
            "assistant_endpoint_url": "http://localhost:11434",
            "theme": "midnight",
        },
    }

    def invoke(operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return json.loads(json.dumps(answers[operation]))

    hidden = AssistantToolbox(invoke)
    changes = json.loads(hidden.run(call("recent_changes")).result.content)["changes"]
    assert changes == [{"title": "Tags written", "track": "t1"}]
    settings = json.loads(hidden.run(call("settings_read")).result.content)["settings"]
    assert set(settings) == {"theme"}
    for privacy in ("tags_and_paths", "tags_and_full_paths"):
        shown = AssistantToolbox(invoke, privacy=privacy)
        shared_settings = json.loads(shown.run(call("settings_read")).result.content)["settings"]
        assert set(shared_settings) == {"theme"}


def test_the_context_names_the_workspace_and_selected_tracks_without_paths() -> None:
    toolbox = AssistantToolbox(RecordingInvoke())
    context = AssistantContext(
        "Library",
        tuple(
            ContextTrack(f"C:\\Music\\{index}.mp3", title=f"Song {index}", artist="A")
            for index in range(30)
        ),
    )
    assert context.summary == "Library · 30 selected tracks"
    document = json.loads(toolbox.describe_context(context))
    assert document["workspace"] == "Library"
    assert document["selected_tracks"] == 30
    assert len(document["tracks"]) == 25
    assert document["tracks"][0] == {
        "track": "t1",
        "title": "Song 0",
        "artist": "A",
        "format": "mp3",
    }
    assert "Music" not in json.dumps(document)
    assert AssistantContext("Review").summary == "Review"


def test_bounded_json_cuts_long_lists_and_says_so() -> None:
    document = {"tracks": [{"title": "x" * 50, "n": index} for index in range(2_000)]}
    text = bounded_json(document, limit=4_000)
    assert len(text) <= 4_000
    parsed = json.loads(text)
    assert len(parsed["tracks"]) < 2_000
    assert "left out" in parsed["note"]
