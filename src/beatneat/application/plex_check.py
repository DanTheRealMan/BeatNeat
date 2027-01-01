"""The built-in Plex check (0.7.82 part B, roadmap item 27): rules without I/O.

Written files used to be verified in Plex with external scripts (they started from the
selection's rating key, chased the new item a rename made Plex add through a title search that
did not fold the curly apostrophe, failed on multi-part items and flagged every track still
under Plex's Various Artists, correct Various Artists originals included: in one batch most
tracks were re-keyed by search and most "not ok" rows were correct VA originals), then
re-synchronized and audited misfiled artists with more scripts.
``automation/plex_check_operations.py`` now does that inside the tool; this module holds its
rules:

* ``misfile_verdict``: whether Plex files a track under an artist its tags do not name
  (``names_related``: one folded name contains the other, or their similarity reaches the
  setting, or the artist-name identity agrees; Various Artists only for a Various Artists album
  artist, or a Various Artists original by decision, ``plex_check_va_originals_correct``);
* 0.7.89: ``va_split`` (``misfile_verdict``): a file whose tags make it a Various Artists album's
  track (the album-artist tag is Various Artists in any language, or empty with the compilation
  flag set) that Plex files under another artist, usually its track artist
  (``plex_various_artists_tag_authority`` enforce): Plex then shows one same-named album per
  track artist ("The Best Of Jukebox Rock" by Jodie Sands, by Guy Mitchell ...) beside the
  Various Artists album;
* 0.7.90 (part A): ``va_needs_research`` (``plex_various_artists_split_repair_scope``
  decided_only): such a file whose Various Artists album artist nobody decided (raw compilation
  tags; ``application/various_artists_decisions``) is left where Plex has it and reported for
  research, not re-synchronized;
* ``part_analysis``: a Plex item with more than one media part (a renamed file's stale old part,
  or two separate files Plex merged into one item);
* ``album_splits``: one album of one folder (its tags) held by several Plex album containers;
* ``classify``: the precedence of the check's statuses;
* ``folder_suggestions``: what to try for a folder whose tracks Plex never adds back.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import PurePath
from typing import Any, Final

from beatneat.application.home_overview import plural
from beatneat.application.plex_integration import (
    normalize_plex_path,
    plex_artist_names_same_identity,
    plex_paths_equivalent,
)
from beatneat.config import UserSettings
from beatneat.domain.plex_album_duplicates import album_title_identity, artist_identity_key
from beatneat.domain.spelling_splits import is_act_billing
from beatneat.domain.various_artists import is_various_artists_name, various_artists_tagged

# The statuses of a checked file, most important first.
STATUSES: Final = (
    "not_in_inventory",
    "not_in_plex",
    "misfiled",
    "va_split",
    "va_needs_research",
    "album_split",
    "different",
    "synchronized",
)
STATUS_MESSAGES: Final[Mapping[str, str]] = {
    "not_in_inventory": (
        "The path is not a current Library file (nor a former path of one); scan its folder."
    ),
    "not_in_plex": "Plex lists no item for this file's exact path.",
    "misfiled": "Plex files the track under an artist its tags do not name.",
    "va_split": (
        "A Various Artists album filed under the track artist: the file's album artist is "
        "Various Artists (or its compilation flag is set), but Plex files the track under "
        "another artist, so the album shows once per artist."
    ),
    "va_needs_research": (
        "Tagged as a Various Artists album's track, but nobody decided that album artist (raw "
        "compilation tags): left where Plex has it; research the track."
    ),
    "album_split": "Plex holds this folder's album in more than one album container.",
    "different": "Plex's track, album or poster differs from the file's tags or cover.",
    "synchronized": "Plex's track, album and poster agree with the file.",
}
# The statuses a re-sync (plex.sync) can repair, and those it re-syncs by default.
RESYNC_STATUSES: Final = frozenset(
    {"different", "misfiled", "va_split", "album_split", "not_in_plex"}
)
DEFAULT_RESYNC_STATUSES: Final = ("different", "misfiled", "va_split", "not_in_plex")
_VARIOUS: Final = frozenset({"variousartists", "variousartist", "various", "va"})
_GENERIC: Final = frozenset(
    {"variousartists", "variousartist", "various", "va", "unknownartist", "multipleartists"}
)
# A Plex item part spelled with a path the check can map back to a local file.
LocalMapper = Callable[[str], PurePath | None]


@dataclass(frozen=True, slots=True)
class CheckSettings:
    """The Plex check's settings (``plex_check_*``)."""

    artwork: bool = True
    follow_renames: bool = True
    va_originals_correct: bool = True
    similarity: float = 0.6
    album_siblings: bool = False
    # 0.7.89: plex_various_artists_tag_authority (enforce: a Various Artists album belongs under
    # Various Artists in Plex; allow_track_artist: the track artist may own it).
    va_tag_authority: str = "enforce"
    # 0.7.90 (part A): plex_various_artists_split_repair_scope (decided_only: undecided Various
    # Artists tags are reported for research, not re-synchronized; all: as 0.7.89).
    va_scope: str = "decided_only"
    # 0.7.95 (ruling cg): artist_name_release_billing (release_credit: a file that
    # bills its act by a shorter name than Plex's artist, "Nilsson" / "Harry Nilsson", is no
    # artist difference and no spelling split; plex_name: as 0.7.94).
    release_billing: str = "release_credit"
    leading_album_article: bool = True

    @classmethod
    def from_user_settings(cls, settings: UserSettings) -> CheckSettings:
        return cls(
            artwork=settings.plex_check_artwork,
            follow_renames=settings.plex_check_follow_renames,
            va_originals_correct=settings.plex_check_va_originals_correct,
            similarity=settings.plex_check_misfile_similarity / 100.0,
            album_siblings=settings.plex_check_album_siblings,
            va_tag_authority=settings.plex_various_artists_tag_authority,
            va_scope=settings.plex_various_artists_split_repair_scope,
            release_billing=settings.artist_name_release_billing,
            leading_album_article=settings.plex_check_leading_album_article,
        )

    def document(self) -> dict[str, Any]:
        return {
            "plex_check_artwork": self.artwork,
            "plex_check_follow_renames": self.follow_renames,
            "plex_check_va_originals_correct": self.va_originals_correct,
            "plex_check_misfile_similarity": round(self.similarity * 100),
            "plex_check_album_siblings": self.album_siblings,
            "plex_various_artists_tag_authority": self.va_tag_authority,
            "plex_various_artists_split_repair_scope": self.va_scope,
            "artist_name_release_billing": self.release_billing,
            "plex_check_leading_album_article": self.leading_album_article,
        }


