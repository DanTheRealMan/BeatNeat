"""Which cover an album has in Plex, when its files carry several (0.9.10).

Plex shows one cover for an album. A sync used to send the cover of any file that had another one
than Plex: with two covers in an album, each sync put back the one that the sync before had
replaced, for ever. The album's cover is now chosen by one rule, whatever part of the album is
compared:

1. the cover that the album's own cover file (``cover.jpg``, ``folder.jpg``) shows. Without a file
   that carries it, there is nothing to send while Plex shows it;
2. the cover that most files carry;
3. with a tie, the one that Plex shows already, else the one of the first file.

A file with another cover than its album is never something to sync.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

from beatneat.application.plex_poster_state import same_image

type ChosenBy = Literal[
    "cover_file", "most_files", "plex", "first_file", "trusted_folder", "trusted_conflict"
]


@dataclass(frozen=True, slots=True)
class AlbumCover:
    """The covers of one album's files, and the ``files`` that carry the album's own."""

    files: frozenset[str]
    covers: int
    chosen_by: ChosenBy


def album_cover(
    files: Iterable[tuple[str, str]],
    *,
    cover_files: Sequence[str] = (),
    poster: str | None = None,
    trusted: frozenset[str] = frozenset(),
) -> AlbumCover:
    """The album's cover. ``files`` are (path, fingerprint of its cover), ``cover_files`` the
    fingerprints of the images beside them, ``poster`` that of Plex's cover (None: it has none)."""

    groups: list[tuple[str, list[str]]] = []
    for path, cover in sorted(files):
        held = next((paths for first, paths in groups if same_image(first, cover)), None)
        if held is None:
            groups.append((cover, [path]))
        else:
            held.append(path)
    groups.sort(key=lambda group: -len(group[1]))  # stable: of equals, the first file's is first
    count = len(groups)

    def who_has(cover: str | None) -> frozenset[str]:
        found = (paths for first, paths in groups if same_image(first, cover))
        return frozenset(next(found, ()))

    # Only the trusted songs can settle a mixed album. If they disagree, no
    # file gets to replace the single poster on behalf of the others.
    if trusted and count > 1:
        choices = [paths for _, paths in groups if not trusted.isdisjoint(paths)]
        if len(choices) > 1:
            return AlbumCover(frozenset(), count, "trusted_conflict")
        if choices:
            return AlbumCover(frozenset(choices[0]), count, "trusted_folder")
    for image in cover_files:
        if (having := who_has(image)) or same_image(image, poster):
            return AlbumCover(having, count, "cover_file")
    if not groups:
        return AlbumCover(frozenset(), 0, "most_files")
    if count == 1 or len(groups[0][1]) > len(groups[1][1]):
        return AlbumCover(frozenset(groups[0][1]), count, "most_files")
    if having := who_has(poster):
        return AlbumCover(having, count, "plex")
    return AlbumCover(frozenset(groups[0][1]), count, "first_file")


__all__ = ["AlbumCover", "ChosenBy", "album_cover"]
