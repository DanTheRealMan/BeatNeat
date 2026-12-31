"""0.9.10: one order for an artist's spelling, the same in every place that decides one.

Your own pick in Artist names, then the band's preferred spelling, then the name in your alphabet
(only while that setting is on), then Plex's name and the rest. The table gives one expected
result per row, and every place is asked for it: Artist names, an approval (the service, the
desktop, and a Review page with its cached evidence), the album's spelling (with and without
that evidence) and the check of approved values. "The spelling most copies use" is a setting for
every artist, so a pick for one of them comes before it too. An approval recorded under the old
order is never written: it says why it is made again. Invented names and synthetic files only.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, NamedTuple

import pytest
from sqlalchemy import select, text
from tests.unit.automation import test_artist_alphabet_service as alphabet_library
from tests.unit.automation.test_v0746_artist_names import write_mp3

from beatneat.application.album_spelling import LibraryAlbumSpellingCache
from beatneat.application.artist_alphabet import invalidate_alphabet_names
from beatneat.application.credit_spelling import LibrarySpellingCache
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.review_album_artist import (
    ReviewAlbumArtistEvidence,
    ReviewAlbumArtistRules,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.application.write_readiness import WriteRefusedError
from beatneat.automation.approved_contradiction_operations import ArtistSpellingAuthority
from beatneat.automation.artist_name_operations import (
    ArtistNameOperations,
    invalidate_artist_name_model_cache,
)
from beatneat.automation.browser_review.apply_preview import ApplyRefused, BrowserApplyPreview
from beatneat.automation.service import AutomationService
from beatneat.db.artist_name_repository import ArtistNameAuthorityStore
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.domain.artist_names import PreferredSpellings, artist_spelling_key, chosen_spelling
from beatneat.ui import review_fields_controller
from beatneat.ui.review_apply_controller import ReviewApplyController

ORIGINAL = "Тихий Лис"
PICK = "ТИХИЙ ЛИС"
LISTED = "Quiet Fox Collective"
IN_YOUR_ALPHABET = "Tikhiy Lis"
PLEX = "Тихий лис"
PAIR = f"{ORIGINAL} = {LISTED}"
FOX = alphabet_library.FOX


class Row(NamedTuple):
    pick: str | None
    pair: bool
    alphabet: bool
    plex: bool
    in_the_files: str
    written: str


TABLE = {
    "pick, pair, alphabet on": Row(PICK, True, True, True, ORIGINAL, PICK),
    "pick, pair, alphabet off": Row(PICK, True, False, True, ORIGINAL, PICK),
    "pick, alphabet on": Row(PICK, False, True, True, ORIGINAL, PICK),
    "pick, alphabet off": Row(PICK, False, False, True, ORIGINAL, PICK),
    # The artist with both a pair and a name in your alphabet: the pair wins.
    "pair, alphabet on": Row(None, True, True, True, ORIGINAL, LISTED),
    "pair, alphabet off": Row(None, True, False, True, ORIGINAL, LISTED),
    "alphabet on": Row(None, False, True, True, ORIGINAL, IN_YOUR_ALPHABET),
    "alphabet off: Plex": Row(None, False, False, True, ORIGINAL, PLEX),
    "nothing: as in the files": Row(None, False, False, False, ORIGINAL, ORIGINAL),
    # A pair names one artist: a pick of either spelling decides both.
    "pick of the pair's second name": Row(
        LISTED.upper(), True, True, False, ORIGINAL, LISTED.upper()
    ),
    "pick of the pair's first name": Row(ORIGINAL, True, True, False, LISTED, ORIGINAL),
}


@pytest.fixture(scope="module")
def library(tmp_path_factory: pytest.TempPathFactory) -> Iterator[AutomationService]:
    """Two songs by the artist, one under the pair's second name, and MusicBrainz's saved name."""

    root = tmp_path_factory.mktemp("own-pick")
    with pytest.MonkeyPatch.context() as patch:
        invalidate_artist_name_model_cache()
        invalidate_alphabet_names()
        alphabet_library._musicbrainz(patch)
        service, folder = alphabet_library._service(root)
        write_mp3(
            folder / "Added" / "Song Four.mp3",
            title="Song Four",
            artist=LISTED,
            album_artist=LISTED,
            album="Third Album",
        )
        service.scan(roots=[folder])
        count = service.invoke(alphabet_library.LOOKUP, {})
        service.invoke(alphabet_library.LOOKUP, {"confirmation_id": count["confirmation_id"]})
        yield service
        service.close()


@pytest.fixture(params=TABLE.values(), ids=TABLE.keys())
def case(
    request: pytest.FixtureRequest, library: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[AutomationService, Row]]:
    row: Row = request.param
    settings = library._settings().model_copy(
        update={
            "artist_name_preferred_spellings": PAIR if row.pair else "",
            "artist_names_alphabet": row.alphabet,
        }
    )
    monkeypatch.setattr(library, "_settings", lambda: settings)
    store = ArtistNameAuthorityStore(library.session_factory)
    original = artist_spelling_key(ORIGINAL)
    if row.plex:
        store.record([(original, PLEX, "plex", None, None)], operation_id="0" * 32)
    if row.pick:
        store.set_override(artist_spelling_key(row.pick), row.pick)
    invalidate_artist_name_model_cache()
    invalidate_alphabet_names()
    yield library, row
    with library.session_factory.begin() as session:
        session.execute(text("DELETE FROM artist_name_authority"))
    invalidate_artist_name_model_cache()
    invalidate_alphabet_names()


def _rules(service: AutomationService, evidence: Any = None) -> ReviewAlbumArtistRules:
    return ReviewAlbumArtistRules(
        service.session_factory,
        service._settings,
        artist_cache=LibrarySpellingCache(service.session_factory),
        album_cache=LibraryAlbumSpellingCache(service.session_factory),
        queue_evidence=evidence,
    )


def _on_the_album(rules: ReviewAlbumArtistRules, value: str) -> str:
    """What the album's spelling makes of the album artist (nothing decides: it stays)."""

    spellings = rules._candidate_spellings(rules._preferred_spellings(), lambda: {FOX}, value)
    found = rules._owner_spelling(None, keep_billing=False, spellings=spellings)(value, [])
    return value if found is None else found[0]