def fold_name(text: object) -> str:
    """Letters and digits only, case-folded, accents removed ("Brandy & Monica" ->
    "brandymonica")."""

    value = unicodedata.normalize("NFKD", str(text or "")).casefold()
    return "".join(
        character
        for character in value
        if character.isalnum() and not unicodedata.combining(character)
    )


def album_titles_match(left: object, right: object, *, accept_article: bool) -> bool:
    """Compare album titles, optionally allowing one leading English article."""

    left_key, right_key = fold_name(left), fold_name(right)
    if left_key == right_key:
        return True
    if not accept_article:
        return False
    for title, other in ((left, right_key), (right, left_key)):
        words = str(title or "").split(maxsplit=1)
        if (
            len(words) == 2
            and words[0].casefold() in {"a", "an", "the"}
            and other
            and fold_name(words[1]) == other
        ):
            return True
    return False


def is_various(name: object) -> bool:
    return fold_name(name) in _VARIOUS or is_various_artists_name(str(name or ""))


def is_generic(name: object) -> bool:
    """Various Artists (in any language, 0.7.89), Unknown Artist or Multiple Artists."""

    return fold_name(name) in _GENERIC or is_various_artists_name(str(name or ""))


def names_related(left: object, right: object, *, similarity: float) -> bool:
    """Whether two artist names are one act in different spellings or credits.

    The artist-name identity (``plex_artist_names_same_identity``: case, punctuation, "&"/"and",
    a leading "The" folded) first; then one folded name containing the other (at least three
    characters: "Dave Brubeck Quartet" and "The Dave Brubeck Quartet"); then a similarity of at
    least ``similarity`` ("Brandy and Monica" / "Brandy & Monica"). Generic names (Various
    Artists) are related only to generic names.
    """

    a, b = fold_name(left), fold_name(right)
    if not a or not b:
        return False
    if is_generic(left) or is_generic(right):
        return is_generic(left) and is_generic(right)
    if a == b or plex_artist_names_same_identity(left, right):
        return True
    a2, b2 = a.removeprefix("the") or a, b.removeprefix("the") or b
    for x, y in ((a, b), (a2, b2)):
        if x == y:
            return True
        if min(len(x), len(y)) >= 3 and (x in y or y in x):
            return True
    if similarity <= 0:
        return True
    return SequenceMatcher(None, a2, b2).ratio() >= similarity


