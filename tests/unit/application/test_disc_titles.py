"""Disc titles come only from the exact approved recording on a named medium."""

from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from beatneat.application import uat_seed
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.providers.musicbrainz import musicbrainz_web_service_base
from beatneat.providers.musicbrainz_tracklists import release_tracklist_cache_key

RELEASE = uat_seed._RELEASE_ID
RECORDING = uat_seed._RECORDING_ID
GROUP = uat_seed._RELEASE_GROUP_ID
OTHER = "abcd1234-0000-4067-8023-123456789abc"
ALBUM = "Synthetic Verified Album"
DISC = "Night takes"


def release():
    return {
        "id": RELEASE,
        "title": ALBUM,
        "release-group": {"id": GROUP},
        "media": [
            {
                "position": 1,
                "title": "Dawn takes",
                "track-count": 1,
                "tracks": [{"position": 1, "recording": {"id": OTHER}, "title": "Dawn"}],
            },
            {
                "position": 2,
                "title": DISC,
                "track-count": 1,
                "tracks": [{"position": 1, "recording": {"id": RECORDING}, "title": "Night"}],
            },
        ],
    }


def cache_release(service, payload, *, expired=False, key=None):
    now = datetime.now(UTC)
    with service.session_factory.begin() as session:
        ProviderCacheRepository(session).upsert(
            provider="musicbrainz",
            key=key or release_tracklist_cache_key(musicbrainz_web_service_base(None), RELEASE),
            payload=payload,
            retrieved_at=now - timedelta(days=2),
            expires_at=now + timedelta(days=-1 if expired else 1),
        )


def approve(service, seeded):
    with service.session_factory.begin() as session:
        candidate = session.get(IdentificationCandidateModel, seeded.candidate_id)
        candidate.release_disc_number, candidate.release_disc_total = 2, 2
        candidate.release_track_number, candidate.release_track_total = 1, 1
    service.approve(seeded.source_path, seeded.candidate_id)


@pytest.fixture
def approved(tmp_path: Path):
    seeded = uat_seed.seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-disc")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        approve(service, seeded)
        yield service, seeded


def _plan(approved, **changes):
    from beatneat.application.disc_titles import plan_disc_title

    service, seeded = approved
    with service.session_factory() as session:
        decision = IdentificationReviewRepository(session).get_approved_decision(
            seeded.source_path, seeded.candidate_id
        )
        assert decision is not None
        fields = {"disc": 2, "track": 1, "album": ALBUM}
        fields.update(changes)
        return plan_disc_title(session, decision, seeded.source_path, **fields)


def test_exact_release_and_track_only(approved):
    service, seeded = approved
    before = seeded.source_path.read_bytes()
    assert _plan(approved).status == "needs_research"
    cache_release(service, release(), expired=True)
    assert _plan(approved).status == "needs_research"
    cache_release(service, release())
    plan = _plan(approved)
    assert plan.status == "ready" and plan.title == DISC and plan.release_id == RELEASE
    for override in ({"disc": 1}, {"disc": None}, {"track": 2}, {"album": "Another album"}):
        assert _plan(approved, **override).title is None
    assert seeded.source_path.read_bytes() == before


def test_incomplete_lists_ambiguous_numbers_and_repeats_never_write(approved):
    service, _ = approved
    for change in (
        lambda r: r.update(id=OTHER),
        lambda r: r["release-group"].update(id=OTHER),
        lambda r: r["media"][0].update(position=2),
        lambda r: r["media"][0].update(position=True),
        lambda r: r["media"][1].pop("position"),
        lambda r: r["media"][1].update(**{"track-count": 2}),
        lambda r: r["media"][1].update(tracks=[]),
        lambda r: r["media"][1]["tracks"][0].update(position=True),
        lambda r: r["media"][1]["tracks"][0].update(recording={"id": OTHER}),
        lambda r: r["media"][0]["tracks"][0].update(recording={"id": RECORDING}),
        lambda r: r["media"][1].update(title="  "),
        lambda r: r["media"][1].update(title="Bad\nTitle"),
        lambda r: r["media"][1].update(title=["Guess"]),
        lambda r: r["media"][1].update(title="A" * 201),
    ):
        payload = release()
        change(payload)
        cache_release(service, payload)
        assert _plan(approved).title is None, payload
    single = release()
    single["media"] = single["media"][:1]
    cache_release(service, single)
    assert _plan(approved).status == "single_disc"
    unnamed = release()
    unnamed["media"][1].pop("title")
    cache_release(service, unnamed)
    assert _plan(approved).status == "untitled"


