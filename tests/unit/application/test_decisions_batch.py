from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat.application.evidence_confidence import FIELDS, EvidenceConfidence
from beatneat.application.hard_track_evidence import CatalogSong, first_edition_date_suggestion
from beatneat.application.manifest_schedule import ScheduleSettings, decide
from beatneat.application.marker_names import plain_summary
from beatneat.config import UserSettings
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.filesystem.discovery import discover_media_entries


def test_apple_year_cannot_displace_a_dated_proposal() -> None:
    proposal = SimpleNamespace(
        title="Song",
        artist="Example Act",
        album="Example Album",
        original_release_date="1985",
        release_date=None,
    )
    songs = [
        CatalogSong(
            "Apple Music catalog", "Song", "Example Act", "Example Album", "1982", 180.0, None
        )
    ]
    assert first_edition_date_suggestion(proposal, songs) is None
    proposal.original_release_date = None
    assert first_edition_date_suggestion(proposal, songs).date == "1982"


def test_threshold_is_reapplied_to_saved_evidence_and_caps_unsupported_fields() -> None:
    values = {field: 0.93 for field in FIELDS}
    supports = {field: ("fingerprint", "musicbrainz") for field in FIELDS}
    supports["date"] = ("musicbrainz",)
    confidence = EvidenceConfidence(values, supports, {field: () for field in FIELDS}, "test")
    stored = EvidenceConfidence.from_json(confidence.json())
    assert stored is not None
    adjusted = stored.with_threshold(90)
    assert adjusted.is_confident("song") and adjusted.is_confident("album")
    assert not adjusted.is_confident("date") and adjusted.overall == 0.89


def test_missed_weekly_check_uses_first_local_time_after_restart() -> None:
    settings = ScheduleSettings()
    last = datetime(2026, 11, 15, 3)
    restarted = datetime(2026, 11, 23, 14)
    catchup = datetime(2026, 11, 24, 3)
    assert not decide(settings, last, restarted, started_at=restarted).due
    result = decide(settings, last, catchup, started_at=restarted)
    assert result.due and result.scheduled_for == datetime(2026, 11, 22, 3)


def test_manifest_catchup_keeps_the_local_hour_when_the_clock_changes() -> None:
    standard = timezone(timedelta(hours=-6))
    daylight = timezone(timedelta(hours=-5))
    settings = ScheduleSettings("weekly", "friday", "03:00")
    restarted = datetime(2026, 3, 7, 12, tzinfo=standard)
    first_clock = datetime(2026, 3, 8, 3, tzinfo=daylight)
    last = datetime(2026, 2, 27, 3, tzinfo=standard)
    assert decide(settings, last, first_clock, started_at=restarted).due

    # The recorded Friday remains handled when the local time zone moves back an hour.
    last = datetime(2026, 10, 30, 3, tzinfo=daylight)
    restarted = datetime(2026, 11, 1, 2, 30, tzinfo=standard)
    first_clock = datetime(2026, 11, 1, 3, tzinfo=standard)
    assert not decide(settings, last, first_clock, started_at=restarted).due


@pytest.mark.parametrize("lanes", [1, 3])
def test_hidden_folder_option_never_includes_hidden_files(tmp_path: Path, lanes: int) -> None:
    hidden = tmp_path / ".collection"
    hidden.mkdir()
    (hidden / "sample.mp3").touch()
    (hidden / ".sample.mp3").touch()
    scope = OperationScope((ScanRoot(tmp_path),))
    assert list(discover_media_entries(scope, listing_lanes=lanes)) == []
    selected = discover_media_entries(scope, listing_lanes=lanes, include_hidden_folders=True)
    assert [path for path, _ in selected] == [hidden / "sample.mp3"]


@pytest.mark.parametrize(
    "code, label",
    [
        ("duration_mismatch", "Length mismatch"),
        ("twin_conflict", "Conflicting duplicate copy"),
        ("identity_conflict_fingerprint", "Fingerprint identifies a different recording"),
        ("identity_risk_fingerprint", "Fingerprint match needs review"),
        ("track_position_ambiguous", "Track position is unclear"),
    ],
)
def test_finding_text_uses_plain_words(code: str, label: str) -> None:
    assert plain_summary(f"{code}: evidence") == f"{label}: evidence"


def test_decode_workers_support_32_and_keep_default() -> None:
    assert UserSettings().duplicate_copies_analysis_workers == 3
    assert (
        UserSettings(duplicate_copies_analysis_workers=32).duplicate_copies_analysis_workers == 32
    )