@dataclass(frozen=True, slots=True)
class MisfileVerdict:
    misfiled: bool
    reason: str

    def document(self) -> dict[str, Any]:
        return {"misfiled": self.misfiled, "reason": self.reason}


MISFILE_REASONS: Final[Mapping[str, str]] = {
    "related_album_artist": "Plex's artist names the file's album artist.",
    "related_artist": "Plex's artist names the file's track artist.",
    "various_artists_tags": (
        "A Various Artists album under Plex's Various Artists (its album artist is Various "
        "Artists, or empty with the compilation flag set)."
    ),
    "va_original": (
        "A Various Artists original by decision (its first release is a soundtrack or "
        "compilation) under Plex's Various Artists: correct."
    ),
    "va_original_under_various_artists": (
        "Research identifies this as a Various Artists original and Plex files it under "
        "Various Artists. The current setting reports the difference."
    ),
    "real_artist_under_various_artists": (
        "The file's album artist is a real artist, but Plex files it under Various Artists."
    ),
    "va_split": (
        "A Various Artists album filed under the track artist (or another artist): the file's "
        "album artist is Various Artists (or empty with the compilation flag set), so the "
        "album belongs under Various Artists, together."
    ),
    "unrelated_artist": "Plex's artist is unrelated to the file's artist and album artist.",
    # 0.7.96 part A, ruling cg.
    "release_billing": (
        "Plex's artist is another billing form of the file's act (a surname, a band billing or "
        "an initialism); the file keeps the release's own billing (Act billed shorter than "
        "Plex)."
    ),
    "no_plex_artist": "Plex reports no album artist for the item.",
    "no_tags": "The file names no artist or album artist to compare with.",
}