def test_normal_edition_pages_preserve_named_media_and_refuse_conflicting_lists(approved):
    from beatneat.providers.musicbrainz import _trimmed_edition

    service, _ = approved
    group_key = f"release-group-official-editions-page:v2:{GROUP}:0"
    page = _trimmed_edition(release(), disc_titles=True)
    assert page["media"][1]["title"] == DISC
    cache_release(service, {"releases": [page]}, key=group_key)
    assert _plan(approved).title == DISC
    different_title = release()
    different_title["media"][1]["title"] = "Other title"
    cache_release(service, different_title)
    assert _plan(approved).title is None


def test_safeguard_missing_recordings_totals_and_partial_pages(approved):
    service, _ = approved
    for alter in (
        lambda r: r["media"][0]["tracks"][0].pop("recording"),
        lambda r: r["media"][0]["tracks"][0].update(recording={"id": "unknown"}),
        lambda r: r["media"][1].update({"track-offset": 1}),
        lambda r: r.update({"media-count": 3}),
        lambda r: r.update({"track-count": 3}),
        lambda r: r["media"][1]["tracks"][0].update(length=10**400),
        lambda r: r["media"].append({**r["media"][0], "position": 3}),
        lambda r: r["media"][1].update(
            {
                "track-count": 2,
                "tracks": [*r["media"][1]["tracks"], {**r["media"][0]["tracks"][0], "position": 2}],
            }
        ),
    ):
        raw = release()
        alter(raw)
        cache_release(service, raw)
        assert _plan(approved).title is None


def test_approved_exact_edition_lookup_also_supplies_saved_titles(approved):
    from urllib.parse import urlencode

    from beatneat.providers.musicbrainz_tracklists import _EXACT_INCLUDES, _cache_key

    service, _ = approved
    base = musicbrainz_web_service_base(None)
    query = urlencode({"inc": _EXACT_INCLUDES, "fmt": "json"})
    cache_release(
        service,
        release(),
        key=_cache_key("exact-edition-release", f"{base}/release/{RELEASE}?{query}"),
    )
    assert _plan(approved).title == DISC


@pytest.mark.parametrize(
    "raw,candidate_album,written",
    [
        (ALBUM + " (Super Deluxe Edition)", ALBUM, ALBUM),
        ("June\u2019s Songs", "June\u2019s Songs", "June's Songs"),
    ],
)
def test_the_approved_album_can_differ_from_the_research_spelling(
    tmp_path, raw, candidate_album, written
):
    seeded = uat_seed.seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-disc-edition")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        with service.session_factory.begin() as session:
            candidate = session.get(IdentificationCandidateModel, seeded.candidate_id)
            candidate.album = candidate_album
        approve(service, seeded)
        with service.session_factory() as session:
            proposal = IdentificationReviewRepository(session).get_approved_decision(
                seeded.source_path, seeded.candidate_id
            )
            assert proposal.proposed_album == written
        cache_release(service, {**release(), "title": raw})
        approved = service, seeded
        assert _plan(approved, album=written).title == DISC
        assert _plan(approved, album="Another album").status == "mismatch"


