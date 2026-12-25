"""0.9.7 (part P): the "Plex wasn't updated" follow-up says why and offers what can work.

The report: one song in a mixed folder; Plex lists it under an artist spelled unlike its tags,
and BeatNeat leaves that artist because it holds songs of other artists too. Every Synchronize
now found the track, updated nothing and raised the same banner, and its Activity rows said only
"See Activity for details". Now each attention item carries its reason in plain words, which
song and what to do, and the steps that can work; an artist difference offers Review and Keep
Plex's artist (never a retry that cannot change anything); keeping it is remembered for the
configured Plex library, with an Undo, and every interface reads the same words.

Synthetic names and temporary databases only; nothing reaches Plex.
"""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application import plex_attention
from beatneat.application.plex_followup import (
    AutomaticTargets,
    PlexNightlyProbe,
    automatic_plex_profile,
    followup_failures,
    followup_notes,
    settle_nightly_retries,
)
from beatneat.application.plex_integration import PlexClient, PlexTrack, _resolve_track_matches
from beatneat.automation import plex_followup_nightly as nightly
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import AppSettingModel
from beatneat.db.plex_followup_repository import (
    PlexAttentionDocument,
    PlexAttentionNote,
    PlexAttentionRepository,
    PlexFollowUpCheckpoint,
    PlexFollowUpRepository,
    PlexFollowUpScope,
    PlexKeptArtist,
    PlexNightlyRetry,
)
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore

pytestmark = pytest.mark.allow_loopback

# The library root follows the platform, as real paths do.
MUSIC = Path(r"C:\Music") if os.name == "nt" else Path("/Music")
SONG = MUSIC / "Mixed" / "Invented Song.mp3"
OTHER = MUSIC / "Mixed" / "Other Song.mp3"
_REASON_CODES = (
    "mixed_container",
    "container_has_unknown_tracks",
    "container_membership_unavailable",
    "not_an_online_agent_match",
    "various_artists_expected",
    "various_artists_container",
    "album_artist_not_authorized",
    "unmatch_rejected",
    "still_unrelated_after_unmatch",
)