def misfile_verdict(
    *,
    artist: str | None,
    album_artist: str | None,
    plex_artist: str | None,
    various_original: bool,
    similarity: float,
    va_originals_correct: bool = True,
    compilation: bool | None = False,
    va_tag_authority: str = "enforce",
    va_decided: bool = True,
    release_billing: bool = False,
) -> MisfileVerdict:
    """Whether Plex files a track under an artist its tags do not name (the misfile rule,
    aware of Various Artists originals).

    0.7.89 (``va_tag_authority`` enforce, ``plex_various_artists_tag_authority``): a file whose
    tags make it a Various Artists album's track (``various_artists_tagged``: the album-artist
    tag a Various Artists name in any language, or empty with ``compilation`` set) under a Plex
    artist that is not Various Artists is a ``va_split``, even when Plex's artist names the
    track artist (before 0.7.89 ``related_artist`` passed it). A real album artist (a composer's
    soundtrack, ruling l) keeps the rules below whatever the compilation flag says.

    0.7.90 (part A): with ``va_decided`` False (``plex_various_artists_split_repair_scope``
    decided_only, and nobody decided the file's Various Artists album artist) such a file is no
    split but ``va_needs_research``: left where Plex has it.

    0.7.90 (part B): under Plex's Various Artists the same rule decides: a file whose album
    artist is empty and whose compilation flag is set is ``various_artists_tags`` (correctly
    filed), no longer ``real_artist_under_various_artists``.
    """

    if not (plex_artist or "").strip():
        return MisfileVerdict(False, "no_plex_artist")
    if (
        va_tag_authority == "enforce"
        and not is_generic(plex_artist)
        and various_artists_tagged(album_artist, compilation)
    ):
        if not va_decided:
            return MisfileVerdict(False, "va_needs_research")
        return MisfileVerdict(True, "va_split")
    if not (artist or "").strip() and not (album_artist or "").strip():
        return MisfileVerdict(False, "no_tags")
    if is_generic(plex_artist):
        if not is_generic(album_artist) and (album_artist or "").strip():
            # A soundtrack credited to one composer (ruling l) is that composer's album, VA
            # original or not.
            return MisfileVerdict(True, "real_artist_under_various_artists")
        if various_original:
            return (
                MisfileVerdict(False, "va_original")
                if va_originals_correct
                else MisfileVerdict(True, "va_original_under_various_artists")
            )
        if is_generic(album_artist) or (
            # 0.7.90 (part B): the 0.7.89 rule: an empty album artist with the compilation flag
            # set is a Various Artists album's track, so under Plex's Various Artists it is
            # filed correctly (it was reported real_artist_under_various_artists).
            va_tag_authority == "enforce" and various_artists_tagged(album_artist, compilation)
        ):
            return MisfileVerdict(False, "various_artists_tags")
        return MisfileVerdict(True, "real_artist_under_various_artists")
    if (
        album_artist
        and not is_generic(album_artist)
        and names_related(plex_artist, album_artist, similarity=similarity)
    ):
        return MisfileVerdict(False, "related_album_artist")
    if artist and names_related(plex_artist, artist, similarity=similarity):
        return MisfileVerdict(False, "related_artist")
    if album_artist and names_related(plex_artist, album_artist, similarity=similarity):
        return MisfileVerdict(False, "related_album_artist")
    if release_billing and any(
        is_act_billing(name, plex_artist) for name in (album_artist, artist) if name
    ):
        # 0.7.96 (ruling cg): Plex's agent names the act in another
        # billing form ("EBN" / "Emergency Broadcast Network").
        return MisfileVerdict(False, "release_billing")
    return MisfileVerdict(True, "unrelated_artist")


@dataclass(frozen=True, slots=True)
class PartAnalysis:
    """A Plex item's media parts against the checked file (one part normally)."""

    parts: tuple[dict[str, Any], ...]
    multi_part: bool
    stale_parts: tuple[str, ...]
    shared_with: tuple[str, ...]
    this_part_index: int | None

    @property
    def problem(self) -> str | None:
        if self.shared_with:
            return "shared_item"
        if self.stale_parts:
            return "stale_parts"
        return None

    def document(self) -> dict[str, Any]:
        return {
            "multi_part": self.multi_part,
            "plex_parts": list(self.parts),
            "this_part_index": self.this_part_index,
            "stale_parts": list(self.stale_parts),
            "shared_with": list(self.shared_with),
            "part_problem": self.problem,
        }


PART_MESSAGES: Final[Mapping[str, str]] = {
    "shared_item": (
        "Plex holds this file and another existing file as parts of one item, so one set of "
        "metadata stands for both; split the item in Plex (Plex Web: ... > Split Apart) or "
        "remove the duplicate copy."
    ),
    "stale_parts": (
        "Plex's item still lists a part whose file is gone (the name before a rename); Plex "
        "drops it when the library's trash is emptied."
    ),
}


def part_analysis(
    plex_paths: Sequence[str],
    expected_plex_path: str,
    *,
    to_local: LocalMapper | None,
    exists: Callable[[PurePath], bool],
) -> PartAnalysis:
    """Each part of a Plex item: whether it is the checked file, another existing file (the
    item is shared) or a file that is gone (a stale part after a rename)."""

    expected = normalize_plex_path(expected_plex_path)
    parts: list[dict[str, Any]] = []
    stale: list[str] = []
    shared: list[str] = []
    this_index: int | None = None
    for index, raw in enumerate(dict.fromkeys(plex_paths)):
        is_this = normalize_plex_path(raw) == expected or plex_paths_equivalent(expected, raw)
        local = None if to_local is None else to_local(raw)
        present = None if local is None else bool(exists(local))
        if is_this and this_index is None:
            this_index = index
        elif present is False:
            stale.append(str(local))
        elif present is True:
            shared.append(str(local))
        parts.append(
            {
                "plex_path": raw,
                "local_path": None if local is None else str(local),
                "this_file": is_this,
                "exists": present,
            }
        )
    return PartAnalysis(
        parts=tuple(parts),
        multi_part=len(parts) > 1,
        stale_parts=tuple(stale),
        shared_with=tuple(shared),
        this_part_index=this_index,
    )


