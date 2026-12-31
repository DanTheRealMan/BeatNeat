"""0.7.91: review findings and the write-time rules (second set).

* the tranche verification of a kept current cover (ruling as) and of the same picture already
  embedded; the eligible row's message;
* the Library's album spelling at write time (``approved_album_spelling``);
* ruling bn's plain album artist (``album_artist_accompaniment_credit``);
* the Full Auto holds of the new moderate and identity markers, and the preview binding of the
  write-time settings only when changed.

Synthetic data, images made in memory and the UAT sandbox only.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Iterator
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image, ImageDraw
from sqlalchemy import select
from tests.unit.automation.test_v0777_full_auto_release_rules import _facts, _twin
from tests.unit.automation.test_v0784_curation_rules_interfaces import _CONTEXT, _candidate

import beatneat.automation.tranche_operations as tranche_module
from beatneat.application.album_spelling import (
    LibraryAlbumSpellings,
    library_album_spelling,
    related_acts,
)
from beatneat.application.artwork_service import a_side_search_title
from beatneat.application.credit_spelling import LibraryArtistSpellings, plain_album_artist
from beatneat.application.release_policy import (
    ALBUM_BEFORE_SINGLE_FIRST_MARKER,
    ALBUM_BEFORE_SINGLE_REVIEW_MARKER,
    CLASSICAL_VA_COPY_HOLD_MARKER,
    COUNTRY_EDITIONS_REVIEW_MARKER,
    CREDITED_NAME_MARKER,
    DEBUT_SINGLES_COLLECTION_MARKER,
    DURATION_MISMATCH_MARKER,
    IDENTITY_CONFLICT_FINGERPRINT_MARKER,
    IDENTITY_RISK_FINGERPRINT_MARKER,
    INSTRUMENTAL_FILE_NAME_MARKER,
    LATER_MAIN_EDITION_ORIGINAL_DATE_MARKER,
    LIBRARY_COPIES_DISAGREE_MARKER,
    LIBRARY_COPY_SETTLED_MARKER,
    MACHINE_RENAMED_FILE_NAME_MARKER,
    NEW_MIX_RERELEASE_DATE_MARKER,
    ORIGINAL_COUNTRY_EDITION_MARKER,
    ORIGINAL_EDITION_POSITION_MARKER,
    ORIGINAL_LP_YEAR_KEPT_MARKER,
    SHOWCASE_GROUP_ALBUM_MARKER,
    STEREO_RERECORDING_HOLD_MARKER,
    UNFINGERPRINTABLE_MARKER,
    UNORDERED_SINGLE_COMPILATION_REVIEW_MARKER,
    UNORDERED_SINGLE_COMPILATION_SINGLE_MARKER,
    UNORDERED_SINGLE_HITS_COLLECTION_REVIEW_MARKER,
    UNORDERED_SINGLE_HITS_COLLECTION_SINGLE_MARKER,
    VA_ORIGINAL_MARKER,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.application.written_twin import written_twin_rule_conflicts
from beatneat.audio.id3_reader import inspect_mp3
from beatneat.automation.service import (
    _FULL_AUTO_CURATION_RULE_0791_DEFAULTS,
    _IDENTITY_HOLD_MARKERS,
    AutomationService,
    _artwork_perceptual_hash,
    _cover_kept_message,
    _full_auto_candidate_has_canonical_original_release,
)
from beatneat.automation.tranche_operations import _FULL_AUTO_DETAIL, TrancheOperations
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.curation_rules_0791 import split_accompaniment

pytestmark = pytest.mark.allow_loopback


# ---- the tranche verification of a cover that stayed ---------------------------------------------


def _picture(size: int, *, variant: int = 0) -> bytes:
    image = Image.new("RGB", (size, size), (240, 240, 240))
    draw = ImageDraw.Draw(image)
    if variant == 0:
        draw.rectangle((0, 0, size // 2, size), fill=(20, 40, 160))
        draw.ellipse((size // 4, size // 4, size * 3 // 4, size * 3 // 4), fill=(200, 30, 30))
    else:
        draw.rectangle((0, size // 2, size, size), fill=(10, 120, 30))
        draw.polygon(((0, 0), (size, 0), (size // 2, size // 2)), fill=(250, 200, 0))
    out = BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def _item(full_auto: dict[str, Any], cover: dict[str, Any]) -> Any:
    return SimpleNamespace(
        detail={"full_auto": full_auto},
        decision_document={"cover": cover},
        state="written",
        outcome="applied",
        decision="candidate",
        inventory_record_id=None,
        current_path="M:/Music/Song.mp3",
    )


@pytest.fixture
def tranche(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[TrancheOperations, dict[str, Any]]]:
    state: dict[str, Any] = {"front": _picture(600)}
    monkeypatch.setattr(
        tranche_module,
        "read_media_embedded_front_cover",
        lambda _path: None if state["front"] is None else SimpleNamespace(data=state["front"]),
    )
    operations = TrancheOperations(SimpleNamespace(_reviewed_cover_store=lambda: None))  # type: ignore[arg-type]
    monkeypatch.setattr(operations, "_current", lambda _item: Path("M:/Music/Song.mp3"))
    monkeypatch.setattr(operations, "_read_back", lambda _item, _full_auto: [])
    yield operations, state


def test_the_kept_cover_reason_reaches_the_tranche_summary() -> None:
    """Example: Full Auto set artwork_current_cover_kept, but the tranche's summary
    of the item left it out, so every such row failed reviewed_cover_not_embedded."""

    assert "artwork_current_cover_kept" in _FULL_AUTO_DETAIL


def test_the_verification_accepts_a_kept_cover_and_the_same_picture(
    tranche: tuple[TrancheOperations, dict[str, Any]],
) -> None:
    operations, state = tranche
    cover = {"sha256": "a" * 64, "perceptual_hash": _artwork_perceptual_hash(_picture(300))}
    kept = operations._verify(_item({"artwork_current_cover_kept": "same_picture"}, cover))
    assert "reviewed_cover_not_embedded" not in kept
    # Nothing recorded, but the embedded front is the decided picture at another size.
    assert "reviewed_cover_not_embedded" not in operations._verify(_item({}, cover))
    # The decided bytes themselves.
    exact = {"sha256": hashlib.sha256(state["front"]).hexdigest()}
    assert "reviewed_cover_not_embedded" not in operations._verify(_item({}, exact))
    # Another picture, or no front at all, is still a failure.
    state["front"] = _picture(600, variant=1)
    assert "reviewed_cover_not_embedded" in operations._verify(_item({}, cover))
    state["front"] = None
    assert "reviewed_cover_not_embedded" in operations._verify(_item({}, cover))


def test_an_eligible_rows_kept_cover_is_not_called_a_kept_row() -> None:
    eligible = _cover_kept_message(Path("Song.mp3"), "same_picture", keep_row=False)
    assert "kept row" not in eligible
    assert "album the approval keeps" in eligible
    assert "a kept row's cover" in _cover_kept_message(Path("Song.mp3"), "same_picture")


# ---- the Library's album spelling ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("left", "right", "related"),
    [
        ("Joan Jett", "Joan Jett & The Blackhearts", True),
        ("Martha and the Vandellas", "Martha Reeves and the Vandellas", True),
        ("Nilsson", "Harry Nilsson", True),
        ("DJ Jazzy Jeff & the Fresh Prince", "Jazzy Jeff & Fresh Prince", True),
        ("Janet", "Janet Jackson", True),
        ("Elvis Presley", "Elvis Costello", False),
        ("Various Artists", "Janet Jackson", False),
        ("Various Artists", "Various Artists", True),
    ],
)
def test_related_acts(left: str, right: str, related: bool) -> None:
    assert related_acts(left, right) is related


def test_the_librarys_majority_spelling_of_the_album() -> None:
    library = LibraryAlbumSpellings.of(
        *([("The Velvet Rope", "Janet Jackson")] * 7),
        *([("The Velvet Rope", "Janet")] * 5),
        ("I Love Rock \u2019n Roll", "Joan Jett & The Blackhearts"),
        ("I Love Rock \u2019n Roll", "Joan Jett & The Blackhearts"),
        ("Some Other Album", "Janet Jackson"),
    )
    peers = library.peers("The Velvet Rope", "Janet", excluding=("The Velvet Rope", "Janet"))
    found = library_album_spelling("The Velvet Rope", "Janet", peers, source="album_key")
    assert (found.album, found.album_artist, found.source) == (
        "The Velvet Rope",
        "Janet Jackson",
        "album_key",
    )
    rock = library.peers("I Love Rock 'n Roll", "Joan Jett", excluding=(None, None))
    converged = library_album_spelling("I Love Rock 'n Roll", "Joan Jett", rock, source="album_key")
    assert (converged.album, converged.album_artist) == (
        "I Love Rock \u2019n Roll",
        "Joan Jett & The Blackhearts",
    )
    # A tie keeps the researched spelling; Various Artists never converges to an act.
    tie = Counter({("Hits", "Janet"): 1, ("Hits", "Janet Jackson"): 1})
    assert library_album_spelling("Hits", "Janet", tie, source="album_key").source is None
    va = Counter({("Hits", "Janet Jackson"): 3})
    assert library_album_spelling("Hits", "Various Artists", va, source="album_key").source is None


# ---- ruling bn: the plain album artist -----------------------------------------------------------


def test_ruling_bn_the_plain_album_artist() -> None:
    assert plain_album_artist("Neil Sedaka with Stan Applebaum and His Orchestra") == "Neil Sedaka"
    assert plain_album_artist("Frank Sinatra with Orchestra Conducted by Nelson Riddle") == (
        "Frank Sinatra"
    )
    # The act's own ensemble only when the Library knows the plain name.
    assert plain_album_artist("Count Basie and His Orchestra") == "Count Basie and His Orchestra"
    known = LibraryArtistSpellings.of(album_artists=["Count Basie"])
    assert plain_album_artist("Count Basie and His Orchestra", spellings=known) == "Count Basie"
    assert plain_album_artist("Bill Haley & His Comets") == "Bill Haley & His Comets"
    assert split_accompaniment("Santana with Rob Thomas") is None


# ---- Full Auto ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "marker",
    [
        DEBUT_SINGLES_COLLECTION_MARKER,
        UNORDERED_SINGLE_HITS_COLLECTION_REVIEW_MARKER,
        COUNTRY_EDITIONS_REVIEW_MARKER,
        UNORDERED_SINGLE_COMPILATION_REVIEW_MARKER,
        ALBUM_BEFORE_SINGLE_REVIEW_MARKER,
        INSTRUMENTAL_FILE_NAME_MARKER,
        MACHINE_RENAMED_FILE_NAME_MARKER,
        LIBRARY_COPIES_DISAGREE_MARKER,
    ],
)
def test_the_rulings_moderate_markers_hold_the_proposal(marker: str) -> None:
    assert _full_auto_candidate_has_canonical_original_release(_candidate(), **_CONTEXT)
    assert not _full_auto_candidate_has_canonical_original_release(_candidate(marker), **_CONTEXT)


@pytest.mark.parametrize(
    "marker",
    [
        UNORDERED_SINGLE_HITS_COLLECTION_SINGLE_MARKER,
        LATER_MAIN_EDITION_ORIGINAL_DATE_MARKER,
        CREDITED_NAME_MARKER,
        SHOWCASE_GROUP_ALBUM_MARKER,
        ORIGINAL_COUNTRY_EDITION_MARKER,
        NEW_MIX_RERELEASE_DATE_MARKER,
        UNORDERED_SINGLE_COMPILATION_SINGLE_MARKER,
        ALBUM_BEFORE_SINGLE_FIRST_MARKER,
        ORIGINAL_LP_YEAR_KEPT_MARKER,
        LIBRARY_COPY_SETTLED_MARKER,
        ORIGINAL_EDITION_POSITION_MARKER,
    ],
)
def test_the_rulings_informational_markers_leave_the_usual_gates(marker: str) -> None:
    assert _full_auto_candidate_has_canonical_original_release(_candidate(marker), **_CONTEXT)


def test_the_identity_holds_name_their_reason() -> None:
    assert set(_IDENTITY_HOLD_MARKERS) == {
        INSTRUMENTAL_FILE_NAME_MARKER,
        MACHINE_RENAMED_FILE_NAME_MARKER,
        LIBRARY_COPIES_DISAGREE_MARKER,
        CLASSICAL_VA_COPY_HOLD_MARKER,
        # 0.7.92: damaged or concatenated audio.
        DURATION_MISMATCH_MARKER,
        # 0.7.94 part B, A8: the identity check before research.
        IDENTITY_CONFLICT_FINGERPRINT_MARKER,
        IDENTITY_RISK_FINGERPRINT_MARKER,
        UNFINGERPRINTABLE_MARKER,
        # 0.7.97 part A, P3-13: a stereo copy of a pre-stereo hit.
        STEREO_RERECORDING_HOLD_MARKER,
    }
    reasons = {reason for reason, _message in _IDENTITY_HOLD_MARKERS.values()}
    assert reasons == {
        "instrumental_file_name",
        "machine_renamed_file_name",
        "library_copies_disagree",
        "classical_va_copy",
        "duration_mismatch",
        "identity_conflict_fingerprint",
        "identity_risk_fingerprint",
        "unfingerprintable",
        "stereo_rerecording",
    }


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0791-production-fixes")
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


def test_the_plain_album_artist_at_write_time(service: AutomationService) -> None:
    def album_artist(artist: str) -> str | None:
        value, _locked = service._decision_album_artist(
            current_artist=artist,
            current_album_artist=artist,
            decision_album="Stairway to Heaven",
            researched=SimpleNamespace(  # type: ignore[arg-type]
                album="Stairway to Heaven", album_artist=artist, provider="musicbrainz"
            ),
            artist=artist,
            finish=False,
        )
        return value

    credit = "Neil Sedaka with Stan Applebaum and His Orchestra"
    assert album_artist(credit) == "Neil Sedaka"
    # "accompanied by" is no guest credit album_artist_featured_credit drops; ruling bn does.
    accompanied = "Perry Como accompanied by Mitchell Ayres and His Orchestra"
    assert album_artist(accompanied) == "Perry Como"
    service.update_settings({"album_artist_accompaniment_credit": "as_credited"})
    assert album_artist(accompanied) == accompanied


def test_the_album_spelling_at_write_time(service: AutomationService) -> None:
    with service.session_factory() as session:
        record = session.scalar(select(InventoryRecordModel))
        assert record is not None
        for index in range(3):
            session.add(
                InventoryRecordModel(
                    path=str(Path(record.path).with_name(f"velvet-{index}.mp3")),
                    normalized_path=normalize_path(
                        Path(record.path).with_name(f"velvet-{index}.mp3")
                    ),
                    filename=f"velvet-{index}.mp3",
                    size_bytes=1,
                    modified_time_ns=1,
                    status="ok",
                    discovered_at=record.discovered_at,
                    album="The Velvet Rope",
                    album_artist="Janet Jackson",
                    artist="Janet Jackson",
                    title=f"Track {index}",
                    artwork_count=0,
                )
            )
        session.commit()
    # 0.7.97 part A: by default a related name converges only within one act and
    # in the preferred spelling order; "Janet" (the release's billing) stays.
    assert service._converged_album_spelling(
        "The Velvet Rope", "Janet", release_group_id=None, inventory_id=-1, current=(None, None)
    ) == ("The Velvet Rope", "Janet")
    service.update_settings(
        {
            "album_artist_convergence_scope": "album_title",
            "album_artist_convergence_spelling": "library_majority",
        }
    )
    converged = service._converged_album_spelling(
        "The Velvet Rope", "Janet", release_group_id=None, inventory_id=-1, current=(None, None)
    )
    assert converged == ("The Velvet Rope", "Janet Jackson")
    service.update_settings({"approved_album_spelling": "as_researched"})
    assert service._converged_album_spelling(
        "The Velvet Rope", "Janet", release_group_id=None, inventory_id=-1, current=(None, None)
    ) == ("The Velvet Rope", "Janet")


def test_the_approval_records_the_librarys_album_spelling_and_apply_writes_it(
    tmp_path: Path,
) -> None:
    """The album title converges when the approval is recorded, so Apply writes exactly the
    approved values: the transaction's durable authority refuses a manifest whose album differs
    from the approval's ("File Apply requires the exact immutable Review execution snapshot")."""

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0791-album-authority")
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory() as session:
            record = session.scalar(select(InventoryRecordModel))
            assert record is not None
            for index in range(3):
                peer = Path(record.path).with_name(f"peer-{index}.mp3")
                session.add(
                    InventoryRecordModel(
                        path=str(peer),
                        normalized_path=normalize_path(peer),
                        filename=peer.name,
                        size_bytes=1,
                        modified_time_ns=1,
                        status="ok",
                        discovered_at=record.discovered_at,
                        album="Synthetic Verified-Album",
                        album_artist="MP3 Cleaner UAT",
                        artist="MP3 Cleaner UAT",
                        title=f"Peer {index}",
                        artwork_count=0,
                    )
                )
            session.commit()
        service.approve(seeded.source_path, seeded.candidate_id)
        with service.session_factory() as session:
            decision = IdentificationReviewRepository(session).get_approved_decision(
                seeded.source_path, seeded.candidate_id
            )
        assert decision is not None
        assert decision.proposed_album == "Synthetic Verified-Album"
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
        )
        written = inspect_mp3(seeded.source_path).metadata
        assert (written.album, written.date) == ("Synthetic Verified-Album", "2026-01-01")
    finally:
        service.close()


