"""Tools > Tags and names > Artist names: the adapter of its page.

Plex lists each spelling of an artist separately. This tool gives each artist one spelling, in the
artist and album artist tags of the files and in Plex.

* **Check** runs ``library.artist_names.audit`` over the whole scope. It only reads.
* **A click on a spelling** picks it on the page (``artist_names_panel.py``): nothing is saved and
  nothing is read again, so it works in a window that only reads.
* **Apply** saves the picked spellings of the ticked artists as the person's own choices
  (``.overrides.set``), plans the files with ``.unify.preview``, asks once and writes them with
  ``.unify.execute`` (at most ``MAX_IDENTITIES`` artists and 256 files at a time). An artist whose
  plan differs from its row is left out (``as_shown``), so no more is written than the person saw.
  **Undo** is ``.unify.undo``. A Plex artist merge has none: such an artist starts unticked and the
  question names every merge.
* After a write the list stays. The service reads the whole library or nothing, so no artist is
  checked again by itself: the write says which artists it finished (``finished_artists``), and any
  other one it took waits for the next check (``Artist.held``).
* **More** removes a saved choice, lists the choices and the journal, and looks up names in the
  person's alphabet (one MusicBrainz request per artist, after its own confirmation).

0.9.9: on the redesigned page (``page_style = "scope"``); moved out of ``tool_catalog.py``, which
still offers it.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Final, Literal

from beatneat.application.move_warnings import warning_lines
from beatneat.db.left_out_files import GONE
from beatneat.domain.artist_names import artist_spelling_key, has_lookalikes
from beatneat.messages import Catalog, Message, display_number, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui import run_capacity
from beatneat.ui.album_picture_undo import PictureControls
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.playlist_file_confirmation import playlist_change_rows
from beatneat.ui.playlists_left_words import playlists_left_words
from beatneat.ui.plex_details import unchanged
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_adapters_tags import repair_undo_spec
from beatneat.ui.tool_common import (
    AUDIT_PAGE,
    change_rows,
    entries,
    mapping,
    plural,
    refused_lines,
    status_note,
)
from beatneat.ui.tool_left_open import counted
from beatneat.ui.tool_model import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    Change,
    NextStep,
    PreviewOutcome,
    ToolAction,
    ToolFilter,
    ToolOption,
    ToolRow,
    Why,
)
from beatneat.ui.whole_check_tool import library_coverage, with_gone
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec
from beatneat.ui.write_results import failed_unchanged, files_in_doubt

if TYPE_CHECKING:
    from beatneat.ui.artist_names_panel import ArtistNamesPanel
    from beatneat.ui.tool_header import Touch
    from beatneat.ui.tool_run import ToolRunPage

# The chips above the results. "" lists everything the check found.
READY: Final = "ready"
CHOICE: Final = "choice"
ALIAS: Final = "alias"
SEPARATE: Final = "separate"
NOTHING: Final = "nothing"
# Among the ready ones: the files agree, and Plex still lists the artist more than once.
ONLY_PLEX: Final = "only_plex"
# No chip: a write took the artist and did not finish it.
HELD: Final = "held"
_CHIPS: Final[tuple[tuple[str, Message], ...]] = (
    ("", words.ARTIST_NAMES_ALL),
    (READY, words.ARTIST_NAMES_READY),
    (CHOICE, words.ARTIST_NAMES_CHOICE),
    (ALIAS, words.ARTIST_NAMES_ALIAS),
    (SEPARATE, words.ARTIST_NAMES_SEPARATE),
)
# Who chose a spelling, and what that says about it. The two services keep their names.
_SOURCES: Final[dict[str, tuple[Message | str, Message]]] = {
    "user_override": (words.ARTIST_NAMES_YOU, words.ARTIST_NAMES_WHY_YOU),
    "preferred": (words.ARTIST_NAMES_PREFERRED, words.ARTIST_NAMES_WHY_PREFERRED),
    "alphabet": (words.ARTIST_NAMES_ALPHABET, words.ARTIST_NAMES_WHY_ALPHABET),
    "plex": ("Plex", words.ARTIST_NAMES_WHY_PLEX),
    "musicbrainz": ("MusicBrainz", words.ARTIST_NAMES_WHY_MUSICBRAINZ),
    "majority": (words.ARTIST_NAMES_MOST, words.ARTIST_NAMES_WHY_MOST),
}
# Why the check could not choose, in the row and in the detail pane.
_REASONS: Final[dict[str, tuple[Message, Message]]] = {
    "several_plex_artists": (words.ARTIST_NAMES_WAIT_PLEX, words.ARTIST_NAMES_WHY_SEVERAL),
    "musicbrainz_name_differs": (
        words.ARTIST_NAMES_WAIT_MUSICBRAINZ,
        words.ARTIST_NAMES_WHY_OTHER_NAME,
    ),
}
_LEFT_OUT: Final[dict[str, tuple[Message, Message]]] = {
    SEPARATE: (words.ARTIST_NAMES_LEFT_SEPARATE, words.ARTIST_NAMES_WHY_SEPARATE),
    ALIAS: (words.ARTIST_NAMES_LEFT_ALIAS, words.ARTIST_NAMES_WHY_ALIAS_OFF),
    NOTHING: (words.ARTIST_NAMES_LEFT_NOTHING, words.ARTIST_NAMES_WHY_NOTHING),
    ONLY_PLEX: (words.ARTIST_NAMES_LEFT_NOTHING, words.ARTIST_NAMES_WHY_PLEX_OFF),
    HELD: (words.ARTIST_NAMES_WHY_HELD, words.ARTIST_NAMES_WHY_HELD),
}
# A step in Plex that got no answer or broke off.
_NO_ANSWER: Final = frozenset({"failed", "unavailable"})
# Why Plex keeps an artist as it is; any other reason comes in the service's words.
_NOT_JOINED: Final[dict[str, Message]] = {
    "no_canonical_plex_artist": words.ARTIST_NAMES_NO_KEPT,
    "not_confirmed": words.ARTIST_NAMES_NEW_IN_PLEX,
    "changed": words.ARTIST_NAMES_PLEX_MOVED,
    "changed_since_preview": words.ARTIST_NAMES_PLEX_MOVED,
    "kept_artist_changed": words.ARTIST_NAMES_KEPT_MOVED,
}
# A line of the question or the result names at most this many artists.
_NAMED: Final = 5
# How many of an artist's other changes the detail pane lists.
_LISTED_CHANGES: Final = 6
# One write takes at most this many artists: the service merges the Plex artists of no more.
MAX_IDENTITIES: Final = 64
# The files a check left out, in the service's names, and how the page names them.
_NOT_COMPARED: Final[dict[str, Message]] = {
    "files_unread": words.ARTIST_NAMES_UNREAD,
    "out_of_reach_count": words.TAGS_NOT_AT_SCAN,
    "manual_lane_rows_excluded": words.ARTIST_NAMES_INTAKE,
    "files_with_several_artists": words.ARTIST_NAMES_SEVERAL,
}
_PLEX: Final = "plex"
_STAYS: Final = "stays"
ALPHABET_LOOKUP: Final = "library.artist_names.alphabet_lookup.run"


@dataclass(frozen=True, slots=True)
class Spelling:
    """One spelling of an artist, as a chip on its row and a choice in the detail pane."""

    name: str
    files: int
    used: bool = False
    # It can be the artist's spelling: it has the same letters and no stand-in characters.
    usable: bool = True
    # Who uses it: Plex, MusicBrainz, most of the files.
    sources: tuple[str, ...] = ()
    # Why it is not usable: the artist it is another name of, or what the whole row waits for.
    artist: str = ""
    waits: str = ""

    def text(self) -> str:
        return words.ARTIST_NAMES_SPELLING_FILES(name=self.name, n=self.files)

    def tip(self) -> str:
        """What a chip says when the pointer rests on it."""

        lines = [self.text()]
        if self.sources:
            lines.append(" · ".join(self.sources))
        if self.waits:
            lines.append(_LEFT_OUT[self.waits][0]())
        elif not self.usable:
            lines.append(
                words.ARTIST_NAMES_STAND_IN()
                if has_lookalikes(self.name)
                else words.ARTIST_NAMES_OTHER_NAME(artist=self.artist)
            )
        elif not self.used:
            lines.append(words.ARTIST_NAMES_USE_TIP())
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class Artist:
    """One result: the check's own account, its chip, and the spelling picked on the page."""

    item: Mapping[str, Any]
    group: str
    # Whether the artist's aliases, typos and accents change too.
    aliases: bool = True
    picked: str = ""
    # Whether duplicate artists in Plex are merged after the write.
    plex: bool = True
    # Whether the originals are kept, so the files can be put back.
    undo: bool = True
    # A write may have changed the artist and did not finish it: it waits for the next check.
    held: bool = False
    # The spellings that a plan saved as the person's choice since the check, by identity.
    saved: Mapping[str, str] = field(default_factory=dict, compare=False, repr=False)

    @property
    def key(self) -> str:
        return str(self.item.get("identity_id") or "").removeprefix("k:")

    @property
    def canonical(self) -> str:
        """The spelling the check chose ("" when it could not)."""

        return str(self.item.get("canonical") or "")

    @property
    def used(self) -> str:
        return self.picked or self.canonical

    @property
    def name(self) -> str:
        return self.used or str(self.item.get("name") or "")

    @property
    def choosable(self) -> bool:
        return not self.held and (
            self.group in {READY, CHOICE}
            or (self.group == ALIAS and self.aliases)
            or (self.group == ONLY_PLEX and self.plex)
        )

    def can_use(self, name: str) -> bool:
        """Whether ``name`` is a spelling of this artist (what ``.overrides.set`` accepts):
        also the other name of a pair in the preferred spellings (0.9.10)."""

        if any(s.get("value") == name for s in entries(self.item.get("spellings"))):
            return True
        if self.aliases and any(
            v.get("class") == "review" and v.get("value") == name
            for v in entries(self.item.get("variants"))
        ):
            return True
        keys = {f"k:{self.key}", *(self.item.get("one_artist") or ())}
        return f"k:{artist_spelling_key(name)}" in keys and not has_lookalikes(name)

    @property
    def preferred(self) -> str:
        """The spelling the preferred spellings in the settings give this artist, or ""."""

        return str(self.item.get("preferred_spelling") or "")

    @property
    def source(self) -> str:
        """Who chose the spelling in use (a key of ``_SOURCES``)."""

        if self.picked or (self.preferred and self.item.get("own_pick")):
            return "user_override"
        return "preferred" if self.preferred else str(self.item.get("canonical_source") or "")

    @property
    def not_preferred(self) -> bool:
        """Your choice is another spelling than the preferred spellings give."""

        return self.source == "user_override" and self.preferred not in ("", self.used)

    def files(self, spelling: str) -> int:
        return int(self._counts(spelling).get("files") or 0)

    def to_change(self) -> int:
        """The files that change when the artist uses the marked spelling."""

        counts = self._counts(self.used)
        return int(counts.get("to_change_with_review" if self.aliases else "to_change") or 0)

    @property
    def plex_artists(self) -> list[Mapping[str, Any]]:
        """The artists Plex lists for these spellings (another act of the same name is none)."""

        return [
            entry
            for entry in entries(self.item.get("plex_artists"))
            if entry.get("role") != "distinct"
        ]

    @property
    def merges(self) -> bool:
        """The write would merge artists in Plex, which has no Undo."""

        if not (self.plex and self.choosable and self.used):
            return False
        listed = self.plex_artists
        if not self.picked or any(
            entry.get("role") == "canonical" and entry.get("agent_matched") for entry in listed
        ):
            return any(entry.get("role") == "duplicate" for entry in listed)
        # The picked spelling decides which artist stays; every other one that Plex has not
        # matched with an artist of its own joins it.
        unmatched = [entry for entry in listed if not entry.get("agent_matched")]
        return len(unmatched) > 1 or any(entry.get("title") != self.used for entry in unmatched)

    def _counts(self, spelling: str) -> Mapping[str, Any]:
        known = mapping(self.item.get("files_by_spelling"))
        return mapping(known.get(spelling) or known.get(""))

    def spellings(self) -> tuple[Spelling, ...]:
        """Every spelling: the one the check chose first, then the most common. A pick marks one
        and moves none, so the chip under the pointer stays where it is."""

        sources: dict[str, list[str]] = {}
        for entry in self.plex_artists:
            if title := str(entry.get("title") or ""):
                sources[title] = ["Plex"]
        alternatives = {**mapping(self.item.get("alternatives")), "preferred": self.preferred}
        for source, name in alternatives.items():
            label = _SOURCES.get(str(source).partition(":")[0])
            # A name MusicBrainz or Plex uses for another identity is no spelling of this one.
            if name and label is not None and self.can_use(str(name)):
                known = sources.setdefault(str(name), [])
                if (text := _shown(label[0])) not in known:
                    known.append(text)
        listed = [str(entry.get("value")) for entry in entries(self.item.get("spellings"))]
        review = {
            str(entry["value"]): int(entry.get("files") or 0)
            for entry in entries(self.item.get("variants"))
            if entry.get("class") == "review" and entry.get("value")
        }
        names = dict.fromkeys(
            name for name in (self.canonical, *listed, *sources, *review, self.picked) if name
        )
        waits = "" if self.choosable else HELD if self.held else self.group
        found = [
            Spelling(
                name,
                self.files(name) or review.get(name, 0),
                used=name == self.used,
                usable=not waits and (name == self.canonical or self.can_use(name)),
                sources=tuple(sources.get(name, ())),
                artist=self.name,
                waits=waits,
            )
            for name in names
        ]
        return tuple(sorted(found, key=lambda one: (one.name != self.canonical, -one.files)))