@dataclass(frozen=True, slots=True)
class SplitMember:
    """One checked (or sibling) track of a folder: its album tags and its Plex container."""

    path: str
    folder: str
    album: str | None
    album_artist: str | None
    album_rating_key: str | None
    plex_album: str | None = None
    plex_artist: str | None = None
    checked: bool = True


def album_unit_key(folder: str, album: str | None, album_artist: str | None) -> str | None:
    """One album of one folder (folded tags), ``None`` without an album tag."""

    title = album_title_identity(album).key if album else ""
    if not title:
        return None
    return f"{folder.casefold()}|{title}|{artist_identity_key(album_artist)}"


def album_splits(members: Iterable[SplitMember]) -> dict[str, dict[str, Any]]:
    """Per album unit held by two or more Plex album containers: the containers, each with
    its tracks (paths) and title; keyed by unit."""

    units: dict[str, list[SplitMember]] = {}
    for member in members:
        if member.album_rating_key is None:
            continue
        key = album_unit_key(member.folder, member.album, member.album_artist)
        if key is not None:
            units.setdefault(key, []).append(member)
    found: dict[str, dict[str, Any]] = {}
    for key, rows in units.items():
        containers: dict[str, list[SplitMember]] = {}
        for row in rows:
            containers.setdefault(str(row.album_rating_key), []).append(row)
        if len(containers) < 2:
            continue
        found[key] = {
            "folder": rows[0].folder,
            "album": rows[0].album,
            "album_artist": rows[0].album_artist,
            "containers": [
                {
                    "album_rating_key": rating_key,
                    "plex_album": members_of[0].plex_album,
                    "plex_artist": members_of[0].plex_artist,
                    "track_count": len(members_of),
                    "paths": sorted(member.path for member in members_of)[:50],
                }
                for rating_key, members_of in sorted(
                    containers.items(), key=lambda pair: (-len(pair[1]), pair[0])
                )
            ],
        }
    return found


def classify(
    *,
    in_inventory: bool,
    comparison_status: str | None,
    misfiled: bool,
    album_split: bool,
    differences: Mapping[str, Any],
    va_split: bool = False,
    va_needs_research: bool = False,
) -> str:
    """The check's status of one file (``STATUSES``, most important first)."""

    if not in_inventory:
        return "not_in_inventory"
    if comparison_status in {None, "not_in_plex"}:
        return "not_in_plex"
    if misfiled:
        return "misfiled"
    if va_split:
        return "va_split"
    if va_needs_research:
        return "va_needs_research"
    if album_split:
        return "album_split"
    if differences or comparison_status == "different":
        return "different"
    return "synchronized"


# -- the folder diagnosis --------------------------------------------------------------------

# Characters an SMB client maps into Unicode's private-use area when the NAS name holds a
# character Windows forbids (Services for Mac / Samba "catia" mapping), and other spellings Plex
# on the NAS may read differently from Windows.
_SMB_PRIVATE_USE: Final = range(0xF000, 0xF100)
_FORBIDDEN: Final = frozenset('<>:"|?*')