def test_artist_names(case: tuple[AutomationService, Row]) -> None:
    service, row = case
    model, _sources, _cached = ArtistNameOperations(service).model(refresh=True)
    for field in ("artist", "album_artist"):
        plan = model.target_for(field, row.in_the_files)  # type: ignore[arg-type]
        assert (row.in_the_files if plan is None else plan.target) == row.written


def test_an_approval(case: tuple[AutomationService, Row]) -> None:
    service, row = case
    written = service._converged_artist_spelling(row.in_the_files, artist_ids=lambda: {FOX})
    assert written == row.written


def test_an_approval_with_reviews_cached_evidence(case: tuple[AutomationService, Row]) -> None:
    service, row = case
    with service.session_factory() as session:
        evidence = ReviewAlbumArtistEvidence.read(session, service._settings(), [])
        rules = _rules(service, evidence)
        written = rules._converged_artist_spelling(row.in_the_files, artist_ids=lambda: {FOX})
        on_the_album = _on_the_album(rules, row.in_the_files)
    assert (written, on_the_album) == (row.written, row.written)


def test_the_albums_spelling(case: tuple[AutomationService, Row]) -> None:
    service, row = case
    assert _on_the_album(_rules(service), row.in_the_files) == row.written


@pytest.mark.parametrize("cached", [False, True], ids=["one approval", "a Review page"])
def test_most_copies_decide_only_without_your_pick(
    case: tuple[AutomationService, Row], monkeypatch: pytest.MonkeyPatch, cached: bool
) -> None:
    service, row = case
    settings = service._settings().model_copy(
        update={"album_artist_convergence_spelling": "library_majority"}
    )
    monkeypatch.setattr(service, "_settings", lambda: settings)
    most = row.written.swapcase()
    copies = SimpleNamespace(peers=lambda *_args, **_more: Counter({("Fourth Album", most): 3}))
    with service.session_factory() as session:
        evidence = ReviewAlbumArtistEvidence.read(session, settings, []) if cached else None
        rules = ReviewAlbumArtistRules(
            service.session_factory,
            service._settings,
            artist_cache=LibrarySpellingCache(service.session_factory),
            album_cache=SimpleNamespace(get=lambda: copies),  # type: ignore[arg-type]
            queue_evidence=evidence,
        )
        found = rules._converged_album_spelling(
            "Fourth Album",
            rules._converged_artist_spelling(row.in_the_files, artist_ids=lambda: {FOX}),
            release_group_id=None,
            inventory_id=None,
            current=(None, None),
        )
    assert found == ("Fourth Album", row.written if row.pick else most)


