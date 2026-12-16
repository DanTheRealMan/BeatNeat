"""0.7.95, ruling (ck): representative covers avoid a film or TV tie-in or another
person first; otherwise the act's own cover (Full Blown Rose: the "Tru Calling" single's cover is
the TV show's). Fake gateways and image clients from the 0.7.86 tests; no network.
"""

from __future__ import annotations

from typing import Any

from tests.unit.application.test_v0786_representative_artwork import (
    _Deezer,
    _deezer_cover,
    _service,
)

from beatneat.application.representative_artwork import (
    RepresentativePolicy,
    RepresentativeQuery,
    tie_in_reason,
)
from beatneat.providers.representative_sources import DeezerAlbum

_QUERY = RepresentativeQuery(
    title="Lost Song", artist="Example Band", album="Demos 2004", date="2004"
)


class _TieInDeezer(_Deezer):
    def albums(self, artist_id: int, *, is_cancelled: Any = None) -> tuple[DeezerAlbum, ...]:
        return (
            DeezerAlbum(21, "Tru Calling", _deezer_cover("t"), "2003-10-30", "single"),
            DeezerAlbum(
                22,
                "Tru Calling (Music from the Television Series)",
                _deezer_cover("s"),
                "2004-03-01",
                "album",
            ),
            DeezerAlbum(23, "Debut", _deezer_cover("d"), "1999-05-01", "album"),
        )

    def song_albums(
        self, artist: str, title: str, *, is_cancelled: Any = None
    ) -> tuple[DeezerAlbum, ...]:
        return ()


def _albums(tie_in: str) -> list[Any]:
    discovery = _service(
        RepresentativePolicy(kinds=("artist_album", "artist_photo"), tie_in=tie_in),
        deezer=_TieInDeezer(),
    ).discover(_QUERY)
    return list(discovery.candidates)


def test_the_tie_in_reasons() -> None:
    assert tie_in_reason("Tru Calling (Music from the Television Series)")
    assert tie_in_reason("Space Jam", secondary_types=("Soundtrack",))
    assert tie_in_reason("Tru Calling", film_keys=frozenset({"tru calling"}))
    assert tie_in_reason("Debut", film_keys=frozenset({"tru calling"})) is None
    assert tie_in_reason(None) is None


def test_a_tie_in_cover_is_offered_after_the_acts_other_images() -> None:
    candidates = _albums("avoid_tie_in")

    titles = [item.title for item in candidates if item.kind == "artist_album"]
    tie_ins = [item for item in candidates if item.tie_in]
    assert tie_ins and all(item.kind == "artist_album" for item in tie_ins)
    assert "Debut" in titles
    first_tie_in = candidates.index(tie_ins[0])
    assert all(
        item.tie_in for item in candidates[first_tie_in:] if item.kind != "generated_text_cover"
    )
    assert candidates[0].tie_in is None
    photos = [index for index, item in enumerate(candidates) if item.kind == "artist_photo"]
    assert photos and max(photos) < first_tie_in
    assert candidates[-1].kind == "generated_text_cover"


def test_nearest_first_keeps_the_0786_order_and_labels_the_tie_in() -> None:
    candidates = _albums("nearest_first")

    albums = [item for item in candidates if item.kind == "artist_album"]
    assert albums[0].title.startswith("Tru Calling") and albums[0].tie_in
    kinds = [item.kind for item in candidates]
    assert kinds.index("artist_album") < kinds.index("artist_photo")