def artist_of(row: ToolRow | None) -> Artist | None:
    payload = None if row is None else row.payload
    if not isinstance(payload, Artist):
        return None  # also an artist that is right, or a typed name that no file has (0.9.10)
    if row is not None and row.left_out and payload.choosable:
        # The page left it out after a write that did not finish it (``tool_recheck.unsure``).
        return replace(payload, held=True)
    return payload


def _shown(text: Message | str) -> str:
    return text() if isinstance(text, Message) else text


def _has_choice(row: ToolRow) -> bool:
    """Whether the artist's spelling is saved as the person's own choice."""

    artist = artist_of(row)
    return artist is not None and (
        replace(artist, picked="").source == "user_override" or row.key in artist.saved
    )


def _in_chip(row: ToolRow, value: str) -> bool:
    artist = artist_of(row)
    if artist is None:
        return False
    if value == READY:
        return artist.group in {READY, ONLY_PLEX} and artist.choosable
    if value == CHOICE:
        return artist.group == CHOICE or (artist.group == ALIAS and artist.choosable)
    return artist.group == value


def _group(item: Mapping[str, Any], *, aliases: bool) -> str:
    """The chip of one artist: from its state at the check, so a pick never moves it away."""

    status, classes = str(item.get("status") or "ok"), set(item.get("classes") or ())
    if status == "needs_decision":
        return CHOICE
    if status == "keep_separate":
        return SEPARATE
    plain = bool(classes & {"auto", "featured"})
    # Such as an artist whose files a write finished and whose merge in Plex it had to leave out.
    listed_twice = any(
        entry.get("role") == "duplicate" for entry in entries(item.get("plex_artists"))
    )
    if "review" in classes and (aliases or not plain):
        return ALIAS
    if item.get("canonical") and (plain or listed_twice):
        return READY if plain else ONLY_PLEX
    return SEPARATE if "keep_separate" in classes else NOTHING


def _aliases(query: Mapping[str, Any] | None) -> bool:
    return bool(mapping(query).get("include_review", True))


def _merges_plex(query: Mapping[str, Any] | None) -> bool:
    return bool(mapping(query).get("plex", False))


@dataclass(frozen=True, slots=True)
class Checked:
    """What the last check compared: only a check of everything can say that all is fine."""

    # The files that were compared.
    files: int = 0
    # Only the artists of a name or a kind.
    part: bool = False
    # Different artists that are kept apart are listed.
    apart: bool = False
    # Some files, or Plex, could not be compared.
    open: bool = False
    needs_lookup: int = 0

    def nothing_found(self, *, left_open: bool = False) -> str:
        if not self.files:
            return words.ARTIST_NAMES_NO_FILES()
        if self.needs_lookup:
            return words.ARTIST_NAMES_LOOKUP_NEEDED(n=self.needs_lookup)
        if self.part:
            return words.ARTIST_NAMES_NONE_LOOKED()
        if left_open or self.apart:
            return words.ARTIST_NAMES_NONE_IN(n=self.files)
        return words.ARTIST_NAMES_NONE()


@dataclass(frozen=True, slots=True)
class Planned:
    """What a plan does to one artist, beside its row."""

    # Nothing but what the row and its pane show.
    same: bool
    # How many of the artist's files change, and how many its row counts.
    files: int = 0
    shown: int = 0
    # The other ticked artist whose name some of its files take.
    joins: str = ""

    @property
    def fewer(self) -> int:
        return max(0, self.shown - self.files)


def as_shown(artist: Artist, preview: Mapping[str, Any]) -> bool:
    """Whether the plan does to this artist what its row says, and no more."""

    return planned_for(artist, preview).same


def planned_for(artist: Artist, preview: Mapping[str, Any]) -> Planned:
    """What the plan does to this artist. It is the ``same`` as its row with the same spelling, no
    more files, only names the row or its pane shows and no Plex artist they don't list. Fewer
    files are the same too, and the question says so; none at all, without a reason, are not."""

    shown, changed = artist.to_change(), Planned(False)
    identity = str(artist.item.get("identity_id"))
    decision = next(
        (
            entry
            for entry in entries(preview.get("canonical_decisions"))
            if entry.get("identity_id") == identity
        ),
        None,
    )
    if decision is None or decision.get("canonical") != artist.used:
        return changed
    names = {str(entry.get("value")) for entry in entries(artist.item.get("spellings"))}
    targets: dict[str, set[str]] = {name: {artist.used} for name in names}
    credits: set[str] = set()
    for variant in entries(artist.item.get("variants")):
        value = str(variant.get("value") or "")
        targets.setdefault(value, {artist.used}).add(str(variant.get("target") or artist.used))
        if "featured" in (variant.get("kinds") or ()):
            credits.add(value)
    files, joins = 0, ""
    for item in entries(preview.get("files")):
        own: list[Mapping[str, Any]] = []
        others: list[Mapping[str, Any]] = []
        for change in entries(item.get("changes")):
            (own if change.get("identity_id") == identity else others).append(change)
        files += bool(own)
        # Another ticked artist lists this name as its alias: the file takes that artist's name.
        joins = joins or next(
            (str(other.get("to")) for other in others if str(other.get("from")) in names), ""
        )
        for change in own:
            before, after = str(change.get("from")), str(change.get("to"))
            if after not in targets.get(before, ()) and not (
                # A credit starts with the artist's spelling, then names the guest.
                before in credits and after.startswith(artist.used)
            ):
                return changed
    listed = {_plex_key(entry) for entry in artist.plex_artists}
    if files > shown or any(
        _plex_key(duplicate) not in listed
        for merge in entries(preview.get("plex_artist_merges_planned"))
        if merge.get("identity_id") == identity
        for duplicate in entries(merge.get("duplicate_items"))
    ):
        return changed
    if shown and not files and not joins:
        # Its files are all left out for a reason that the question lists, or they changed.
        waits = entries(preview.get("refused")) or int(preview.get("remaining_files") or 0)
        return Planned(bool(waits), shown=shown)
    return Planned(True, files, shown, joins)


def _plex_key(entry: Mapping[str, Any]) -> str:
    return str(entry.get("rating_key") or entry.get("title") or "")


def _drop_kept_model() -> None:
    """The service keeps its model of the library for ten minutes. After a write or an Undo that
    the background server did, this window's own model is out of date."""

    from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache

    invalidate_artist_name_model_cache()


