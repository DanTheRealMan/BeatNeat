"""0.7.90 (part B): approved credits are written in the Library's spelling of the act.

Example: candidates carried credits such as Missy "Misdemeanor"
Elliott, Zhane, Tony Toni Tone, T'Pau with a straight apostrophe, "Miracles", Bruce Hornsby and
the Range, and Louis Jordan and His Tympany Five, while the Library and Plex spell those acts
Missy Elliott, Zhané, Tony! Toni! Toné!, T'Pau (a typographic apostrophe), The Miracles, Bruce
Hornsby & The Range and Louis Jordan & His Tympany Five. 0.7.46's authority converged only to a
recorded spelling, so each such
write would create a second Plex artist. Under ``approved_credit_spelling=library`` (default) an
approval and the Apply manifest write the Library's spelling. Synthetic fixtures only.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import select
from tests.unit.application.library_statistics_support import add_root
from tests.unit.automation.test_v0746_artist_name_convergence import _seed

from beatneat.application.credit_spelling import (
    LibraryArtistSpellings,
    library_credit_spelling,
)
from beatneat.db.models import InventoryRecordModel, ReviewDecisionModel
from beatneat.db.repositories import InventoryRepository

TYPOGRAPHIC_TPAU = "T\u2019Pau"
LIBRARY = LibraryArtistSpellings.of(
    album_artists=[
        "Missy Elliott",
        "Zhané",
        "Tony! Toni! Toné!",
        TYPOGRAPHIC_TPAU,
        "The Miracles",
        "The Miracles",
        "Miracles",
        "Bruce Hornsby & The Range",
        "Louis Jordan & His Tympany Five",
        "Beyoncé",
        "Beyonce Knowles Tribute Band",
    ],
)


def _spelled(value: str, **options: object) -> tuple[str, str | None]:
    found = library_credit_spelling(value, LIBRARY, **options)  # type: ignore[arg-type]
    assert found is not None
    return found.value, found.source


def test_the_production_credits_take_the_librarys_spelling() -> None:
    assert _spelled('Missy "Misdemeanor" Elliott') == ("Missy Elliott", "nickname")
    assert _spelled("Missy \u201cMisdemeanor\u201d Elliott") == ("Missy Elliott", "nickname")
    assert _spelled("Zhane") == ("Zhané", "diacritics")
    assert _spelled("Tony Toni Tone") == ("Tony! Toni! Toné!", "diacritics")
    assert _spelled("T'Pau") == (TYPOGRAPHIC_TPAU, "library")
    # The Library's most common spelling of the identity ("The Miracles" twice, "Miracles" once).
    assert _spelled("Miracles") == ("The Miracles", "library")
    assert _spelled("Bruce Hornsby and the Range") == ("Bruce Hornsby & The Range", "library")
    assert _spelled("Louis Jordan and His Tympany Five") == (
        "Louis Jordan & His Tympany Five",
        "library",
    )


def test_what_stays_as_it_is() -> None:
    # Already the Library's spelling, an unknown act, several acts in one tag.
    assert _spelled("The Miracles") == ("The Miracles", None)
    assert _spelled("Unknown Act") == ("Unknown Act", None)
    assert _spelled("Zhané; Missy Elliott") == ("Zhané; Missy Elliott", None)
    # Diacritics are only ever added, never dropped.
    assert _spelled("Beyoncé") == ("Beyoncé", None)
    library = LibraryArtistSpellings.of(album_artists=["Beyonce"])
    assert library_credit_spelling("Beyoncé", library) is not None
    assert library_credit_spelling("Beyoncé", library).value == "Beyoncé"  # type: ignore[union-attr]
    # A recorded authority spelling wins over the Library's.
    assert _spelled(
        "Miracles", authority=lambda key: "Miracles" if key == "miracles" else None
    ) == (
        "Miracles",
        None,
    )


def test_a_featured_credit_converges_its_primary_act_and_an_alias_is_followed() -> None:
    assert _spelled("Tony Toni Tone feat. DJ Quik") == (
        "Tony! Toni! Toné! feat. DJ Quik",
        "diacritics",
    )
    library = LibraryArtistSpellings.of(album_artists=["Prince"])
    found = library_credit_spelling(
        "The Artist Formerly Known as Prince",
        library,
        aliases=lambda name: ("Prince", "TAFKAP"),
    )
    assert found is not None and (found.value, found.source) == ("Prince", "alias")


def _add_library_rows(service: object, spellings: list[str]) -> None:
    add_root(service.engine, Path("C:/Library"))  # type: ignore[attr-defined]
    with service.session_factory.begin() as session:  # type: ignore[attr-defined]
        repository = InventoryRepository(session)
        for index in range(len(spellings)):
            repository.upsert_discovered_file(
                path=Path(f"C:/Library/Motown/{index:02d} Song.mp3"),
                size_bytes=1000 + index,
                modified_time_ns=1,
                status="ok",
            )
        session.flush()
        for row in session.scalars(select(InventoryRecordModel)).all():
            if "Motown" in row.path:
                index = int(Path(row.path).name[:2])
                row.artist = spellings[index]
                row.album_artist = spellings[index]


def _decision_artist(service: object) -> str:
    with service.session_factory() as session:  # type: ignore[attr-defined]
        decision = session.scalar(
            select(ReviewDecisionModel).order_by(ReviewDecisionModel.sequence.desc())
        )
    assert decision is not None
    return str(decision.proposed_artist)


def test_an_approval_and_the_manifest_write_the_librarys_spelling(tmp_path: Path) -> None:
    seeded, service = _seed(
        tmp_path, "credit-library", file_artist="Somebody Else", research_artist="Miracles"
    )
    try:
        _add_library_rows(service, ["The Miracles", "The Miracles", "The Miracles"])
        service.approve(seeded.source_path, seeded.candidate_id)
        assert _decision_artist(service) == "The Miracles"
        managed = service.preview_review_apply(seeded.source_path, seeded.candidate_id)["manifest"][
            "managed_values"
        ]
        assert (managed["artist"], managed["album_artist"]) == ("The Miracles", "The Miracles")
    finally:
        service.close()


def test_as_researched_keeps_the_candidates_spelling(tmp_path: Path) -> None:
    seeded, service = _seed(
        tmp_path, "credit-researched", file_artist="Somebody Else", research_artist="Miracles"
    )
    try:
        _add_library_rows(service, ["The Miracles", "The Miracles"])
        settings = service._settings().model_copy(
            update={"approved_credit_spelling": "as_researched"}
        )
        service._settings = lambda: settings  # type: ignore[method-assign]
        service.approve(seeded.source_path, seeded.candidate_id)
        assert _decision_artist(service) == "Miracles"
    finally:
        service.close()


def test_the_written_file_is_no_evidence_of_the_librarys_spelling() -> None:
    # Research corrects "38 Special" to ".38 Special": with no other file of the act the
    # correction is written (0.7.26); with other files the Library's spelling is kept.
    alone = LibraryArtistSpellings.of(album_artists=["38 Special"], artists=["38 Special"])
    view = alone.excluding(album_artist="38 Special", artist="38 Special")
    assert library_credit_spelling(".38 Special", view) == library_credit_spelling(
        ".38 Special", LibraryArtistSpellings()
    )
    found = library_credit_spelling(".38 Special", view)
    assert found is not None and (found.value, found.source) == (".38 Special", None)
    crowd = LibraryArtistSpellings.of(album_artists=["38 Special"] * 3)
    kept = library_credit_spelling(
        ".38 Special", crowd.excluding(album_artist="38 Special", artist="38 Special")
    )
    assert kept is not None and (kept.value, kept.source) == ("38 Special", "library")
