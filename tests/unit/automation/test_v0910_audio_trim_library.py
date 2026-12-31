"""What the Library knows about a song after a trim and after its Undo: everything that compares or
identifies by fingerprint uses the audio that is there now, or knows that there is none. An
approval a person gave stays; a proposal still waiting in Review belongs to the old audio."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.unit.audio import duration_header_fixtures as dh
from tests.unit.audio import trim_fixtures as fx
from tests.unit.automation import audio_trim_support as support
from tests.unit.automation.audio_trim_support import Library

from beatneat.audio import mp3_trim
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.automation import media_repairs as repairs
from beatneat.automation.audio_repair_operations import AudioRepairOperations
from beatneat.automation.repair_recovery import recover_repairs
from beatneat.automation.service import AutomationService
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import FingerprintModel, IdentificationRunModel, InventoryRecordModel
from beatneat.db.review_repository import IdentificationReviewRepository

pytestmark = pytest.mark.skipif(not dh.has_lame(), reason="ffmpeg with libmp3lame is missing")
library = support.library
fingerprints = support.fingerprints

_PROJECTION = (
    "current_fingerprint_id",
    "current_identification_run_id",
    "fingerprint",
    "fingerprint_state",
    "fingerprint_duration_seconds",
    "identification_state",
    "confidence_score",
    "review_state",
    "candidate_count",
    "unresolved_reason",
)


def _facts(service: AutomationService, song: Path) -> dict[str, Any]:
    """The record's projection, and whether its fingerprint link is the file's own."""

    track = support.record(service, song).id
    with service.session_factory() as session:
        model = session.get(InventoryRecordModel, track)
        assert model is not None
        link = model.current_fingerprint_id
        linked = None if link is None else session.get(FingerprintModel, link)
        return {
            **{name: getattr(model, name) for name in _PROJECTION},
            "linked": None if linked is None else linked.fingerprint_payload,
        }


def _research(service: AutomationService, song: Path, *, review: str) -> str:
    """A completed research run of the song as it is, with its row in Review."""

    now = datetime(2026, 12, 18, tzinfo=UTC)
    track = support.record(service, song).id
    with service.session_factory.begin() as session:
        repository = IdentificationWorkRepository(session)
        run = repository.begin_identification_run(
            inventory_record_id=track, resolver_version="1", scoring_policy_version="1", now=now
        )
        stored = session.get(IdentificationRunModel, run.id)
        model = session.get(InventoryRecordModel, track)
        assert stored is not None and model is not None
        stored.status, stored.completed_at = "completed", now
        model.identification_state, model.identified_at = "identified", now
        model.review_state, model.confidence_score = review, 0.97
        model.provider_lookup_state = "completed"
        return str(run.id)


def _review(service: AutomationService, song: Path, state: str) -> None:
    """What a person does with the proposal of the song as it is."""

    track = support.record(service, song).id
    with service.session_factory.begin() as session:
        model = session.get(InventoryRecordModel, track)
        assert model is not None
        model.review_state = state


def _current(service: AutomationService, run: str) -> bool:
    with service.session_factory() as session:
        return IdentificationWorkRepository(session).identification_run_is_current(run)


def _copies(service: AutomationService, song: Path) -> Path:
    """A second copy of the song in another folder, both fingerprinted."""

    copy = song.parent.parent / "Copy" / song.name
    copy.parent.mkdir()
    copy.write_bytes(song.read_bytes())
    service.scan(selected_files=[copy])
    service.invoke("library.fingerprint", {"paths": [str(song), str(copy)]})
    return copy


def test_the_fingerprint_link_is_the_audio_that_is_there(library: Library) -> None:
    service, song = library
    service.invoke("library.fingerprint", {"paths": [str(song)]})
    before = _facts(service, song)
    assert before["linked"] == before["fingerprint"] is not None
    result = support.execute(service, support.request(song))
    after = _facts(service, song)
    assert after["fingerprint_state"] == "ready"
    assert after["linked"] == after["fingerprint"] != before["fingerprint"]
    assert after["current_fingerprint_id"] != before["current_fingerprint_id"]
    service.invoke("audio.trim.undo", {"run_id": result["run_id"]})
    assert _facts(service, song) == before


def test_the_duplicate_tools_do_not_take_a_trimmed_song_for_its_untrimmed_copy(
    library: Library,
) -> None:
    service, song = library
    copy = _copies(service, song)

    def proofs() -> set[str]:
        found = service.invoke(
            "library.duplicates.remove.preview", {"paths": [str(song), str(copy)]}
        )
        return {
            proof["kind"]
            for group in (*found["groups"], *found["refused"])
            for proof in group["proofs"]
        }

    def grouped() -> int:
        try:
            plan = service.invoke("duplicates.auto_deduplicate.preview", {})["plan"]
        except ValueError as error:
            assert "No current duplicate groups" in str(error)
            return 0
        return len(plan["groups"])

    assert proofs() == {"identical_file"} and grouped() == 1
    result = support.execute(service, support.request(song))
    assert "same_fingerprint" not in proofs() and grouped() == 0
    service.invoke("audio.trim.undo", {"run_id": result["run_id"]})
    assert proofs() == {"identical_file"} and grouped() == 1


def test_a_failed_fingerprint_leaves_no_link(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, song = library
    service.invoke("library.fingerprint", {"paths": [str(song)]})
    run = _research(service, song, review="required")
    before = _facts(service, song)
    with monkeypatch.context() as broken:
        _without_fpcalc(broken)
        result = support.execute(service, support.request(song))
        after = _facts(service, song)
        assert after["fingerprint"] is after["linked"] is after["current_fingerprint_id"] is None
        assert after["fingerprint_state"] == "not_started"
        assert after["current_identification_run_id"] is None
        assert after["identification_state"] == "identified"
        # The original's bytes are back, so its own fingerprint is right again without fpcalc.
        service.invoke("audio.trim.undo", {"run_id": result["run_id"]})
    assert _facts(service, song) == before and _current(service, run)


def _approval_without_a_fingerprint(service: AutomationService, song: Path, run: str) -> None:
    """The approval stands, the old audio's fingerprint does not, and no other song shares what
    stands in for it."""

    after = _facts(service, song)
    assert after["review_state"] == "approved" and _current(service, run)
    assert after["fingerprint"] is None and after["fingerprint_state"] == "failed"
    assert str(after["linked"]).startswith("unavailable:")


def test_an_approval_stays_also_when_fingerprinting_fails(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, song = library
    service.invoke("library.fingerprint", {"paths": [str(song)]})
    run = _research(service, song, review="approved")
    before = _facts(service, song)
    with monkeypatch.context() as broken:
        _without_fpcalc(broken)
        result = support.execute(service, support.request(song))
        assert result["results"][0]["registration"]["identification"] == "approval kept"
        _approval_without_a_fingerprint(service, song, run)
    # Fingerprinting what has none does not cost the approval later either.
    service.invoke("library.fingerprint.missing", {})
    assert _facts(service, song)["review_state"] == "approved"
    service.invoke("audio.trim.undo", {"run_id": result["run_id"]})
    assert _facts(service, song) == before and _current(service, run)


@pytest.mark.parametrize("fpcalc", ["works", "fails"])
def test_an_approval_stays_when_the_program_ended_after_the_library_update(
    library: Library, monkeypatch: pytest.MonkeyPatch, fpcalc: str
) -> None:
    service, song = library
    service.invoke("library.fingerprint", {"paths": [str(song)]})
    run = _research(service, song, review="approved")
    before = _facts(service, song)
    append = AudioRepairOperations._append

    class Stopped(BaseException):
        pass

    def ending(self: Any, entry: str, event: str, *args: Any, **kwargs: Any) -> None:
        if event == "REPAIRED":
            raise Stopped
        append(self, entry, event, *args, **kwargs)

    if fpcalc == "fails":
        _without_fpcalc(monkeypatch)
    with monkeypatch.context() as stopping, pytest.raises(Stopped):
        stopping.setattr(AudioRepairOperations, "_append", ending)
        support.execute(service, support.request(song))
    stopped = _facts(service, song)
    assert stopped["review_state"] == "approved"
    assert recover_repairs(service.session_factory) == 1
    assert _facts(service, song) == stopped and _current(service, run)
    (entry,) = service.lossless_repairs_journal()["entries"]
    assert entry["state"] == "REPAIRED"
    service.invoke("audio.trim.undo", {"repair_ids": [entry["id"]]})
    assert _facts(service, song) == before and _current(service, run)


def test_an_approval_given_while_the_trim_runs_stays(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, song = library
    service.invoke("library.fingerprint", {"paths": [str(song)]})
    run = _research(service, song, review="required")
    publish = repairs.put_in_place

    def approving(*args: Any, **kwargs: Any) -> None:
        _review(service, song, "approved")
        publish(*args, **kwargs)

    monkeypatch.setattr(repairs, "put_in_place", approving)
    support.execute(service, support.request(song))
    assert _facts(service, song)["review_state"] == "approved" and _current(service, run)


@pytest.mark.parametrize("before_the_trim", ["no research", "required", "approved"])
@pytest.mark.parametrize("stopped", [False, True])
def test_undo_keeps_an_approval_given_after_the_trim(
    library: Library, monkeypatch: pytest.MonkeyPatch, before_the_trim: str, stopped: bool
) -> None:
    service, song = library
    service.invoke("library.fingerprint", {"paths": [str(song)]})
    if before_the_trim != "no research":
        _research(service, song, review=before_the_trim)
    before = _facts(service, song)
    result = support.execute(service, support.request(song))
    later = _research(service, song, review="approved")
    if stopped:
        append = AudioRepairOperations._append

        class Stopped(BaseException):
            pass

        def ending(self: Any, entry: str, event: str, *args: Any, **kwargs: Any) -> None:
            if event == "UNDONE":
                raise Stopped
            append(self, entry, event, *args, **kwargs)

        with monkeypatch.context() as stopping, pytest.raises(Stopped):
            stopping.setattr(AudioRepairOperations, "_append", ending)
            service.invoke("audio.trim.undo", {"run_id": result["run_id"]})
        assert recover_repairs(service.session_factory) == 1
    else:
        service.invoke("audio.trim.undo", {"run_id": result["run_id"]})
    after = _facts(service, song)
    assert after["review_state"] == "approved" and _current(service, later)
    assert after["linked"] == before["linked"] == after["fingerprint"]
    assert after["fingerprint_duration_seconds"] == before["fingerprint_duration_seconds"]


def test_undo_does_not_bring_back_an_approval_that_was_taken_back(library: Library) -> None:
    service, song = library
    service.invoke("library.fingerprint", {"paths": [str(song)]})
    run = _research(service, song, review="approved")
    before = _facts(service, song)
    result = support.execute(service, support.request(song))
    _review(service, song, "required")
    service.invoke("audio.trim.undo", {"run_id": result["run_id"]})
    assert _facts(service, song) == {**before, "review_state": "required"}
    assert _current(service, run)


def test_an_approval_of_an_earlier_version_is_named_before_it_goes(library: Library) -> None:
    """The file was touched after its approval, so the approval no longer holds for it."""

    service, song = library
    service.invoke("library.fingerprint", {"paths": [str(song)]})
    _research(service, song, review="approved")
    before = _facts(service, song)
    found = song.stat()
    os.utime(song, ns=(found.st_atime_ns, found.st_mtime_ns + 5_000_000_000))
    (item,) = support.preview(service, support.request(song))["items"]
    assert "approval" in item["library_note"] and "Approve it again" in item["library_note"]
    result = support.execute(service, support.request(song))
    assert result["results"][0]["library_note"] == item["library_note"]
    assert _facts(service, song)["review_state"] == "required"  # it waits under To decide
    service.invoke("audio.trim.undo", {"run_id": result["run_id"]})
    assert _facts(service, song) == before


def test_an_approval_stays_and_a_waiting_proposal_is_made_again(library: Library) -> None:
    service, song = library
    service.invoke("library.fingerprint", {"paths": [str(song)]})
    run = _research(service, song, review="approved")
    before = _facts(service, song)
    (item,) = support.preview(service, support.request(song))["items"]
    assert "library_note" not in item
    result = support.execute(service, support.request(song))
    after = _facts(service, song)
    assert after["review_state"] == "approved" and after["current_identification_run_id"] == run
    assert _current(service, run) and after["linked"] == after["fingerprint"]
    service.invoke("audio.trim.undo", {"run_id": result["run_id"]})
    assert _facts(service, song) == before and _current(service, run)


def test_evidence_of_the_old_audio_is_not_evidence_of_the_new(library: Library) -> None:
    service, song = library
    service.invoke("library.fingerprint", {"paths": [str(song)]})
    run = _research(service, song, review="required")
    before = _facts(service, song)
    (item,) = support.preview(service, support.request(song))["items"]
    assert item["library_note"] == (
        "Its proposal in Review was made from the old audio. BeatNeat makes a new one when you "
        "identify the song again."
    )
    result = support.execute(service, support.request(song))
    after = _facts(service, song)
    assert after["review_state"] == "not_ready" and after["current_identification_run_id"] is None
    assert after["identification_state"] == "identified", "what it is does not change"
    assert not _current(service, run)
    with service.session_factory() as session:
        stored = session.get(IdentificationRunModel, run)
        assert stored is not None and stored.fingerprint_id == before["current_fingerprint_id"]
        assert (
            IdentificationReviewRepository(session).list_exact_source_snapshot_candidates(
                song, limit=8
            )
            == []
        )
    service.invoke("audio.trim.undo", {"run_id": result["run_id"]})
    assert _facts(service, song) == before and _current(service, run)


def test_undo_of_an_undo_that_stopped_knows_the_library_too(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, song = library
    service.invoke("library.fingerprint", {"paths": [str(song)]})
    run = _research(service, song, review="required")
    before = _facts(service, song)
    trimmed = support.execute(service, support.request(song))["results"][0]
    publish = repairs.put_in_place

    class Stopped(BaseException):
        pass

    def ending(*args: Any, **kwargs: Any) -> None:
        publish(*args, **kwargs)
        raise Stopped

    with monkeypatch.context() as stopping:
        stopping.setattr(repairs, "put_in_place", ending)
        with pytest.raises(Stopped):
            service.invoke("audio.trim.undo", {"repair_ids": [trimmed["repair_id"]]})
    assert recover_repairs(service.session_factory) == 1
    assert _facts(service, song) == before and _current(service, run)


def test_a_repair_that_takes_a_better_copy_links_its_fingerprint(library: Library) -> None:
    """Audio from a backup copy is the same recording in other bytes: the research stays, and the
    fingerprint is the one of the audio that is there."""

    service, song = library
    service.invoke("library.fingerprint", {"paths": [str(song)]})
    run = _research(service, song, review="required")
    before, original, found = _facts(service, song), song.read_bytes(), song.stat()
    repairs = AudioRepairOperations(service)

    def replaced(content: bytes) -> dict[str, Any]:
        was = song.stat()
        song.write_bytes(content)
        repairs.register(song, previous=(was.st_size, was.st_mtime_ns))
        return _facts(service, song)

    after = replaced(support.tagged(fx.mp3("-q:a", "5")))
    assert after["linked"] == after["fingerprint"] != before["fingerprint"]
    assert after["review_state"] == "required" and _current(service, run)
    assert replaced(original) == before and _current(service, run)
    assert song.stat().st_size == found.st_size


def _damaged(service: AutomationService, song: Path) -> None:
    """Break a frame in the middle of the song; a mirror folder holds it whole."""

    music = song.parent.parent
    whole = song.read_bytes()
    copy = music.with_name("Mirror") / song.parent.name / song.name
    copy.parent.mkdir(parents=True)
    copy.write_bytes(whole)
    offsets = mp3_trim.read_stream(whole).layout.frame_offsets
    cut = offsets[len(offsets) // 2]
    song.write_bytes(whole[:cut] + whole[cut : cut + 120] + b"U" * 400 + whole[cut:])
    if not fx.pcm(song)[1]:
        pytest.skip("this ffmpeg decodes the damage without a complaint")
    service.scan(selected_files=[song])
    service.update_settings({"genre_restore_mirror_roots": [f"{music}={music.parent / 'Mirror'}"]})


def _from_backup(service: AutomationService, song: Path) -> str:
    """Take the song's audio from the mirror; the repair's run."""

    preview = service.preview_backup_replacement([song])
    result = service.execute_backup_replacement(
        [song], confirmation_id=str(preview["confirmation_id"])
    )
    assert result["repaired_count"] == 1, (preview["items"], result["results"])
    return str(result["run_id"])


def _without_fpcalc(monkeypatch: pytest.MonkeyPatch) -> None:
    def fails(_self: object, _path: Path) -> object:
        raise RuntimeError("fpcalc is not installed")

    monkeypatch.setattr(ChromaprintAdapter, "fingerprint", fails)


@pytest.mark.parametrize("review", ["approved", "required"])
def test_a_better_copy_without_a_fingerprint_has_no_link(
    library: Library, monkeypatch: pytest.MonkeyPatch, review: str
) -> None:
    service, song = library
    _damaged(service, song)
    service.invoke("library.fingerprint", {"paths": [str(song)]})
    run = _research(service, song, review=review)
    before = _facts(service, song)
    assert before["linked"] is not None
    _without_fpcalc(monkeypatch)
    repair = _from_backup(service, song)
    after = _facts(service, song)
    if review == "approved":
        _approval_without_a_fingerprint(service, song, run)
    else:
        assert after["fingerprint"] is after["linked"] is after["current_fingerprint_id"] is None
        assert after["fingerprint_state"] == "not_started"
        assert after["current_identification_run_id"] is None and not _current(service, run)
    assert after["identification_state"] == "identified"
    service.undo_lossless_repairs(run_id=repair)
    assert _facts(service, song) == before and _current(service, run)


def test_undo_of_a_better_copy_keeps_a_later_decision(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The copy is the same recording, so its research stays, and so does what was decided about it
    after the repair. The original's own fingerprint comes back without fpcalc."""

    service, song = library
    _damaged(service, song)
    service.invoke("library.fingerprint", {"paths": [str(song)]})
    run = _research(service, song, review="required")
    before = _facts(service, song)
    repair = _from_backup(service, song)
    after = _facts(service, song)
    assert after["linked"] == after["fingerprint"] != before["fingerprint"]
    assert after["review_state"] == "required" and _current(service, run)
    with service.session_factory.begin() as session:
        model = session.get(InventoryRecordModel, support.record(service, song).id)
        assert model is not None
        model.review_state = "approved"
    _without_fpcalc(monkeypatch)
    service.undo_lossless_repairs(run_id=repair)
    assert _facts(service, song) == {**before, "review_state": "approved"}
    assert _current(service, run)


