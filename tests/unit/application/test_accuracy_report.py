"""The monthly accuracy report: its measures, the falls-behind rule, the schedule and a report
over synthetic decisions (temporary databases only)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text
from tests.accuracy_report_fixtures import NOW, Track, build_library

from beatneat.application import accuracy_report
from beatneat.application.accuracy_report import (
    MINIMUM_SAMPLE,
    Tally,
    build_report,
    decide_monthly,
    describe_schedule,
    falls_behind,
    latest_month_slot,
    next_month_slot,
    ordinal,
    report_schedule,
    status_of,
    wilson_interval,
)
from beatneat.application.evidence_confidence import CONFIDENT, default_model
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V0858_ACCURACY_PROFILE_FIELDS,
    V0858_PROFILE_FIELDS,
    V0859_PROFILE_FIELDS,
    V0860_PROFILE_FIELDS,
    V0861_PROFILE_FIELDS,
    V0862_PROFILE_FIELDS,
    V0863_PROFILE_FIELDS,
    V0864_PROFILE_FIELDS,
    V0865_PLEX_FOLLOWUP_PROFILE_FIELDS,
    V0910_PROFILE_FIELDS,
    V09100_PROFILE_FIELDS,
    V0911_PROFILE_FIELDS,
    V0913_PROFILE_FIELDS,
    V0920_PROFILE_FIELDS,
    V0940_PROFILE_FIELDS,
    V0950_PROFILE_FIELDS,
    V0960_PROFILE_FIELDS,
    V0980_PROFILE_FIELDS,
    V0990_PROFILE_FIELDS,
    SettingsProfileError,
    SettingsProfileService,
)
from beatneat.config import UserSettings

# -- the measures ---------------------------------------------------------------------------------


def test_the_wilson_interval_matches_the_published_values() -> None:
    low, high = wilson_interval(81, 100) or (0.0, 0.0)
    assert (round(low, 4), round(high, 4)) == (0.7222, 0.8749)
    low, high = wilson_interval(0, 10) or (1.0, 1.0)
    assert low == 0.0 and round(high, 4) == 0.2775
    low, high = wilson_interval(10, 10) or (0.0, 0.0)
    assert round(low, 4) == 0.7225 and round(high, 4) == 1.0
    assert wilson_interval(0, 0) is None
    with pytest.raises(ValueError):
        wilson_interval(11, 10)


def test_small_samples_are_too_few_to_judge_and_never_fall_behind() -> None:
    assert MINIMUM_SAMPLE == 30
    assert status_of(0, 29, target=0.95) == "too_few"
    assert status_of(29, 29, target=0.95) == "too_few"
    assert status_of(30, 30, target=0.95) == "on_target"
    assert not falls_behind(0, 29, target=0.95, rule="estimate_below")
    tally = Tally()
    for index in range(10):
        tally.add(index < 5, "kept" if index % 2 else "corrected")
    document = tally.document(target=0.95)
    assert document["count"] == 10 and document["right"] == 5
    assert document["kept"] + document["corrected"] == 5
    assert document["status"] == "too_few" and document["status_text"] == "Too few to judge"
    assert document["low"] is not None and document["high"] is not None


def test_the_falls_behind_rule_reads_the_upper_bound_by_default() -> None:
    target = CONFIDENT  # the calibration's target precision, read from the code
    assert target == 0.95
    # 85 of 100: even the top of the interval (about 0.91) is below 95 %.
    assert status_of(85, 100, target=target) == "behind"
    assert falls_behind(85, 100, target=target, rule="interval_below")
    # 93 of 100: the share is below, the interval reaches the target.
    assert status_of(93, 100, target=target) == "near"
    assert not falls_behind(93, 100, target=target, rule="interval_below")
    assert falls_behind(93, 100, target=target, rule="estimate_below")
    assert status_of(97, 100, target=target) == "on_target"
    assert not falls_behind(85, 100, target=target, rule="never")
    with pytest.raises(ValueError):
        falls_behind(85, 100, target=target, rule="sometimes")


# -- the schedule ---------------------------------------------------------------------------------

_LOCAL = timezone(timedelta(hours=-6))


def test_the_month_slots_are_the_first_at_four_including_across_the_year() -> None:
    settings = report_schedule(UserSettings())
    assert settings.schedule == "monthly" and settings.time == "04:00" and settings.day == "1"
    assert report_schedule(UserSettings(accuracy_report_schedule="off")).schedule == "off"
    now = datetime(2026, 1, 1, 3, 30, tzinfo=_LOCAL)
    assert latest_month_slot(settings, now) == datetime(2025, 12, 1, 4, tzinfo=_LOCAL)
    assert next_month_slot(settings, now) == datetime(2026, 1, 1, 4, tzinfo=_LOCAL)
    later = datetime(2026, 3, 17, 12, tzinfo=_LOCAL)
    assert latest_month_slot(settings, later) == datetime(2026, 3, 1, 4, tzinfo=_LOCAL)
    assert next_month_slot(settings, later) == datetime(2026, 4, 1, 4, tzinfo=_LOCAL)


def test_the_day_and_time_settings_move_the_slot() -> None:
    chosen = UserSettings(accuracy_report_day=28, accuracy_report_time="21:30")
    settings = report_schedule(chosen)
    assert (settings.day, settings.time) == ("28", "21:30")
    # Before the 28th's time: the slot is last month's 28th (February has one too).
    now = datetime(2026, 3, 28, 21, 0, tzinfo=_LOCAL)
    assert latest_month_slot(settings, now) == datetime(2026, 2, 28, 21, 30, tzinfo=_LOCAL)
    assert next_month_slot(settings, now) == datetime(2026, 3, 28, 21, 30, tzinfo=_LOCAL)
    later = datetime(2026, 12, 31, 8, tzinfo=_LOCAL)
    assert latest_month_slot(settings, later) == datetime(2026, 12, 28, 21, 30, tzinfo=_LOCAL)
    assert next_month_slot(settings, later) == datetime(2027, 1, 28, 21, 30, tzinfo=_LOCAL)
    due = decide_monthly(settings, None, datetime(2026, 3, 28, 21, 35, tzinfo=_LOCAL))
    assert due.due and due.scheduled_for == datetime(2026, 3, 28, 21, 30, tzinfo=_LOCAL)
    assert describe_schedule(chosen) == "Monthly, on the 28th at 21:30"
    assert describe_schedule(UserSettings()) == "Monthly, on the 1st at 04:00"
    assert describe_schedule(UserSettings(accuracy_report_schedule="off")) == "Off"
    assert [ordinal(day) for day in (1, 2, 3, 4, 11, 12, 13, 21, 22, 23)] == [
        "1st",
        "2nd",
        "3rd",
        "4th",
        "11th",
        "12th",
        "13th",
        "21st",
        "22nd",
        "23rd",
    ]
    for invalid in ({"accuracy_report_day": 0}, {"accuracy_report_day": 29}):
        with pytest.raises(ValueError):
            UserSettings(**invalid)  # type: ignore[arg-type]
    for invalid_time in ("4:00", "24:00", "04:60"):
        with pytest.raises(ValueError):
            UserSettings(accuracy_report_time=invalid_time)


def test_the_monthly_decision_waits_runs_and_catches_up_after_a_start() -> None:
    settings = report_schedule(UserSettings())
    off = report_schedule(UserSettings(accuracy_report_schedule="off"))
    first = datetime(2026, 12, 1, 4, 5, tzinfo=_LOCAL)
    assert decide_monthly(off, None, first).reason == "off"
    # The first of the month, minutes after the time: due.
    decision = decide_monthly(settings, None, first)
    assert decision.due and decision.scheduled_for == datetime(2026, 12, 1, 4, tzinfo=_LOCAL)
    # Handled: waits for January.
    waiting = decide_monthly(settings, decision.scheduled_for, first + timedelta(hours=1))
    assert not waiting.due and waiting.reason == "waiting"
    assert waiting.next_at == datetime(2027, 1, 1, 4, tzinfo=_LOCAL)
    # A new install mid-month starts with the next month (the current one is the baseline).
    baseline = decide_monthly(settings, None, datetime(2026, 12, 9, tzinfo=_LOCAL))
    assert baseline.skip and not baseline.due and baseline.reason == "baseline"
    # A month the server missed runs soon after it starts.
    started = datetime(2027, 1, 9, 9, tzinfo=_LOCAL)
    soon = decide_monthly(settings, decision.scheduled_for, started, started_at=started)
    assert not soon.due and soon.reason == "after_start_delay"
    caught_up = decide_monthly(
        settings, decision.scheduled_for, started + timedelta(minutes=11), started_at=started
    )
    assert caught_up.due and caught_up.reason == "missed_after_start"
    assert caught_up.scheduled_for == datetime(2027, 1, 1, 4, tzinfo=_LOCAL)


# -- the settings ---------------------------------------------------------------------------------


def test_the_report_settings_default_and_travel_with_profiles(tmp_path: Path) -> None:
    defaults = UserSettings()
    assert defaults.accuracy_report_schedule == "monthly"
    assert (defaults.accuracy_report_day, defaults.accuracy_report_time) == (1, "04:00")
    assert defaults.accuracy_report_window_days == 30
    assert defaults.accuracy_report_refit_rule == "interval_below"
    with pytest.raises(ValueError):
        UserSettings(accuracy_report_window_days=3)
    chosen = UserSettings(
        accuracy_report_schedule="off",
        accuracy_report_day=15,
        accuracy_report_time="22:15",
        accuracy_report_window_days=90,
        accuracy_report_refit_rule="estimate_below",
    )
    service = SettingsProfileService()
    path = tmp_path / "profile.json"
    service.export(chosen, path)
    content = json.loads(path.read_text(encoding="utf-8"))
    assert content["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    imported = service.preview_import(path, UserSettings()).settings
    assert (
        imported.accuracy_report_schedule,
        imported.accuracy_report_day,
        imported.accuracy_report_time,
        imported.accuracy_report_window_days,
        imported.accuracy_report_refit_rule,
    ) == ("off", 15, "22:15", 90, "estimate_below")
    # The report's settings are among v101's new portable fields (v101 holds others too, such
    # as the Mood playlist and Discogs style proposal switches), and each one travels.
    report_fields = {
        "accuracy_report_schedule",
        "accuracy_report_day",
        "accuracy_report_time",
        "accuracy_report_window_days",
        "accuracy_report_refit_rule",
    }
    assert report_fields == V0858_ACCURACY_PROFILE_FIELDS
    assert report_fields <= V0858_PROFILE_FIELDS
    assert report_fields <= set(content["settings"])
    # A v100 profile predates them: the receiving computer keeps its own values.
    content["schema"] = "mp3-cleaner-settings-profile-v100"
    content["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in content["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    for field in (
        V0858_PROFILE_FIELDS
        | V0859_PROFILE_FIELDS
        | V0860_PROFILE_FIELDS
        | V0861_PROFILE_FIELDS
        | V0862_PROFILE_FIELDS
        | V0863_PROFILE_FIELDS
        | V0864_PROFILE_FIELDS
        | V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | V0910_PROFILE_FIELDS
        | V0920_PROFILE_FIELDS
        | V0940_PROFILE_FIELDS
        | V0950_PROFILE_FIELDS
        | V0960_PROFILE_FIELDS
        | V0980_PROFILE_FIELDS
        | V0990_PROFILE_FIELDS
        | V09100_PROFILE_FIELDS
        | V0911_PROFILE_FIELDS
        | V0913_PROFILE_FIELDS
    ):
        del content["settings"][field]
    path.write_text(json.dumps(content), encoding="utf-8")
    kept = service.preview_import(path, chosen).settings
    assert (kept.accuracy_report_day, kept.accuracy_report_time) == (15, "22:15")
    assert kept.accuracy_report_window_days == 90
    assert kept.accuracy_report_refit_rule == "estimate_below"
    content["settings"]["accuracy_report_window_days"] = 60
    path.write_text(json.dumps(content), encoding="utf-8")
    with pytest.raises(SettingsProfileError):
        service.preview_import(path, chosen)


# -- a report over decisions ----------------------------------------------------------------------


def _report(factory: object, **overrides: object) -> dict[str, object]:
    arguments: dict[str, object] = {
        "window_days": 30,
        "threshold_percent": 95,
        "rule": "interval_below",
        "model": default_model(),
        "now": NOW,
    }
    arguments.update(overrides)
    report = build_report(factory, **arguments)  # type: ignore[arg-type]
    assert report is not None
    return report


def _fields(report: dict[str, object]) -> dict[str, dict[str, object]]:
    return {str(item["field"]): item for item in report["fields"]}  # type: ignore[attr-defined,index]


def test_a_report_counts_the_window_by_field_and_kind_and_suggests_a_refit(
    tmp_path: Path,
) -> None:
    tracks = [
        *(Track() for _ in range(26)),
        *(Track(outcome="title") for _ in range(4)),
        *(Track(outcome="date") for _ in range(3)),
        *(Track(outcome="kept") for _ in range(3)),
        Track(outcome="held"),
        Track(confident=False, outcome="title"),
        Track(confident=False),
        # Outside the 30-day window: not counted.
        *(Track(outcome="title", days_ago=45) for _ in range(5)),
    ]
    factory = build_library(tmp_path, tracks)
    seen: list[tuple[int, int]] = []
    report = _report(factory, progress=lambda done, total, _text: seen.append((done, total)))
    decisions = report["decisions"]
    assert decisions == {  # 36 confident + 2 others judged, the hold not
        "total": 39,
        "judged": 38,
        "accepted": 27,
        "kept": 3,
        "corrected": 8,
        "held": 1,
        "without_proposal": 0,
        "without_confidence": 0,
        "worked_out": 0,
    }
    assert seen[0] == (0, 39) and seen[-1] == (39, 39)
    confident = report["confident"]
    assert confident["count"] == 36 and confident["right"] == 26  # type: ignore[index]
    assert confident["kept"] == 3 and confident["corrected"] == 7  # type: ignore[index]
    assert confident["status"] == "behind"  # type: ignore[index]
    assert report["not_confident"]["count"] == 2  # type: ignore[index]
    assert report["target"] == 0.95 and report["model"] == default_model().name
    fields = _fields(report)
    assert set(fields) == {"title", "artist", "album", "date", "genre"}
    title = fields["title"]["confident"]
    # Title: the corrected titles and the kept tags were wrong; the corrected dates kept it.
    assert title["count"] == 36 and title["right"] == 29  # type: ignore[index]
    date = fields["date"]["confident"]
    # Date: judged when the answer has a year (kept tags here have none).
    assert date["count"] == 33 and date["right"] == 30  # type: ignore[index]
    # Genre: approved as proposed, or named by the corrected values (the kept tags name none).
    genre = fields["genre"]["confident"]
    assert genre["count"] == 33 and genre["right"] == 33  # type: ignore[index]
    kinds = {item["kind"]: item for item in report["kinds"]}  # type: ignore[attr-defined]
    assert {"fingerprint", "musicbrainz", "discogs"} <= set(kinds)
    assert kinds["discogs"]["label"] == "Discogs"
    assert kinds["discogs"]["confident"]["count"] == 36
    assert report["not_measured"][0]["field"] == "cover"  # type: ignore[index]
    assert report["falls_behind"] is True
    refit = report["refit"]
    assert refit["suggested"] is True  # type: ignore[index]
    assert refit["operation"] == "library.evidence_confidence.refit.preview"  # type: ignore[index]
    assert "below the 95 % target" in str(refit["reason"])  # type: ignore[index]
    # The rule "never" reports the same and suggests nothing.
    assert _report(factory, rule="never")["refit"]["suggested"] is False  # type: ignore[index]


def test_a_small_window_is_too_few_to_judge_and_the_report_is_stored(tmp_path: Path) -> None:
    factory = build_library(tmp_path, [Track(outcome="title") for _ in range(12)])
    settings = UserSettings(accuracy_report_window_days=30)
    result = accuracy_report.run_report(factory, settings, model=default_model(), now=NOW)
    assert result["stored"] is True
    report = result["report"]
    assert report["confident"]["status"] == "too_few"
    assert report["falls_behind"] is False and report["refit"]["suggested"] is False
    assert "too few to judge" in report["refit"]["reason"]
    latest = accuracy_report.latest_report(factory)
    assert latest["report"]["id"] == report["id"] and latest["reports"] == 1
    assert latest["refit"] is None and latest["last_refit"] is None
    history = accuracy_report.history(factory, limit=24)
    assert history["count"] == 1
    item = history["items"][0]
    assert (item["count"], item["right"], item["too_few"]) == (12, 0, True)
    assert item["low"] == 0.0 and item["high"] is not None
    # One compact row a report; no other table is written.
    with factory() as session:
        assert session.execute(text("SELECT COUNT(*) FROM accuracy_reports")).scalar_one() == 1
        assert (
            session.execute(text("SELECT COUNT(*) FROM evidence_confidence_models")).scalar_one()
            == 0
        )


def test_reports_keep_the_saved_minimum_that_each_run_used(tmp_path: Path) -> None:
    factory = build_library(tmp_path, [Track(outcome="title") for _ in range(12)])
    original = accuracy_report.run_report(factory, UserSettings(), model=default_model(), now=NOW)
    configured = accuracy_report.run_report(
        factory,
        UserSettings(accuracy_report_min_decisions=8),
        model=default_model(),
        now=NOW + timedelta(minutes=1),
    )
    assert original["report"]["minimum_sample"] == 30
    assert original["report"]["confident"]["status"] == "too_few"
    assert configured["report"]["minimum_sample"] == 8
    assert configured["report"]["confident"]["status"] == "behind"
    assert configured["report"]["fields"][0]["confident"]["status"] == "behind"
    assert configured["report"]["refit"]["suggested"] is True
    rows = accuracy_report.history(factory)["items"]
    assert [(row["minimum_sample"], row["too_few"]) for row in rows] == [(8, False), (30, True)]


def test_a_stop_stores_nothing_and_a_stored_suggestion_stands_until_the_model_changes(
    tmp_path: Path,
) -> None:
    factory = build_library(
        tmp_path, [*(Track() for _ in range(20)), *(Track(outcome="title") for _ in range(20))]
    )
    stopped = accuracy_report.run_report(
        factory, UserSettings(), model=default_model(), now=NOW, is_cancelled=lambda: True
    )
    assert stopped == {
        "stored": False,
        "stopped": True,
        "cancelled": True,
        "done": 0,
        "total": 40,
        "continue_note": "Stopped before it finished: nothing was stored.",
    }
    assert accuracy_report.latest_report(factory)["report"] is None
    result = accuracy_report.run_report(factory, UserSettings(), model=default_model(), now=NOW)
    assert result["report"]["refit"]["suggested"] is True
    pending = accuracy_report.read_pending_refit(factory)
    assert pending is not None and pending["count"] == 40 and pending["accuracy"] == 0.5
    # Another active model (a refit applied since): the suggestion no longer stands.
    with factory.begin() as session:
        session.execute(
            text(
                "INSERT INTO evidence_confidence_models (id, name, status, based_on, examples, "
                "document, metrics, created_at, applied_at, operation_id) VALUES (:id, 'other', "
                "'active', :based, 0, :document, '{}', :at, :at, :operation)"
            ),
            {
                "id": "a" * 32,
                "based": default_model().name,
                "document": json.dumps({**default_model().document(), "name": "other"}),
                "at": NOW.isoformat(),
                "operation": "b" * 32,
            },
        )
    assert accuracy_report.read_pending_refit(factory) is None


def test_proposals_stored_without_a_confidence_are_worked_out_by_the_model(tmp_path: Path) -> None:
    factory = build_library(tmp_path, [Track() for _ in range(5)], keep_stored_confidence=False)
    report = _report(factory)
    assert report["decisions"]["worked_out"] == 5  # type: ignore[index]
    assert report["decisions"]["judged"] == 5  # type: ignore[index]
    assert report["confident"]["count"] + report["not_confident"]["count"] == 5  # type: ignore[index]


def test_the_threshold_decides_the_confident_band_and_the_target(tmp_path: Path) -> None:
    factory = build_library(tmp_path, [Track() for _ in range(3)])
    # At 98 % the stored values (0.97 for the date) are not confident any more.
    report = _report(factory, threshold_percent=98)
    assert report["target"] == 0.98
    assert report["confident"]["count"] == 0 and report["not_confident"]["count"] == 3  # type: ignore[index]
    assert _fields(report)["title"]["confident"]["count"] == 3  # type: ignore[index]


def test_the_report_needs_a_valid_window_and_rule(tmp_path: Path) -> None:
    factory = build_library(tmp_path, [])
    with pytest.raises(ValueError):
        _report(factory, window_days=0)
    with pytest.raises(ValueError):
        _report(factory, rule="always")
    empty = _report(factory)
    assert empty["decisions"]["total"] == 0  # type: ignore[index]
    assert empty["confident"]["status"] == "too_few"  # type: ignore[index]
    assert empty["created_at"] == NOW.isoformat()
    assert datetime.fromisoformat(str(empty["since"])) == NOW - timedelta(days=30)
    assert NOW.tzinfo is UTC