def test_the_check_of_approved_values(case: tuple[AutomationService, Row]) -> None:
    service, row = case
    names = ArtistSpellingAuthority.read(service.session_factory, service._settings())
    for album_artist in (True, False):
        spelled, basis = names.spelling(row.in_the_files, album_artist=album_artist)
        assert (spelled or row.in_the_files) == row.written
        assert basis == (
            "name_authority"
            if row.pick
            else "preferred_spelling"
            if row.pair or row.alphabet
            else "name_authority"
            if row.plex
            else None
        )


def test_an_approval_on_the_desktop(
    case: tuple[AutomationService, Row], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, row = case
    monkeypatch.setattr(
        review_fields_controller, "candidate_artist_ids", lambda _session, _id: frozenset({FOX})
    )
    artists = LibrarySpellingCache(service.session_factory)
    controller = SimpleNamespace(
        _window=SimpleNamespace(
            _user_settings=service._settings(),
            _session_factory=service.session_factory,
            _library_spelling_cache=lambda: artists,
        )
    )
    item = SimpleNamespace(current_album_artist=None, current_artist=None, path=None)
    candidate = SimpleNamespace(id="candidate", provider="musicbrainz", artist=row.in_the_files)
    artist, _album = review_fields_controller.ReviewFieldsController.converged_approval_values(
        controller,  # type: ignore[arg-type]
        item,  # type: ignore[arg-type]
        candidate,  # type: ignore[arg-type]
        row.in_the_files,
        None,
        lock_artist=False,
        lock_album=False,
    )
    assert artist == row.written


def test_two_picks_for_one_pair_each_keep_their_own_name() -> None:
    preferred = PreferredSpellings.of([("Quiet Fox", LISTED), ("The Fox Quiet", LISTED)])
    picks = {"quietfox": "QUIET FOX", "quietfoxcollective": "Quiet Fox COLLECTIVE"}

    def written(name: str) -> str | None:
        chosen = chosen_spelling((artist_spelling_key(name),), picks=picks.get, preferred=preferred)
        return None if chosen is None else chosen.name

    assert written("Quiet Fox") == "QUIET FOX"
    assert written(LISTED) == "Quiet Fox COLLECTIVE"
    # The spelling you picked nothing for follows the pair's preferred one.
    assert written("The Fox Quiet") == "Quiet Fox COLLECTIVE"
    assert written("Neon Atlas") is None
    model = preferred.with_picks(picks.get)
    assert [model.key(name) for name in ("Quiet Fox", LISTED, "The Fox Quiet")] == [
        "quietfox",
        "quietfoxcollective",
        "quietfoxcollective",
    ]


# -- an approval recorded under the old order ------------------------------------------------------


@pytest.fixture
def approved(tmp_path: Path) -> Iterator[tuple[AutomationService, Path, str]]:
    """A track approved with the pair's spelling, whose artist you then spell your own way."""

    seeded = seed_synthetic_uat(tmp_path / "beatneat-uat-own-pick")
    service = AutomationService.open(seeded.app_paths)
    service.update_settings({"artist_name_preferred_spellings": "Neon Atlas = Atlas of Neon"})
    with service.session_factory.begin() as session:
        candidate = session.get(IdentificationCandidateModel, seeded.candidate_id)
        assert candidate is not None
        candidate.artist = "Neon Atlas"
    service.approve(seeded.source_path, seeded.candidate_id, lock_filename=True)
    try:
        yield service, seeded.source_path, seeded.candidate_id
    finally:
        service.close()


def test_an_old_approval_is_made_again_never_written(
    approved: tuple[AutomationService, Path, str],
) -> None:
    service, path, candidate_id = approved
    before = path.read_bytes()

    def planned() -> dict[str, Any]:
        return service.preview_review_apply(path, candidate_id)

    first = planned()
    assert first["writable"] and first["manifest"]["managed_values"]["artist"] == "Atlas of Neon"

    service.set_artist_name_override("Neon Atlas")
    refused = planned()
    assert refused["writable"] is False
    assert refused["write_refusal"]["reason"] == "artist_pick_reapproval"
    message = refused["write_refusal"]["message"]
    assert message == (
        'This approval says "Atlas of Neon", but you picked "Neon Atlas" for this artist in '
        "Artist names. Undo the approval, then approve the track again."
    )
    with pytest.raises(WriteRefusedError, match="approve the track again"):
        service.execute_review_apply(path, candidate_id, confirmation_id=refused["confirmation_id"])
    with service.session_factory() as session:
        record = session.scalar(select(InventoryRecordModel.id))
    model: Any = SimpleNamespace(refs=SimpleNamespace(row_id=lambda _ref: record))
    browser = BrowserApplyPreview(service, model)
    browser._selection = lambda _records: ()  # type: ignore[method-assign]
    browser._decisions = lambda _selections: ()  # type: ignore[method-assign]
    service.invoke = lambda *_args, **_kwargs: refused  # type: ignore[method-assign]
    with pytest.raises(ApplyRefused, match="approve the track again"):
        browser.prepare(["row"], service._settings())
    del service.invoke
    assert path.read_bytes() == before

    service.approve(path, candidate_id, lock_filename=True)
    again = planned()
    assert again["writable"] and again["manifest"]["managed_values"]["artist"] == "Neon Atlas"


def test_the_desktop_does_not_write_an_old_approval_either(
    approved: tuple[AutomationService, Path, str],
) -> None:
    service, path, candidate_id = approved
    service.set_artist_name_override("Neon Atlas")
    artists = LibrarySpellingCache(service.session_factory)
    albums = LibraryAlbumSpellingCache(service.session_factory)
    controller = SimpleNamespace(
        _window=SimpleNamespace(
            _user_settings=service._settings(),
            _session_factory=service.session_factory,
            _safe_mode=False,
            _library_spelling_cache=lambda: artists,
            _library_album_cache=lambda: albums,
        )
    )
    with pytest.raises(MetadataMutationError, match='but you picked "Neon Atlas"'):
        ReviewApplyController._build_safe_manifest(
            controller,  # type: ignore[arg-type]
            path=path,
            candidate_id=candidate_id,
            lock_title=False,
            lock_artist=False,
            lock_album=False,
        )


def test_an_approval_of_the_proposals_own_name_is_written_as_approved(
    approved: tuple[AutomationService, Path, str],
) -> None:
    """An approval that holds the proposal's own artist was read and approved so: it is written."""

    service, path, candidate_id = approved
    with service.session_factory.begin() as session:
        candidate = session.get(IdentificationCandidateModel, candidate_id)
        assert candidate is not None
        candidate.artist = "Atlas of Neon"
    service.set_artist_name_override("Neon Atlas")
    assert service.preview_review_apply(path, candidate_id)["writable"]
