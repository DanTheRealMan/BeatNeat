"""The overnight measurement's window and decisions (0.8.64, application/overnight_measure)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from beatneat.application.overnight_measure import (
    OvernightSettings,
    OvernightStateStore,
    RunView,
    Step,
    clock_minutes,
    describe,
    kind_names,
    plan,
)
from beatneat.config import UserSettings

ZONE = timezone(timedelta(hours=-6))
NIGHTLY = OvernightSettings(enabled=True, start="02:00", end="06:30")
# Tempo and key alone, for the decisions about one kind's run.
TEMPO_ONLY = OvernightSettings(enabled=True, start="02:00", end="06:30", kinds=("tempo_key",))
WRITER = "host:1:aaaa"
OTHER = "host:2:bbbb"


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=ZONE)


def window(day: int) -> str:
    return f"2026-12-{day:02d}T02:00"


def test_a_new_installation_has_the_measurement_off_with_the_suggested_window() -> None:
    settings = UserSettings()
    assert settings.overnight_measure == "off"
    assert (settings.overnight_measure_start, settings.overnight_measure_end) == ("02:00", "06:30")
    assert settings.overnight_measure_tempo_key and settings.overnight_measure_mood
    schedule = OvernightSettings.of(settings, mood_available=True)
    assert not schedule.active
    assert describe(schedule) == "Off"
    with pytest.raises(ValueError):
        UserSettings(overnight_measure_start="02:15")


def test_mood_is_measured_only_with_the_add_on() -> None:
    settings = UserSettings(overnight_measure="nightly")
    assert OvernightSettings.of(settings, mood_available=False).kinds == ("tempo_key",)
    assert OvernightSettings.of(settings, mood_available=True).kinds == ("tempo_key", "mood")
    only_mood = UserSettings(overnight_measure="nightly", overnight_measure_tempo_key=False)
    assert OvernightSettings.of(only_mood, mood_available=True).kinds == ("mood",)
    assert not OvernightSettings.of(only_mood, mood_available=False).active
    assert kind_names(("tempo_key", "mood")) == "Mood, tempo and key"
    assert kind_names(("tempo_key",)) == "Tempo and key"


def test_the_window_and_the_next_start() -> None:
    assert clock_minutes("06:30") == 390
    with pytest.raises(ValueError):
        clock_minutes("06:15")
    assert NIGHTLY.window_containing(at(4, 3)) == at(4, 2)
    assert NIGHTLY.window_containing(at(4, 2)) == at(4, 2)
    assert NIGHTLY.window_containing(at(4, 6, 30)) is None
    assert NIGHTLY.window_containing(at(4, 1, 59)) is None
    assert NIGHTLY.next_start(at(4, 10)) == at(5, 2)
    assert NIGHTLY.next_start(at(4, 1)) == at(4, 2)
    assert describe(NIGHTLY) == "Nightly 02:00 to 06:30"
    late = OvernightSettings(enabled=True, start="22:00", end="02:00")
    assert late.window_containing(at(4, 23)) == at(4, 22)
    assert late.window_containing(at(5, 1, 30)) == at(4, 22)
    assert late.window_containing(at(5, 2)) is None
    same = OvernightSettings(enabled=True, start="03:00", end="03:00")
    assert not same.active and same.window_containing(at(4, 3)) is None
    assert describe(same).startswith("Off")


def test_the_window_start_starts_both_measurements_together() -> None:
    decision = plan(NIGHTLY, {}, {}, at(4, 2, 1), writer=WRITER)
    # Tempo and key first, so mood finds it running and takes its half of the read lanes.
    assert decision.steps == (Step("start", "tempo_key"), Step("start", "mood"))
    assert decision.reason == "window_start"
    assert decision.state["window"] == window(4)
    assert decision.state["started"] == {"tempo_key": window(4), "mood": window(4)}
    assert decision.window == at(4, 2)
    assert decision.next_start == at(5, 2)


def test_the_window_start_continues_the_paused_run_of_last_night() -> None:
    state = {
        "window": window(3),
        "ended": window(3),
        "writer": OTHER,
        "runs": {"tempo_key": "a" * 32},
        "started": {"tempo_key": window(3)},
    }
    # T1013d: last night's window end paused it (the schedule's own pause).
    runs = {"tempo_key": RunView("a" * 32, "paused", "schedule_window"), "mood": None}
    decision = plan(NIGHTLY, state, runs, at(4, 2), writer=WRITER)
    # Last night's tempo and key continues; mood, which never ran, starts beside it.
    assert decision.steps == (Step("continue", "tempo_key", "a" * 32), Step("start", "mood"))
    assert decision.state["ended"] is None and decision.state["writer"] == WRITER


def test_one_measurement_running_never_holds_back_the_other() -> None:
    state = {
        "window": window(4),
        "writer": WRITER,
        "runs": {"tempo_key": "a" * 32},
        "started": {"tempo_key": window(4)},
    }
    runs = {"tempo_key": RunView("a" * 32, "running")}
    decision = plan(NIGHTLY, state, runs, at(4, 3), writer=WRITER)
    assert decision.steps == (Step("start", "mood"),)
    # Both running: watching. Both finished tonight: nothing more until the next window.
    state = {**decision.state, "runs": {"tempo_key": "a" * 32, "mood": "b" * 32}}
    runs["mood"] = RunView("b" * 32, "running")
    watching = plan(NIGHTLY, state, runs, at(4, 3, 5), writer=WRITER)
    assert watching.steps == () and watching.reason == "watching"
    runs = {"tempo_key": RunView("a" * 32, "completed"), "mood": RunView("b" * 32, "completed")}
    assert plan(NIGHTLY, state, runs, at(4, 5), writer=WRITER).reason == "done_tonight"


def test_a_running_run_is_left_alone_inside_the_window() -> None:
    state = {"window": window(4), "writer": WRITER, "started": {"tempo_key": window(4)}}
    runs = {"tempo_key": RunView("a" * 32, "running")}
    decision = plan(TEMPO_ONLY, state, runs, at(4, 3), writer=WRITER)
    assert decision.steps == () and decision.reason == "watching"


def test_a_missed_window_waits_for_the_next_one_never_the_day() -> None:
    # The computer slept through last night: nothing starts at 10:00.
    state = {"window": window(2), "ended": window(2), "runs": {"tempo_key": "a" * 32}}
    runs = {"tempo_key": RunView("a" * 32, "paused", "schedule_window")}
    decision = plan(NIGHTLY, state, runs, at(4, 10), writer=WRITER)
    assert decision.steps == () and decision.reason == "waiting"
    assert decision.next_start == at(5, 2)
    # A first start in the day does nothing either.
    assert plan(NIGHTLY, {}, {}, at(4, 14), writer=WRITER).steps == ()
    # Waking inside the next window starts it.
    assert plan(TEMPO_ONLY, state, runs, at(5, 5), writer=WRITER).steps == (
        Step("continue", "tempo_key", "a" * 32),
    )


def test_the_window_end_pauses_once_and_leaves_a_run_the_user_continues() -> None:
    state = {"window": window(4), "writer": WRITER, "runs": {"tempo_key": "a" * 32}}
    runs = {"tempo_key": RunView("a" * 32, "running")}
    decision = plan(NIGHTLY, state, runs, at(4, 6, 31), writer=WRITER)
    assert decision.steps == (Step("pause", "tempo_key", "a" * 32),)
    assert decision.reason == "window_end" and decision.state["ended"] == window(4)
    assert decision.state["closing"] == ["tempo_key"]
    # The Pause was accepted (the look records it): the run is asked once.
    asked = plan(
        NIGHTLY,
        decision.state,
        {"tempo_key": RunView("a" * 32, "running", None, "pause")},
        at(4, 6, 32),
        writer=WRITER,
    )
    assert asked.steps == () and asked.state["closing"] == []
    # Continued by the user at 09:00: the schedule leaves it running.
    later = plan(NIGHTLY, asked.state, runs, at(4, 9), writer=WRITER)
    assert later.steps == () and later.reason == "waiting"


def test_window_end_retries_a_refused_pause() -> None:
    # Codex T1013: a refused Pause was forgotten and the run went on in the day.
    state = {"window": window(4), "writer": WRITER, "runs": {"tempo_key": "a" * 32}}
    runs = {"tempo_key": RunView("a" * 32, "running")}
    closing = plan(NIGHTLY, state, runs, at(4, 6, 30), writer=WRITER)
    assert closing.steps == (Step("pause", "tempo_key", "a" * 32),)
    # The Pause was refused, so the look kept the kind in ``closing``: asked again.
    retry = plan(NIGHTLY, closing.state, runs, at(4, 6, 31), writer=OTHER)
    assert retry.steps == (Step("pause", "tempo_key", "a" * 32),)
    # Paused (or finished) meanwhile: done with.
    paused = {"tempo_key": RunView("a" * 32, "paused", "paused")}
    settled = plan(NIGHTLY, retry.state, paused, at(4, 6, 32), writer=WRITER)
    assert settled.steps == () and settled.state["closing"] == []


def test_turning_it_off_inside_the_window_pauses_the_run() -> None:
    state = {"window": window(4), "writer": WRITER, "runs": {"mood": "b" * 32}}
    runs = {"mood": RunView("b" * 32, "queued")}
    off = OvernightSettings(enabled=False)
    decision = plan(off, state, runs, at(4, 3), writer=WRITER)
    assert decision.steps == (Step("pause", "mood", "b" * 32),)
    acknowledged = {**decision.state, "closing": []}
    assert plan(off, acknowledged, runs, at(4, 3, 1), writer=WRITER).reason == "off"


def test_disabling_one_kind_in_the_window_pauses_only_that_kind() -> None:
    # Codex T1013: unchecking mood left tonight's mood run going until the window's end.
    state = {
        "window": window(4),
        "writer": WRITER,
        "runs": {"tempo_key": "a" * 32, "mood": "b" * 32},
        "started": {"tempo_key": window(4), "mood": window(4)},
    }
    runs = {
        "tempo_key": RunView("a" * 32, "running"),
        "mood": RunView("b" * 32, "running"),
    }
    decision = plan(TEMPO_ONLY, state, runs, at(4, 4), writer=WRITER)
    assert decision.steps == (Step("pause", "mood", "b" * 32),)
    # Asked (or refused and asked again by the next look) until the Pause is accepted; then
    # a Continue of the user's is left running.
    assert plan(TEMPO_ONLY, decision.state, runs, at(4, 4, 1), writer=WRITER).steps == (
        Step("pause", "mood", "b" * 32),
    )
    acknowledged = {**decision.state, "closing": []}
    assert plan(TEMPO_ONLY, acknowledged, runs, at(4, 4, 2), writer=WRITER).steps == ()
    # Turned back on: it stops being paused for being off.
    again = plan(NIGHTLY, decision.state, runs, at(4, 4, 3), writer=WRITER)
    assert again.steps == () and again.state["closing"] == []


@pytest.mark.parametrize("reason", ["drain", "closing", None])
def test_a_new_writer_inside_the_window_continues_at_once(reason: str | None) -> None:
    # Take over writing drained the server ("drain"), or the window that held the writer closed
    # and paused its run ("closing"), or its program ended (interrupted).
    state = {
        "window": window(4),
        "writer": OTHER,
        "runs": {"tempo_key": "a" * 32},
        "started": {"tempo_key": window(4)},
    }
    status = "interrupted" if reason is None else "paused"
    runs = {"tempo_key": RunView("a" * 32, status, reason)}
    decision = plan(TEMPO_ONLY, state, runs, at(4, 4), writer=WRITER)
    assert decision.reason == "handover"
    assert decision.steps == (Step("continue", "tempo_key", "a" * 32),)
    assert decision.state["writer"] == WRITER


def test_handover_must_preserve_user_pause_between_monitor_ticks() -> None:
    # Codex T1013: Activity's Pause settled after the old writer's last look; the new writer
    # continued it. The user's Pause is ``paused``; a writer's way out is ``drain``/``closing``.
    state = {
        "window": window(4),
        "writer": WRITER,
        "runs": {"tempo_key": "a" * 32, "mood": "b" * 32},
        "started": {"tempo_key": window(4), "mood": window(4)},
    }
    runs = {
        "tempo_key": RunView("a" * 32, "paused", "paused"),
        "mood": RunView("b" * 32, "running"),
    }
    decision = plan(NIGHTLY, state, runs, at(4, 4), writer=OTHER)
    assert decision.steps == ()
    assert decision.reason == "handover" and decision.state["held"] == ["tempo_key"]


def test_a_new_writer_outside_the_window_waits_for_the_next_one() -> None:
    state = {
        "window": window(4),
        "writer": OTHER,
        "ended": window(4),
        "runs": {"tempo_key": "a" * 32},
    }
    runs = {"tempo_key": RunView("a" * 32, "paused", "drain")}
    assert plan(TEMPO_ONLY, state, runs, at(4, 8), writer=WRITER).steps == ()
    assert plan(TEMPO_ONLY, state, runs, at(5, 2), writer=WRITER).steps == (
        Step("continue", "tempo_key", "a" * 32),
    )


def test_the_users_pause_holds_until_the_user_continues_it() -> None:
    state = {
        "window": window(4),
        "writer": WRITER,
        "runs": {"tempo_key": "a" * 32},
        "started": {"tempo_key": window(4)},
    }
    runs = {"tempo_key": RunView("a" * 32, "paused", "paused")}
    decision = plan(TEMPO_ONLY, state, runs, at(4, 3), writer=WRITER)
    assert decision.steps == () and decision.reason == "held"
    assert decision.state["held"] == ["tempo_key"]
    # A writer that takes over keeps the pause.
    assert plan(TEMPO_ONLY, decision.state, runs, at(4, 3, 5), writer=WRITER).steps == ()
    assert plan(TEMPO_ONLY, decision.state, runs, at(4, 4), writer=OTHER).steps == ()
    # T1013d (ruling): the next window does not continue it either; the user's own Continue
    # does.
    following = plan(TEMPO_ONLY, decision.state, runs, at(5, 2), writer=WRITER)
    assert following.steps == () and following.reason == "held"
    assert following.state["held"] == ["tempo_key"]


def test_a_paused_measurement_holds_only_itself() -> None:
    state = {
        "window": window(4),
        "writer": WRITER,
        "runs": {"tempo_key": "a" * 32, "mood": "b" * 32},
        "started": {"tempo_key": window(4), "mood": window(4)},
    }
    runs = {
        "tempo_key": RunView("a" * 32, "paused", "paused"),
        "mood": RunView("b" * 32, "running"),
    }
    decision = plan(NIGHTLY, state, runs, at(4, 3), writer=WRITER)
    # The user paused tempo and key: it waits; mood goes on.
    assert decision.steps == () and decision.reason == "watching"
    assert decision.state["held"] == ["tempo_key"]
    runs["mood"] = RunView("b" * 32, "completed")
    assert plan(NIGHTLY, decision.state, runs, at(4, 4), writer=WRITER).reason == "held"


def test_a_run_that_failed_tonight_is_not_started_again_until_the_next_window() -> None:
    state = {
        "window": window(4),
        "writer": WRITER,
        "runs": {"tempo_key": "a" * 32},
        "started": {"tempo_key": window(4)},
    }
    runs = {"tempo_key": RunView("a" * 32, "failed"), "mood": None}
    off_mood = OvernightSettings(enabled=True, kinds=("tempo_key",))
    assert plan(off_mood, state, runs, at(4, 3), writer=WRITER).reason == "done_tonight"
    assert plan(off_mood, state, runs, at(5, 2), writer=WRITER).steps == (
        Step("start", "tempo_key"),
    )


def test_the_state_file_round_trips_and_ignores_a_broken_one(tmp_path: Path) -> None:
    store = OvernightStateStore(tmp_path / "overnight-measure-state.json")
    assert store.load() == {}
    saved = store.save({"window": window(4), "runs": {"tempo_key": "a" * 32}})
    assert store.load() == saved
    store.path.write_text("{broken", encoding="utf-8")
    assert store.load() == {}


@pytest.mark.parametrize(
    "bpm", ["propose", "fill_if_empty", "strong_evidence_only", "never_change"]
)
@pytest.mark.parametrize(
    "key", ["propose", "fill_if_empty", "strong_evidence_only", "never_change"]
)
def test_nightly_tempo_stays_enabled_with_protected_tag_policies(bpm: str, key: str) -> None:
    settings = UserSettings(
        overnight_measure="nightly", field_policy_bpm=bpm, field_policy_initial_key=key
    )
    assert OvernightSettings.of(settings, mood_available=True).kinds == ("tempo_key", "mood")
    alone = OvernightSettings.of(settings, mood_available=False)
    assert alone.active and alone.kinds == ("tempo_key",)


def test_home_lists_opted_in_tempo_and_key_with_protected_tag_policies() -> None:
    from beatneat.application.overnight_measure_home import overnight_check

    protected = UserSettings(
        overnight_measure="nightly",
        field_policy_bpm="never_change",
        field_policy_initial_key="never_change",
    )
    label = overnight_check(None, protected, at(4, 21), mood_available=True).label
    assert label == "Mood, tempo and key"
    alone = overnight_check(None, protected, at(4, 21), mood_available=False)
    assert alone.label == "Tempo and key" and alone.at is not None


# ---- Codex T1013b -------------------------------------------------------------------------------
def _both_started() -> dict[str, object]:
    return {
        "window": window(4),
        "writer": WRITER,
        "runs": {"tempo_key": "a" * 32, "mood": "b" * 32},
        "started": {"tempo_key": window(4), "mood": window(4)},
    }


@pytest.mark.parametrize("handoff", ["closing", "drain", "interrupted"])
def test_continue_clears_old_user_hold_before_a_writer_handoff(handoff: str) -> None:
    paused = {"tempo_key": RunView("a" * 32, "paused", "paused")}
    held = plan(TEMPO_ONLY, _both_started(), paused, at(4, 3), writer=WRITER)
    assert held.steps == () and held.state["held"] == ["tempo_key"]
    # The user continued it: the hold ends.
    manual_continue = {"tempo_key": RunView("a" * 32, "running")}
    watching = plan(TEMPO_ONLY, held.state, manual_continue, at(4, 3, 1), writer=WRITER)
    assert watching.state["held"] == []
    prior_writer = RunView(
        "a" * 32,
        "interrupted" if handoff == "interrupted" else "paused",
        None if handoff == "interrupted" else handoff,
    )
    takeover = plan(TEMPO_ONLY, watching.state, {"tempo_key": prior_writer}, at(4, 4), writer=OTHER)
    assert takeover.steps == (Step("continue", "tempo_key", "a" * 32),)


def test_without_manual_continue_user_pause_survives_writer_handoff() -> None:
    paused = {"tempo_key": RunView("a" * 32, "paused", "paused")}
    held = plan(TEMPO_ONLY, _both_started(), paused, at(4, 3), writer=WRITER)
    assert plan(TEMPO_ONLY, held.state, paused, at(4, 4), writer=OTHER).steps == ()


def test_turning_mood_off_then_back_on_does_not_turn_it_into_a_user_hold() -> None:
    running = {"tempo_key": RunView("a" * 32, "running"), "mood": RunView("b" * 32, "running")}
    disable = plan(TEMPO_ONLY, _both_started(), running, at(4, 3), writer=WRITER)
    assert disable.steps == (Step("pause", "mood", "b" * 32),)
    assert disable.state["off"] == {"mood": "paused"}
    # T1013c: the schedule's Pause is stored as its own (``schedule_disabled``).
    after_pause = {**running, "mood": RunView("b" * 32, "paused", "schedule_disabled")}
    enable = plan(NIGHTLY, disable.state, after_pause, at(4, 3, 1), writer=WRITER)
    assert enable.steps == (Step("continue", "mood", "b" * 32),)
    assert enable.state["off"] == {} and enable.state["held"] == []


def test_window_end_leaves_the_manually_continued_disabled_kind_running() -> None:
    running = {"tempo_key": RunView("a" * 32, "running"), "mood": RunView("b" * 32, "running")}
    disable = plan(TEMPO_ONLY, _both_started(), running, at(4, 3), writer=WRITER)
    assert disable.steps == (Step("pause", "mood", "b" * 32),)
    after_pause = {**running, "mood": RunView("b" * 32, "paused", "paused")}
    settled = plan(TEMPO_ONLY, disable.state, after_pause, at(4, 3, 1), writer=WRITER)
    manual_continue = plan(TEMPO_ONLY, settled.state, running, at(4, 3, 2), writer=WRITER)
    assert manual_continue.steps == ()
    assert manual_continue.state["off"] == {"mood": "continued"}
    end = plan(TEMPO_ONLY, manual_continue.state, running, at(4, 6, 30), writer=WRITER)
    assert end.steps == (Step("pause", "tempo_key", "a" * 32),)


def test_a_turned_off_kind_still_pausing_is_not_taken_for_the_users_continue() -> None:
    running = {"tempo_key": RunView("a" * 32, "running"), "mood": RunView("b" * 32, "running")}
    disable = plan(TEMPO_ONLY, _both_started(), running, at(4, 3), writer=WRITER)
    # The Pause was accepted (the look drops it from ``closing``); the run has not reached its
    # boundary yet.
    accepted = {**disable.state, "closing": []}
    pausing = {**running, "mood": RunView("b" * 32, "running", None, "pause")}
    looked = plan(TEMPO_ONLY, accepted, pausing, at(4, 3, 1), writer=WRITER)
    assert looked.state["off"] == {"mood": "paused"}


def test_manual_continue_after_window_end_stays_running() -> None:
    running = {"tempo_key": RunView("a" * 32, "running")}
    end = plan(TEMPO_ONLY, _both_started(), running, at(4, 6, 30), writer=WRITER)
    assert end.steps == (Step("pause", "tempo_key", "a" * 32),)
    settled = plan(
        TEMPO_ONLY,
        end.state,
        {"tempo_key": RunView("a" * 32, "paused", "paused")},
        at(4, 6, 31),
        writer=WRITER,
    )
    assert plan(TEMPO_ONLY, settled.state, running, at(4, 12), writer=WRITER).steps == ()


# ---- Codex T1013c -------------------------------------------------------------------------------
# Who paused a run is kept on the run (its stop reason, and the origin of a Pause it has not
# reached yet): the schedule's Pause is ``schedule_window`` or ``schedule_disabled``, the user's
# ``paused``.
BOTH_RUNNING = {"tempo_key": RunView("a" * 32, "running"), "mood": RunView("b" * 32, "running")}
MOOD_PAUSING = RunView("b" * 32, "running", None, "pause", "schedule_disabled")
MOOD_OFF = RunView("b" * 32, "paused", "schedule_disabled")
NOTHING = OvernightSettings(enabled=True, start="02:00", end="06:30", kinds=())


def _utc(day: int, hour: int, minute: int = 0) -> str:
    return datetime(2026, 12, day, hour, minute, tzinfo=UTC).isoformat()


def test_the_schedules_pauses_name_why_they_were_asked() -> None:
    disable = plan(TEMPO_ONLY, _both_started(), BOTH_RUNNING, at(4, 3), writer=WRITER)
    assert [step.origin for step in disable.steps] == ["schedule_disabled"]
    end = plan(NIGHTLY, _both_started(), BOTH_RUNNING, at(4, 6, 30), writer=WRITER)
    assert [step.origin for step in end.steps] == ["schedule_window", "schedule_window"]


def test_reenabling_before_the_schedules_pause_settles_continues_it_once_it_does() -> None:
    disable = plan(TEMPO_ONLY, _both_started(), BOTH_RUNNING, at(4, 3), writer=WRITER)
    accepted = {**disable.state, "closing": []}
    pausing = {**BOTH_RUNNING, "mood": MOOD_PAUSING}
    enable = plan(NIGHTLY, accepted, pausing, at(4, 3, 1), writer=OTHER)
    assert enable.steps == ()
    off = {**BOTH_RUNNING, "mood": MOOD_OFF}
    settled = plan(NIGHTLY, enable.state, off, at(4, 3, 2), writer=OTHER)
    assert settled.steps == (Step("continue", "mood", "b" * 32),)


def test_the_schedule_never_takes_over_a_users_pause() -> None:
    # The user's Pause was asked before mood was turned off: it stays the user's.
    asked = {**BOTH_RUNNING, "mood": RunView("b" * 32, "running", None, "pause", "user")}
    disable = plan(TEMPO_ONLY, _both_started(), asked, at(4, 3), writer=WRITER)
    assert disable.steps == ()
    users = {**BOTH_RUNNING, "mood": RunView("b" * 32, "paused", "paused")}
    enable = plan(NIGHTLY, disable.state, users, at(4, 3, 1), writer=OTHER)
    assert enable.steps == () and enable.state["held"] == ["mood"]


def test_a_refused_continue_of_the_schedules_pause_is_asked_again() -> None:
    disable = plan(TEMPO_ONLY, _both_started(), BOTH_RUNNING, at(4, 3), writer=WRITER)
    off = {**BOTH_RUNNING, "mood": MOOD_OFF}
    enable = plan(NIGHTLY, {**disable.state, "closing": []}, off, at(4, 3, 1), writer=WRITER)
    assert enable.steps == (Step("continue", "mood", "b" * 32),)
    # Refused: the run is still the schedule's pause, so the next look asks again.
    again = plan(NIGHTLY, enable.state, off, at(4, 3, 2), writer=OTHER)
    assert again.steps == (Step("continue", "mood", "b" * 32),)


def test_a_users_pause_from_before_the_window_waits_for_the_user() -> None:
    # T1013d (ruling): the schedule never continues a user Pause, not even at a later window.
    state = {
        "window": window(3),
        "ended": window(3),
        "writer": WRITER,
        "runs": {"tempo_key": "a" * 32},
        "started": {"tempo_key": window(3)},
    }
    earlier = {"tempo_key": RunView("a" * 32, "paused", "paused", paused_at=_utc(3, 15))}
    start = plan(TEMPO_ONLY, state, earlier, at(4, 2), writer=WRITER)
    assert start.steps == () and start.reason == "held"
    assert start.state["held"] == ["tempo_key"]
    # The user continued it: tonight's window runs it, and pauses it at its end.
    running = {"tempo_key": RunView("a" * 32, "running", segment=2)}
    assert plan(TEMPO_ONLY, start.state, running, at(4, 3), writer=WRITER).state["held"] == []


def test_turning_off_the_last_kind_inside_the_window_is_not_its_end() -> None:
    running = {"tempo_key": RunView("a" * 32, "running")}
    disable = plan(NOTHING, _both_started(), running, at(4, 3), writer=WRITER)
    assert disable.steps == (Step("pause", "tempo_key", "a" * 32),)
    assert disable.steps[0].origin == "schedule_disabled"
    assert disable.state["ended"] is None and disable.state["off"] == {"tempo_key": "paused"}
    off = {"tempo_key": RunView("a" * 32, "paused", "schedule_disabled")}
    enable = plan(TEMPO_ONLY, {**disable.state, "closing": []}, off, at(4, 3, 2), writer=OTHER)
    assert enable.steps == (Step("continue", "tempo_key", "a" * 32),)


def test_the_windows_end_still_asks_a_refused_pause_of_a_turned_off_kind() -> None:
    disable = plan(TEMPO_ONLY, _both_started(), BOTH_RUNNING, at(4, 6, 29), writer=WRITER)
    assert disable.state["closing"] == ["mood"]
    # Refused: the look kept it in ``closing``; the window's end asks both.
    end = plan(TEMPO_ONLY, disable.state, BOTH_RUNNING, at(4, 6, 30), writer=OTHER)
    assert end.steps == (Step("pause", "tempo_key", "a" * 32), Step("pause", "mood", "b" * 32))
    assert [step.origin for step in end.steps] == ["schedule_window", "schedule_disabled"]


def test_a_run_continued_while_its_kind_is_off_stays_the_users_across_nights() -> None:
    disable = plan(TEMPO_ONLY, _both_started(), BOTH_RUNNING, at(4, 3), writer=WRITER)
    off = {**BOTH_RUNNING, "mood": MOOD_OFF}
    settled = plan(TEMPO_ONLY, disable.state, off, at(4, 3, 1), writer=WRITER)
    manual = plan(TEMPO_ONLY, settled.state, BOTH_RUNNING, at(4, 3, 2), writer=WRITER)
    assert manual.state["off"] == {"mood": "continued"}
    tempo_done = {**BOTH_RUNNING, "tempo_key": RunView("a" * 32, "completed")}
    assert plan(TEMPO_ONLY, manual.state, tempo_done, at(4, 6, 30), writer=WRITER).steps == ()
    next_night = plan(TEMPO_ONLY, manual.state, tempo_done, at(5, 2), writer=WRITER)
    assert next_night.state["off"] == {"mood": "continued"}
    second_end = plan(TEMPO_ONLY, next_night.state, tempo_done, at(5, 6, 30), writer=WRITER)
    assert second_end.steps == ()


def test_a_turned_off_kinds_pause_survives_a_restart_across_midnight(tmp_path: Path) -> None:
    late = OvernightSettings(enabled=True, start="22:00", end="02:00")
    late_tempo = OvernightSettings(enabled=True, start="22:00", end="02:00", kinds=("tempo_key",))
    started = {
        **_both_started(),
        "window": "2026-12-04T22:00",
        "started": {"tempo_key": "2026-12-04T22:00", "mood": "2026-12-04T22:00"},
    }
    disable = plan(late_tempo, started, BOTH_RUNNING, at(4, 23, 50), writer=WRITER)
    assert disable.steps == (Step("pause", "mood", "b" * 32),)
    store = OvernightStateStore(tmp_path / "overnight-measure-state.json")
    store.save({**disable.state, "closing": []})
    off = {**BOTH_RUNNING, "mood": MOOD_OFF}
    handover = plan(late_tempo, store.load(), off, at(5, 0, 5), writer=OTHER)
    assert handover.steps == () and handover.state["off"] == {"mood": "paused"}
    enable = plan(late, handover.state, off, at(5, 0, 15), writer=OTHER)
    assert enable.steps == (Step("continue", "mood", "b" * 32),)


# ---- Codex T1013d -------------------------------------------------------------------------------
def test_a_pause_of_the_users_its_program_never_reached_stays_theirs() -> None:
    # The program running it ended before it reached the user's Pause: interrupted, with the
    # user's Pause kept on the run. The schedule does not continue it.
    state = {**_both_started(), "window": window(3), "ended": window(3)}
    for control in ("pause", None):
        asked = RunView("a" * 32, "interrupted", "process_ended", control, "user", segment=1)
        decision = plan(TEMPO_ONLY, state, {"tempo_key": asked}, at(4, 2), writer=WRITER)
        assert decision.steps == () and decision.state["held"] == ["tempo_key"]
    # An interrupted run with no Pause of the user's continues as before.
    ended = RunView("a" * 32, "interrupted", "process_ended", segment=1)
    decision = plan(TEMPO_ONLY, state, {"tempo_key": ended}, at(4, 2), writer=WRITER)
    assert decision.steps == (Step("continue", "tempo_key", "a" * 32),)


def test_the_schedules_steps_name_the_segment_and_the_reason_they_saw() -> None:
    off = {**BOTH_RUNNING, "mood": RunView("b" * 32, "paused", "schedule_disabled", segment=3)}
    enable = plan(NIGHTLY, _both_started(), off, at(4, 3), writer=WRITER)
    (step,) = enable.steps
    assert (step.action, step.segment, step.expected) == ("continue", 3, "schedule_disabled")
    running = {**BOTH_RUNNING, "mood": RunView("b" * 32, "running", segment=4)}
    disable = plan(TEMPO_ONLY, _both_started(), running, at(4, 3), writer=WRITER)
    (pause,) = disable.steps
    assert (pause.action, pause.segment, pause.origin) == ("pause", 4, "schedule_disabled")
    end = plan(NIGHTLY, _both_started(), running, at(4, 6, 30), writer=WRITER)
    assert [(step.kind, step.segment) for step in end.steps] == [("tempo_key", None), ("mood", 4)]


def test_the_windows_end_leaves_a_run_continued_after_its_accepted_disable_pause() -> None:
    running = {"tempo_key": RunView("a" * 32, "running")}
    disable = plan(NOTHING, _both_started(), running, at(4, 6, 29), writer=WRITER)
    assert [(step.action, step.origin) for step in disable.steps] == [
        ("pause", "schedule_disabled")
    ]
    # Accepted (the look drops it from closing); the run paused and the user continued it
    # before the next look, which comes at the window's end.
    accepted = {**disable.state, "closing": []}
    assert plan(NOTHING, accepted, running, at(4, 6, 30), writer=WRITER).steps == ()


def test_a_refused_disable_pause_whose_run_moved_on_is_the_users() -> None:
    running = {**BOTH_RUNNING, "mood": RunView("b" * 32, "running", segment=1)}
    disable = plan(TEMPO_ONLY, _both_started(), running, at(4, 3), writer=WRITER)
    assert disable.state["closing"] == ["mood"]
    # Refused (kept in closing). Same segment: asked again, inside the window and at its end.
    assert plan(TEMPO_ONLY, disable.state, running, at(4, 3, 1), writer=WRITER).steps == (
        Step("pause", "mood", "b" * 32),
    )
    end = plan(TEMPO_ONLY, disable.state, running, at(4, 6, 30), writer=WRITER)
    assert Step("pause", "mood", "b" * 32) in end.steps
    # The user paused and continued it meanwhile (segment 2): theirs, not asked again.
    moved = {**BOTH_RUNNING, "mood": RunView("b" * 32, "running", segment=2)}
    inside = plan(TEMPO_ONLY, disable.state, moved, at(4, 3, 1), writer=WRITER)
    assert inside.steps == () and inside.state["off"] == {"mood": "continued"}
    assert inside.state["closing"] == []
    at_end = plan(TEMPO_ONLY, disable.state, moved, at(4, 6, 30), writer=WRITER)
    assert Step("pause", "mood", "b" * 32) not in at_end.steps
