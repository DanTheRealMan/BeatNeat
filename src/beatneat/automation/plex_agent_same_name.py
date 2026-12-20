"""Same-name acts in one Plex artist: never rewrite the minority's MusicBrainz ids (0.7.99).

0.7.99. Example: a Plex artist "The Other Ones" can hold many tracks of the Grateful Dead
offshoot (MusicBrainz a4c13824..., US 1998-2002) and one track by the Australian-German band of
the same name (221bdb79..., disambiguation 'Australian-German band, hit single "Holiday"'):
``The Other Ones - Holiday.mp3``, which carries its own act's id correctly. The agent-match fix
(0.7.98: the reviewer's ``guids`` choice of the offshoot) is right for the offshoot's tracks, but
its ``file_ids`` next step would rewrite Holiday's correct id to the offshoot's, because it lists
every file whose id contradicts the chosen match.

:class:`SameNameActCheck` weighs, per contradicting file, the act its own id names against the
chosen match (``domain/plex_agent_identity.judge_file_act``): each act's MusicBrainz profile
(disambiguation words, areas, active years: the 0.7.98 identity check's cached lookups) against
the file's own folders, title, album, album artist, genre and date, and each act's catalog (the
titles of its release groups and recordings, ``MusicBrainzArtistProfileGateway.catalog_titles``,
cached) against the file's title and album (``plex_agent_match_catalog_titles``). A file its own
id fits better is ``distinct_act_same_name`` (never offered for a rewrite); one the chosen match
fits better is ``rewrite``; even evidence, or MusicBrainz not answering (the check is then
**blind**: ``identity_check: unavailable``), is ``identity_unknown``. Under
``plex_agent_match_same_name_acts`` = ``keep_apart`` (default) only ``rewrite`` files are offered
and ``plex.artists.agent_mismatch.file_ids.preview`` skips the others unless a reviewer names them
in ``include_paths``; ``rewrite_all`` is 0.7.98's behaviour (every contradicting file).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from beatneat.audio.media import inspect_media
from beatneat.domain.plex_agent_identity import (
    CandidateFacts,
    FileActCheck,
    FilesContext,
    IdentityCheck,
    catalog_titles_found,
    judge_file_act,
    weigh,
)
from beatneat.domain.plex_agent_mismatch import musicbrainz_id

_FOLDERS: Final = 3
SPLIT_NOTE: Final = (
    "Plex groups a library's artists by name: these files stay under the Plex artist "
    "whose agent match is now the other act's. Their own MusicBrainz ids are right and "
    "are not rewritten. To show them apart in Plex, a reviewer may give them a "
    "distinguishing album artist with Approve Values, or leave them under the shared "
    "name."
)
# 0.8.0: what the split offer (split_offer) can and cannot promise.
SPLIT_OFFER_NOTE: Final = (
    "A reviewer's choice, never the next step: the majority act's MusicBrainz artist id "
    "is written to the majority's files that carry none (metadata transaction, journal, "
    "verified backup, Undo); the minority's files keep their own ids. Every file then "
    "names its act by id. Whether Plex lists the acts apart afterwards is up to Plex: it "
    "groups a library's artists by name and may use the files' MusicBrainz ids when it "
    "matches the artist again (after a scan, a Refresh Metadata or a Fix Match), which is "
    "expected but not guaranteed. Check for an agent mismatch after the next scan. If "
    "Plex still lists one artist, a reviewer can choose a distinguishing album artist."
)


@dataclass(frozen=True, slots=True)
class FileContext:
    """What one file says about itself (its folders and tags), for the per-file check."""

    path: str
    folders: tuple[str, ...] = ()
    title: str | None = None
    album: str | None = None
    album_artist: str | None = None
    artist: str | None = None
    genre: str | None = None
    date: str | None = None

    @classmethod
    def read(cls, path: Path | str) -> FileContext:
        """The file's folders and tags (a read-only tag read; empty tags when unreadable)."""

        location = Path(str(path))
        folders = tuple(location.parent.parts[-_FOLDERS:])
        try:
            inspection = inspect_media(location)
        except (OSError, ValueError):
            return cls(path=str(path), folders=folders)
        if inspection.status == "error":
            return cls(path=str(path), folders=folders)
        metadata = inspection.metadata
        return cls(
            path=str(path),
            folders=folders,
            title=metadata.title,
            album=metadata.album,
            album_artist=metadata.album_artist,
            artist="; ".join(metadata.artists) or None,
            genre=metadata.genre,
            date=metadata.date,
        )

    def files_context(self) -> FilesContext:
        return FilesContext.of(
            folder_names=self.folders,
            tag_texts=[self.title, self.album, self.album_artist, self.genre],
            dates=[self.date],
        )


