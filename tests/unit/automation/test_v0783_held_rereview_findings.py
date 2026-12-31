"""0.7.83: the tool findings of a held-row re-review (996 held rows).

The re-review listed 37 rows whose 0.7.80 proposal contradicts a ruling. Replayed offline on the
saved research (a read-only extract of a library, Full Auto's decision only), 0.7.82 would still
write six of them automatically: three album writes (#358 and #601 on the catalog route, #682 on
the full route) and three identity-only writes. The fixtures below carry each row's evidence (the
research markers, the durations, the file name, the tags) into the synthetic sandbox:

* #358 "Auld Lang Syne" (Guy Lombardo, catalog route, fingerprint disagrees, an edit not of the
  album's era), #601 "December, 1963" (catalog route, no release, fingerprint disagrees) and
  #618 "Here Comes the Hotstepper" (a hits collection): the catalog route is not taken for a
  proposal the fingerprint does not name (``full_auto_fingerprint_disagrees_release``);
* #682 "My Baby" (Lil' Romeo): the header says 333.1 s, the decoded audio 222.0 s
  (``full_auto_unreliable_header_duration``);
* #9 "Comedy - South Park - (Big Gay Al) - Back That Ass Up.mp3" tagged Al Green "Back Up
  Train": a file name of several parts none naming the act or the song
  (``proposal_names_another_act``, under ``full_auto_identity_mismatch``);
* #274 "Track01" (Pickin' On Shania Twain) matched to Jakob Pischeltsrieder's "Track01"
  (``full_auto_placeholder_title``);
* #234 and #817 (another act's recording) stay held by 0.7.77's ``proposal_names_another_act``.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

import beatneat.automation.service as automation_module
from beatneat.application.proposal_quality import (
    filename_segments_name_another_act_and_song,
    title_is_placeholder,
)
from beatneat.application.release_policy import (
    EDIT_ERA_UNPROVEN_MARKER,
    EDIT_IDENTITY_MARKER,
    FINGERPRINT_DISAGREES_MARKER,
    FINGERPRINT_LEAD_SOURCE,
    ORIGINAL_ALBUM_VERIFICATION_MARKER,
    OTHER_ACT_RECORDING_MARKER,
    PRECISION_GUARDS_POLICY_MARKER,
    RELEASE_RULES_POLICY_MARKER,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import (
    AutomationService,
    _full_auto_catalog_fingerprint_disagrees,
)
from beatneat.config import UserSettings
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path

_BASE = (
    "Deep Research used current tags, MusicBrainz indexed search, canonical recording data, "
    "local-versus-reference duration, and original-release chronology "
    f"({ORIGINAL_ALBUM_VERIFICATION_MARKER}){{extra}}. Human review remains required. "
    f"{PRECISION_GUARDS_POLICY_MARKER}. {RELEASE_RULES_POLICY_MARKER}."
)


def _summary(*markers: str, lead: str | None = None) -> str:
    text = _BASE.replace("{extra}", "".join(f"; {marker}" for marker in markers))
    return text if lead is None else text.replace("current tags", lead)


# Row #358's lead: catalog route, "same-length sibling recording lead", the fingerprint
# disagrees and the edit was not released in the album's era.
_AULD_LANG_SYNE = _summary(
    FINGERPRINT_DISAGREES_MARKER,
    EDIT_ERA_UNPROVEN_MARKER,
    lead="same-length sibling recording lead",
)
# Row #601's lead: catalog route without a release, the fingerprint disagrees.
_DECEMBER_1963 = _summary(
    FINGERPRINT_DISAGREES_MARKER, "original album tracklist lists the song v1"
)
# A radio edit of the album track (identity from the edit's own recording): it takes the album.
_RADIO_EDIT = _summary(FINGERPRINT_DISAGREES_MARKER, EDIT_IDENTITY_MARKER)


def _candidate(summary: str = _summary(), **changes: object) -> Any:
    values: dict[str, object] = {
        "id": "candidate",
        "provider": "musicbrainz-deep-research",
        "title": "My Baby",
        "artist": "Lil' Romeo",
        "album": "Lil' Romeo",
        "release_date": "2001-07-03",
        "original_release_date": "2001",
        "query_summary": summary,
    }
    values.update(changes)
    return SimpleNamespace(**values)


# ---- pure rules ---------------------------------------------------------------------------------


def test_a_file_name_of_several_parts_naming_another_act_and_song() -> None:
    row_9 = Path("M:/Music/Main Library/Comedy - South Park - (Big Gay Al) - Back That Ass Up.mp3")
    assert filename_segments_name_another_act_and_song(
        row_9, title="Back Up Train", artist="Al Green"
    )
    for name in (
        "030(16) - Al Green - Back Up Train.mp3",  # a chart prefix: the act is named
        "Soundtrack - Al Green - Back Up Train.mp3",
        "Comedy - South Park - Back Up Train (Live).mp3",  # the song is named
        "Al Green - Back Up Train.mp3",  # two parts: the explicit identity's rules decide
        "07 - Back Up Train.mp3",
    ):
        assert not filename_segments_name_another_act_and_song(
            Path(name), title="Back Up Train", artist="Al Green"
        ), name
    assert not filename_segments_name_another_act_and_song(row_9, title=None, artist="Al Green")


@pytest.mark.parametrize(
    ("title", "placeholder"),
    [
        ("Track01", True),
        ("Track 10", True),
        ("track_06", True),
        ("Untitled", True),
        ("Piste 3", True),
        ("Track of My Tears", False),
        ("Tracks of My Tears", False),
        ("Back on Track", False),
        ("", False),
        (None, False),
    ],
)
def test_placeholder_titles(title: str | None, placeholder: bool) -> None:
    assert title_is_placeholder(title) is placeholder


def test_the_catalog_route_needs_the_fingerprint_unless_the_file_is_an_edit() -> None:
    assert _full_auto_catalog_fingerprint_disagrees(_candidate(_AULD_LANG_SYNE))
    assert _full_auto_catalog_fingerprint_disagrees(
        _candidate(_DECEMBER_1963, provider_release_id=None)
    )
    assert not _full_auto_catalog_fingerprint_disagrees(_candidate(_RADIO_EDIT))
    assert not _full_auto_catalog_fingerprint_disagrees(_candidate(_summary()))
    # A recording the fingerprint itself named is never "disagreeing".
    assert not _full_auto_catalog_fingerprint_disagrees(
        _candidate(_AULD_LANG_SYNE, provider="acoustid+musicbrainz")
    )


def test_the_evidence_gate_holds_an_unreliable_header_and_a_placeholder() -> None:
    gate = AutomationService._full_auto_evidence_gate
    settings = UserSettings()
    # Row #682: the header says 5:33, the decoded audio 3:42 (= the album track).
    my_baby = SimpleNamespace(
        title="My Baby", duration_seconds=333.064, fingerprint_duration_seconds=222.04
    )
    with pytest.raises(automation_module._FullAutoExpectedOutcome) as held:
        gate(my_baby, _candidate(), settings, lock_album=False)
    assert held.value.classification == {
        "reason": "header_duration_unreliable",
        "header_seconds": 333.1,
        "decoded_seconds": 222.0,
    }
    gate(my_baby, _candidate(), settings, lock_album=True)  # the identity route keeps the album
    gate(
        my_baby,
        _candidate(),
        settings.model_copy(update={"full_auto_unreliable_header_duration": "decoded"}),
        lock_album=False,
    )
    agreeing = SimpleNamespace(
        title="My Baby", duration_seconds=222.1, fingerprint_duration_seconds=222.04
    )
    gate(agreeing, _candidate(), settings, lock_album=False)
    # Row #274: a placeholder title matched to another act's placeholder.
    track01 = SimpleNamespace(
        title="Track01", duration_seconds=230.27, fingerprint_duration_seconds=230.27
    )
    other_act = _candidate(
        title="Track01", artist="Jakob Pischeltsrieder", album="Zwergerlgschichten"
    )
    with pytest.raises(automation_module._FullAutoExpectedOutcome) as held:
        gate(track01, other_act, settings, lock_album=True)
    assert held.value.classification == {"reason": "placeholder_title", "title": "Track01"}
    gate(
        track01,
        other_act,
        settings.model_copy(update={"full_auto_placeholder_title": "allow"}),
        lock_album=True,
    )
    # The fingerprint names the recording: a placeholder title is no doubt then.
    confirmed = _candidate(
        _summary(lead=FINGERPRINT_LEAD_SOURCE), title="Track01", artist="Pickin' On Shania Twain"
    )
    gate(track01, confirmed, settings, lock_album=False)


# ---- the gate in the sandbox -----------------------------------------------------------------


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0783-findings")
    opened = AutomationService.open(seeded.app_paths)
    try:
        opened.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        yield opened
    finally:
        opened.close()


def _record(service: AutomationService, **changes: object) -> Path:
    with service.session_factory.begin() as session:
        record = session.scalar(select(InventoryRecordModel))
        assert record is not None
        for field, value in changes.items():
            setattr(record, field, value)
        return Path(record.path)


def _set(service: AutomationService, **candidate: object) -> str:
    # The sandbox's candidate came from the fingerprint (acoustid+musicbrainz); the rows'
    # proposals came from Deep Research.
    candidate = {"provider": "musicbrainz-deep-research", **candidate}
    with service.session_factory.begin() as session:
        model = session.scalar(select(IdentificationCandidateModel))
        assert model is not None
        for field, value in candidate.items():
            setattr(model, field, value)
        return str(model.id)


def _refused(service: AutomationService, path: Path, candidate_id: str, **locks: bool) -> Any:
    with pytest.raises(automation_module._FullAutoExpectedOutcome) as held:
        service.approve(path, candidate_id, decision_origin="full_auto", **locks)
    return dict(held.value.classification or {})


def test_row_9_a_file_name_naming_another_act_and_song_is_held(service: AutomationService) -> None:
    path = _record(service)
    renamed = path.with_name("Comedy - South Park - (Big Gay Al) - Back That Ass Up.mp3")
    path.rename(renamed)
    _record(
        service,
        path=str(renamed),
        normalized_path=normalize_path(renamed),
        filename=renamed.name,
        title="Back Up Train",
        artist="Al Green",
    )
    candidate_id = _set(
        service,
        title="Back Up Train",
        artist="Al Green",
        album="Back Up Train",
        original_release_date="1967",
        query_summary=_summary(),
    )

    assert _refused(service, renamed, candidate_id) == {
        "reason": "proposal_names_another_act",
        "identity_conflict": "filename_act and song",
    }
    service.update_settings({"full_auto_identity_mismatch": "write_confident_fields"})
    assert service.approve(renamed, candidate_id, decision_origin="full_auto")["approved"]


def test_row_682_an_unreliable_header_holds_the_album_write(service: AutomationService) -> None:
    path = _record(service, duration_seconds=333.064125, fingerprint_duration_seconds=222.04)
    candidate_id = _set(service, query_summary=_summary())

    assert _refused(service, path, candidate_id)["reason"] == "header_duration_unreliable"
    # The identity route (the album kept) and a reviewer's approval are not held.
    assert service.approve(path, candidate_id, decision_origin="full_auto", lock_album=True)[
        "approved"
    ]
    assert service.approve(path, candidate_id)["approved"]
    service.update_settings({"full_auto_unreliable_header_duration": "decoded"})
    assert service.approve(path, candidate_id, decision_origin="full_auto")["approved"]


def test_row_274_a_placeholder_title_is_held(service: AutomationService) -> None:
    path = _record(service, title="Track01", artist="Pickin' On Shania Twain")
    candidate_id = _set(
        service,
        title="Track01",
        artist="Jakob Pischeltsrieder",
        album="Zwergerlgschichten",
        original_release_date="2017",
        query_summary=_summary(),
    )

    assert _refused(service, path, candidate_id, lock_album=True) == {
        "reason": "placeholder_title",
        "title": "Track01",
    }
    service.update_settings({"full_auto_placeholder_title": "allow"})
    assert service.approve(path, candidate_id, decision_origin="full_auto", lock_album=True)[
        "approved"
    ]


@pytest.mark.parametrize("row", ["234", "817"])
def test_rows_234_and_817_another_acts_recording_stays_held(
    service: AutomationService, row: str
) -> None:
    from beatneat.application.review_warnings import TITLE_WARNING

    proposal = {
        "234": {"artist": "Andrew Lloyd Webber", "title": "Don't Cry for Me Argentina"},
        "817": {"artist": "Danny Elfman", "title": "Main Titles", "album": "Dick Tracy"},
    }[row]
    path = _record(service)
    candidate_id = _set(service, query_summary=_summary(OTHER_ACT_RECORDING_MARKER), **proposal)

    assert _refused(service, path, candidate_id) == {"approval_warnings": [TITLE_WARNING]}
    # Even without the title warning, the other recording still blocks approval.
    _record(service, title=proposal["title"])
    assert _refused(service, path, candidate_id) == {"reason": "proposal_names_another_act"}


def test_rows_358_and_601_the_catalog_route_is_not_taken(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _record(service)
    monkeypatch.setattr(
        automation_module, "_catalog_album_evidence_is_sufficient", lambda *_a, **_k: True
    )
    with service.session_factory() as session:
        model = session.scalar(select(IdentificationCandidateModel))
        assert model is not None
        candidate_id = str(model.id)

    def proven(summary: str, **changes: object) -> bool:
        _set(service, query_summary=summary, **changes)
        from beatneat.db.review_repository import IdentificationReviewRepository

        with service.session_factory() as session:
            candidate = IdentificationReviewRepository(session).get_dossier(candidate_id)
        assert candidate is not None
        return service._full_auto_catalog_album_proven(candidate.candidate, None, path=path)

    assert proven(_summary())
    assert not proven(_AULD_LANG_SYNE)
    assert not proven(_DECEMBER_1963, provider_release_id=None)
    assert proven(_RADIO_EDIT)
    service.update_settings({"full_auto_fingerprint_disagrees_release": "allow"})
    assert proven(_AULD_LANG_SYNE)