def test_the_write_time_settings_are_bound_only_when_changed(service: AutomationService) -> None:
    assert _FULL_AUTO_CURATION_RULE_0791_DEFAULTS == {
        "album_artist_accompaniment_credit": "plain_name",
        "album_choice_credited_name": "credited_name",
        "approved_album_spelling": "library_majority",
    }
    with service.session_factory() as session:
        record = session.scalar(select(InventoryRecordModel))
        assert record is not None
        path = Path(record.path)
    default = service.preview_full_auto([path])
    assert not set(_FULL_AUTO_CURATION_RULE_0791_DEFAULTS) & set(default["preview"]["settings"])
    service.update_settings({"approved_album_spelling": "as_researched"})
    changed = service.preview_full_auto([path])
    assert changed["preview"]["settings"]["approved_album_spelling"] == "as_researched"
    assert changed["confirmation_id"] != default["confirmation_id"]


# ---- the AGREE shortcut's guards in the tool's own paths ---------------------------------------


def test_a_twin_written_with_the_track_artist_on_a_va_soundtrack_waits() -> None:
    """#868 Next Friday: the twin's album is research's VA original, but its write named the
    track artist as album artist; the copy no longer repeats it automatically."""

    summary = (
        'Deep Research ...; its earliest official release is the soundtrack "Next Friday" (1999), '
        'taken as the original album with album artist "Various Artists" (original-album '
        f"verification v18); {VA_ORIGINAL_MARKER}. Human review remains required."
    )
    twin = replace(
        _twin(album="Next Friday", album_artist="Ice Cube", date="1999"),
        release=_facts(summary, album="Next Friday"),
    )
    rules = {conflict.rule for conflict in written_twin_rule_conflicts(twin)}
    assert "va_album_track_artist" in rules
    va = replace(twin, values=replace(twin.values, album_artist="Various Artists"))
    assert "va_album_track_artist" not in {
        conflict.rule for conflict in written_twin_rule_conflicts(va)
    }


@pytest.mark.parametrize(
    ("release_types", "tracks", "a_side"),
    [
        (("Single",), 2, "Tell Me"),
        ((), None, "Tell Me"),
        ((), 12, None),
        # A 78 is often catalogued as an album: the type alone proves nothing.
        (("Album",), None, "Tell Me"),
    ],
)
def test_an_lp_titled_after_two_songs_is_not_searched_as_a_single(
    release_types: tuple[str, ...], tracks: int | None, a_side: str | None
) -> None:
    found = a_side_search_title(
        "Tell Me / The Mountain's High", release_types=release_types, release_track_total=tracks
    )
    assert found == a_side
    assert a_side_search_title("Tell Me / The Mountain's High", enabled=False) is None
