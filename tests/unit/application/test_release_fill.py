"""The finished-song fill follows the applied approval and leaves every other tag alone."""

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest

from beatneat.application import release_folder_evidence as evidence
from beatneat.config import UserSettings
from beatneat.db.models import ReviewDecisionModel
from beatneat.domain.release_names import ReleaseNames


def approved(track_id, path):
    return ReviewDecisionModel(
        id=str(uuid4()),
        batch_id=str(uuid4()),
        inventory_record_id=track_id,
        candidate_id=f"candidate-{track_id}",
        path=str(path),
        decision="approved",
        provider="musicbrainz",
        provider_recording_id=str(uuid4()),
        provider_release_id=str(uuid4()),
        proposed_title="By the shed",
        proposed_artist="The Pines",
        proposed_album="Second garden",
        keep_current_filename=True,
        confidence_score=1.0,
        decided_at=datetime.now(UTC),
        origin="manual",
    )


def evidence_for(decision, album="Second garden"):
    return evidence.ApprovedRelease(
        album, "The Pines", ReleaseNames(decision.provider_release_id), decision.id
    )


def fixed_sorts(session, record, decision):
    assert decision.inventory_record_id == record.id
    return SimpleNamespace(
        status="ready",
        reason="From the approved release.",
        values=SimpleNamespace(artist_sort="Pines, The", album_artist_sort="Alders, The"),
        artist_reason=None,
        album_artist_reason=None,
        needs_research=False,
    )


def test_finished_song_requires_the_same_album_and_the_latest_applied_decision(
    tmp_path, monkeypatch
):
    from beatneat.application.release_fill import decisions
    from beatneat.automation.service import AutomationService
    from beatneat.platform_paths import AppPaths

    service = AutomationService.open(AppPaths.from_base(tmp_path))
    try:
        with service.session_factory.begin() as session:
            one = approved(1, tmp_path / "one.mp3")
            two = approved(2, tmp_path / "two.mp3")
            session.add_all([one, two])
            session.flush()
            records = {
                i: SimpleNamespace(id=i, album="Second Garden", album_artist="The Alders")
                for i in range(1, 6)
            }

            def read(session, ids, readings, *, rename, exact_values=None):
                assert rename and set(ids) == set(records)
                readings.update(
                    {
                        1: evidence_for(one),
                        2: evidence_for(two, "A different album"),
                        3: evidence_for(two),
                        4: None,
                    }
                )

            monkeypatch.setattr(evidence, "read_approved_releases", read)
            found = decisions(session, records)
            assert list(found) == [1] and found[1].id == one.id
    finally:
        service.close()


@pytest.mark.parametrize("disc,sorts", [(True, False), (False, True), (True, True)])
def test_fill_uses_only_opted_in_fields_and_never_requests_new_research(
    tmp_path, monkeypatch, disc, sorts
):
    from beatneat.application import disc_titles, release_fill, sort_names

    record = SimpleNamespace(
        id=1,
        path=tmp_path / "one.mp3",
        artist="The Pines",
        album_artist="The Alders",
        album="Second garden",
        disc_total=2,
        disc_number=2,
    )
    decision = approved(1, record.path)
    settings = UserSettings().model_copy(
        update={"fill_missing_disc_titles": disc, "fill_missing_sort_names": sorts}
    )
    calls = []

    def title(*args, **kwargs):
        assert args[-1] is decision
        calls.append("title")
        return "Late takes", ""

    def names(session, song, approval):
        assert song is record and approval is decision
        calls.append("sorts")
        return fixed_sorts(session, song, approval)

    monkeypatch.setattr(disc_titles, "finished_disc_title", title)
    monkeypatch.setattr(sort_names, "finished_sort_names", names)
    monkeypatch.setattr(
        sort_names,
        "plan_sort_names",
        lambda *args, **kwargs: pytest.fail("Apply uses only the approval's original run."),
    )
    with pytest.raises(ValueError, match="Turn on"):
        release_fill.options(UserSettings())
    absent = release_fill.plan(None, settings, record, None)
    assert absent.patch is None and absent.status == "needs_research"
    assert not calls
    planned = release_fill.plan(None, settings, record, decision)
    assert planned.patch.release_fill and planned.status == "ready"
    assert ("title" in calls) == disc and ("sorts" in calls) == sorts
    expected = {"disc_title": ("Late takes",)} if disc else {}
    if sorts:
        expected.update(artist_sort=("Pines, The",), album_artist_sort=("Alders, The",))
    assert dict(planned.patch.fields) == expected


def test_unsupported_format_and_incomplete_research_stay_visible(tmp_path, monkeypatch):
    from beatneat.application import disc_titles, release_fill, sort_names

    record = SimpleNamespace(
        id=1,
        path=tmp_path / "one.wma",
        artist="The Pines",
        album_artist="The Alders",
        album="Second garden",
        disc_total=2,
        disc_number=2,
    )
    decision = approved(1, record.path)
    settings = UserSettings().model_copy(
        update={"fill_missing_disc_titles": True, "fill_missing_sort_names": True}
    )
    assert release_fill.plan(None, settings, record, None).status == "unsupported"
    record.path = tmp_path / "one.mp3"
    monkeypatch.setattr(
        disc_titles, "finished_disc_title", lambda *args, **kwargs: (None, "needs research first")
    )
    monkeypatch.setattr(sort_names, "finished_sort_names", fixed_sorts)
    planned = release_fill.plan(None, settings, record, decision)
    assert planned.needs_research and planned.status == "ready"
    assert "disc_title" not in dict(planned.patch.fields)
    assert "research" in planned.notes["disc_title"].lower()


@pytest.mark.parametrize("incomplete", [True, False])
def test_saved_list_and_unknown_disc_are_distinguished_with_partial_roles(
    tmp_path, monkeypatch, incomplete
):
    from beatneat.application import disc_titles, release_fill, sort_names

    record = SimpleNamespace(
        id=1,
        path=tmp_path / "a.mp3",
        artist="The Pines",
        album="Second garden",
        album_artist="The Alders",
        disc_number=2,
        disc_total=2,
    )
    decision = approved(1, record.path)
    settings = UserSettings().model_copy(
        update={"fill_missing_disc_titles": True, "fill_missing_sort_names": True}
    )
    missing = "The saved track list is incomplete. Research the song again to get the disc title."
    unknown = "The title of disc 2 isn't known, so it stays empty."
    reason = missing if incomplete else unknown
    monkeypatch.setattr(
        disc_titles,
        "finished_disc_title",
        lambda *args, include_details=False: (
            (None, reason) if include_details else (None, "needs research first")
        ),
    )
    plan = release_fill.plan
    monkeypatch.setattr(sort_names, "finished_sort_names", fixed_sorts)
    initial = plan(None, settings, record, decision)
    assert initial.notes["disc_title"] == reason and initial.needs_research == incomplete

    def partial(*args, **options):
        selection = fixed_sorts(*args, **options)
        selection.values.album_artist_sort = None
        selection.album_artist_reason = "Needs research first. No saved artist ID."
        selection.needs_research = True
        return selection

    monkeypatch.setattr(sort_names, "finished_sort_names", partial)
    result = plan(None, settings, record, decision)
    assert result.needs_research and "album_artist_sort" in result.notes
    assert dict(result.patch.fields) == {"artist_sort": ("Pines, The",)}
