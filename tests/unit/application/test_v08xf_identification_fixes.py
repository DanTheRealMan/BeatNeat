"""0.8.x (unreleased), part F: identification fixes from an intake of new files.

Example: 18 untagged video rips ("Artist - Title (Official Video).mp3") went through
``library.process``. AcoustID refused every lookup (HTTP 400 ``{"code": 4, "message": "invalid
API key"}``: the stored key had been overwritten), the files were then researched without a
fingerprint match and left "identified", so a later ``library.process`` never asked AcoustID
again (F1); every rejection failed one file at a time and told nobody (F3); and once the key was
fixed, 13 files conflicted with their correct fingerprint matches because their names carried
the upload's video labels (F2).
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text, update

from beatneat.application.identification_service import IdentificationService
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.proposal_quality import (
    assess_filename_proposal,
    explicit_filename_identity,
    filename_declares_variant,
    filename_title_hint,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import InventoryRecordModel, ProviderLookupJobModel
from beatneat.db.repositories import InventoryRepository
from beatneat.domain import upload_labels
from beatneat.domain.upload_labels import is_upload_label, without_upload_labels
from beatneat.providers.acoustid import (
    AcoustIdGateway,
    AcoustIdLookup,
    AcoustIdMatch,
    ProviderCredentialRejectedError,
    acoustid_error_reason,
)
from beatneat.providers.credential_health import CREDENTIALS, CredentialHealth
from beatneat.providers.http import (
    HttpRequest,
    HttpResponse,
    JsonHttpClient,
    ProviderHttpError,
    RateLimiter,
    keyed_provider_error_reason,
)
from beatneat.providers.musicbrainz import MusicBrainzRecording, MusicBrainzRelease

_NOW = datetime(2026, 11, 15, 7, 12, tzinfo=UTC)
_ACOUSTID_ID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
_RECORDING_ID = "4646efe0-1234-4234-9234-123456789abc"
_RELEASE_ID = "3d70b863-4321-4321-8321-cba987654321"
_KEY_REJECTED = json.dumps(
    {"status": "error", "error": {"code": 4, "message": "invalid API key"}}
).encode()


# ---- F2: the upload's video labels -----------------------------------------------------------


@pytest.mark.parametrize(
    ("stem", "expected"),
    [
        # Labels seen on such uploads, and their case variants.
        ("Alex Warren - EMERALD EYES (Official Video)", "Alex Warren - EMERALD EYES"),
        ("almost monday - no more regrets (official video)", "almost monday - no more regrets"),
        ("Goose - Good Times End Times (Official Music Video)", "Goose - Good Times End Times"),
        ("Shinedown - Three Six Five (Lyric Video)", "Shinedown - Three Six Five"),
        (
            "Muse - Hush (feat. Ellie Goulding) [Official Visualiser]",
            "Muse - Hush (feat. Ellie Goulding)",
        ),
        ("Cage The Elephant - Cold Cold Cold (Audio)", "Cage The Elephant - Cold Cold Cold"),
        ("Matt Maeson - Get Happy (Official Audio)", "Matt Maeson - Get Happy"),
        ("Soul Asylum - Black Gold (Official HD Video)", "Soul Asylum - Black Gold"),
        # (REMASTERED) is no upload label: it stays for the remaster rule that reads it.
        (
            "Aztec Camera - Oblivious (Official Video) (REMASTERED)",
            "Aztec Camera - Oblivious (REMASTERED)",
        ),
        ("Artist - Title_H264_AAC_360p", "Artist - Title"),
        ("Artist - Title (OFFICIAL VIDEO)", "Artist - Title"),
        ("Artist - Title (Official Video 2019) [HD]", "Artist - Title"),
        ("Artist - Title - Official Video", "Artist - Title"),
        ("Artist - Title 720p", "Artist - Title"),
        # Version markers are never stripped, also beside a label.
        ("Artist - Title (Live) (Official Video)", "Artist - Title (Live)"),
        ("Artist - Title (Live Video)", "Artist - Title (Live Video)"),
        ("Artist - Title (Acoustic) (Official Audio)", "Artist - Title (Acoustic)"),
        ("Artist - Title (Radio Edit) [Official Music Video]", "Artist - Title (Radio Edit)"),
        ("Artist - Title (Remix)", "Artist - Title (Remix)"),
        ("Artist - Title (Demo)", "Artist - Title (Demo)"),
        ("Artist - Title (Video Version)", "Artist - Title (Video Version)"),
        # A title's own words stay; a name that is only a label keeps it.
        ("Artist - Title HD", "Artist - Title HD"),
        ("Buggles - Video Killed the Radio Star", "Buggles - Video Killed the Radio Star"),
        # A title that is an upload word, or ends in a codec name, stays.
        ("India.Arie - Video", "India.Arie - Video"),
        ("Band - Magnum Opus", "Band - Magnum Opus"),
        ("Artist - Title - Lyric Video", "Artist - Title"),
        ("(Official Video)", "(Official Video)"),
        # Nothing removed: the name is returned exactly, its spacing included.
        ("Song(Remix)", "Song(Remix)"),
        ("Title  (Live)", "Title  (Live)"),
        ("Title ", "Title "),
        # Only the label's span goes; the rest keeps its own spacing.
        ("Artist - Title (Official Video) (Live)", "Artist - Title (Live)"),
        ("A - B(Official Video)", "A - B"),
    ],
)
def test_upload_labels_leave_the_name_and_its_version_markers(stem: str, expected: str) -> None:
    assert without_upload_labels(stem) == expected


def test_a_name_of_many_short_words_is_read_in_linear_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    possible_tail = upload_labels._POSSIBLE_CODEC_TAIL
    separators = upload_labels._TAIL_SEPARATOR
    strong_codec = upload_labels._STRONG_CODEC
    scanned = 0

    class CountedPrefilter:
        def search(self, stem: str):
            nonlocal scanned
            scanned += len(stem)
            return possible_tail.search(stem)

    class CountedSeparators:
        def finditer(self, stem: str):
            nonlocal scanned
            scanned += len(stem)
            return separators.finditer(stem)

    class CountedCodecWords:
        def match(self, word: str):
            nonlocal scanned
            scanned += len(word) + 1
            return strong_codec.match(word)

    monkeypatch.setattr(upload_labels, "_POSSIBLE_CODEC_TAIL", CountedPrefilter())
    monkeypatch.setattr(upload_labels, "_TAIL_SEPARATOR", CountedSeparators())
    monkeypatch.setattr(upload_labels, "_STRONG_CODEC", CountedCodecWords())

    # Count the text examined by the prefilter, separator and word patterns. A codec in the
    # middle forces the separator scan without making the tail removable.
    for prefix, word, terminator, count in (
        ("Title", ".a", "!", 60),
        ("Title H264 text", ".a", "!", 3000),
        ("Title H264 text", " a", "!", 3000),
        ("T H264 text", "_aac", "?", 2000),
        ("T H264 text", "_aac", "", 2000),
    ):
        scanned = 0
        short = prefix + word * (count // 2) + terminator
        assert without_upload_labels(short) == short
        short_scan = scanned

        scanned = 0
        long = prefix + word * count + terminator
        assert without_upload_labels(long) == long
        assert 0 < short_scan <= scanned <= 3 * short_scan


def test_a_label_is_only_upload_words_with_a_core_word() -> None:
    assert is_upload_label("Official Video")
    assert is_upload_label("official HD video")
    assert is_upload_label("Official")
    assert not is_upload_label("New")
    assert not is_upload_label("Live Video")
    assert not is_upload_label("Radio Edit")
    assert not is_upload_label("feat. Ellie Goulding")


@pytest.mark.parametrize(
    ("name", "artist", "title", "fingerprint_title", "fingerprint_artist"),
    [
        (
            "Alex Warren - EMERALD EYES (Official Video).mp3",
            "Alex Warren",
            "EMERALD EYES",
            "EMERALD EYES",
            "Alex Warren",
        ),
        (
            "Young The Giant - Evergreen (Official Music Video).mp3",
            "Young The Giant",
            "Evergreen",
            "Evergreen",
            "Young the Giant",
        ),
        (
            "Aztec Camera - Oblivious (Official Video) (REMASTERED).mp3",
            "Aztec Camera",
            "Oblivious",
            "Oblivious",
            "Aztec Camera",
        ),
        (
            "Muse - Hush (feat. Ellie Goulding) [Official Visualiser].mp3",
            "Muse",
            "Hush (feat. Ellie Goulding)",
            "Hush",
            "Muse feat. Ellie Goulding",
        ),
    ],
)
def test_the_intake_names_agree_with_their_fingerprint_matches(
    name: str, artist: str, title: str, fingerprint_title: str, fingerprint_artist: str
) -> None:
    path = Path("M:/Music/Unfiled") / name
    assert explicit_filename_identity(path) == (artist, title)
    assessment = assess_filename_proposal(path, title=fingerprint_title, artist=fingerprint_artist)
    assert assessment.state == "agrees"
    assert filename_title_hint(path) is not None
    assert "Official" not in (filename_title_hint(path) or "")


def test_version_markers_beside_a_label_still_declare_the_version() -> None:
    assert filename_declares_variant(Path("Band - Song (Live) (Official Video).mp3"))
    assert filename_declares_variant(Path("Band - Song (Radio Edit) [Official Music Video].mp3"))
    assert not filename_declares_variant(Path("Band - Song (Official Video).mp3"))
    # Another song still conflicts.
    assert (
        assess_filename_proposal(
            Path("Band - Song (Official Video).mp3"), title="Other Tune", artist="Band"
        ).state
        == "title_conflict"
    )


def _inventory(tmp_path: Path, name: str) -> tuple[Any, Path]:
    path = tmp_path / name
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory() as session:
        record = InventoryRepository(session).upsert_discovered_file(
            path=path, size_bytes=1234, modified_time_ns=5678, status="ok"
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=record.id,
            fingerprint_payload="fingerprint",
            duration_seconds=156,
            generated_at=_NOW,
        )
        session.commit()
    return factory, path


class _AcoustId:
    def __init__(self, error: BaseException | None = None) -> None:
        self.error = error
        self.calls = 0

    def lookup(
        self, *, fingerprint: str, duration_seconds: float, is_cancelled: object = None
    ) -> AcoustIdLookup:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return AcoustIdLookup(
            matches=(AcoustIdMatch(_ACOUSTID_ID, 0.95, (_RECORDING_ID,)),),
            retrieved_at=_NOW,
            from_cache=False,
        )


class _MusicBrainz:
    def recording(self, recording_id: str, *, is_cancelled: object = None) -> MusicBrainzRecording:
        return MusicBrainzRecording(
            recording_id=recording_id,
            title="EMERALD EYES",
            artist_credit="Alex Warren",
            duration_ms=157_000,
            releases=(
                MusicBrainzRelease(
                    release_id=_RELEASE_ID,
                    title="WILDCHILD",
                    date="2026-08-28",
                    country="US",
                    status="Official",
                    release_group_id="3d70b863-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                    release_group_title="WILDCHILD",
                    release_group_first_release_date="2026-08-28",
                    secondary_types=(),
                    primary_type="Album",
                    artist_credit="Alex Warren",
                ),
            ),
            retrieved_at=_NOW,
            from_cache=False,
        )


def test_a_video_rip_no_longer_conflicts_with_its_fingerprint_match(tmp_path: Path) -> None:
    factory, path = _inventory(tmp_path, "Alex Warren - EMERALD EYES (Official Video).mp3")
    outcome = IdentificationService(
        session_factory=factory, acoustid=_AcoustId(), musicbrainz=_MusicBrainz(), now=lambda: _NOW
    ).identify(path)
    assert "conflicted with the explicit" not in outcome.summary
    assert outcome.disposition == "review_required"
    assert outcome.candidate_count >= 1


# ---- F1 and F3: a rejected key -------------------------------------------------------------


def _response(status: int, body: bytes = b"") -> HttpResponse:
    return HttpResponse(status=status, headers={}, body=body)


def test_acoustid_errors_are_read_by_their_code() -> None:
    assert acoustid_error_reason(_response(400, _KEY_REJECTED)) == ("credential_rejected", 4)
    top_level = json.dumps({"code": 4, "message": "invalid API key"}).encode()
    assert acoustid_error_reason(_response(400, top_level)) == ("credential_rejected", 4)
    fingerprint = json.dumps({"error": {"code": 3, "message": "invalid fingerprint"}}).encode()
    assert acoustid_error_reason(_response(400, fingerprint)) == ("request_rejected", 3)
    quota = json.dumps({"error": {"code": 14, "message": "too many requests"}}).encode()
    assert acoustid_error_reason(_response(400, quota)) == ("rate_limited", 14)
    service = json.dumps({"error": {"code": 5, "message": "internal error"}}).encode()
    assert acoustid_error_reason(_response(400, service)) == ("provider_error", 5)
    assert acoustid_error_reason(_response(503)) == ("provider_error", None)
    assert acoustid_error_reason(_response(401)) == ("credential_rejected", None)
    assert keyed_provider_error_reason(_response(401)) == ("credential_rejected", None)
    assert keyed_provider_error_reason(_response(429)) == ("rate_limited", None)
    assert keyed_provider_error_reason(_response(404)) == (None, None)


class _Clock:
    def __init__(self) -> None:
        self.now = 10.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class _Transport:
    def __init__(self, response: HttpResponse) -> None:
        self.response = response
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        if 200 <= self.response.status < 300:
            return replace(self.response, final_url=request.url)
        return self.response


class _Credentials:
    def __init__(self, value: str, user_key: str = "fake-personal-key") -> None:
        self.value = value
        self.user_key = user_key

    def resolve(self, reference: str) -> str | None:
        if reference == "keyring:mp3-cleaner/acoustid-user":
            return self.user_key
        return self.value


def _gateway(
    tmp_path: Path, transport: _Transport, key: str, health: CredentialHealth | None = None
) -> tuple[AcoustIdGateway, Any]:
    from beatneat.application.provider_runtime import TransactionalProviderCache

    database = tmp_path / "inventory.sqlite3"
    factory = create_session_factory(create_database(database))
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1000, clock=(clock := _Clock())),
        clock=clock,
        error_reason=acoustid_error_reason,
    )
    cache = TransactionalProviderCache(factory)
    gateway = AcoustIdGateway(
        http_client=client,
        cache=cache,
        credentials=_Credentials(key),
        credential_reference="keyring:mp3-cleaner/acoustid",
        now=lambda: _NOW,
        credential_health=health,
    )
    return gateway, cache


def test_a_rejected_key_pauses_lookups_until_the_key_changes(tmp_path: Path) -> None:
    transport = _Transport(_response(400, _KEY_REJECTED))
    gateway, cache = _gateway(tmp_path, transport, "badkey0001")

    with pytest.raises(ProviderCredentialRejectedError, match="rejected the application API"):
        gateway.lookup(fingerprint="AQAA", duration_seconds=156)
    assert len(transport.requests) == 1
    # Paused: the next file asks AcoustID nothing.
    with pytest.raises(ProviderCredentialRejectedError, match="paused"):
        gateway.lookup(fingerprint="AQAB", duration_seconds=157)
    assert len(transport.requests) == 1
    snapshot = CREDENTIALS.snapshot(cache=cache)
    assert [item["provider"] for item in snapshot["rejected"]] == ["acoustid"]
    assert "AcoustID application API key > Change…" in snapshot["attention"][0]
    # The stored record names the reason and status, never the key.
    record = cache.get(provider="provider-credential", key="rejected-v1:acoustid")
    assert record is not None and record.payload["state"] == "rejected"
    assert "badkey0001" not in json.dumps(record.payload)
    assert record.payload["code"] == 4
    # A new key is asked at once, and its success ends the rejection everywhere.
    transport.response = _response(
        200,
        json.dumps(
            {"status": "ok", "results": [{"id": _ACOUSTID_ID, "score": 0.97, "recordings": []}]}
        ).encode(),
    )
    gateway._credentials = _Credentials("goodkey002")
    gateway.lookup(fingerprint="AQAC", duration_seconds=158)
    assert len(transport.requests) == 2
    assert CREDENTIALS.snapshot(cache=cache)["rejected"] == []
    stored = cache.get(provider="provider-credential", key="rejected-v1:acoustid")
    assert stored is not None and stored.payload["state"] == "accepted"


def test_another_process_tries_a_stored_rejection_once(tmp_path: Path) -> None:
    from beatneat.application.provider_runtime import TransactionalProviderCache

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    cache = TransactionalProviderCache(factory)
    first = CredentialHealth()
    first.rejected("acoustid", secret="badkey0001", reason="invalid API key", cache=cache)
    second = CredentialHealth()
    # The stored record alone: not paused (one probe), but owed lookups wait.
    assert not second.paused("acoustid", "badkey0001")
    assert not second.retry_ready("acoustid", "badkey0001", cache=cache)
    assert second.snapshot(cache=cache)["rejected"][0]["paused_here"] is False
    second.rejected("acoustid", secret="badkey0001", reason="invalid API key", cache=cache)
    assert second.paused("acoustid", "badkey0001")
    # A changed key in this process may be retried at once.
    assert second.retry_ready("acoustid", "goodkey002", cache=cache)
    # Storing a new key through Settings clears it everywhere.
    second.forget("acoustid", cache=cache)
    third = CredentialHealth()
    assert third.retry_ready("acoustid", "anykey0003", cache=cache)
    assert third.snapshot(cache=cache)["rejected"] == []


def test_a_rejected_personal_key_stays_private_and_a_replacement_retries(tmp_path: Path) -> None:
    transport = _Transport(
        _response(
            400,
            b'{"status":"error","error":{"code":6,"message":"bad-client fake-personal-key"}}',
        )
    )
    gateway, cache = _gateway(tmp_path, transport, "bad-client")
    with pytest.raises(ProviderCredentialRejectedError, match="AcoustID user API key"):
        gateway.lookup(fingerprint="AQAA", duration_seconds=156)
    with pytest.raises(ProviderCredentialRejectedError, match="AcoustID user API key"):
        gateway.lookup(fingerprint="AQAB", duration_seconds=157)
    assert len(transport.requests) == 1
    snapshot = json.dumps(CREDENTIALS.snapshot(cache=cache))
    assert "AcoustID user API key" in snapshot
    assert "bad-client" not in snapshot and "fake-personal-key" not in snapshot
    gateway._credentials = _Credentials("bad-client", "replacement-personal-key")
    transport.response = _response(200, b'{"status":"ok","results":[]}')
    gateway.lookup(fingerprint="AQAB", duration_seconds=157)
    assert len(transport.requests) == 2
    assert CREDENTIALS.snapshot(cache=cache)["rejected"] == []


def test_a_rejected_key_leaves_the_file_retryable(tmp_path: Path) -> None:
    factory, path = _inventory(tmp_path, "Train - Drive By (Official Music Video).mp3")
    rejection = ProviderCredentialRejectedError(
        "AcoustID rejected the stored key (invalid API key, AcoustID error 4). Lookups are "
        "paused until the key changes.",
        http_status=400,
    )
    outcome = IdentificationService(
        session_factory=factory,
        acoustid=_AcoustId(rejection),
        musicbrainz=_MusicBrainz(),
        now=lambda: _NOW,
    ).identify(path)
    assert outcome.disposition == "blocked"
    with factory() as session:
        record = InventoryRepository(session).get_by_path(path)
        job = session.execute(
            text("select status, last_http_status, last_error from provider_lookup_jobs")
        ).one()
        assert record is not None
        assert record.identification_state.value == "blocked"
        assert "rejected the stored key" in (record.unresolved_reason or "")
        assert job[0] == "blocked" and job[1] == 400 and job[2].endswith("[credential]")
        assert IdentificationWorkRepository(session).fingerprint_lookup_owed(record.id, now=_NOW)


def test_a_refused_request_is_terminal_for_its_file(tmp_path: Path) -> None:
    factory, path = _inventory(tmp_path, "Artist - Title.mp3")
    error = ProviderHttpError(
        "Provider returned HTTP 400.",
        status=400,
        retryable=False,
        failure_kind="http",
        provider_reason="request_rejected",
        provider_code=3,
    )
    outcome = IdentificationService(
        session_factory=factory,
        acoustid=_AcoustId(error),
        musicbrainz=_MusicBrainz(),
        now=lambda: _NOW,
    ).identify(path)
    assert outcome.disposition == "failed_terminal"
    assert "AcoustID error 3" in outcome.summary and outcome.summary.endswith("[request]")
    with factory() as session:
        record = InventoryRepository(session).get_by_path(path)
        assert record is not None
        assert not IdentificationWorkRepository(session).fingerprint_lookup_owed(
            record.id, now=_NOW
        )


@pytest.mark.parametrize(
    ("status", "error", "next_attempt", "owed"),
    [
        ("blocked", "AcoustID rejected the stored key ... [credential]", None, True),
        # No key configured, or a cancelled run: AcoustID was never asked.
        ("blocked", "AcoustID credential is unavailable or not configured.", None, False),
        (
            "blocked",
            "Identification was cancelled before provider enrichment completed.",
            None,
            False,
        ),
        ("failed_retryable", "AcoustID fingerprint lookup failed with HTTP 503 [http]", -60, True),
        ("failed_retryable", "AcoustID fingerprint lookup failed with HTTP 503 [http]", 600, False),
        # Before 0.8.x a rejected key was recorded as a terminal HTTP 400: owed once.
        ("failed_terminal", "AcoustID fingerprint lookup failed with HTTP 400 [http]", None, True),
        (
            "failed_terminal",
            "AcoustID refused this file's fingerprint lookup [request]",
            None,
            False,
        ),
        ("succeeded", None, None, False),
        ("no_match", None, None, False),
    ],
)
def test_which_lookups_are_owed(
    tmp_path: Path, status: str, error: str | None, next_attempt: int | None, owed: bool
) -> None:
    factory, path = _inventory(tmp_path, "Artist - Title.mp3")
    with factory() as session:
        record = InventoryRepository(session).get_by_path(path)
        assert record is not None
        work = IdentificationWorkRepository(session)
        job = work.enqueue_provider_lookup(
            fingerprint_id=record.current_fingerprint_id,
            provider="acoustid",
            lookup_kind="fingerprint",
            request_summary="AcoustID fingerprint lookup (credentials omitted)",
            now=_NOW,
        )
        session.execute(
            update(ProviderLookupJobModel)
            .where(ProviderLookupJobModel.id == job.id)
            .values(
                status=status,
                last_error=error,
                next_attempt_at=(
                    None if next_attempt is None else _NOW + timedelta(seconds=next_attempt)
                ),
            )
        )
        session.commit()
        assert work.fingerprint_lookup_owed(record.id, now=_NOW) is owed


class _NoFingerprint:
    def fingerprint_file(self, path: Path) -> object:
        raise AssertionError("not fingerprinted")


def test_the_next_process_asks_acoustid_again_once_it_can(tmp_path: Path) -> None:
    """The production path: AcoustID refused the key, Deep Research then left the record
    "identified" without a fingerprint match; the next pass must identify it again."""

    factory, path = _inventory(tmp_path, "Train - Drive By (Official Music Video).mp3")
    rejection = ProviderCredentialRejectedError("AcoustID rejected the stored key.")
    IdentificationService(
        session_factory=factory,
        acoustid=_AcoustId(rejection),
        musicbrainz=_MusicBrainz(),
        now=lambda: _NOW,
    ).identify(path)
    with factory.begin() as session:
        # What Deep Research's run left: "identified" (unresolved), provider state completed.
        session.execute(
            update(InventoryRecordModel).values(
                identification_state="unresolved", provider_lookup_state="completed"
            )
        )
    ready = {"value": False}
    service = LibraryProcessingService(
        session_factory=factory,
        fingerprint=_NoFingerprint(),  # type: ignore[arg-type]
        identification_factory=lambda: None,  # type: ignore[arg-type,return-value]
        deep_research_factory=lambda: None,  # type: ignore[arg-type,return-value]
        written_twins=lambda _record: None,
        fingerprint_lookup_ready=lambda: ready["value"],
    )
    with factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    assert record is not None
    # AcoustID cannot answer yet (the key is still the rejected one): no retry.
    assert not service._needs_identification(record)
    ready["value"] = True
    service._fingerprint_ready_checked = None
    assert service._needs_identification(record)
    # Without the readiness check (an older caller) nothing changes.
    plain = LibraryProcessingService(
        session_factory=factory,
        fingerprint=_NoFingerprint(),  # type: ignore[arg-type]
        identification_factory=lambda: None,  # type: ignore[arg-type,return-value]
        deep_research_factory=lambda: None,  # type: ignore[arg-type,return-value]
        written_twins=lambda _record: None,
    )
    assert not plain._needs_identification(record)
