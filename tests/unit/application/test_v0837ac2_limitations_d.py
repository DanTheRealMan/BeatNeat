"""0.8.37 part AC2: limitations batch D (FA-9, ID-24, ID-15).

* FA-9: a track whose research fails the same way waits until the app version or the file
  changes (``research_repeat_failure_backoff``).
* ID-24: a medley written with a slash keeps its title (and so its file name), with or without
  length evidence.
* ID-15: tribute and namesake acts ("Garth Brooks Tribute", "Hank Williams Jr.") are other acts.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.proposal_quality import (
    credits_name_same_act,
    explicit_medley_title,
    names_tribute_of,
    research_title_in_doubt,
    tags_name_another_act,
)
from beatneat.application.research_failure_memory import (
    REPEATS,
    ResearchFailureMemory,
    failure_code,
    state_identity,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.pipeline import IdentificationState, ProviderLookupState

# -- FA-9 ----------------------------------------------------------------------------------------

_REASON = (
    "Deep Research stopped on an unexpected error (KeyError: 'releases' at 12); the track was "
    "released and the next pass researches it again."
)


@pytest.fixture
def factory(tmp_path: Path) -> Any:
    return create_session_factory(create_database(tmp_path / "library.sqlite3"))


def _record(path: str = r"M:\Music\Artist\Album\01 Title.mp3", **values: Any) -> Any:
    fields: dict[str, Any] = {
        "path": Path(path),
        "size_bytes": 4_000_000,
        "modified_time_ns": 1_700_000_000_000_000_000,
        "current_fingerprint_id": 7,
        "identification_state": IdentificationState.FAILED,
        "provider_lookup_state": ProviderLookupState.FAILED_TERMINAL,
    }
    fields.update(values)
    return SimpleNamespace(**fields)


def test_the_same_failure_twice_waits_until_the_file_or_the_version_changes(factory: Any) -> None:
    memory = ResearchFailureMemory(factory, version="0.8.37")
    record = _record()

    memory.remember(record, _REASON)
    assert not memory.waits(record)  # once may be a passing fault: research again
    memory.remember(record, _REASON.replace("at 12", "at 31"))  # only a number differs
    assert REPEATS == 2 and memory.waits(record)

    assert not memory.waits(_record(size_bytes=4_000_001))  # the file changed
    assert not memory.waits(_record(current_fingerprint_id=8))
    assert not ResearchFailureMemory(factory, version="0.8.38").waits(record)  # a new version

    memory.forget((record.path,))
    assert not memory.waits(record)


def test_another_failure_starts_counting_again(factory: Any) -> None:
    memory = ResearchFailureMemory(factory, version="0.8.37")
    record = _record()
    memory.remember(record, _REASON)
    memory.remember(record, "Deep Research stopped on an unexpected error (TimeoutError).")
    assert not memory.waits(record)


def test_failure_codes_ignore_numbers_and_spacing() -> None:
    assert failure_code("Error 404 at  row 12") == failure_code("error 500 at row 9")
    assert failure_code("KeyError: 'releases'") != failure_code("KeyError: 'media'")
    assert state_identity(_record(), version="1.0").startswith("1.0|4000000|")


def _service(factory: Any, backoff: str) -> LibraryProcessingService:
    unused: Any = None
    return LibraryProcessingService(
        session_factory=factory,
        fingerprint=unused,
        identification_factory=lambda: unused,
        deep_research_factory=lambda: unused,
        repeat_failure_backoff=backoff,
    )


def test_processing_skips_a_track_that_failed_the_same_way_twice(factory: Any) -> None:
    record = _record()
    service = _service(factory, "until_change")
    assert service._provider_retry_is_due(record)
    service._remember_failure(record, _REASON)
    service._remember_failure(record, _REASON)
    assert not service._provider_retry_is_due(record)
    assert not service._needs_identification(record)

    # every_pass: researched on every pass, as before 0.8.37.
    assert _service(factory, "every_pass")._provider_retry_is_due(record)

    # A passing provider fault neither counts nor forgets.
    service._settle_failure(record, SimpleNamespace(disposition="failed_retryable", summary=""))
    assert not service._provider_retry_is_due(record)
    # A research that ends without failing forgets the failures.
    service._settle_failure(record, SimpleNamespace(disposition="review", summary=""))
    assert service._provider_retry_is_due(record)


def test_a_provider_refusing_the_same_way_twice_waits_too(factory: Any) -> None:
    service = _service(factory, "until_change")
    record = _record()
    refusal = SimpleNamespace(
        disposition="failed_terminal",
        summary="AcoustID refused this file's fingerprint lookup (HTTP 400) [request]",
    )
    service._settle_failure(record, refusal)
    assert service._provider_retry_is_due(record)
    service._settle_failure(record, refusal)
    assert not service._provider_retry_is_due(record)


def test_only_failed_tracks_consult_the_memory(factory: Any) -> None:
    service = _service(factory, "until_change")
    failed = _record()
    service._remember_failure(failed, _REASON)
    service._remember_failure(failed, _REASON)
    identified = _record(
        identification_state=IdentificationState.IDENTIFIED,
        provider_lookup_state=ProviderLookupState.COMPLETED,
    )
    assert service._provider_retry_is_due(identified)


# -- ID-24 ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("witness", "proposed", "expected"),
    [
        ("Chicago / We Can Change the World", "Chicago", True),
        ("Medley: Chicago / We Can Change the World", "We Can Change the World", True),
        ("Chicago \u2215 We Can Change the World", "Chicago", True),  # a file name's slash
        ("Penny Lane / Strawberry Fields Forever (Remastered 2009)", "Penny Lane", True),
        ("24/7", "24", False),  # digits are no song
        ("Chicago", "Chicago", False),
        ("Chicago / We Can Change the World", "Teach Your Children", False),
    ],
)
def test_explicit_medley_titles(witness: str, proposed: str, expected: bool) -> None:
    assert explicit_medley_title(witness, proposed) is expected


def test_a_medley_title_is_kept_without_length_evidence() -> None:
    # Before 0.8.37 only a materially longer file kept the medley's title.
    assert research_title_in_doubt("Chicago / We Can Change the World", "Chicago", None)


def test_the_file_names_medley_is_read_before_equal_titles_return() -> None:
    assert research_title_in_doubt(
        "Chicago", "Chicago", None, filename_title="Chicago \u2215 We Can Change the World"
    )
    assert not research_title_in_doubt("Chicago", "Chicago", None, filename_title="Chicago")


# -- ID-15 ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tag", "proposed"),
    [
        ("Garth Brooks Tribute", "Garth Brooks"),
        ("The Doors Jr", "The Doors"),
        ("Hank Williams Jr.", "Hank Williams"),
        ("Bob Marley Jr", "Bob Marley"),
        ("A Salute to Glenn Miller", "Glenn Miller"),
    ],
)
def test_tribute_and_namesake_acts_are_other_acts(tag: str, proposed: str) -> None:
    assert names_tribute_of(tag, proposed)
    assert not credits_name_same_act(tag, proposed)
    assert tags_name_another_act(tag, proposed)
    assert tags_name_another_act(proposed, tag)


@pytest.mark.parametrize(
    ("tag", "proposed"),
    [
        ("Santana", "Carlos Santana"),
        ("Jimi Hendrix", "The Jimi Hendrix Experience"),
        ("Sammy Davis Jr.", "Sammy Davis, Jr."),
        ("Junior Walker", "Junior Walker & The All Stars"),
    ],
)
def test_one_act_in_two_credits_stays_one_act(tag: str, proposed: str) -> None:
    assert not names_tribute_of(tag, proposed)
    assert not tags_name_another_act(tag, proposed)