def name_issues(name: str) -> list[str]:
    """Spelling problems of one path component that can make Plex's scanner (on the NAS) see
    another name than Windows, or skip it."""

    issues: list[str] = []
    if name != name.rstrip(" ."):
        issues.append("trailing_space_or_dot")
    if name != name.lstrip(" "):
        issues.append("leading_space")
    if unicodedata.normalize("NFC", name) != name:
        issues.append("not_nfc")
    if any(ord(character) in _SMB_PRIVATE_USE for character in name):
        issues.append("smb_private_use_character")
    if any(character in _FORBIDDEN for character in name):
        issues.append("forbidden_character")
    if any(unicodedata.category(character) in {"Cc", "Cf"} for character in name):
        issues.append("control_or_format_character")
    if len(name.encode("utf-8")) > 255:
        issues.append("longer_than_255_bytes")
    if name.startswith("."):
        issues.append("hidden_dot_name")
    return issues


NAME_ISSUE_MESSAGES: Final[Mapping[str, str]] = {
    "trailing_space_or_dot": "ends in a space or dot (Windows hides it; the NAS keeps it)",
    "leading_space": "starts with a space",
    "not_nfc": "is not in composed Unicode (NFC); the NAS may store another byte spelling",
    "smb_private_use_character": (
        "holds a private-use character an SMB client maps from a character Windows forbids"
    ),
    "forbidden_character": "holds a character Windows forbids",
    "control_or_format_character": "holds an invisible control or format character",
    "longer_than_255_bytes": "is longer than 255 bytes in UTF-8 (the NAS's limit per name)",
    "hidden_dot_name": "starts with a dot (Plex's scanner skips hidden names)",
}


@dataclass(slots=True)
class FolderEvidence:
    """What the folder diagnosis read (local folder, inventory and Plex)."""

    folder: str
    plex_folder: str | None
    exists: bool
    is_directory: bool
    audio_files: list[dict[str, Any]] = field(default_factory=list)
    inventory_count: int = 0
    plex_tracks_in_folder: int = 0
    plex_files_found: int = 0
    held_as_parts_elsewhere: list[dict[str, Any]] = field(default_factory=list)
    same_title_elsewhere: list[dict[str, Any]] = field(default_factory=list)
    parent_plex_tracks: int | None = None
    sibling_folders_in_plex: int | None = None
    in_library_locations: bool | None = None
    plexignore_files: list[str] = field(default_factory=list)
    folder_name_issues: list[dict[str, Any]] = field(default_factory=list)
    attribute_differences: list[dict[str, Any]] = field(default_factory=list)
    reparse_point: bool = False
    scan_running: bool | None = None
    damaged_files: list[str] = field(default_factory=list)
    plex_errors: list[str] = field(default_factory=list)
    library_key: str | None = None