def _mismatch(
    reason: str = "mixed_container",
    path: Path = SONG,
    *,
    plex_artist: str = "The Example Band",
    also: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    return {
        "source_path": str(path),
        "status": "different",
        "differences": {"album_artist": ["Example Band", plex_artist], **(also or {})},
        "plex_artist_mismatch": {
            "expected_album_artist": "Example Band",
            "plex_artist": plex_artist,
            "plex_guid": "plex://artist/abc",
            "artist_rating_key": "77",
            "reason": reason,
        },
    }


def _result(*items: dict[str, Any]) -> dict[str, Any]:
    attention = AutomationService._plex_attention_items({"items": list(items)})
    return {
        "status": "accepted",
        "attention_items": attention,
        "attention_count": len(attention),
        "failed_items": [],
        "failed_count": 0,
    }


# -- the attention items ------------------------------------------------------------------------


@pytest.mark.parametrize("reason", _REASON_CODES)
def test_an_artist_difference_says_why_which_song_and_what_to_do_in_plain_words(
    reason: str,
) -> None:
    (item,) = AutomationService._plex_attention_items({"items": [_mismatch(reason)]})

    message = item["message"]
    assert item["kind"] == "plex_artist_mismatch"
    assert "Invented Song.mp3" in message
    assert "\u201cThe Example Band\u201d" in message and "\u201cExample Band\u201d" in message
    assert "Review" in message and "keep Plex's artist" in message
    assert reason not in message and "_" not in message.replace("Invented Song.mp3", "")
    assert item["plex_artist"] == "The Example Band"
    assert item["expected_album_artist"] == "Example Band"
    assert item["steps"][-2:] == ["review_tags", "keep_plex_artist"]


def test_a_retry_is_offered_only_when_comparing_again_can_pass() -> None:
    steps = {
        reason: AutomationService._plex_attention_items({"items": [_mismatch(reason)]})[0]["steps"]
        for reason in (*_REASON_CODES, "unmatch_rejected: HTTP 500")
    }

    retryable = {reason for reason, listed in steps.items() if "synchronize" in listed}
    assert retryable == {
        "container_membership_unavailable",
        "album_artist_not_authorized",
        "unmatch_rejected",
        "unmatch_rejected: HTTP 500",
    }
    assert steps["mixed_container"] == ["review_tags", "keep_plex_artist"]


def test_every_other_attention_kind_says_its_reason_and_offers_a_step_that_can_work() -> None:
    items = AutomationService._plex_attention_items(
        {
            "items": [
                {"source_path": str(MUSIC / "a.mp3"), "status": "not_in_plex"},
                {
                    "source_path": str(MUSIC / "b.mp3"),
                    "status": "different",
                    "differences": {"title": ["x", "y"], "date": ["1999", "2000"]},
                },
                {
                    "source_path": str(MUSIC / "c.mp3"),
                    "status": "different",
                    "differences": {"artwork": ["present", "missing"]},
                    "artwork_content_status": "poster_missing",
                },
                {
                    "source_path": str(MUSIC / "d.mp3"),
                    "status": "different",
                    "differences": {"artist": ["Expected", "Current"]},
                    "artist_rating_key": None,
                    "artwork_rating_key": "album-42",
                },
                {"source_path": str(MUSIC / "e.mp3"), "status": "synchronized"},
            ]
        }
    )

    by_name = {Path(item["path"]).name: item for item in items}
    assert set(by_name) == {"a.mp3", "b.mp3", "c.mp3", "d.mp3"}
    for name, item in by_name.items():
        assert name in item["message"], name
        assert item["steps"], name
    assert by_name["a.mp3"]["steps"] == ["check_now", "plex_settings"]
    assert "folder mapping" in by_name["a.mp3"]["message"]
    assert by_name["b.mp3"]["steps"] == ["synchronize"]
    assert "date, title" in by_name["b.mp3"]["message"]
    assert by_name["c.mp3"]["kind"] == "poster_not_applied"
    assert by_name["c.mp3"]["steps"] == ["synchronize"]
    assert "poster_missing" not in by_name["c.mp3"]["message"]
    assert by_name["d.mp3"]["kind"] == "orphaned_album_artist"
    assert by_name["d.mp3"]["steps"] == ["synchronize"]


def test_the_sync_activity_row_carries_the_first_reason() -> None:
    items = _result(_mismatch(), _mismatch(path=OTHER))["attention_items"]

    tail = plex_attention.first_reason(items)

    assert tail.startswith(" Plex lists Invented Song.mp3 under")
    assert tail.endswith("1 more file needs you too.")
    assert plex_attention.first_reason([]) == ""


# -- the follow-up's notes -----------------------------------------------------------------------


def test_the_followup_keeps_each_files_own_reason_and_skips_a_kept_artist() -> None:
    result = _result(_mismatch(), {"source_path": str(OTHER), "status": "not_in_plex"})

    notes = followup_notes(result, (SONG, OTHER))
    assert set(notes) == {SONG, OTHER}
    assert notes[SONG].kind == "plex_artist_mismatch"
    assert notes[SONG].message == result["attention_items"][0]["message"]
    assert notes[OTHER].steps == ("check_now", "plex_settings")
    assert followup_failures(result, (SONG,)) == {SONG: notes[SONG].message}

    kept = PlexKeptArtist(
        # Windows paths ignore letter case; elsewhere the case counts.
        path=Path(str(SONG).upper()) if os.name == "nt" else SONG,
        plex_artist="the example  band",
        expected_album_artist="EXAMPLE BAND",
        message=notes[SONG].message,
        kept_at=datetime(2026, 12, 22, tzinfo=UTC),
    )
    assert set(followup_notes(result, (SONG, OTHER), (kept,))) == {OTHER}
    # A kept artist is not a failure of the whole scope.
    assert followup_notes(_result(_mismatch()), (SONG,), (kept,)) == {}
    # Another artist on either side asks again.
    renamed = kept.model_copy(update={"plex_artist": "Another Band"})
    assert set(followup_notes(result, (SONG,), (renamed,))) == {SONG}


def test_a_request_that_failed_for_the_whole_scope_names_every_file() -> None:
    notes = followup_notes({"status": "failed"}, (SONG, OTHER))

    assert set(notes) == {SONG, OTHER}
    assert all(note.steps == ("synchronize",) for note in notes.values())


def test_keep_and_reopen_round_trip_the_note() -> None:
    note = followup_notes(_result(_mismatch()), (SONG,))[SONG]
    document = PlexAttentionDocument(notes=(note.stored(),))
    now = datetime(2026, 12, 22, 8, tzinfo=UTC)

    kept_document, kept, skipped = plex_attention.keep_artists(
        document, {SONG: note}, (SONG, OTHER), now
    )
    assert kept == (SONG,)
    assert skipped == {OTHER: "This file does not wait in the Plex follow-up."}
    assert kept_document.notes == ()
    assert kept_document.kept[0].plex_artist == "The Example Band"

    reopened_document, reopened = plex_attention.reopen_artists(kept_document, (SONG,))
    assert reopened_document.kept == ()
    assert reopened == (note,)
    assert reopened_document.notes == (note.stored(),)

    other = replace(note, kind="not_in_plex", steps=("check_now",))
    _document, none, why = plex_attention.keep_artists(document, {SONG: other}, (SONG,), now)
    assert none == () and "another artist" in why[SONG]


# -- the stored documents ------------------------------------------------------------------------


def test_the_notes_live_beside_the_followup_and_never_change_its_document(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    profile = "c" * 64
    scope = PlexFollowUpScope(paths=(SONG,), scan_required=False)
    PlexFollowUpRepository(factory).save(profile, PlexFollowUpCheckpoint(failed=scope))
    note = followup_notes(_result(_mismatch()), (SONG,))[SONG].stored()
    attention = PlexAttentionRepository(factory)
    attention.save(profile, PlexAttentionDocument(notes=(note,)))

    with factory() as session:
        keys = sorted(row.key for row in session.query(AppSettingModel).all())
        followup = session.get(AppSettingModel, f"plex-followup-{profile[:48]}")
    assert f"plex-attention-{profile[:49]}" in keys
    assert followup is not None and "message" not in json.loads(followup.value)["failed"]
    assert attention.load(profile) == PlexAttentionDocument(notes=(note,))
    assert all(len(key) <= 64 for key in keys)

    def keep(
        state: PlexFollowUpCheckpoint, document: PlexAttentionDocument
    ) -> tuple[PlexFollowUpCheckpoint, PlexAttentionDocument]:
        return state.model_copy(update={"failed": None}), document.model_copy(update={"notes": ()})

    attention.update_with_followup(profile, keep)
    assert PlexFollowUpRepository(factory).load(profile) is None
    assert attention.load(profile) is None


@pytest.mark.parametrize(
    "value",
    (
        '{"path":"relative.mp3","kind":"different","message":"x"}',
        '{"path":"C:/m.mp3","kind":"Different!","message":"x"}',
        '{"path":"C:/m.mp3","kind":"different","message":"x","steps":["delete_file"]}',
        '{"path":"C:/m.mp3","kind":"different","message":"x","confirmation_id":"invented"}',
    ),
)
def test_a_stored_note_refuses_invalid_paths_kinds_steps_or_authority(value: str) -> None:
    with pytest.raises(ValueError):
        PlexAttentionNote.model_validate_json(value, strict=True)


def test_the_server_followup_keeps_the_reason_and_honours_a_kept_artist(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    settings = _automatic_settings()
    profile = automatic_plex_profile(settings)
    assert profile is not None
    service: Any = type(
        "Service", (), {"session_factory": factory, "_settings": lambda _self: settings}
    )()
    scope = PlexFollowUpScope(paths=(SONG, OTHER), scan_required=False)

    nightly.save_server_followup_result(service, scope, _result(_mismatch()))
    state = PlexFollowUpRepository(factory).load(profile)
    assert state is not None and state.failed is not None and state.failed.paths == (SONG,)
    stored = PlexAttentionRepository(factory).load(profile)
    assert stored is not None and [note.path for note in stored.notes] == [SONG]
    assert "Invented Song.mp3" in stored.notes[0].message

    def keep(
        state: PlexFollowUpCheckpoint, document: PlexAttentionDocument
    ) -> tuple[PlexFollowUpCheckpoint, PlexAttentionDocument]:
        updated, _kept, _skipped = plex_attention.keep_artists(
            document,
            {SONG: plex_attention.AttentionNote.of(document.notes[0])},
            (SONG,),
            datetime.now(UTC),
        )
        return state.model_copy(update={"failed": None}), updated

    PlexAttentionRepository(factory).update_with_followup(profile, keep)
    nightly.save_server_followup_result(service, scope, _result(_mismatch()))
    assert PlexFollowUpRepository(factory).load(profile) is None
    after = PlexAttentionRepository(factory).load(profile)
    assert after is not None and after.notes == () and len(after.kept) == 1


# -- plex.followup.* on every interface ---------------------------------------------------------


def _automatic_settings() -> UserSettings:
    return UserSettings(
        plex_enabled=True,
        plex_sync_mode="automatic",
        plex_library_key="1",
        plex_server_url="http://127.0.0.1:32400",
        plex_windows_root=str(MUSIC),
        plex_server_root="/music",
        plex_credential_ref="keyring:beatneat/plex",
    )


def _open_service(base: Path) -> tuple[AutomationService, str]:
    service = AutomationService.open(AppPaths.from_base(base))
    with service.session_factory.begin() as session:
        repository = UserSettingsRepository(session)
        repository.save(
            repository.load().model_copy(update=_automatic_settings().model_dump(include=_KEYS))
        )
    profile = automatic_plex_profile(service._settings())
    assert profile is not None
    note = followup_notes(_result(_mismatch()), (SONG,))[SONG]
    PlexFollowUpRepository(service.session_factory).save(
        profile,
        PlexFollowUpCheckpoint(
            failed=PlexFollowUpScope(paths=(SONG,), scan_required=False),
            nightly_retries=(
                PlexNightlyRetry(
                    path=SONG,
                    window=datetime(2026, 12, 21).date(),
                    attempts=1,
                    reason=note.message[:300],
                ),
            ),
        ),
    )
    PlexAttentionRepository(service.session_factory).save(
        profile, PlexAttentionDocument(notes=(note.stored(),))
    )
    return service, note.message


_KEYS = {
    "plex_enabled",
    "plex_sync_mode",
    "plex_library_key",
    "plex_server_url",
    "plex_windows_root",
    "plex_server_root",
    "plex_credential_ref",
}


def test_every_interface_reports_the_same_reason_and_keep_and_undo_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    base = tmp_path / "app"
    service, message = _open_service(base)
    try:
        listed = service.invoke("plex.followup.get", {})
        assert listed["status"] == "needs_you" and listed["needs_you_count"] == 1
        (entry,) = listed["needs_you"]
        assert entry == {
            "path": str(SONG),
            "kind": "plex_artist_mismatch",
            "message": message,
            "steps": ["review_tags", "keep_plex_artist"],
            "plex_artist": "The Example Band",
            "expected_album_artist": "Example Band",
            "overnight_checks": 1,
        }

        app = create_api_app(service, api_token="test-token")
        headers = {"Authorization": "Bearer test-token"}
        with TestClient(app) as client:
            assert client.get("/v1/plex/followup").status_code == 401
            http = client.get("/v1/plex/followup", headers=headers, params={"limit": 5}).json()
            refused = client.post(
                "/v1/plex/followup/keep-artist", json={"paths": []}, headers=headers
            )
        assert http["needs_you"][0]["message"] == message
        assert refused.status_code == 422

        async def through_mcp() -> dict[str, Any]:
            async with Client(create_mcp_server(service)) as client:
                tools = {tool.name: tool for tool in (await client.list_tools()).tools}
                assert tools["plex_followup_get"].annotations.read_only_hint is True
                assert tools["plex_followup_keep_artist"].annotations.read_only_hint is False
                result = await client.call_tool("plex_followup_get", {})
                return dict(result.structured_content or {})

        assert asyncio.run(through_mcp())["needs_you"][0]["message"] == message

        kept = service.invoke("plex.followup.keep_artist", {"paths": [str(SONG), str(OTHER)]})
        assert kept["status"] == "kept" and kept["kept"] == [str(SONG)]
        assert kept["skipped"] == [
            {"path": str(OTHER), "reason": "This file does not wait in the Plex follow-up."}
        ]
        assert kept["undo"] == {"operation": "plex.followup.reopen", "paths": [str(SONG)]}
        after = service.invoke("plex.followup.get", {})
        assert after["status"] == "clear" and after["needs_you"] == []
        assert after["kept"][0]["plex_artist"] == "The Example Band"
        assert after["kept"][0]["message"] == message
        rows = WorkflowActivityEventStore(service.session_factory).list_recent(limit=5)
        assert "Kept the artist Plex lists Invented Song.mp3 under" in rows[0].message
        assert "no file or Plex item changed" in rows[0].message
    finally:
        service.close()

    # The terminal reads the same words after a restart, and its Undo asks again.
    monkeypatch.setattr(
        AppPaths, "from_platform", classmethod(lambda cls: AppPaths.from_base(base))
    )
    assert (
        main(
            [
                "automation",
                "call",
                "plex.followup.reopen",
                "--input",
                json.dumps({"paths": [str(SONG)]}),
            ]
        )
        == 0
    )
    reopened = json.loads(capsys.readouterr().out)
    assert reopened["status"] == "reopened" and reopened["reopened"] == [str(SONG)]
    assert main(["automation", "call", "plex.followup.get", "--input", "{}"]) == 0
    terminal = json.loads(capsys.readouterr().out)
    assert terminal["needs_you"][0]["message"] == message
    assert terminal["kept"] == []


def test_without_an_automatic_plex_setup_there_is_no_followup(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        assert service.invoke("plex.followup.get", {})["status"] == "not_automatic"
        with pytest.raises(ValueError, match="not synchronized automatically"):
            service.invoke("plex.followup.keep_artist", {"paths": [str(SONG)]})
        with pytest.raises(ValueError, match="absolute"):
            service.invoke("plex.followup.reopen", {"paths": ["relative.mp3"]})
    finally:
        service.close()


# -- review fixes --------------------------------------------------------------------------------


def _kept(plex_artist: str = "The Example Band") -> PlexKeptArtist:
    return PlexKeptArtist(
        path=SONG,
        plex_artist=plex_artist,
        expected_album_artist="Example Band",
        message="kept",
        kept_at=datetime(2026, 12, 22, tzinfo=UTC),
    )


def test_a_kept_artist_answers_only_the_artist_not_a_later_difference_in_another_tag() -> None:
    titled = _result(_mismatch(also={"title": ["New Title", "Old Title"]}))
    (item,) = titled["attention_items"]
    assert item["other_fields"] == ["title"]
    assert item["steps"] == ["synchronize", "review_tags"]
    assert "Plex also differs in title" in item["message"]

    notes = followup_notes(titled, (SONG,), (_kept(),))
    assert notes[SONG].kind == "different"
    assert notes[SONG].steps == ("synchronize",)
    assert notes[SONG].message == (
        "Plex still differs in title for Invented Song.mp3 after the update was sent and "
        "checked again. Synchronize it again."
    )
    # Only the artist: kept. Another artist: asks again. Another file: not kept.
    assert followup_notes(_result(_mismatch()), (SONG,), (_kept(),)) == {}
    third = followup_notes(_result(_mismatch(plex_artist="Third Artist")), (SONG,), (_kept(),))
    assert third[SONG].kind == "plex_artist_mismatch"
    assert set(followup_notes(_result(_mismatch(path=OTHER)), (OTHER,), (_kept(),))) == {OTHER}


def test_keep_waits_while_plex_also_differs_in_another_tag() -> None:
    note = followup_notes(_result(_mismatch(also={"artwork": ["present", "missing"]})), (SONG,))[
        SONG
    ]
    assert note.other_fields == ("artwork",)
    assert not plex_attention.can_keep(note)

    document = PlexAttentionDocument(notes=(note.stored(),))
    _document, kept, skipped = plex_attention.keep_artists(
        document, {SONG: note}, (SONG,), datetime(2026, 12, 22, tzinfo=UTC)
    )
    assert kept == ()
    assert skipped[SONG] == "Plex also differs in artwork for this file: synchronize it first."
    assert plex_attention.AttentionNote.of(note.stored()) == note


@pytest.mark.parametrize(
    "reason", ("unmatch_rejected: HTTP 500", "container_membership_unavailable")
)
def test_an_artist_difference_back_in_the_same_words_offers_review_and_keep(reason: str) -> None:
    first = followup_notes(_result(_mismatch(reason)), (SONG,))[SONG]
    assert first.steps == ("synchronize", "review_tags", "keep_plex_artist")

    again = followup_notes(_result(_mismatch(reason)), (SONG,), (), {SONG: first})[SONG]
    assert again.steps == ("review_tags", "keep_plex_artist")
    assert again.message == first.message
    assert plex_attention.can_keep(again)
    # Stable on later tries; a different reason starts over.
    assert followup_notes(_result(_mismatch(reason)), (SONG,), (), {SONG: again})[SONG] == again
    other = followup_notes(
        _result(_mismatch("album_artist_not_authorized")), (SONG,), (), {SONG: first}
    )
    assert other[SONG].steps[0] == "synchronize"

    # Plex also differs in another tag: after one more comparison, Review is left.
    titled = _result(_mismatch(also={"title": ["New", "Old"]}))
    before = followup_notes(titled, (SONG,))[SONG]
    assert followup_notes(titled, (SONG,), (), {SONG: before})[SONG].steps == ("review_tags",)


def test_the_overnight_reason_is_cut_at_a_sentence_never_inside_one() -> None:
    message = followup_notes(_result(_mismatch()), (SONG,))[SONG].message
    long = f"{message} {message}"
    assert len(long) > 300

    (entry,) = settle_nightly_retries((), datetime(2026, 12, 22).date(), (SONG,), {SONG: long})
    assert len(entry.reason) <= 300
    assert entry.reason.endswith(".") and long.startswith(entry.reason)
    assert plex_attention.sentence_cut("short.", 300) == "short."
    assert plex_attention.sentence_cut("a" * 20 + " " + "b" * 20, 30).endswith("\u2026")
    assert len(plex_attention.sentence_cut("x" * 400, 300)) == 300


def test_the_server_overnight_row_carries_the_whole_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _automatic_settings().model_copy(
        update={"overnight_measure_start": "22:00", "overnight_measure_end": "03:00"}
    )
    profile = automatic_plex_profile(settings)
    assert profile is not None
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "Mixed" / "Invented Song.mp3"
    repository = PlexFollowUpRepository(factory)
    repository.save(
        profile,
        PlexFollowUpCheckpoint(failed=PlexFollowUpScope(paths=(song,), scan_required=False)),
    )
    message = followup_notes(_result(_mismatch(path=song)), (song,))[song].message
    long = f"{message} {message}"

    def execute(_paths: list[Path], **_options: Any) -> dict[str, Any]:
        return {"attention_items": [{"path": str(song), "message": long}], "attention_count": 1}

    service = type(
        "Service",
        (),
        {
            "session_factory": factory,
            "writer_lease": type("Lease", (), {"held": True})(),
            "_settings": lambda _self: settings,
            "_update_checks_paused": lambda _self: False,
            "preview_plex_sync": lambda _self, _paths, **_o: {"confirmation_id": "previewed"},
            "execute_plex_sync": lambda _self, paths, **o: execute(paths, **o),
        },
    )()
    service.activity = type(
        "Activity",
        (),
        {
            # Asked without the background tag read (include_background=False).
            "activities_in_flight": lambda _self, **_options: 0,
            "track": lambda _self, *_a, **_k: __import__("contextlib").nullcontext(),
        },
    )()
    monkeypatch.setattr(
        nightly, "probe_nightly_plex", lambda _service, _previous: PlexNightlyProbe("50", 1, ())
    )
    monkeypatch.setattr(
        nightly,
        "automatic_targets",
        lambda _sf, _settings, paths, pending, _projections: AutomaticTargets(paths, pending, 0, 0),
    )
    night = datetime(2026, 12, 8, 23, tzinfo=UTC)
    for day in (8, 9, 10):
        monitor = nightly.ServerPlexNightlyCheck(service, now=lambda d=day: night.replace(day=d))
        assert monitor.step() == {"status": "Overnight Plex check complete"}

    saved = repository.load(profile)
    assert saved is not None and saved.nightly_retries[0].attempts == 3
    assert len(saved.nightly_retries[0].reason) <= 300
    rows = WorkflowActivityEventStore(factory).list_recent(limit=10)
    escalated = [row for row in rows if "three overnight checks" in row.message]
    assert [row.message for row in escalated] == [
        f"Plex needs you after three overnight checks. {long}"
    ]


def test_more_than_one_plex_item_or_another_path_each_say_their_own_reason() -> None:
    path = "/music/Mixed/Invented Song.mp3"
    first = PlexTrack("41", path, "Song", "Artist", "Album", "1999", True)
    second = PlexTrack("42", path, "Song", "Artist", "Album", "1999", True)
    ambiguous: set[str] = set()
    assert _resolve_track_matches([path], [first, second], ambiguous=ambiguous) == {}
    assert ambiguous == {path}

    class TwoItems(PlexClient):
        def list_tracks(self, *_args: Any, **_kwargs: Any) -> tuple[PlexTrack, ...]:
            return (first, second)

    found: set[str] = set()
    client = TwoItems("http://127.0.0.1:32400")
    assert (
        client.list_tracks_for_paths(
            "1",
            path_titles={path: "Song"},
            allow_catalog_fallback=False,
            group_by_folder=False,
            ambiguous=found,
        )
        == ()
    )
    assert found == {path}

    items = AutomationService._plex_attention_items(
        {
            "items": [
                {
                    "source_path": str(MUSIC / "a.mp3"),
                    "status": "not_in_plex",
                    "plex_match": "none",
                },
                {
                    "source_path": str(MUSIC / "b.mp3"),
                    "status": "not_in_plex",
                    "plex_match": "several",
                },
                {
                    "source_path": str(MUSIC / "c.mp3"),
                    "status": "not_in_plex",
                    "plex_match": "other_path",
                },
            ]
        }
    )
    by_name = {Path(item["path"]).name: item for item in items}
    assert by_name["a.mp3"]["steps"] == ["check_now", "plex_settings"]
    assert "has no item" in by_name["a.mp3"]["message"]
    assert by_name["b.mp3"]["kind"] == "several_plex_items"
    assert by_name["b.mp3"]["steps"] == ["synchronize"]
    assert "more than one item for b.mp3" in by_name["b.mp3"]["message"]
    assert by_name["c.mp3"]["kind"] == "other_plex_path"
    assert by_name["c.mp3"]["steps"] == ["plex_settings", "synchronize"]
    assert "another file path" in by_name["c.mp3"]["message"]
    notes = followup_notes(
        {"attention_items": items, "attention_count": 3},
        (MUSIC / "a.mp3", MUSIC / "b.mp3", MUSIC / "c.mp3"),
    )
    assert sorted(note.kind for note in notes.values()) == [
        "not_in_plex",
        "other_plex_path",
        "several_plex_items",
    ]


def test_the_comparison_says_which_plex_match_a_file_lacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from beatneat.application.plex_integration import PlexMetadataComparison

    service = AutomationService.open(AppPaths.from_base(tmp_path / "plex-match"))
    names = ("Twice.mp3", "Elsewhere.mp3", "Missing.mp3")
    paths = [tmp_path / name for name in names]
    records = [
        SimpleNamespace(
            path=path,
            title=path.stem,
            artist="Artist",
            album_artist=None,
            album="Album",
            date="2000",
            year=2000,
            artwork_count=0,
            status="ok",
        )
        for path in paths
    ]

    class Client:
        def list_tracks(self, *_args: object, **_kwargs: object) -> tuple[PlexTrack, ...]:
            return ()

        def list_tracks_for_paths(self, *_args: object, **kwargs: Any) -> tuple[PlexTrack, ...]:
            kwargs["ambiguous"].add("/music/Twice.mp3")
            # Plex returns an item for Elsewhere.mp3 whose path is another file's.
            return (
                PlexTrack(
                    "7",
                    "/music/Other/Elsewhere.mp3",
                    "Elsewhere",
                    "Artist",
                    "Album",
                    "2000",
                    False,
                    matched_path="/music/Elsewhere.mp3",
                ),
            )

        def compare(self, **values: Any) -> PlexMetadataComparison:
            return PlexClient("http://127.0.0.1:32400").compare(**values)

    settings = UserSettings(
        plex_enabled=True,
        plex_credential_ref="keyring:synthetic",
        plex_library_key="1",
        plex_windows_root=str(tmp_path),
        plex_server_root="/music",
    )
    mapper = SimpleNamespace(to_plex=lambda path: f"/music/{Path(path).name}")
    monkeypatch.setattr(service, "_inventory_records", lambda *_args, **_kwargs: records)
    monkeypatch.setattr(service, "_configured_plex", lambda **_kw: (settings, Client(), mapper))
    try:
        result = service.compare_plex(
            paths, verify_artwork_content=False, allow_artist_aliases=False
        )
    finally:
        service.close()

    by_name = {Path(item["source_path"]).name: item for item in result["items"]}
    assert {name: by_name[name]["status"] for name in names} == dict.fromkeys(names, "not_in_plex")
    assert {name: by_name[name]["plex_match"] for name in names} == {
        "Twice.mp3": "several",
        "Elsewhere.mp3": "other_path",
        "Missing.mp3": "none",
    }


_NOTES_KEY = "plex-attention-" + "d" * 49
_PROFILE = "d" * 64


def _store(factory: Any, value: str) -> None:
    with factory.begin() as session:
        session.merge(AppSettingModel(key=_NOTES_KEY, value=value, updated_at=datetime.now(UTC)))


def _stored_value(factory: Any) -> str | None:
    with factory() as session:
        row = session.get(AppSettingModel, _NOTES_KEY)
        return None if row is None else row.value


def _kept_entry(**extra: Any) -> dict[str, Any]:
    return {
        "path": str(SONG),
        "plex_artist": "The Example Band",
        "expected_album_artist": "Example Band",
        "message": "kept",
        "kept_at": "2026-12-22T08:00:00Z",
        **extra,
    }


def _note_entry(**extra: Any) -> dict[str, Any]:
    return {"path": str(OTHER), "kind": "different", "message": "Plex differs.", **extra}


def _followup_state() -> PlexFollowUpCheckpoint:
    return PlexFollowUpCheckpoint(failed=PlexFollowUpScope(paths=(SONG,), scan_required=False))


def test_damaged_notes_json_is_replaced_not_a_failed_save(tmp_path: Path) -> None:
    from beatneat.ui.plex_sync_controller import _save_followup

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    note = followup_notes(_result(_mismatch()), (SONG,))[SONG]
    state = _followup_state()
    for damaged in ("{not json", "[]", json.dumps({"version": "one", "kept": []})):
        _store(factory, damaged)
        assert PlexAttentionRepository(factory).load(_PROFILE) is None

        _save_followup(factory, _PROFILE, state, {SONG: note})

        stored = PlexAttentionRepository(factory).load(_PROFILE)
        assert stored is not None and stored.notes == (note.stored(),)
        assert PlexFollowUpRepository(factory).load(_PROFILE) == state

    # Keep through the server's operation replaces a damaged document too.
    _store(factory, "{not json")
    PlexAttentionRepository(factory).update_with_followup(
        _PROFILE, lambda current, document: (current, document)
    )
    assert _stored_value(factory) is None

    # Unchanged notes are not written again (None): the stored ones stay as they are.
    PlexAttentionRepository(factory).save(_PROFILE, PlexAttentionDocument(notes=(note.stored(),)))
    _save_followup(factory, _PROFILE, state, None)
    assert PlexAttentionRepository(factory).load(_PROFILE) == PlexAttentionDocument(
        notes=(note.stored(),)
    )


@pytest.mark.parametrize(
    "document",
    (
        # A kept entry with a field this version does not know.
        {"version": 1, "notes": [_note_entry()], "kept": [_kept_entry(source="plex")]},
        # One note that cannot be read (and one that can).
        {
            "version": 1,
            "notes": [_note_entry(), _note_entry(kind="Not A Kind!")],
            "kept": [_kept_entry()],
        },
        # A kept entry that cannot be read beside one that can, and an unknown top-level field.
        {
            "version": 1,
            "notes": [],
            "kept": [_kept_entry(path="relative.mp3"), _kept_entry()],
            "extra": True,
        },
    ),
)
def test_kept_artists_survive_a_note_or_field_this_version_cannot_read(
    tmp_path: Path, document: dict[str, Any]
) -> None:
    from beatneat.ui.plex_sync_controller import _save_followup

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    repository = PlexAttentionRepository(factory)
    paths_kept = [(SONG, "The Example Band")]

    def kept(found: PlexAttentionDocument | None) -> list[tuple[Path, str]]:
        assert found is not None
        return [(entry.path, entry.plex_artist) for entry in found.kept]

    _store(factory, json.dumps(document))
    assert kept(repository.load(_PROFILE)) == paths_kept

    # The desktop's save with changed notes.
    note = followup_notes(_result(_mismatch(path=OTHER)), (OTHER,))[OTHER]
    _save_followup(factory, _PROFILE, _followup_state(), {OTHER: note})
    assert kept(repository.load(_PROFILE)) == paths_kept

    # A server sync's notes (``update``), and Keep or Undo (``update_with_followup``).
    _store(factory, json.dumps(document))
    nightly_notes = {OTHER: note}
    repository.update(
        _PROFILE, lambda current: plex_attention.replace_notes(current, (OTHER,), nightly_notes)
    )
    assert kept(repository.load(_PROFILE)) == paths_kept
    _store(factory, json.dumps(document))
    repository.update_with_followup(
        _PROFILE,
        lambda state, current: (state, current.model_copy(update={"notes": ()})),
    )
    assert kept(repository.load(_PROFILE)) == paths_kept


def test_a_later_versions_notes_are_read_but_never_overwritten(tmp_path: Path) -> None:
    from beatneat.ui.plex_sync_controller import _save_followup

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    repository = PlexAttentionRepository(factory)
    newer = json.dumps(
        {
            "version": 2,
            "notes": [_note_entry(severity="high")],
            "kept": [_kept_entry(decided_by="person")],
            "history": [],
        }
    )
    _store(factory, newer)

    # Read as far as it can be: the Keep decisions still hold in this version.
    read = repository.load(_PROFILE)
    assert read is not None and [entry.plex_artist for entry in read.kept] == ["The Example Band"]
    assert followup_notes(_result(_mismatch()), (SONG,), read.kept) == {}

    # The desktop's save with changed notes: the follow-up is saved, the notes are not touched.
    note = followup_notes(_result(_mismatch(path=OTHER)), (OTHER,))[OTHER]
    state = _followup_state()
    _save_followup(factory, _PROFILE, state, {OTHER: note})
    assert PlexFollowUpRepository(factory).load(_PROFILE) == state
    assert _stored_value(factory) == newer

    # A server sync's notes, unchanged or changed: left as they are.
    assert repository.update(_PROFILE, lambda current: current) is False
    assert (
        repository.update(
            _PROFILE, lambda current: plex_attention.replace_notes(current, (OTHER,), {OTHER: note})
        )
        is False
    )
    assert _stored_value(factory) == newer

    # Keep or Undo through the server is refused as a whole: nothing half done.
    with pytest.raises(ValueError, match="later BeatNeat version"):
        repository.update_with_followup(
            _PROFILE,
            lambda current, document: (
                current.model_copy(update={"failed": None}),
                document.model_copy(update={"kept": ()}),
            ),
        )
    assert PlexFollowUpRepository(factory).load(_PROFILE) == state
    assert _stored_value(factory) == newer
    # A follow-up change that leaves the notes alone is still saved.
    repository.update_with_followup(
        _PROFILE, lambda current, document: (current.model_copy(update={"failed": None}), document)
    )
    assert PlexFollowUpRepository(factory).load(_PROFILE) is None
    assert _stored_value(factory) == newer