# -- a confirmation is good for one execution ----------------------------------------------------


def test_a_confirmation_works_once(library: Library) -> None:
    service, song = library
    request = support.request(song)
    confirmation = support.preview(service, request)["confirmation_id"]
    assert support.preview(service, request)["confirmation_id"] == confirmation
    done = service.invoke(
        "audio.trim.execute", {"requests": [request], "confirmation_id": confirmation}
    )
    service.invoke("audio.trim.undo", {"run_id": done["run_id"]})
    original = song.read_bytes()
    with pytest.raises(ValueError, match="confirmation does not match"):
        service.invoke(
            "audio.trim.execute", {"requests": [request], "confirmation_id": confirmation}
        )
    assert song.read_bytes() == original
    assert support.execute(service, request)["repaired_count"] == 1


def test_two_executions_of_one_confirmation_at_once(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, song = library
    request = support.request(song)
    arguments = {
        "requests": [request],
        "confirmation_id": support.preview(service, request)["confirmation_id"],
    }
    one = AudioRepairOperations.repair_one
    refused: list[str] = []

    def while_the_first_runs(self: Any, *args: Any, **kwargs: Any) -> Any:
        with pytest.raises(ValueError, match="already being carried out") as caught:
            service.invoke("audio.trim.execute", arguments)
        refused.append(str(caught.value))
        return one(self, *args, **kwargs)

    monkeypatch.setattr(AudioRepairOperations, "repair_one", while_the_first_runs)
    assert service.invoke("audio.trim.execute", arguments)["repaired_count"] == 1
    assert len(refused) == 1


def test_the_other_lossless_repairs_take_a_confirmation_once(library: Library) -> None:
    service, song = library
    plain = song.with_name("Headerless.mp3")
    plain.write_bytes(dh.vbr_frames())
    service.scan(selected_files=[plain])
    confirmation = service.preview_duration_header_repair([plain])["confirmation_id"]
    done = service.execute_duration_header_repair([plain], confirmation_id=confirmation)
    assert done["repaired_count"] == 1
    service.undo_lossless_repairs(run_id=done["run_id"])
    with pytest.raises(ValueError, match="confirmation does not match"):
        service.execute_duration_header_repair([plain], confirmation_id=confirmation)