def folder_suggestions(evidence: FolderEvidence) -> list[dict[str, Any]]:
    """What to try, most specific first (each ``code``, ``message`` and, where the tool can do
    it, the ``operation`` and its ``arguments``)."""

    found: list[dict[str, Any]] = []

    def add(code: str, message: str, **extra: Any) -> None:
        found.append({"code": code, "message": message, **extra})

    if not evidence.exists or not evidence.is_directory:
        add("folder_missing", "The folder does not exist (or is not a folder) on this computer.")
        return found
    if evidence.plex_folder is None:
        add(
            "outside_plex_mapping",
            "The folder is outside the Windows-to-Plex root mapping (Settings > Plex and media "
            "servers > Connection), so the tool cannot name it to Plex.",
        )
        return found
    if not evidence.audio_files:
        add("no_audio_files", "The folder holds no audio file the Library reads.")
        return found
    if evidence.in_library_locations is False:
        add(
            "not_in_library_locations",
            "The folder is below none of the Plex music library's folders; add its root to the "
            "library in Plex (Manage Library > Edit > Add folders).",
        )
    if evidence.plexignore_files:
        add(
            "plexignore",
            "A .plexignore file in the folder or above it can make Plex's scanner skip it: "
            + "; ".join(evidence.plexignore_files[:5]),
            paths=list(evidence.plexignore_files),
        )
    if evidence.folder_name_issues:
        add(
            "name_characters",
            "A folder or file name is spelled so that Plex on the NAS may read another name or "
            "skip it. Rename it without the characters listed here. "
            + "; ".join(
                f"{issue['name']} ({', '.join(issue['issues'])})"
                for issue in evidence.folder_name_issues[:5]
            ),
        )
    if evidence.reparse_point:
        add(
            "reparse_point",
            "The folder is a link (junction or symbolic link); Plex's scanner on the NAS does "
            "not follow a Windows link. Move the files into a real folder.",
        )
    if evidence.attribute_differences:
        add(
            "attributes_differ",
            "The folder or its files carry attributes its sibling folders do not ("
            + "; ".join(
                f"{item['name']}: {', '.join(item['attributes'])}"
                for item in evidence.attribute_differences[:5]
            )
            + "); on the NAS this can mean other permissions. Check that Plex's account may "
            "read the folder (compare it with a sibling folder in the NAS's file manager).",
        )
    if evidence.damaged_files:
        add(
            "damaged_audio",
            f"{plural(len(evidence.damaged_files), 'file')}"
            " failed the Library's integrity audit; Plex "
            "skips audio it cannot read.",
            paths=list(evidence.damaged_files[:20]),
        )
    if evidence.held_as_parts_elsewhere:
        add(
            "held_as_parts_elsewhere",
            "Plex treats files in this folder as parts of other items, so it "
            "adds no item of their own: split those items in Plex (Plex Web: ... > Split "
            "Apart), or refresh them.",
            rating_keys=sorted(
                {str(item.get("rating_key")) for item in evidence.held_as_parts_elsewhere}
            ),
        )
    if evidence.same_title_elsewhere:
        add(
            "same_title_elsewhere",
            "Plex has items with the same titles under other paths (for example the names "
            "before a rename); if those files are gone, empty the library's trash in Plex so "
            "the old items are removed, then scan the folder again.",
            rating_keys=sorted(
                {str(item.get("rating_key")) for item in evidence.same_title_elsewhere}
            )[:50],
        )
    if evidence.scan_running:
        add(
            "scan_running",
            "Plex is scanning the music library now; check the folder again when it finished.",
        )
    if evidence.plex_files_found < len(evidence.audio_files):
        paths = [str(item["path"]) for item in evidence.audio_files]
        add(
            "scan_exact_folder",
            (
                "Preview a Plex sync of these files with a targeted scan of this folder. "
                "Confirm the preview, then check the folder again."
            ),
            operation="plex.sync.preview",
            arguments={
                "paths": paths,
                "scan_roots": [evidence.folder],
                "scan_required": True,
            },
            plex_folder=evidence.plex_folder,
        )
        add(
            "refresh_folder_forced",
            "If a targeted scan adds nothing, a forced refresh of the exact folder makes Plex "
            "read every file of it again: in Plex Web, or GET "
            f"/library/sections/{evidence.library_key or '<library>'}/refresh?force=1&path=<the "
            "Plex folder> with the server's token.",
            plex_folder=evidence.plex_folder,
            request_path=(
                f"/library/sections/{evidence.library_key or '<library>'}/refresh"
                "?force=1&path=<plex_folder, URL-encoded>"
            ),
        )
        add(
            "scanner_log",
            "Plex's scanner logs why it skips a file: search 'Plex Media Scanner.log' on the "
            "server for the Plex folder path.",
            plex_folder=evidence.plex_folder,
        )
        add(
            "rename_folder_round_trip",
            "Last resort: rename the folder (for example add ' (1)'), let Plex scan it as a new "
            "folder, then rename it back and synchronize; the tool's rename keeps the Library's "
            "records.",
        )
    return found


def folder_summary(evidence: FolderEvidence) -> str:
    """One sentence of what the diagnosis saw."""

    if not evidence.exists:
        return "The folder does not exist."
    present = len(evidence.audio_files)
    siblings = (
        ""
        if evidence.sibling_folders_in_plex is None
        else " and tracks from "
        f"{plural(evidence.sibling_folders_in_plex, 'sibling folder')} in Plex"
    )
    return (
        f"{plural(present, 'audio file')}"
        f" present ({evidence.inventory_count} in the Library); Plex "
        f"holds {evidence.plex_files_found} of them by exact path and lists "
        f"{plural(evidence.plex_tracks_in_folder, 'item')} with a part in the folder{siblings}."
    )
