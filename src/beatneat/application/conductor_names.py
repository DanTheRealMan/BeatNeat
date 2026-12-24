"""Select a single conductor spelling from a linked recording artist and saved choices."""

from dataclasses import dataclass
from typing import Literal

from sqlalchemy.orm import Session

from beatneat.db.artist_name_repository import recorded_artist_names
from beatneat.domain.artist_names import artist_spelling_key
from beatneat.domain.curation_rules_0796 import is_other_script_stylization
from beatneat.domain.release_identity import VARIOUS_ARTISTS_ID, canonical_uuid
from beatneat.domain.song_artists import valid_artist_text
from beatneat.domain.various_artists import is_various_artists_name
from beatneat.providers.musicbrainz_works import ConductorEvidence


@dataclass(frozen=True, slots=True)
class ConductorName:
    value: str
    source: Literal["override", "library", "canonical", "latin_credit"]


class AmbiguousConductorName(ValueError):
    """More than one spelling at the applicable priority, even after overrides."""


def _usable(name: str) -> bool:
    return valid_artist_text(name) and "\ufffd" not in name and not is_various_artists_name(name)


def conductor_name(session: Session, evidence: ConductorEvidence) -> ConductorName | None:
    """Prefer owner choices, then one saved spelling of this ID. Never use loose keys."""
    if evidence.status != "ready":
        return None
    return credited_spelling(session, evidence.artist_id, evidence.name, evidence.credited_name)


def credited_spelling(
    session: Session, artist_id: str | None, main: str | None, credit: str | None
) -> ConductorName | None:
    """The same spelling rule for a conductor, an orchestra or a soloist."""
    if (
        not artist_id
        or canonical_uuid(artist_id) != artist_id
        or artist_id == VARIOUS_ARTISTS_ID
        or not main
        or not _usable(main)
        or (credit is not None and not _usable(credit))
    ):
        return None
    overrides: set[str] = set()
    by_name: set[str] = set()
    spellings: set[str] = set()
    for row in recorded_artist_names(
        session, artist_id, artist_spelling_key(main), artist_spelling_key(credit)
    ):
        if row.musicbrainz_artist_id == artist_id:
            (overrides if row.is_override else spellings).add(row.canonical_name)
        elif row.is_override and row.musicbrainz_artist_id is None:
            if row.spelling_key != artist_spelling_key(row.canonical_name):
                return None
            by_name.add(row.canonical_name)
    chosen = overrides or by_name or spellings
    if chosen:
        if len(chosen) != 1:
            raise AmbiguousConductorName
        (value,) = chosen
        if not _usable(value):
            return None
        return ConductorName(value, "override" if overrides or by_name else "library")
    # Reuse the album-title helper from printed_title to compare the scripts of
    # two names for this same conductor. It does not establish artist identity.
    if credit and is_other_script_stylization(main, credit):
        return ConductorName(credit, "latin_credit")
    return ConductorName(main, "canonical")