class SameNameActCheck:
    """The per-file check (see the module); lookups are made once per id and kept."""

    def __init__(self, profiles: Any, *, catalog_titles: bool) -> None:
        self._profiles = profiles
        self._catalog_titles = catalog_titles
        self._facts: dict[str, CandidateFacts | None] = {}
        self._titles: dict[str, tuple[str, ...] | None] = {}
        self.problems: list[str] = []
        self.blind_checks = 0

    @property
    def available(self) -> bool:
        """Whether MusicBrainz can be asked at all (lookups on)."""

        return self._profiles is not None

    def facts(self, identifier: str) -> CandidateFacts | None:
        """What MusicBrainz says about one artist id (``None``: not answered or unknown)."""

        if identifier in self._facts:
            return self._facts[identifier]
        found: CandidateFacts | None = None
        if self._profiles is not None:
            try:
                profile = self._profiles.profile(identifier)
            except Exception as error:  # a failed lookup leaves the act unknown (blind)
                self.problems.append(f"{type(error).__name__}: {error}"[:200])
                profile = None
            if profile is not None:
                first, last = profile.years()
                found = CandidateFacts(
                    musicbrainz_id=identifier,
                    name=profile.name,
                    disambiguation=profile.disambiguation,
                    country=profile.country,
                    area=profile.area,
                    begin_area=profile.begin_area,
                    first_year=first,
                    last_year=last,
                )
        self._facts[identifier] = found
        return found

    def titles(self, identifier: str) -> tuple[str, ...] | None:
        """The titles of the act's release groups and recordings (``None``: not looked up)."""

        if not self._catalog_titles or self._profiles is None:
            return None
        if identifier in self._titles:
            return self._titles[identifier]
        lookup = getattr(self._profiles, "catalog_titles", None)
        found: tuple[str, ...] | None = None
        if callable(lookup):
            try:
                catalog = lookup(identifier)
            except Exception as error:  # the titles are extra evidence; the profile still counts
                self.problems.append(f"{type(error).__name__}: {error}"[:200])
                catalog = None
            if catalog is not None:
                found = (*catalog.release_groups, *catalog.recordings)
        self._titles[identifier] = found
        return found

    def check(
        self,
        context: FileContext,
        *,
        own_ids: Iterable[str],
        target_id: str,
        artist_title: str | None,
    ) -> FileActCheck:
        """Whether this file's own (contradicting) id is wrong or names a same-named act."""

        files = context.files_context()
        title = artist_title or context.album_artist or context.artist
        target_facts = self.facts(target_id)
        target = (
            None if target_facts is None else weigh(target_facts, artist_title=title, context=files)
        )
        target_titles = catalog_titles_found(
            self.titles(target_id), title=context.title, album=context.album
        )
        best: FileActCheck | None = None
        for value in dict.fromkeys(clean for item in own_ids if (clean := musicbrainz_id(item))):
            own_facts = self.facts(value)
            own: IdentityCheck | None = (
                None if own_facts is None else weigh(own_facts, artist_title=title, context=files)
            )
            judged = judge_file_act(
                own,
                target,
                own_titles=catalog_titles_found(
                    self.titles(value), title=context.title, album=context.album
                ),
                target_titles=target_titles,
                blind=own is None or target is None,
            )
            if best is None or _rank(judged) > _rank(best):
                best = judged
        if best is None:
            best = judge_file_act(None, target, target_titles=target_titles, blind=True)
        if best.blind:
            self.blind_checks += 1
        return best


def _rank(check: FileActCheck) -> tuple[int, int]:
    """A file carrying several contradicting ids is judged by the one that fits it best."""

    order = {"distinct_act_same_name": 2, "identity_unknown": 1, "rewrite": 0}
    return order[check.verdict], check.own_score


def partition(
    entries: Sequence[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """The checked entries split into ``rewrite``, ``distinct_act_same_name`` and
    ``identity_unknown`` (an entry without a check counts as ``rewrite``)."""

    rewrite: list[dict[str, Any]] = []
    distinct: list[dict[str, Any]] = []
    unknown: list[dict[str, Any]] = []
    for entry in entries:
        verdict = (entry.get("identity") or {}).get("verdict", "rewrite")
        if verdict == "distinct_act_same_name":
            distinct.append(entry)
        elif verdict == "identity_unknown":
            unknown.append(entry)
        else:
            rewrite.append(entry)
    return rewrite, distinct, unknown


__all__ = ["SPLIT_NOTE", "SPLIT_OFFER_NOTE", "FileContext", "SameNameActCheck", "partition"]