def test_legacy_profile_keeps_this_machines_worker_count(tmp_path: Path) -> None:
    import json

    from beatneat.application import settings_profile

    service = settings_profile.SettingsProfileService()
    profile = tmp_path / "profile.json"
    service.export(UserSettings(duplicate_copies_analysis_workers=7), profile)
    document = json.loads(profile.read_text(encoding="utf-8"))
    assert document["schema"] == "mp3-cleaner-settings-profile-v119"
    assert "duplicate_copies_analysis_workers" not in document["settings"]
    assert "duplicate_copies_analysis_workers" in document["preserved_on_import"]

    document["schema"] = "mp3-cleaner-settings-profile-v82"
    document["settings"]["duplicate_copies_analysis_workers"] = 7
    for field in (
        settings_profile.V0838_PROFILE_FIELDS
        | settings_profile.V0839_PROFILE_FIELDS
        | settings_profile.V0840_PROFILE_FIELDS
        | settings_profile.V0841CXQ_PROFILE_FIELDS
        | settings_profile.V0842CXY_PROFILE_FIELDS
        | settings_profile.V0843_PROFILE_FIELDS
        | settings_profile.V0844_PROFILE_FIELDS
        | settings_profile.V0845LV_PROFILE_FIELDS
        | settings_profile.V0846TP_PROFILE_FIELDS
        | settings_profile.V0846DW_PROFILE_FIELDS
        | settings_profile.V0847GT_PROFILE_FIELDS
        | settings_profile.V0849TK_PROFILE_FIELDS
        | settings_profile.V0850PN_PROFILE_FIELDS
        | settings_profile.V0851SS_PROFILE_FIELDS
        | settings_profile.V0852_HOME_PROFILE_FIELDS
        | settings_profile.V0852_TOOLS_PROFILE_FIELDS
        | settings_profile.V0853_PROFILE_FIELDS
        | settings_profile.V0854_PROFILE_FIELDS
        | settings_profile.V0856_PROFILE_FIELDS
        | settings_profile.V0858_PROFILE_FIELDS
        | settings_profile.V0859_PROFILE_FIELDS
        | settings_profile.V0860_PROFILE_FIELDS
        | settings_profile.V0861_PROFILE_FIELDS
        | settings_profile.V0862_PROFILE_FIELDS
        | settings_profile.V0863_PROFILE_FIELDS
        | settings_profile.V0864_PROFILE_FIELDS
        | settings_profile.V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | settings_profile.V0910_PROFILE_FIELDS
        | settings_profile.V0920_PROFILE_FIELDS
        | settings_profile.V0940_PROFILE_FIELDS
        | settings_profile.V0950_PROFILE_FIELDS
        | settings_profile.V0960_PROFILE_FIELDS
        | settings_profile.V0980_PROFILE_FIELDS
        | settings_profile.V0990_PROFILE_FIELDS
        | settings_profile.V09100_PROFILE_FIELDS
        | settings_profile.V0911_PROFILE_FIELDS
        | settings_profile.V0913_PROFILE_FIELDS
    ):
        document["settings"].pop(field)
    document["preserved_on_import"] = [
        field
        for field in document["preserved_on_import"]
        if field
        not in (
            settings_profile.V0838CXA_MACHINE_LOCAL_FIELDS
            | settings_profile.V0838CXB_MACHINE_LOCAL_FIELDS
            | settings_profile.V0839_MACHINE_LOCAL_FIELDS
            | settings_profile.V0844CV_MACHINE_LOCAL_FIELDS
            | settings_profile.V0848MS_MACHINE_LOCAL_FIELDS
            | settings_profile.MOOD_MACHINE_LOCAL_FIELDS
            | settings_profile.LOCAL_REMOVAL_MACHINE_LOCAL_FIELDS
            | settings_profile.V0854_MACHINE_LOCAL_FIELDS
        )
    ]
    profile.write_text(json.dumps(document), encoding="utf-8")
    preview = service.preview_import(profile, UserSettings(duplicate_copies_analysis_workers=32))
    assert preview.settings.duplicate_copies_analysis_workers == 32


def test_plex_album_article_is_a_selectable_match() -> None:
    from beatneat.application.plex_check import album_titles_match

    assert album_titles_match("The Very Best", "Very Best", accept_article=True)
    assert not album_titles_match("The Very Best", "Very Best", accept_article=False)
    assert not album_titles_match("The Very Best", "A Very Best", accept_article=True)
    assert not album_titles_match("The Very Best", "Very Best Live", accept_article=True)


def test_cover_size_aggregate_joins_current_facts() -> None:
    from beatneat.application.library_analytics import _rows_cte
    from beatneat.db.analytics_expressions import KEY_EXPRESSIONS
    from beatneat.db.models import InventoryRecordModel

    ctx = SimpleNamespace(
        where=[],
        column=lambda name: KEY_EXPRESSIONS[name](InventoryRecordModel),
    )
    statement = str(_rows_cte(ctx, ["cover_size"], materialized=True).element)
    assert "LEFT OUTER JOIN cover_facts" in statement
    assert "cover_facts.facts_version" in statement
    assert "cover_facts.stale_at IS NULL" in statement


def test_plex_same_artist_id_accepts_a_different_credit(monkeypatch: pytest.MonkeyPatch) -> None:
    from beatneat.automation import plex_check_operations

    artist_id = "12345678-1234-1234-1234-123456789abc"
    monkeypatch.setattr(
        plex_check_operations,
        "read_musicbrainz_identifiers",
        lambda _path: SimpleNamespace(album_artist_ids=(artist_id,), artist_ids=()),
    )
    operation = plex_check_operations.PlexCheckOperations(SimpleNamespace())
    entry = {
        "path": "sample.mp3",
        "differences": {"album_artist": {"file": "Old Credit", "plex": "New Credit"}},
        "album_differences": {},
        "comparison_status": "different",
        "misfile": {"misfiled": True, "reason": "different_artist"},
        "plex": {"artist_rating_key": "19"},
    }
    operation._joint_credit_diagnoses(
        {"track": entry}, UserSettings(), plex_artist_ids={"19": (artist_id,)}
    )
    assert entry["comparison_status"] == "synchronized"
    assert entry["misfile"]["misfiled"] is False
    assert entry["credited_name"]["artist_id"] == artist_id