class ArtistNamesTool:
    """One spelling per artist."""

    key = "artist_names"
    name = "Artist names"
    page_style = "scope"
    tool_touches: tuple[Touch, ...] = ("files", "plex", "undo")
    touches: tuple[Touch, ...] = ("files", "undo")
    subtitle = words.ARTIST_NAMES_SUBTITLE.text
    description = words.ARTIST_NAMES_START.text
    start_text = words.ARTIST_NAMES_START.text
    help_topic = "tool-artist-names"
    columns = (
        words.ARTIST_NAMES_SPELLING.text,
        words.ARTIST_NAMES_TO_CHANGE.text,
        words.ARTIST_NAMES_CHOSEN_BY.text,
    )
    change_column = words.ARTIST_NAMES_CHOSEN_BY.text
    why_column = ""  # the detail pane says why
    noun = "artist"
    cancellable = True
    has_full_tool = False
    takes_query = True
    # A long result fills the table in turns, so the window stays responsive.
    fill_in_batches = True
    # One write names at most this many artists (the page says so).
    preview_limit = MAX_IDENTITIES
    # The plan says which merges are part of the write: none when Plex can't or may not.
    undo_in_plan = True
    # Why files were not compared, or an artist stays listed.
    reason_words: ClassVar[Mapping[str, Message]] = {
        **_NOT_COMPARED,
        _PLEX: words.ARTIST_NAMES_PLEX_ERROR,
        _STAYS: words.ARTIST_NAMES_STAY,
    }
    filters = (
        ToolFilter(
            "query",
            words.ARTIST_NAMES_FIND.text,
            placeholder=words.ARTIST_NAMES_FIND_HINT.text,
            tooltip=words.ARTIST_NAMES_FIND_TIP.text,
        ),
        ToolFilter(
            "artist_class",
            words.ARTIST_NAMES_LOOK_FOR.text,
            kind="choice",
            choices=(
                (words.ARTIST_NAMES_LOOK_ALL.text, None),
                (words.ARTIST_NAMES_LOOK_PLAIN.text, "auto"),
                (words.ARTIST_NAMES_LOOK_FEATURED.text, "featured"),
                (words.TOOL_ADAPTER_ALPHABET.text, "alphabet"),
            ),
            tooltip=words.ARTIST_NAMES_LOOK_FOR_TIP.text,
        ),
        ToolFilter(
            "show",
            words.ARTIST_NAMES_SHOW.text,
            kind="chips",
            choices=tuple((label.text, value) for value, label in _CHIPS),
            match=_in_chip,
        ),
    )
    options = (
        ToolOption(
            "include_review",
            words.ARTIST_NAMES_ALIASES.text,
            words.ARTIST_NAMES_ALIASES_TIP.text,
            default=True,
        ),
        ToolOption(
            "plex",
            words.ARTIST_NAMES_PLEX.text,
            words.ARTIST_NAMES_PLEX_TIP.text,
            default=False,
            apply_only=True,
        ),
    )
    actions = (
        ToolAction(
            "remove_choice",
            words.ARTIST_NAMES_REMOVE.text,
            words.ARTIST_NAMES_REMOVE_TIP.text,
            progress_text=words.ARTIST_NAMES_REMOVING.text,
            needs_row=True,
            applies=_has_choice,
            writes="change",
        ),
        ToolAction(
            "choices",
            words.ARTIST_NAMES_CHOICES.text,
            words.ARTIST_NAMES_CHOICES_TIP.text,
            progress_text=words.ARTIST_NAMES_CHOICES_READING.text,
            reads_only=True,
        ),
        ToolAction(
            "journal",
            words.ARTIST_NAMES_JOURNAL.text,
            words.ARTIST_NAMES_JOURNAL_TIP.text,
            progress_text=words.ARTIST_NAMES_JOURNAL_READING.text,
            reads_only=True,
        ),
        # 0.9.8: artist names in your own alphabet.
        ToolAction(
            "alphabet_lookup",
            words.TOOL_ADAPTER_ALPHABET_LOOKUP.text,
            words.TOOL_ADAPTER_ALPHABET_LOOKUP_TIP.text,
            progress_text=words.TOOL_ADAPTER_ALPHABET_COUNTING.text,
            writes="change",
        ),
    )

    def __init__(self) -> None:
        # The spellings picked on the page and not saved yet, by identity. They survive the check
        # after a write (which may have planned only a part) and end with the page.
        self.picks: dict[str, str] = {}
        self._merged: set[str] = set()
        # Those that the last plan saved already.
        self._saved: dict[str, str] = {}
        # 0.9.10: a row's artist whose saved pick is the other name of its pair has that name's
        # identity from then on, until the next check.
        self._moved: dict[str, str] = {}
        # The last check asked Plex and got no answer.
        self._plex_silent = False
        self.checked = Checked()

    def whole_scope(self, _query: Mapping[str, Any]) -> bool:
        """The Tools page shows the last check of the whole library, never one of a name or a
        kind, or of no file at all."""

        return bool(self.checked.files) and not self.checked.part

    @staticmethod
    def read_undo(service: Any) -> Touch:
        """How a write can be taken back, as the settings are now."""

        return "undo"

    @staticmethod
    def undo_kind(row: ToolRow) -> str:
        """A merge in Plex has no Undo. With files that change too, Undo takes back a part; any
        other row has the tool's own."""

        artist = artist_of(row)
        if artist is None or not artist.merges:
            return ""
        return "some_undo" if artist.undo and artist.to_change() else "no_undo"

    @staticmethod
    def proposal(row: ToolRow) -> object:
        """What a tick on this row confirms: all that the row and its pane show. Who chose the
        spelling is no part of it: a plan saves the picked ones."""

        artist = artist_of(row)
        if artist is None:
            return None
        item = artist.item
        return (
            artist.used,
            artist.to_change(),
            artist.merges,
            artist.undo,
            {str(one.get("value")): one.get("files") for one in entries(item.get("spellings"))},
            [
                (one.get("field"), one.get("value"), one.get("class"), one.get("files"))
                for one in entries(item.get("variants"))
            ],
            _other_changes(artist),
            {_plex_key(one): one.get("title") for one in artist.plex_artists},
        )

    def build_picture_panel(self, page: ToolRunPage) -> ArtistNamesPanel:
        from beatneat.ui.artist_names_panel import ArtistNamesPanel

        self.picks, self._saved, self._moved, self.checked = {}, {}, {}, Checked()
        return ArtistNamesPanel(page, self)

    # Scope and check ---------------------------------------------------------------------------

    @staticmethod
    def coverage(service: Any, _query: Mapping[str, Any]) -> str:
        """Before the check: the files of the Library that it will not compare."""

        return library_coverage(service)

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        values = mapping(query)
        artist_class = values.get("artist_class")
        steps = {
            "library": words.ARTIST_NAMES_STEP_FILES(),
            "plex": words.ARTIST_NAMES_STEP_PLEX(),
            "musicbrainz": words.ARTIST_NAMES_STEP_MUSICBRAINZ(),
            "model": words.ARTIST_NAMES_STEP_COMPARE(),
        }

        def report(done: int, total: int | None, step: str) -> None:
            # The service counts the songs over the whole check and names the part it reads.
            progress(done, total or 0, steps.get(step, steps["library"]))

        progress(0, 0, steps["library"])
        # 0.8.35 (part QB): the model is a large, long-lived build (gui_thread_priority).
        with long_lived_build():
            result = mapping(
                service.audit_artist_names(
                    classes=[str(artist_class)] if artist_class else None,
                    query=str(values.get("query") or "") or None,
                    limit=AUDIT_PAGE,
                    refresh=bool(values.get("refresh", True)),
                    progress=report,
                    is_cancelled=is_cancelled,
                    whole=True,
                )
            )
        items = entries(result.get("items"))
        self._saved = {}
        for key in self._moved:
            self.picks.pop(key, None)  # saved, and its row has the other identity now
        self._moved = {}
        aliases = _aliases(query)
        merges = _merges_plex(query)
        rows = tuple(self._row(item, aliases, merges) for item in items)
        found, listed = self.found_in(rows), len(rows)
        typed = " ".join(str(values.get("query") or "").split())
        summary = mapping(result.get("filtered_summary") or result.get("summary"))
        files = sum(
            artist.to_change()
            for row in rows
            if (artist := artist_of(row)) and artist.choosable and artist.used
        )
        sources = mapping(result.get("sources"))
        plex = str(mapping(sources.get("plex")).get("status") or "")
        self._plex_silent = plex == "error"
        unread = {
            **({_PLEX: 1} if self._plex_silent else {}),
            **{name: count for name in _NOT_COMPARED if (count := int(sources.get(name) or 0))},
        }
        if typed:
            left_out = any(name in unread for name in _NOT_COMPARED)
            rows += _answers(service, typed, rows, is_cancelled, left_out=left_out)
        # The service counts a file with several artists as one it read.
        several = unread.get("files_with_several_artists", 0)
        read = int(sources.get("library_rows") or 0) - several
        read_text = words.ARTIST_NAMES_READ_PLEX if plex == "read" else words.ARTIST_NAMES_READ
        note = [words.ARTIST_NAMES_FILES(n=files)] if found else []
        note.append(read_text(n=read))
        part = bool(artist_class or typed)
        # A named check without a match already explains the Plex failure in its heading.
        note += [
            counted(self.reason_words[name], count)
            for name, count in unread.items()
            if name != _PLEX or found or not part
        ]
        if stay := listed - found:
            note.append(
                words.ARTIST_NAMES_STAY(n=stay) + ("." if sources.get("gone_count") else "")
            )
        self.checked = Checked(
            read,
            part=part,
            apart=any(_in_chip(row, SEPARATE) for row in rows),
            open=bool(unread),
            needs_lookup=sum(
                mapping(item.get("alphabet")).get("status") == "needs_lookup" for item in items
            ),
        )
        if typed:
            note.insert(0, words.TOOL_ANSWERS_NAMES(n=1))
        with using_catalog(Catalog("en")):  # the saved record of the last check
            headline = self.found_text(found)
        stays = sum(row.unsolved for row in rows)
        return AuditOutcome(
            rows=rows,
            headline=headline,
            read_note=with_gone(" · ".join(note), {GONE: sources.get("gone_count")}),
            found=found,
            read=read + sum(unread.values()),
            total=read + sum(unread.values()),
            lines=_audit_lines(result, summary, found),
            unread_reasons=unread,
            unsolved_reasons={_STAYS: stays} if stays else {},
            named=bool(typed),
            names=int(bool(typed)),
        )

    def found_in(self, rows: Sequence[ToolRow]) -> int:
        return sum(
            not (row.answer or _in_chip(row, SEPARATE) or _in_chip(row, NOTHING)) for row in rows
        )

    def answers_text(self, rows: Sequence[ToolRow], counts: Mapping[str, int]) -> str:
        """How the artists of a typed name came out. An artist is only called right when every
        file was compared, and none is when Plex didn't answer: the heading says that instead."""

        del counts
        if self._plex_silent:
            return ""
        right = [row for row in rows if row.answer == "right"]
        other = sum(row.answer == "other" for row in rows)
        if [row.answer for row in rows] in (["absent"], ["other"]):
            return _absent_text(rows[0])
        if not (right or other):
            return ""
        if len(rows) == 1:
            one = words.ARTIST_NAMES_ONE_SEEN if self.checked.open else words.TOOL_ANSWERS_ONE_RIGHT
            return one(name=right[0].cells[0])
        parts = (
            (self.found_in(rows), words.ARTIST_NAMES_FOUND),
            (sum(_in_chip(row, SEPARATE) for row in rows), words.ARTIST_NAMES_N_APART),
            (sum(row.unsolved for row in rows), words.TOOL_PAGE_UNSOLVED),
            (other, words.ARTIST_NAMES_N_OTHER),
            (
                len(right),
                words.ARTIST_NAMES_N_SEEN if self.checked.open else words.TOOL_ANSWERS_N_RIGHT,
            ),
        )
        return words.TOOL_ANSWERS_SUM(
            checked=words.PLEX_ARTISTS_CHECKED(n=len(rows)),
            parts=", ".join(message(n=n) for n, message in parts if n),
        )

    def found_text(self, found: int) -> str:
        return words.ARTIST_NAMES_FOUND(n=found) if found else self.checked.nothing_found()

    def open_text(self, found: int, _checked: int, _words: str) -> str:
        """The heading when something was left open. The line under it names what, and why."""

        if found:
            return words.ARTIST_NAMES_FOUND(n=found)
        if self.checked.part and self._plex_silent:
            return words.ARTIST_NAMES_PLEX_ERROR()
        return self.checked.nothing_found(left_open=True)

    # Results -----------------------------------------------------------------------------------

    def _row(self, item: Mapping[str, Any], aliases: bool, merges: bool) -> ToolRow:
        """One artist; a spelling picked before the check still stands unless it is the one the
        check now uses."""

        artist = Artist(
            item,
            _group(item, aliases=aliases),
            aliases,
            plex=merges,
            saved=self._saved,
        )
        pick = self.picks.get(str(item.get("identity_id")), "")
        if pick and pick != artist.canonical and artist.choosable and artist.can_use(pick):
            artist = replace(artist, picked=pick)
        return artist_row(artist)

    def pick(self, row: ToolRow, spelling: str) -> ToolRow:
        """The row with ``spelling`` as the one to use: a decision on the page, not saved yet."""

        artist = artist_of(row)
        if artist is None or not artist.choosable or not artist.can_use(spelling):
            return row
        picked = "" if spelling == artist.canonical else spelling
        if picked:
            self.picks[row.key] = picked
        else:
            self.picks.pop(row.key, None)
        return artist_row(replace(artist, picked=picked))

    def adjust_rows(
        self, rows: Sequence[ToolRow], query: Mapping[str, Any] | None
    ) -> tuple[ToolRow, ...]:
        """The check boxes decide which artists can be ticked (aliases, typos and accents), and
        which ones wait for the person's tick (a merge in Plex)."""

        aliases, merges = _aliases(query), _merges_plex(query)
        return tuple(
            self._row(artist.item, aliases, merges)
            if (artist := artist_of(row)) is not None and not artist.held
            else row
            for row in rows
        )

    def why(self, row: ToolRow) -> Why:
        """The detail pane: who uses the spelling, what else changes and what Plex lists."""

        artist = artist_of(row)
        if artist is None:
            return _why_answer(row)
        item = artist.item
        alphabet = mapping(item.get("alphabet"))
        blocking = int(mapping(alphabet.get("blocking")).get("files") or 0)
        note = ""
        if artist.picked:
            note = words.ARTIST_NAMES_KEPT()
        elif artist.choosable and artist.used:
            note = words.ARTIST_NAMES_NEXT()
        elif blocking:
            note = words.ARTIST_NAMES_NAME_STAYS(n=blocking)
        waits = ""
        if artist.choosable and artist.used and not artist.undo:
            waits = words.ARTIST_NAMES_NO_BACKUP_WAITS()
        elif artist.merges:
            waits = words.ARTIST_NAMES_MERGE_WAITS()
        note = " ".join(part for part in (waits, note) if part)
        changes, rest = ((), ()) if artist.held else _other_changes(artist)
        facts = [(words.ARTIST_NAMES_FEATURED(), name) for name in rest]
        if plex := _in_plex(artist):
            facts.append((words.ARTIST_NAMES_IN_PLEX(), plex))
        other = str(mapping(item.get("alternatives")).get("musicbrainz") or "")
        if other and not artist.can_use(other):
            facts.append(("MusicBrainz", other))
        if alphabet.get("message"):
            facts.append((words.ARTIST_NAMES_ALPHABET(), str(alphabet["message"])))
        identities = [
            str(entry.get("artist_id")) for entry in entries(item.get("musicbrainz_evidence"))
        ]
        technical = (
            (words.ARTIST_NAMES_ORIGINAL(), str(alphabet.get("original") or "")),
            (words.ARTIST_NAMES_ARTIST_PAGE(), str(alphabet.get("musicbrainz_url") or "")),
            (words.ARTIST_NAMES_ARTIST_ID(), ", ".join(identities)),
        )
        return Why(
            title=artist.name,
            text=_reason(artist),
            changes=changes,
            facts=tuple(facts),
            note=note,
            technical=tuple((name, value) for name, value in technical if value),
        )

    def row_paths(self, row: ToolRow) -> tuple[Path, ...]:
        """0.9.8: the songs that keep a name in another alphabet as it is (Show in Library and
        the right-click track menu open them)."""

        artist = artist_of(row)
        alphabet = mapping(artist.item.get("alphabet")) if artist is not None else {}
        paths = mapping(alphabet.get("blocking")).get("paths") or ()
        return tuple(Path(str(path)) for path in paths if path)

    # Apply and Undo ----------------------------------------------------------------------------

    def apply_label(self, count: int) -> str:
        return words.ARTIST_NAMES_APPLY(n=count)

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        """Save a spelling as the person's own choice: a decision that writes no file."""

        saved = mapping(
            service.set_artist_name_override(value, identity_id=self._moved.get(row.key, row.key))
        )
        self._moved.pop(row.key, None)
        if (now := str(saved.get("identity_id") or row.key)) != row.key:
            self._moved[row.key] = now
        _drop_kept_model()
        return words.ARTIST_NAMES_SAVED(name=value)

    def _as_shown(self, document: Any) -> Any:
        """A plan or a result with the artists under the identities of their rows."""

        rows = {now: key for key, now in self._moved.items()}
        return _with_identities(document, rows) if rows else document

    def _request(self, rows: Sequence[ToolRow], query: Mapping[str, Any] | None) -> dict[str, Any]:
        plex = _merges_plex(query)
        return {
            "identity_ids": [self._moved.get(row.key, row.key) for row in rows],
            "classes": ["auto", "featured", *(["review"] if _aliases(query) else [])],
            "synchronize_plex": plex,
            "merge_plex_artists": plex,
            "merge_album_splits": plex,
        }

    def preview(
        self, service: Any, rows: Sequence[ToolRow], query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        planned = rows[:MAX_IDENTITIES]
        picked = {
            row.key: artist.picked
            for row in planned
            if (artist := artist_of(row)) is not None and artist.picked
        }
        for row in planned:
            # The plan follows the saved choices, so the picked ones are saved first. Back at the
            # check's spelling, that one takes the place of a pick an earlier plan saved.
            artist = artist_of(row)
            if artist is not None and not artist.picked and row.key in self._saved:
                picked[row.key] = artist.canonical
            if (value := picked.get(row.key)) and self._saved.get(row.key) != value:
                self.choose(service, row, value)
                self._saved[row.key] = value
        left_out: list[str] = []
        while True:
            request = self._request(planned, query)
            with long_lived_build():  # the model again when a choice was saved or it is old
                preview = mapping(self._as_shown(service.preview_artist_name_unify(**request)))
            for key in ("synchronize_plex", "merge_plex_artists", "merge_album_splits"):
                if preview.get(key) is False:
                    request[key] = False
            plans = {
                row.key: planned_for(artist, preview)
                for row in planned
                if (artist := artist_of(row)) is not None
            }
            kept = [row for row in planned if row.key not in plans or plans[row.key].same]
            if len(kept) == len(planned):
                break
            # What is not as the person saw it is not written; the others are planned again.
            left_out += [row.key for row in planned if row not in kept]
            planned = kept
            if not planned:
                message = self._left_out(len(left_out))
                return PreviewOutcome(None, 0, message, lines=(f"Unify preview: {message}",))
        files, refused = entries(preview.get("files")), entries(preview.get("refused"))
        merges = _planned_merges(preview) if request["merge_plex_artists"] else frozenset()
        lines = tuple(
            f"  not unified: {item.get('path') or item.get('identity_id')} · {item.get('message')}"
            for item in refused[:50]
        )
        if not (files or merges) or not run_capacity.token(preview):
            message = words.ARTIST_NAMES_NO_FILE()
            if refused:
                message = words.ARTIST_NAMES_NOTHING_LEFT(n=len(refused))
            elif apart := entries(preview.get("plex_artist_merges_left_out")):
                message = " ".join(_not_joined(apart))
            if left_out:
                message = f"{self._left_out(len(left_out))} {message}"
            return PreviewOutcome(None, 0, message, lines=lines)
        renames = int(preview.get("rename_count") or 0)
        problems = self._problems(preview, refused, len(rows), request)
        if files:
            spec = self._confirmation(preview, files, problems, len(picked), request)
        else:
            spec = self._merge_question(preview, problems, len(picked))
        notes = _shortfalls(planned, plans, preview)
        if left_out:
            notes.insert(0, self._left_out(len(left_out)))
        spec = replace(spec, problems=(*notes, *spec.problems))
        return PreviewOutcome(
            run_capacity.recovery_question(spec, preview),
            len(files) or len(merges),
            spec.summary,
            context={
                "only_plex": not files,
                "request": request,
                "confirmation_id": str(run_capacity.token(preview)),
                "whole": _planned_whole(planned, preview),
                "merges": merges,
                "artists": _planned_files(planned, files),
                "left_out": tuple(left_out),
            },
            planned=tuple(row.key for row in planned),
            lines=(
                f"Unify preview: {plural(len(files), 'file')}, {plural(renames, 'rename')}"
                + (f", merges in Plex for {plural(len(merges), 'artist')}" if merges else ""),
                *lines,
                *(f"  {note.get('reason')}" for note in entries(preview.get("playlist_notes"))),
            ),
        )

    def _left_out(self, count: int) -> str:
        """How many artists are not as the check showed them, and why."""

        text = (
            words.ARTIST_NAMES_LEFT_UNREAD if self._plex_silent else words.ARTIST_NAMES_LEFT_CHANGED
        )
        return text(n=count)

    @staticmethod
    def _problems(
        preview: Mapping[str, Any],
        refused: Sequence[Mapping[str, Any]],
        ticked: int,
        request: Mapping[str, Any],
    ) -> tuple[str, ...]:
        """What the plan leaves out or warns of."""

        problems = [*warning_lines(preview), *refused_lines(refused)]
        if request["synchronize_plex"]:
            problems += _not_joined(entries(preview.get("plex_artist_merges_left_out")))
        if ticked > MAX_IDENTITIES:
            problems.append(
                words.TOOL_ADAPTER_ARTIST_LIMIT(
                    limit=MAX_IDENTITIES, first=MAX_IDENTITIES, selected=ticked
                )
            )
        if remaining := int(preview.get("remaining_files") or 0):
            problems.append(words.ARTIST_NAMES_LEFT_FILES(n=remaining))
        # 0.9.8: the local playlists whose lines stop working (0.9.9: the others follow).
        if preview.get("playlist_warning"):
            problems.append(str(preview["playlist_warning"]))
        return tuple(problems)

    @staticmethod
    def _merge_question(
        preview: Mapping[str, Any], problems: tuple[str, ...], picked: int
    ) -> WriteConfirmationSpec:
        """No file changes, only Plex: the question names the merges and nothing else."""

        merges, songs = _merge_rows(preview)
        summary = words.ARTIST_NAMES_CONFIRM_ONLY_PLEX(
            n=len(merges), songs=words.ARTIST_NAMES_SONGS(n=songs)
        )
        if picked:
            summary += " " + words.ARTIST_NAMES_CONFIRM_KEPT(n=picked)
        title = words.ARTIST_NAMES_MERGE_TITLE(n=len(merges))
        return WriteConfirmationSpec(
            title=title,
            kind="change",
            eyebrow=words.TOOL_PLEXPLAN_CHANGES(),
            summary=summary,
            rows=merges,
            steps=(
                words.TOOL_PLEXPLAN_MERGE_READ(),
                words.ARTIST_NAMES_STEP_MERGE(),
                words.TOOL_PLEXPLAN_MERGE_CHECK(),
            ),
            problems=problems,
            unchanged=unchanged(),
            confirm_label=title,
            reversibility=words.TOOL_PLEXPLAN_NO_UNDO(),
            no_undo=True,
            required_acknowledgement=words.PLEX_ARTISTS_ACCEPT(),
        )

    @staticmethod
    def _confirmation(
        preview: Mapping[str, Any],
        files: Sequence[Mapping[str, Any]],
        problems: tuple[str, ...],
        picked: int,
        request: Mapping[str, Any],
    ) -> WriteConfirmationSpec:
        """What changes in the files and in Plex, and what has no Undo."""

        renames = int(preview.get("rename_count") or 0)
        summary = [words.ARTIST_NAMES_CONFIRM(n=len(files))]
        if renames:
            summary.append(words.ARTIST_NAMES_CONFIRM_RENAMED(n=renames))
        # Said above the list too: below it, a long one hides the line.
        summary.append(words.APPLY_RETAINED_ONE())
        synchronized = bool(request["synchronize_plex"])
        # Every merge by name with its songs, and every album whose parts Plex may split off:
        # these are the parts that have no Undo.
        merges, songs = _merge_rows(preview) if synchronized else ((), 0)
        albums = _album_rows(preview, files) if request["merge_album_splits"] else ()
        playlist_lines = int(preview.get("playlist_line_count") or 0)
        if playlist_lines:
            summary.append(words.TOOL_ADAPTER_PLAYLIST_LINES(n=playlist_lines))
        irreversible = ""
        if not synchronized:
            summary.append(words.TOOL_ADAPTER_NO_SYNC())
        elif merges:
            summary.append(
                words.ARTIST_NAMES_CONFIRM_MERGE(
                    n=len(merges), songs=words.ARTIST_NAMES_SONGS(n=songs)
                )
            )
        if albums:
            summary.append(words.ARTIST_NAMES_CONFIRM_ALBUMS())
        if merges or albums:
            irreversible = words.ARTIST_NAMES_MERGE_STAYS()
        if picked:
            summary.append(words.ARTIST_NAMES_CONFIRM_KEPT(n=picked))
        labels = {
            "artist": words.ARTIST_NAMES_FIELD_ARTIST(),
            "album_artist": words.ARTIST_NAMES_FIELD_ALBUM_ARTIST(),
        }
        title = words.TOOL_ADAPTER_UNIFY_FILES(n=len(files))
        return WriteConfirmationSpec(
            title=title,
            summary=" ".join(summary),
            rows=(
                *merges,
                *albums,
                *change_rows(files, label=lambda field: labels.get(str(field), str(field))),
                *playlist_change_rows(preview),
            ),
            steps=(
                words.TOOL_ADAPTER_CHECK_FILE(),
                words.TOOL_ADAPTER_BACKUP(),
                words.TOOL_ADAPTER_TAG_ARTIST(),
                words.TOOL_ADAPTER_RENAME_ARTIST(),
                *((words.TOOL_ADAPTER_WRITE_PLAYLISTS(),) if playlist_lines else ()),
                words.TOOL_ADAPTER_LOG_ARTIST(),
                *((words.TOOL_ADAPTER_SYNC_ARTIST(),) if synchronized else ()),
            ),
            problems=problems,
            unchanged=(
                words.TOOL_ADAPTER_TITLES(),
                words.TOOL_ADAPTER_ALBUMS(),
                words.TOOL_ADAPTER_OTHER_TAG(),
                words.TOOL_ADAPTER_AUDIO(),
            ),
            confirm_label=title,
            reversibility=irreversible,
            # Joining the parts that Plex just split off an album only puts it back together.
            no_undo=bool(merges),
            can_undo=not merges,
        )

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        context = mapping(preview.context)
        try:
            result = mapping(
                self._as_shown(
                    service.execute_artist_name_unify(
                        confirmation_id=str(context["confirmation_id"]),
                        progress=progress,
                        **dict(mapping(context.get("request"))),
                    )
                )
            )
        finally:
            _drop_kept_model()
        files = int(result.get("file_count") or 0)
        message = [words.ARTIST_NAMES_DONE(n=files)]
        if renames := int(result.get("rename_count") or 0):
            message.append(words.ARTIST_NAMES_DONE_RENAMED(n=renames))
        merges = entries(result.get("plex_artist_merges"))
        merged = len(entries(result.get("plex_rating_key_changes"))) or sum(
            merge.get("outcome") == "verified" for merge in merges
        )
        if context.get("only_plex"):
            message = [words.ARTIST_NAMES_DONE_ONLY_PLEX(n=merged)]
        elif merged:
            message.append(words.ARTIST_NAMES_DONE_PLEX(n=merged))
            if files and result.get("operation_id"):
                self._merged.add(str(result["operation_id"]))
        problems = []
        if doubt := files_in_doubt(result):
            problems.append(words.TOOL_FILES_IN_DOUBT(n=doubt))
        if failed := failed_unchanged(result):
            problems.append(words.ARTIST_NAMES_FAILED(n=failed))
        apart = [merge for merge in merges if unmerged(merge)]
        if any(not merge.get("identity_id") for merge in apart):
            # Not one artist's failure: Plex could not be asked at all.
            problems.append(words.ARTIST_NAMES_PLEX_SILENT())
        else:
            problems += _not_joined([left for merge in apart for left in unmerged(merge)])
        # "attention": the files are written, but something in Plex did not end well.
        if _plex_behind(result) or (result.get("status") == "attention" and not problems):
            problems.append(words.ARTIST_NAMES_PLEX_BEHIND())
        return ApplyOutcome(
            " ".join(message),
            str(result.get("operation_id")) if files else None,
            merged if context.get("only_plex") else files,
            tuple(problems),
            lines=unification_lines(result),
            written=finished_artists(context, result),
            left_out=self._why_left(context, result),
            not_reached=_not_reached(context, result),
        )

    def _why_left(self, context: Mapping[str, Any], result: Mapping[str, Any]) -> dict[str, str]:
        """Why this write did not finish an artist, as far as it said."""

        changed = (
            words.ARTIST_NAMES_ROW_UNREAD if self._plex_silent else words.ARTIST_NAMES_ROW_CHANGED
        )
        reasons = {key: [changed()] for key in context.get("left_out") or ()}
        failed = {str(item.get("path")): item for item in entries(result.get("failed_files"))}
        merges = entries(result.get("plex_artist_merges"))
        silent = any(not merge.get("identity_id") and unmerged(merge) for merge in merges)
        for key, (paths, shown) in mapping(context.get("artists")).items():
            lines = reasons.setdefault(key, [])
            if len(paths) < shown:
                lines.append(words.ARTIST_NAMES_ROW_PART(n=len(paths), total=shown))
            its_own = {"failed_files": [failed[path] for path in paths if path in failed]}
            if doubt := files_in_doubt(its_own):
                lines.append(words.TOOL_FILES_IN_DOUBT(n=doubt))
            if count := failed_unchanged(its_own):
                lines.append(words.ARTIST_NAMES_FAILED(n=count))
            for merge in merges:
                if merge.get("identity_id") == key:
                    lines += _not_joined(unmerged(merge))
            if silent and key in (context.get("merges") or ()):
                lines.append(words.ARTIST_NAMES_PLEX_SILENT())
        return {key: " ".join(lines) for key, lines in reasons.items() if lines}

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        return repair_undo_spec(
            words.TOOL_ADAPTER_UNDO_NOUN_UNIFY(), outcome, words.TOOL_ADAPTER_UNDO_PLEX()
        )

    def undo(self, service: Any, operation_id: str) -> ActionOutcome:
        try:
            result = mapping(service.undo_artist_name_unify(operation_id))
        finally:
            _drop_kept_model()
        restored = int(result.get("restored_count") or 0)
        message = words.ARTIST_NAMES_UNDONE(n=restored)
        left = entries(result.get("files_not_undone"))
        partly = bool(left or result.get("chunks_not_undone"))
        if partly:  # the Undo stopped at a part of the run that it can't put back
            reason = str(result.get("refusal") or "").rstrip(". ")
            why = f"{reason}." if reason else words.TAGS_UNDO_STOPPED()
            if left:
                message += " " + words.TOOL_ADAPTER_UNDO_LEFT(n=len(left), reason=why)
            else:  # an older server names the parts of the run, not their files
                message = words.TAGS_UNDO_PARTLY(n=restored, why=why)
        if operation_id in self._merged:
            plex = words.ARTIST_NAMES_MERGED_STILL()
            if partly:
                message = f"{plex} {message}"
            else:
                message += f" {plex}"
                self._merged.discard(operation_id)
        if playlists := playlists_left_words([result]):
            message += f" {playlists}"
        return ActionOutcome(
            message,
            (
                *(
                    f"  restored: {item.get('from')} → {item.get('to')}"
                    for item in entries(result.get("restored"))
                ),
                *(f"  not restored: {item.get('path')}" for item in left),
            ),
            keep_undo=partly,
        )

    # More --------------------------------------------------------------------------------------

    def run_action(
        self, service: Any, key: str, rows: Sequence[ToolRow], query: Mapping[str, Any]
    ) -> ActionOutcome | PreviewOutcome:
        del query
        if key == "alphabet_lookup":
            return alphabet_lookup_preview(service)
        if key == "remove_choice" and rows:
            from beatneat.ui import messages_tools_tags as captions

            row = rows[0]
            artist = artist_of(row)
            if artist is None or not _has_choice(row):
                return PreviewOutcome(None, 0, captions.SPELLING_STALE())
            identity = self._moved.get(row.key, row.key)
            names = {identity, *artist.item.get("one_artist", ())}
            choices = [
                item
                for item in entries(mapping(service.artist_name_overrides()).get("items"))
                if item.get("identity_id") in names
            ]
            if len(choices) != 1:
                return PreviewOutcome(None, 0, captions.SPELLING_STALE())
            saved = dict(choices[0])
            old = str(saved.get("canonical") or "")
            if not old or old not in {artist.canonical, artist.used, artist.saved.get(row.key)}:
                return PreviewOutcome(None, 0, captions.SPELLING_STALE())
            # Only name a successor we can establish from this identity's reviewed evidence.
            after = artist.preferred or captions.SPELLING_RECHECK()
            if artist.preferred:
                after += " · " + words.ARTIST_NAMES_PREFERRED()
            title = words.ARTIST_NAMES_REMOVE()
            return PreviewOutcome(
                WriteConfirmationSpec(
                    title=title,
                    summary=captions.SPELLING_RETURN(),
                    rows=(ChangeRow(artist.name, words.FIELD_ARTIST(), old, after),),
                    steps=(captions.SPELLING_RETURN(),),
                    confirm_label=title,
                    kind="change",
                    no_undo=True,
                    reversibility=captions.SPELLING_RESTORE(),
                ),
                1,
                captions.SPELLING_RETURN(),
                context=(row.key, saved),
            )
        if key == "choices":
            items = entries(mapping(service.artist_name_overrides()).get("items"))
            return ActionOutcome(
                words.ARTIST_NAMES_CHOICES_DONE(n=len(items)),
                (
                    f"Your spellings ({len(items):,}):",
                    *(
                        f"  {item.get('canonical')!r} ({item.get('identity_id')})"
                        + (f" · {item.get('note')}" if item.get("note") else "")
                        for item in items
                    ),
                ),
            )
        if key == "journal":
            items = entries(mapping(service.artist_name_journal(limit=50)).get("items"))
            return ActionOutcome(
                words.ARTIST_NAMES_JOURNAL_DONE(n=len(items)),
                (
                    f"Artist-name journal ({len(items):,} newest):",
                    *(
                        f"  {item.get('updated_at')} · {item.get('operation_kind')} · "
                        f"{item.get('state')} · {item.get('subject')} · {item.get('message')}"
                        + (" · interrupted" if item.get("interrupted") else "")
                        for item in items
                    ),
                ),
            )
        return ActionOutcome(words.ARTIST_NAMES_NOTHING_TO_DO())

    def apply_action(
        self, service: Any, key: str, preview: PreviewOutcome, progress: Progress
    ) -> ApplyOutcome:
        if key == "remove_choice":
            from beatneat.ui.messages_tools_tags import SPELLING_STALE

            row_key, saved = preview.context
            current = entries(mapping(service.artist_name_overrides()).get("items"))
            if not isinstance(saved, dict) or not saved.get("identity_id") or saved not in current:
                return ApplyOutcome(SPELLING_STALE(), None, reaudit=True)
            service.remove_artist_name_override(saved["identity_id"])
            self._moved.pop(row_key, None)
            _drop_kept_model()
            self.picks.pop(row_key, None)
            self._saved.pop(row_key, None)
            return ApplyOutcome(
                words.ARTIST_NAMES_REMOVED(name=saved["canonical"]), None, count=1, reaudit=True
            )
        if key != "alphabet_lookup" or not isinstance(preview.context, str):
            return ApplyOutcome(words.ARTIST_NAMES_NOTHING_TO_DO(), None)
        result = mapping(
            service.invoke(
                ALPHABET_LOOKUP,
                {"confirmation_id": preview.context},
                controls=PictureControls(progress),
            )
        )
        _drop_kept_model()
        return ApplyOutcome(
            str(result.get("message") or ""),
            None,
            count=int(result.get("looked_up") or 0),
            problems=tuple(alphabet_lines(result)),
            reaudit=bool(result.get("looked_up")),
        )


def _file_counts(files: Sequence[Mapping[str, Any]]) -> Counter[str]:
    """How many of these files change for each artist."""

    return Counter(
        identity
        for item in files
        for identity in {str(change.get("identity_id")) for change in entries(item.get("changes"))}
    )


def _planned_whole(rows: Sequence[ToolRow], preview: Mapping[str, Any]) -> dict[str, int]:
    """The artists whose plan holds every file their row counts, with that number. One write takes
    256 files, and a file that can't be written is left out of it."""

    planned = _file_counts(entries(preview.get("files")))
    return {
        row.key: planned[row.key]
        for row in rows
        if (artist := artist_of(row)) is not None and planned[row.key] == artist.to_change()
    }


def _planned_files(
    rows: Sequence[ToolRow], files: Sequence[Mapping[str, Any]]
) -> dict[str, tuple[frozenset[str], int]]:
    """The files of each planned artist, and how many its row counts."""

    paths: dict[str, set[str]] = {row.key: set() for row in rows}
    for item in files:
        for change in entries(item.get("changes")):
            paths.setdefault(str(change.get("identity_id")), set()).add(str(item.get("path")))
    return {
        row.key: (frozenset(paths[row.key]), artist.to_change())
        for row in rows
        if (artist := artist_of(row)) is not None
    }


def _not_reached(context: Mapping[str, Any], result: Mapping[str, Any]) -> tuple[str, ...]:
    """The artists of a stopped write whose files it never got to."""

    from beatneat.automation.isolated_writes import STOPPED_REASON

    waiting = {
        str(item.get("path"))
        for item in entries(result.get("not_written"))
        if item.get("reason") == STOPPED_REASON
    }
    merged = {str(merge.get("identity_id")) for merge in entries(result.get("plex_artist_merges"))}
    return tuple(
        key
        for key, (paths, _shown) in mapping(context.get("artists")).items()
        if paths and paths <= waiting and key not in merged
    )


def _planned_merges(preview: Mapping[str, Any]) -> frozenset[str]:
    return frozenset(
        str(merge.get("identity_id"))
        for merge in entries(preview.get("plex_artist_merges_planned"))
        if merge.get("duplicate_items")
    )


def _shortfalls(
    rows: Sequence[ToolRow], plans: Mapping[str, Planned], preview: Mapping[str, Any]
) -> list[str]:
    """Where the plan changes fewer files than the rows count. Files that it leaves out, or takes
    next time, have a line of their own."""

    known = [
        (artist.name, plans[row.key])
        for row in rows
        if (artist := artist_of(row)) is not None and row.key in plans
    ]
    notes = []
    if joined := [f"{name} → {plan.joins}" for name, plan in known if plan.joins]:
        notes.append(words.ARTIST_NAMES_JOINS(names=_first(joined)))
    fewer = [(name, plan) for name, plan in known if plan.fewer and not plan.joins]
    explained = len(entries(preview.get("refused"))) + int(preview.get("remaining_files") or 0)
    if sum(plan.fewer for _name, plan in fewer) > explained:
        counts = [
            words.ARTIST_NAMES_FEWER_OF(name=name, n=plan.files, total=plan.shown)
            for name, plan in fewer
        ]
        notes.append(words.ARTIST_NAMES_FEWER(names=_first(counts)))
    return notes


def _first(names: Sequence[str]) -> str:
    """The first names of a list, then how many more there are."""

    shown = list(names[:_NAMED])
    if rest := len(names) - len(shown):
        shown.append(words.ARTIST_NAMES_MORE_CHANGES(n=rest))
    return ", ".join(shown)


def _merge_rows(preview: Mapping[str, Any]) -> tuple[tuple[ChangeRow, ...], int]:
    """The artists that Plex merges into another, each with its songs, and all their songs."""

    rows, songs = [], 0
    for merge in entries(preview.get("plex_artist_merges_planned")):
        for duplicate in entries(merge.get("duplicate_items")):
            title, count = str(duplicate.get("title") or ""), int(duplicate.get("track_count") or 0)
            songs += count
            named = words.ARTIST_NAMES_PLEX_SONGS(
                name=title, songs=words.ARTIST_NAMES_SONGS(n=count)
            )
            rows.append(_plex_row(words.ARTIST_NAMES_FIELD_PLEX(), named, merge.get("canonical")))
    return tuple(rows), songs


def _album_rows(
    preview: Mapping[str, Any], files: Sequence[Mapping[str, Any]]
) -> tuple[ChangeRow, ...]:
    """The albums of these files. While their names change, Plex may put some of an album's songs
    in a second one; the write joins only such new parts again."""

    if mapping(mapping(preview.get("sources")).get("plex")).get("status") != "read":
        return ()
    names = dict.fromkeys(str(item["album"]) for item in files if item.get("album"))
    return tuple(
        _plex_row(
            words.ARTIST_NAMES_FIELD_ALBUM(),
            words.ARTIST_NAMES_ALBUM_SPLIT(name=name),
            words.ARTIST_NAMES_ALBUM_JOINED(),
        )
        for name in names
    )


def _plex_row(what: str, before: str, after: object) -> ChangeRow:
    """A change in Plex. It names no track, so the question doesn't count it as a file."""

    return ChangeRow("", what, before, str(after or ""), kind="other")


def unmerged(merge: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """What one artist's merge left as it is in Plex, each with its name and the reason. Another
    act of the same name is no part of it."""

    name = merge.get("canonical") or str(merge.get("identity_id") or "").removeprefix("k:")
    left: list[Mapping[str, Any]] = [
        {"title": name, **refusal}
        for refusal in entries(merge.get("refused"))
        if refusal.get("reason") != "distinct_agent_match"
    ]
    if left or merge.get("outcome") in {"verified", None}:
        return left
    reason = merge.get("reason") or merge.get("outcome")
    return [{"title": name, "reason": reason, "message": merge.get("message")}]


def _not_joined(left: Sequence[Mapping[str, Any]]) -> list[str]:
    """One line for each artist that Plex does not merge, with the reason; the first ones only."""

    lines = []
    for item in left[:_NAMED]:
        reason = _NOT_JOINED.get(str(item.get("reason")))
        lines.append(
            words.ARTIST_NAMES_NOT_JOINED(
                name=str(item.get("title") or item.get("canonical") or ""),
                reason=reason() if reason else str(item.get("message") or ""),
            ).strip()
        )
    if rest := len(left) - len(lines):
        lines.append(words.ARTIST_NAMES_AND_MORE(n=rest))
    return lines


def _with_identities(value: Any, names: Mapping[str, str]) -> Any:
    if isinstance(value, Mapping):
        return {
            key: names.get(one, one)
            if key == "identity_id" and isinstance(one, str)
            else _with_identities(one, names)
            for key, one in value.items()
        }
    return [_with_identities(one, names) for one in value] if isinstance(value, list) else value


def finished_artists(context: Mapping[str, Any], result: Mapping[str, Any]) -> tuple[str, ...]:
    """The artists this write finished: every file of theirs is written, and Plex merged all of
    their duplicates."""

    written = _file_counts(entries(result.get("files")))
    failed = [
        str(merge.get("identity_id") or "")
        for merge in entries(result.get("plex_artist_merges"))
        if unmerged(merge)
    ]
    # Without an artist's name Plex could not be asked at all: no merge happened.
    open_merges = {*failed, *(context.get("merges") or ())} if "" in failed else set(failed)
    return tuple(
        key
        for key, files in mapping(context.get("whole")).items()
        if written[key] == files and key not in open_merges
    )


def artist_row(artist: Artist) -> ToolRow:
    """The row of one artist: its spelling, the files to change, and who chose it or what it
    waits for."""

    left_out = why = ""
    waits = False
    if not artist.choosable:
        left_out = _LEFT_OUT[artist.group][0]()
    elif not artist.used:
        waits, why = True, _waiting(artist)[0]()
    elif artist.group == ALIAS and not artist.picked:
        waits, why = True, words.ARTIST_NAMES_WAIT_ALIAS()
    label = _SOURCES.get(artist.source)
    chosen_by = [_shown(label[0])] if label is not None else []
    if artist.not_preferred:
        chosen_by = [words.ARTIST_NAMES_WHY_YOU_FIRST(name=artist.preferred)]
    if artist.merges:
        chosen_by.append(words.ARTIST_NAMES_MERGES())
    files = display_number(artist.to_change()) if artist.choosable and artist.used else ""
    return ToolRow(
        key=str(artist.item.get("identity_id")),
        cells=(artist.name, files, " · ".join(chosen_by)),
        why=why,
        needs_choice=waits,
        # What has no Undo is never ticked for the person.
        starts_unchecked=artist.merges or not artist.undo,
        selectable=artist.choosable and bool(artist.used),
        payload=artist,
        left_out=left_out,
        # Not right, and nothing here changes it, such as a name that has to stay. Different
        # artists that are kept apart are right as they are. An alias counts as found, and so does
        # an artist that Plex lists more than once, also while its check box is off.
        unsolved=artist.group == NOTHING,
    )


def _answers(
    service: Any,
    typed: str,
    rows: Sequence[ToolRow],
    is_cancelled: Callable[[], bool],
    *,
    left_out: bool = False,
) -> tuple[ToolRow, ...]:
    """What the check doesn't list of a typed name: the artists that are right, those with other
    differences than the kind looked for, or that no file has the name. With ``left_out`` files,
    one of those can still have it."""

    listed = frozenset(row.key for row in rows)
    found = mapping(
        service._artist_names().looked_up(typed, listed=listed, is_cancelled=is_cancelled)
    )

    def lines(key: str, text: Message, answer: Literal["right", "other"]) -> list[ToolRow]:
        return [
            ToolRow(
                key=str(artist.get("identity_id")),
                cells=(str(artist.get("name")), "", text()),
                why="",
                selectable=False,
                payload={"files": int(artist.get("files") or 0)},
                answer=answer,
            )
            for artist in entries(found.get(key))
        ]

    answers = [
        *lines("other", words.ARTIST_NAMES_OTHER, "other"),
        *lines("right", words.ARTIST_NAMES_ONE_WAY, "right"),
    ]
    if rows or answers:
        return tuple(answers)
    near = [str(name) for name in found.get("near") or ()]
    like = words.ARTIST_NAMES_NEAR(names=", ".join(near)) if near else ""
    absent = words.ARTIST_NAMES_ABSENT_SEEN_SHORT if left_out else words.ARTIST_NAMES_ABSENT_SHORT
    return (
        ToolRow(
            key=f"name:{typed.casefold()}",
            cells=(typed, "", like or absent()),
            why="",
            selectable=False,
            payload={"near": near, "left_out": left_out},
            answer="absent",
        ),
    )


def _absent_text(row: ToolRow) -> str:
    if row.answer == "other":
        said = words.ARTIST_NAMES_OTHER_KIND
    elif mapping(row.payload).get("left_out"):
        said = words.ARTIST_NAMES_ABSENT_SEEN
    else:
        said = words.ARTIST_NAMES_ABSENT
    return said(name=row.cells[0])


def _why_answer(row: ToolRow) -> Why:
    """The detail pane of an artist that is right, or of a typed name that isn't listed."""

    payload, name = mapping(row.payload), row.cells[0]
    if row.answer == "right":
        files = int(payload.get("files") or 0)
        return Why(title=name, text=words.ARTIST_NAMES_ALL_ALIKE(n=files) if files else "")
    if row.answer == "other":
        every = NextStep(
            words.TOOL_ANSWERS_CHECK(name=name), check={"query": name, "artist_class": None}
        )
        return Why(title=name, text=_absent_text(row), steps=(every,))
    near = [str(one) for one in payload.get("near") or ()]
    said = [_absent_text(row)]
    if near:
        said.append(words.ARTIST_NAMES_NEAR(names=", ".join(near)))
    steps = (NextStep(words.TOOL_ANSWERS_CHECK(name=one), check={"query": one}) for one in near)
    return Why(title=name, text="\n\n".join(said), steps=tuple(steps))


def _waiting(artist: Artist) -> tuple[Message, Message]:
    known = (_REASONS.get(str(code)) for code in artist.item.get("reasons") or ())
    return next(
        (reason for reason in known if reason is not None),
        (words.ARTIST_NAMES_WAIT, words.ARTIST_NAMES_WHY_CHOOSE),
    )


def _reason(artist: Artist) -> str:
    """One sentence: who uses the spelling, or why the artist waits or is left out."""

    if artist.held:
        return words.ARTIST_NAMES_WHY_HELD()
    if not artist.choosable:
        return _LEFT_OUT[artist.group][1]()
    if artist.not_preferred:
        return words.ARTIST_NAMES_WHY_YOU_FIRST(name=artist.preferred)
    if artist.picked:
        return words.ARTIST_NAMES_WHY_YOU()
    if artist.group == ONLY_PLEX:
        return words.ARTIST_NAMES_WHY_ONLY_PLEX()
    if not artist.used:
        return _waiting(artist)[1]()
    if artist.group == ALIAS:
        return words.ARTIST_NAMES_WHY_ALIAS()
    source = _SOURCES.get(artist.source)
    return source[1]() if source is not None else ""


def _other_changes(artist: Artist) -> tuple[tuple[tuple[str, Change], ...], tuple[str, ...]]:
    """The featured credits and aliases that change with the artist (now, after), and the credits
    that wait for its spelling."""

    changes: dict[str, tuple[str, Change]] = {}
    waiting: dict[str, None] = {}
    own = {str(entry.get("value")) for entry in entries(artist.item.get("spellings"))}
    for variant in entries(artist.item.get("variants")):
        kind, value = str(variant.get("class")), str(variant.get("value") or "")
        target = str(variant.get("target") or "")
        if kind == "review" and artist.aliases and artist.used and value != artist.used:
            changes.setdefault(
                value, (words.ARTIST_NAMES_ALIAS_CHANGE(), Change(value, artist.used))
            )
        elif kind == "featured" and target:
            # The credit starts with the artist's spelling, then names the guest.
            after = artist.used + target.removeprefix(artist.canonical) if artist.picked else target
            if after != value:
                changes.setdefault(value, (words.ARTIST_NAMES_FEATURED(), Change(value, after)))
        elif kind == "auto" and target and value not in own:
            # 0.9.8: a name from the person's alphabet that goes back to the original.
            changes.setdefault(value, (words.ARTIST_NAMES_ALPHABET(), Change(value, target)))
        elif kind == "needs_decision" and "featured" in (variant.get("kinds") or ()):
            waiting.setdefault(value)
    shown = tuple(changes.values())[:_LISTED_CHANGES]
    rest = tuple(waiting)[: _LISTED_CHANGES - len(shown)]
    if more := len(changes) + len(waiting) - len(shown) - len(rest):
        rest += (words.ARTIST_NAMES_MORE_CHANGES(n=more),)
    return shown, rest


def _in_plex(artist: Artist) -> str:
    """The artists Plex lists for these spellings, and whether they become one."""

    listed = artist.plex_artists
    names = ", ".join(f"“{entry.get('title')}”" for entry in listed)
    if len(listed) < 2 or not (artist.choosable and artist.used):
        return names
    text = words.ARTIST_NAMES_PLEX_MERGE if artist.plex else words.ARTIST_NAMES_PLEX_APART
    return text(names=names)


# The page's record of each step ("Show every step") -----------------------------------------------


def _audit_lines(
    result: Mapping[str, Any], summary: Mapping[str, Any], found: int
) -> tuple[str, ...]:
    """What the check adds up to, by class, with what Plex and MusicBrainz could not say."""

    files = mapping(summary.get("class_file_counts"))
    lines = [
        f"Audit: {plural(found, 'artist')} to look at"
        + "".join(
            f" · {str(name).replace('_', ' ')}: {int(count or 0):,} "
            f"({plural(int(files.get(name) or 0), 'file')})"
            for name, count in mapping(summary.get("class_identity_counts")).items()
        )
    ]
    plex = mapping(mapping(result.get("sources")).get("plex"))
    if plex.get("status") == "error":
        lines.append(f"  Plex could not be read: {plex.get('message')}")
    alphabet = mapping(result.get("alphabet"))
    if alphabet:
        # 0.9.8: artist names in your own alphabet.
        lines.append(
            f"  Your alphabet: {int(alphabet.get('names_in_your_alphabet') or 0):,} names "
            f"from MusicBrainz · {int(alphabet.get('needs_lookup') or 0):,} artists to look "
            f"up (More > Look up names in your alphabet) · "
            f"{int(alphabet.get('artists_without_a_name') or 0):,} without a name in your "
            "languages"
        )
        lines.extend(alphabet_lines(alphabet))
    return tuple(lines)


def _plex_behind(result: Mapping[str, Any]) -> bool:
    """Whether Plex did not take over the files, or albums it split stay in parts."""

    check = mapping(result.get("plex_album_splits"))
    parts = ("failed", "unverified", "own_split_remaining")
    return (
        mapping(result.get("plex_sync")).get("status") not in {None, "accepted"}
        or check.get("status") in _NO_ANSWER
        or any(int(check.get(f"album_consolidation_{name}_count") or 0) for name in parts)
    )


def unification_lines(result: Mapping[str, Any]) -> tuple[str, ...]:
    """What a unification did, file by file (the retired window's results log): failures,
    renamed files, Plex artist merges and the album splits its sync merged or left."""

    merges = entries(result.get("plex_artist_merges"))
    # 0.7.48: a file whose write failed was isolated; the rest were written.
    failed = entries(result.get("failed_files"))
    unwritten = entries(result.get("not_written"))
    count = int(result.get("file_count") or 0)
    lines = [
        f"Unified {plural(count, 'file')}, renamed {int(result.get('rename_count') or 0):,} · "
        "Plex artist merges verified: "
        f"{sum(item.get('outcome') == 'verified' for item in merges):,}"
        f"{status_note(result.get('status'))}"
        + (f" · {len(failed):,} failed" if failed else "")
        + (f" · {len(unwritten):,} not written" if unwritten else "")
    ]
    for item in failed:
        stands = "may have changed" if item.get("recovery_required") else "left unchanged"
        lines.append(f"  failed, {stands}: {item.get('path')} · {item.get('message')}")
    for item in unwritten:
        lines.append(f"  not written: {item.get('path')} · {item.get('reason')}")
    if result.get("recovery_required"):
        lines.append(
            "  Transaction recovery is required: restart BeatNeat and review Activity before "
            "writing again."
        )
    for rename in entries(result.get("renamed_paths")):
        lines.append(f"  renamed: {rename.get('from')} → {rename.get('to')}")
    for change in entries(result.get("plex_rating_key_changes")):
        lines.append(
            f"  Plex artist {change.get('from')} merged into {change.get('to')} "
            f"({change.get('identity_id')})"
        )
    for merge in merges:
        if merge.get("outcome") not in {"verified", None}:
            lines.append(
                f"  Plex merge {merge.get('identity_id')}: {merge.get('outcome')} · "
                f"{merge.get('message') or merge.get('reason')}"
            )
        for refusal in entries(merge.get("refused")):
            lines.append(f"    not merged: {refusal.get('rating_key')} · {refusal.get('message')}")
        for gone in entries(merge.get("already_gone")):
            lines.append(f"  Plex no longer lists {gone.get('title')}: nothing was left to merge")
    sync, check = mapping(result.get("plex_sync")), mapping(result.get("plex_album_splits"))
    for step, answer, good in (
        ("Plex sync", sync, sync.get("status") in {None, "accepted"}),
        ("Plex album check", check, check.get("status") not in _NO_ANSWER),
    ):
        if not good:
            why = answer.get("message") or answer.get("reason") or "no reason was given"
            lines.append(f"  {step}: {answer.get('status')} · {why}")
    lines.extend(album_split_lines(result))
    remaining = int(result.get("remaining_files") or 0)
    if remaining:
        lines.append(f"  {plural(remaining, 'more file')}: preview again to continue.")
    return tuple(lines)


def album_split_lines(result: Mapping[str, Any]) -> list[str]:
    """0.7.49: album containers the sync or the unification merged, and splits left."""

    lines: list[str] = []
    check = result.get("plex_album_splits")
    for source in (result.get("plex_sync"), check):
        for item in entries(mapping(source).get("album_consolidation_items")):
            lines.append(
                f"  Plex album {item.get('artist')} - {item.get('title')}: "
                f"{plural(len(item.get('duplicate_rating_keys') or []), 'split container')} "
                f"merged into {item.get('primary_rating_key')} ({item.get('outcome')})"
            )
    if not isinstance(check, Mapping):
        return lines
    for item in entries(check.get("album_consolidation_remaining")):
        if item.get("folder"):
            lines.append(
                f"  album still split in Plex: {item.get('artist')} - {item.get('title')} in "
                f"{item.get('folder')} · {item.get('message')}"
            )
    for item in entries(check.get("album_consolidation_cross_artist")):
        lines.append(
            f"  album under several Plex artists: {item.get('title')} in {item.get('folder')} · "
            f"{item.get('message')}"
        )
    return lines


def alphabet_lines(result: Mapping[str, Any]) -> list[str]:
    """0.9.8: the artists MusicBrainz names in none of your languages, each with its page."""

    return [
        f"  no name in your languages: {item.get('name') or item.get('artist_id')} · "
        f"{item.get('musicbrainz_url')}"
        for item in entries(result.get("without_name"))
    ]


def alphabet_lookup_preview(service: Any) -> PreviewOutcome:
    """0.9.8: count the artists to look up; the confirmation sends one request per artist."""

    result = mapping(service.invoke(ALPHABET_LOOKUP, {}))
    confirmation = result.get("confirmation_id")
    missing = int(result.get("missing") or 0)
    lines = tuple(alphabet_lines(result))
    if not isinstance(confirmation, str) or not missing:
        return PreviewOutcome(None, 0, str(result.get("message") or ""), lines=lines)
    spec = WriteConfirmationSpec(
        title=f"Look up {plural(missing, 'artist')}",
        summary=str(result.get("message") or ""),
        rows=(),
        steps=(
            "BeatNeat asks MusicBrainz for each artist's names, one request per artist.",
            words.ARTIST_NAMES_LOOKUP_NOTE(),
        ),
        kind="change",
        eyebrow=words.TOOL_PAGE_READS(),
        reversibility="Nothing in your files or in Plex changes.",
    )
    return PreviewOutcome(spec, missing, str(result.get("message") or ""), confirmation, lines)


__all__ = [
    "ALPHABET_LOOKUP",
    "Artist",
    "ArtistNamesTool",
    "Spelling",
    "alphabet_lines",
    "alphabet_lookup_preview",
    "artist_of",
    "unification_lines",
]