def test_finished_disc_details_distinguish_an_incomplete_list_and_an_unnamed_disc(approved):
    from dataclasses import replace

    from sqlalchemy import select

    from beatneat.application.disc_titles import finished_disc_title
    from beatneat.db.models import ReviewDecisionModel
    from beatneat.db.repositories import InventoryRepository

    service, seeded = approved
    for complete in (True, False):
        payload = release()
        if complete:
            payload["media"][1].pop("title")
        else:
            payload["media"][1]["tracks"] = []
        cache_release(service, payload)
        with service.session_factory() as session:
            approval = IdentificationReviewRepository(session).get_approved_decision(
                seeded.source_path, seeded.candidate_id
            )
            decision = session.scalar(
                select(ReviewDecisionModel).where(ReviewDecisionModel.id == approval.id)
            )
            inventory = InventoryRepository(session).get_by_path(seeded.source_path)
            record = replace(inventory, album=ALBUM, disc_number=2, track_number=1)
            args = session, service._settings(), record, decision
            assert finished_disc_title(*args) == (
                None,
                "The approved release gives this disc no title."
                if complete
                else "needs research first",
            )
            assert finished_disc_title(*args, include_details=True) == (
                None,
                "The title of disc 2 isn't known, so it stays empty."
                if complete
                else (
                    "The saved track list is incomplete. "
                    "Research the song again to get the disc title."
                ),
            )


@pytest.mark.parametrize("failure", ["missing", "offline"])
def test_finished_song_explains_unreadable_file_instead_of_claiming_a_title(
    approved, failure, monkeypatch
):
    import builtins
    from dataclasses import replace

    from sqlalchemy import select

    from beatneat.application.disc_titles import finished_disc_title
    from beatneat.db.models import ReviewDecisionModel
    from beatneat.db.repositories import InventoryRepository

    service, seeded = approved
    cache_release(service, release())
    with service.session_factory() as session:
        approval = IdentificationReviewRepository(session).get_approved_decision(
            seeded.source_path, seeded.candidate_id
        )
        decision = session.scalar(
            select(ReviewDecisionModel).where(ReviewDecisionModel.id == approval.id)
        )
        inventory = InventoryRepository(session).get_by_path(seeded.source_path)
        record = replace(inventory, album=ALBUM, disc_number=2, track_number=1)
        if failure == "missing":
            record = replace(record, path=record.path.with_name("Missing.mp3"))
        else:
            original_open = builtins.open

            def offline(path, *args, **kwargs):
                if str(path) == str(record.path):
                    raise OSError("Drive offline")
                return original_open(path, *args, **kwargs)

            monkeypatch.setattr(builtins, "open", offline)
        assert finished_disc_title(session, service._settings(), record, decision) == (
            None,
            "The file can't be read now.",
        )


def test_an_ape_disc_title_counts_as_filled_even_without_an_id3v2_tag(approved):
    from mutagen.apev2 import APEv2
    from mutagen.id3 import ID3

    service, seeded = approved
    cache_release(service, release())
    source = seeded.source_path
    ID3(source).delete(source)
    assert _plan(approved).title == DISC
    ape = APEv2()
    ape["DiscSubtitle"] = "My Disc"
    ape.save(source)
    assert _plan(approved).status == "present"
    ID3().save(source, v2_version=4)
    assert _plan(approved).status == "present"


def test_disc_preview_uses_the_configured_album_title_source(approved):
    service, seeded = approved
    raw = release()
    raw["title"] = "Different release title"
    raw["release-group"]["title"] = ALBUM
    cache_release(service, raw)
    service.update_settings({"fill_missing_disc_titles": True})

    def status():
        plan = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        return plan["manifest"]["managed_values"]["disc_title"]["status"]

    assert status() == "mismatch"
    service.update_settings({"album_title_source": "release_group_title"})
    assert status() == "ready"
    raw["release-group"]["title"] = [ALBUM]
    cache_release(service, raw)
    assert status() == "incomplete"
