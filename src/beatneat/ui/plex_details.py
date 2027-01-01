"""The words of the Plex tools on the five-step page (0.8.37, part RD2: 6A stage 2).

The labels and the readable accounts of an artist item and of an album group. The pages of Plex
artist items (``ui/plex_artists_tool.py``) and Duplicate albums (``ui/album_duplicates_tool.py``)
say in plain words what is wrong; these accounts, with every ID, stay folded in the detail pane.
What the two pages' confirmations share is here too.

An artist item disagrees with its tracks' tags when its title is another spelling of its artist
(the online agent's styling, Plex's ASCII punctuation), it holds another act's tracks, it holds
several acts, or two items stand for one artist. A repair sets the artist-name authority's
spelling as the title and locks it, removes an agent match that names another act and re-files
other acts' tracks by their tags; a merge folds an artist's duplicate items into its primary.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any, Final

from PySide6.QtWidgets import QLineEdit

from beatneat.domain.plex_artist_repair import BLOCKER_MESSAGES, CLASS_MESSAGES
from beatneat.messages import Message
from beatneat.ui import review_messages as msg
from beatneat.ui.credit_details import code_text
from beatneat.ui.local_choices import part_at_cursor, units
from beatneat.ui.tool_common import entries as _entries
from beatneat.ui.tool_common import mapping as _mapping
from beatneat.ui.tool_model import ToolRow
from beatneat.ui.tool_suggestions import Suggestion, Suggestions, folded

# A confirmation lists at most this many items.
CONFIRMATION_ROWS: Final = 200


def artist_names(text: object) -> list[str] | None:
    """The typed names. Semicolons part them: a name can hold a comma ("Beatles, The")."""

    names = [name.strip() for name in str(text or "").split(";") if name.strip()]
    return list(dict.fromkeys(names)) or None


@dataclass(frozen=True, slots=True)
class ChosenArtist:
    position: int
    name: str
    key: str
    library: tuple[str, str]


def artist_library(settings: Any) -> tuple[str, str]:
    if not settings.plex_enabled:
        return ("", "")
    return str(settings.plex_server_url or ""), str(settings.plex_library_key or "")


def cached_artists(service: Any) -> tuple[tuple[str, str], tuple[Suggestion, ...]]:
    """Read only existing Plex models. A requested check refreshes the underlying cache."""
    from time import monotonic

    from beatneat.automation import plex_artist_repair_operations as repair

    if not hasattr(service, "_settings") or not hasattr(service, "_artist_names"):
        return ("", ""), ()
    settings = service._settings()
    library = artist_library(settings)
    if not all(library):
        return library, ()
    saved = service._artist_names().cached_model()
    artists = saved[0].plex_items if saved else ()
    operations = service._plex_artists() if hasattr(service, "_plex_artists") else None
    if isinstance(operations, repair.PlexArtistRepairOperations):
        key = operations._snapshot_key(settings)
        with repair._CACHE_LOCK:
            few = repair._FEW_CACHE.get(key)
            if (
                few
                and few[0] > monotonic()
                and (not saved or few[1].check.names.built_at > saved[0].built_at)
            ):
                artists = few[1].check.names.plex_items
    return library, tuple(
        Suggestion(
            item.rating_key,
            item.title,
            f"{item.title} · Plex {item.rating_key}",
            folded(item.title),
        )
        for item in sorted(
            artists, key=lambda item: (folded(item.title), item.title, item.rating_key)
        )
        if item.title.strip() and ";" not in item.title and item.rating_key
    )


class ArtistChoice(Suggestions):
    def __init__(self, edit: QLineEdit) -> None:
        super().__init__(edit)
        self.library = ("", "")
        self.chosen: dict[int, ChosenArtist] = {}
        self.part = (0, 0)
        edit.textChanged.connect(self._keep)

    def _keep(self, text: str) -> None:
        tokens = text.split(";")
        self.chosen = {
            i: choice
            for i, choice in self.chosen.items()
            if i < len(tokens) and tokens[i].strip() == choice.name
        }

    def term(self) -> str:
        start, end = self.part = part_at_cursor(self.edit)
        return self.edit.text()[start:end]

    def _current(self) -> bool:
        settings = getattr(self.edit.window(), "_user_settings", None)
        if settings is None or artist_library(settings) == self.library:
            return True
        self.items = ()
        self.matches.clear()
        self.popup.hide()
        return False

    def suggest(self) -> None:
        if self._current():
            super().suggest()

    def accept(self, item: Suggestion) -> None:
        if not self._current():
            return
        text = self.edit.text()
        head, tail = text[: self.part[0]], text[self.part[1] :]
        position = head.count(";")
        head += " " if head.endswith(";") else ""
        self.chosen[position] = ChosenArtist(position, item.value, item.key, self.library)
        self.popup.hide()
        self.edit.setText(head + item.value + tail)
        self.edit.setCursorPosition(units(head + item.value))


def artist_scope(service: Any, query: Mapping[str, Any]) -> tuple[ChosenArtist, ...]:
    text = str(query.get("artists") or "")
    if text.strip() and not artist_names(text):
        raise ValueError(msg.PICK_EMPTY())
    chosen = tuple(query.get("artist_choices") or ())
    if chosen:
        library = artist_library(service._settings())
        tokens = text.split(";")
        for item in chosen:
            if (
                not all(library)
                or item.library != library
                or not item.key
                or not 0 <= item.position < len(tokens)
                or tokens[item.position].strip() != item.name
            ):
                raise ValueError(msg.PICK_AGAIN())
    return chosen


def forget_plex_lists(*, names: bool = False) -> None:
    """Drop the album and artist lists this window keeps (for ten minutes). A change that a
    server wrote drops only the server's own, and one tool's change shows in the other's list.
    ``names``: artist items are gone, so the artist-name model that lists them is dropped too.
    The list of split compilations needs none of it: a check always reads that one again."""

    from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache
    from beatneat.automation.plex_album_duplicate_operations import invalidate_album_catalog_cache
    from beatneat.automation.plex_artist_repair_operations import invalidate_plex_artist_cache

    invalidate_album_catalog_cache()
    invalidate_plex_artist_cache()
    if names:
        invalidate_artist_name_model_cache()


def plan_as_shown[Shown](
    seen: Mapping[str, Shown],
    plan: Callable[[Mapping[str, Shown]], Mapping[str, Any]],
    planned: Callable[[Mapping[str, Any]], Mapping[str, Shown]],
    is_cancelled: Callable[[], bool],
) -> tuple[Mapping[str, Any] | None, tuple[str, ...]]:
    """A plan of merges that are exactly what the rows showed, and the rows it leaves out.

    Plex is read again for a plan, and a merge has no Undo. So each row (``seen``, by its key) is
    compared with what the plan holds for it (``planned``); the rows that differ are left out and
    the others are planned again, until all are as shown. A row the plan itself refuses stays:
    the plan says why. None: nothing is left to merge, or the person gave the plan up."""

    left = dict(seen)
    while left and not is_cancelled():
        found = plan(left)
        now = planned(found)
        same = {key: shown for key, shown in left.items() if now.get(key, shown) == shown}
        if len(same) == len(left) and now.keys() <= left.keys():
            return found, tuple(key for key in seen if key not in left)
        # A plan for something nobody ticked is never confirmed.
        left = same if len(same) < len(left) else {}
    return None, () if left else tuple(seen)


class LookAgain:
    """What a row says when it comes back after an Apply (0.9.9).

    A merge has no Undo, so a tick must never pass to something the person did not look at. The
    page takes the tick from every row that comes back; here each one says why in the list, each
    time in other words, and only a person ticks it again."""

    def __init__(self) -> None:
        self._why: dict[str, Message] = {}
        self._attempts: Counter[str] = Counter()

    def new_check(self) -> None:
        self._why = {}
        self._attempts.clear()

    def expect(self, keys: Iterable[str]) -> None:
        """A change of these rows starts. What comes back was refused, failed or is not
        confirmed, unless ``changed`` or ``forget`` says otherwise."""

        self._why = dict.fromkeys(keys, msg.PLEX_TOOLS_AGAIN_UNFINISHED)

    def changed(self, keys: Iterable[str]) -> None:
        self._why |= dict.fromkeys(keys, msg.PLEX_TOOLS_AGAIN_CHANGED)

    def forget(self, keys: Iterable[str]) -> None:
        for key in keys:
            self._why.pop(key, None)

    def reasons(self) -> dict[str, str]:
        """Why each row would come back, for ``ApplyOutcome.left_out``: at its tick and in the
        pane it says the same as in the list."""

        return {key: why() for key, why in self._why.items()}

    def marked(self, row: ToolRow, column: int) -> ToolRow:
        """``row`` with the reason in its cell ``column``, when it could be ticked."""

        why = self._why.pop(row.key, None)
        if why is None or not row.selectable:
            return row
        self._attempts[row.key] += 1
        text = why()
        if (attempt := self._attempts[row.key]) > 1:
            text = msg.PLEX_TOOLS_AGAIN_ATTEMPT(why=text, n=attempt)
        cells = list(row.cells)
        cells[column] = text
        return replace(row, cells=tuple(cells))


def unchanged() -> tuple[str, ...]:
    return (msg.TOOL_PLEXPLAN_MEDIA(), msg.TOOL_PLEXPLAN_TAGS(), msg.TOOL_PLEXPLAN_OTHER())


def undo_note(preview: Mapping[str, Any], fallback: str = "") -> str:
    """Translate only built-in notices. Leave custom server guidance verbatim."""

    note = str(_mapping(preview.get("undo")).get("note") or fallback)
    if note == msg.TOOL_PLEXPLAN_REPAIR_REVERSIBLE.text:
        return msg.TOOL_PLEXPLAN_REPAIR_REVERSIBLE()
    if note == msg.TOOL_PLEXPLAN_MERGE_SEPARATE.text:
        return msg.TOOL_PLEXPLAN_MERGE_SEPARATE()
    if note == msg.ALBUM_DUPLICATES_NO_UNDO.text:
        return msg.ALBUM_DUPLICATES_NO_UNDO()
    return note


_CLASS_WORDS: Final[Mapping[str, Message]] = {
    "ok": msg.TOOL_PLEXDETAIL_CODE_OK,
    "title_differs": msg.TOOL_PLEXDETAIL_CODE_TITLE_DIFFERS,
    "unrelated": msg.TOOL_PLEXDETAIL_CODE_UNRELATED,
    "mixed": msg.TOOL_PLEXDETAIL_CODE_MIXED,
    "duplicate_items": msg.TOOL_PLEXDETAIL_CODE_DUPLICATE_ITEMS,
    "unknown_tracks": msg.TOOL_PLEXDETAIL_CODE_UNKNOWN_TRACKS,
    "empty": msg.TOOL_PLEXDETAIL_CODE_EMPTY,
    "repaired": msg.TOOL_PLEXDETAIL_CODE_REPAIRED,
    "merged": msg.TOOL_PLEXDETAIL_CODE_MERGED,
}
CLASS_LABELS: Final[Mapping[str, str]] = {code: word.text for code, word in _CLASS_WORDS.items()}


def class_text(code: str) -> str:
    word = _CLASS_WORDS.get(code)
    return word() if word is not None else code


_RELATION_WORDS: Final[Mapping[str, Message]] = {
    "exact": msg.TOOL_PLEXDETAIL_CODE_EXACT,
    "spelling": msg.TOOL_PLEXDETAIL_CODE_SPELLING,
    "inverted": msg.TOOL_PLEXDETAIL_CODE_INVERTED,
    "diacritics": msg.TOOL_PLEXDETAIL_CODE_DIACRITICS,
    "tag_spelling": msg.TOOL_PLEXDETAIL_CODE_TAG_SPELLING,
    "featured": msg.TOOL_PLEXDETAIL_CODE_FEATURED,
    "alias": msg.TOOL_PLEXDETAIL_CODE_ALIAS,
    "joint": msg.TOOL_PLEXDETAIL_CODE_JOINT,
    "partial": msg.TOOL_PLEXDETAIL_CODE_PARTIAL,
    "tags_inverted": msg.TOOL_PLEXDETAIL_CODE_TAGS_INVERTED,
    "none": msg.TOOL_PLEXDETAIL_CODE_NONE,
}
RELATION_LABELS: Final[Mapping[str, str]] = {
    code: word.text for code, word in _RELATION_WORDS.items()
}


def relation_text(code: str) -> str:
    word = _RELATION_WORDS.get(code)
    return word() if word is not None else code


def _tracks(count: object) -> str:
    number = int(count) if isinstance(count, int | float) and not isinstance(count, bool) else 0
    return msg.TOOL_PLEXPLAN_TRACKS(n=number)


def merge_text(item: Mapping[str, Any]) -> str | None:
    """The planned merge of a duplicate item in a few words (``None``: not part of one)."""

    merge = _mapping(item.get("merge"))
    if not merge:
        return None
    key = str(item.get("rating_key"))
    primary = str(merge.get("primary_rating_key") or "")
    if merge.get("mergeable"):
        if key == primary:
            count = len(merge.get("duplicate_rating_keys") or [])
            retitle = _mapping(merge.get("retitle"))
            keep = msg.TOOL_PLEXDETAIL_KEEP(n=count)
            return keep + (
                ", " + msg.TOOL_PLEXDETAIL_NEW_TITLE(title=str(retitle.get("title")))
                if retitle
                else ""
            )
        if key in [str(value) for value in merge.get("duplicate_rating_keys") or []]:
            return msg.TOOL_PLEXDETAIL_INTO(key=primary)
    refused = next(
        (entry for entry in _entries(merge.get("refused")) if str(entry.get("rating_key")) == key),
        None,
    )
    if refused is not None:
        return msg.TOOL_PLEXDETAIL_NOT_MERGED(why=code_text(refused.get("code")))
    codes = [str(entry.get("code")) for entry in _entries(merge.get("blockers"))]
    return (
        msg.TOOL_PLEXDETAIL_NOT_MERGED(why=", ".join(code_text(code) for code in codes))
        if codes
        else None
    )


def plan_text(item: Mapping[str, Any]) -> str:
    """The planned repair (or merge), or why the item is not repaired, in a few words."""

    merged = merge_text(item) if item.get("class") == "duplicate_items" else None
    if merged is not None:
        return merged
    plan = _mapping(item.get("plan"))
    steps = _entries(plan.get("steps"))
    if plan.get("repairable"):
        words: list[str] = []
        for step in steps:
            if step.get("kind") == "unmatch":
                words.append(msg.TOOL_PLEXDETAIL_REMOVE())
            elif step.get("kind") == "retitle":
                title = msg.TOOL_PLEXDETAIL_NEW_TITLE(title=str(step.get("title")))
                words.append(msg.TOOL_PLEXDETAIL_LOCKED(value=title) if step.get("lock") else title)
            elif step.get("kind") == "refile":
                words.append(msg.TOOL_PLEXDETAIL_REFILE(tracks=_tracks(step.get("track_count"))))
        return "; ".join(words)
    codes = [str(entry.get("code")) for entry in _entries(plan.get("blockers"))]
    return (
        msg.TOOL_PLEXDETAIL_NOT_REPAIRED(why=", ".join(code_text(code) for code in codes))
        if codes
        else "-"
    )


def item_details_text(item: Mapping[str, Any]) -> str:
    """A readable account of one artist item: its identities, the plan and the reasons."""

    item_class = str(item.get("class"))
    match = (
        msg.TOOL_PLEXDETAIL_MATCH if item.get("agent_matched") else msg.TOOL_PLEXDETAIL_MATCH_LOCAL
    )
    key = msg.TOOL_PLEXPLAN_TOOLTIP(title=str(item.get("title")), key=str(item.get("rating_key")))
    lines = [
        f"{key} · {class_text(item_class)}",
        str(item.get("class_message") or CLASS_MESSAGES.get(item_class, "")),
        match(guid=str(item.get("guid") or msg.TOOL_PLEXDETAIL_NONE())),
        msg.TOOL_PLEXDETAIL_TRACKS(
            value=str(item.get("track_count", 0)), missing=str(item.get("unknown_track_count", 0))
        ),
        "",
        msg.TOOL_PLEXDETAIL_IDENTITY(),
    ]
    for group in _entries(item.get("identities")):
        relation = str(group.get("relation"))
        spellings = ", ".join(
            f"{entry.get('value')} ({entry.get('tracks')})"
            for entry in _entries(group.get("tag_spellings"))[:4]
        )
        lines.append(
            f"  {group.get('canonical') or group.get('key')} · {_tracks(group.get('track_count'))}"
            f" · {msg.TOOL_PLEXDETAIL_RELATION(value=relation_text(relation))}"
            + (" · " + msg.TOOL_PLEXDETAIL_SPELLINGS(values=spellings) if spellings else "")
        )
    others = _entries(item.get("other_items"))
    if others:
        lines.append(
            msg.TOOL_PLEXDETAIL_OTHERS(
                values=", ".join(
                    f"{other.get('title')} ({other.get('rating_key')})" for other in others
                )
            )
        )
    plan = _mapping(item.get("plan"))
    lines.append("")
    if plan.get("repairable"):
        lines.append(msg.TOOL_PLEXDETAIL_REPAIR())
        for step in _entries(plan.get("steps")):
            kind = step.get("kind")
            if kind == "unmatch":
                lines.append("  " + msg.TOOL_PLEXDETAIL_UNMATCH())
            elif kind == "retitle":
                title = msg.TOOL_PLEXDETAIL_SET(title=repr(step.get("title")))
                if step.get("title_sort"):
                    title += ", " + msg.TOOL_PLEXDETAIL_SORT(title=repr(step.get("title_sort")))
                lock = (
                    msg.TOOL_PLEXDETAIL_LOCK() if step.get("lock") else msg.TOOL_PLEXDETAIL_UNLOCK()
                )
                lines.append(f"  {title}, {lock}")
            elif kind == "refile":
                lines.append(
                    "  " + msg.TOOL_PLEXDETAIL_REFILE(tracks=_tracks(step.get("track_count"))) + ":"
                )
                for track in _entries(step.get("tracks"))[:20]:
                    lines.append(
                        f"    {track.get('path')} -> {track.get('album_artist')} / "
                        f"{track.get('album')}"
                    )
    for entry in _entries(plan.get("blockers")):
        code = str(entry.get("code"))
        lines.append(
            msg.TOOL_PLEXDETAIL_REPAIR_BLOCKED(
                code=code_text(code), detail=BLOCKER_MESSAGES.get(code, "")
            )
        )
    for note in plan.get("notes") or []:
        lines.append(msg.TOOL_PLEXDETAIL_NOTE(note=str(note)))
    for entry in _entries(plan.get("skipped_tracks")):
        lines.append(
            msg.TOOL_PLEXDETAIL_SKIPPED(
                path=str(entry.get("path")), reason=code_text(entry.get("reason"))
            )
        )
    lines.extend(_merge_lines(item))
    if item.get("next_action") and not plan.get("repairable"):
        lines.append(msg.TOOL_PLEXDETAIL_NEXT(action=str(item.get("next_action"))))
    return "\n".join(lines)


def _merge_lines(item: Mapping[str, Any]) -> list[str]:
    merge = _mapping(item.get("merge"))
    if not merge:
        return []
    lines = [
        "",
        msg.TOOL_PLEXDETAIL_MERGE(artist=str(merge.get("canonical") or merge.get("identity_id"))),
    ]
    source = merge.get("canonical_source")
    if source == "agent_matched_item":
        # 0.7.65: no artist-name decision; the only agent-matched item's title is the spelling.
        lines.append("  " + msg.TOOL_PLEXDETAIL_AGENT_SPELLING())
    elif source == "musicbrainz_name":
        # 0.7.68: two or more agent matches; the title that is the artist's MusicBrainz name.
        lines.append("  " + msg.TOOL_PLEXDETAIL_BRAINZ_SPELLING())
    elif source == "most_tracks":
        lines.append("  " + msg.TOOL_PLEXDETAIL_TRACKS_SPELLING())
    review = _mapping(merge.get("spelling_review"))
    if review:
        lines.append(
            "  "
            + msg.TOOL_PLEXDETAIL_REVIEW(
                code=code_text(review.get("code")), detail=str(review.get("message"))
            )
        )
    if merge.get("mergeable"):
        lines.append(
            "  "
            + msg.TOOL_PLEXDETAIL_PRIMARY(
                key=str(merge.get("primary_rating_key")),
                reason=str(merge.get("primary_reason_text")),
                values=", ".join(str(key) for key in merge.get("duplicate_rating_keys") or []),
            )
        )
        retitle = _mapping(merge.get("retitle"))
        if retitle:
            lines.append(
                "  "
                + msg.TOOL_PLEXDETAIL_RETITLE(title=repr(retitle.get("title")))
                + (", " + msg.TOOL_PLEXDETAIL_LOCK() if retitle.get("lock") else "")
            )
    for entry in _entries(merge.get("blockers")):
        lines.append(
            "  "
            + msg.TOOL_PLEXDETAIL_MERGE_BLOCKED(
                code=code_text(entry.get("code")), detail=str(entry.get("message"))
            )
        )
    for entry in _entries(merge.get("refused")):
        lines.append(
            "  "
            + msg.TOOL_PLEXDETAIL_STAYS(
                title=str(entry.get("title")),
                key=str(entry.get("rating_key")),
                code=code_text(entry.get("code")),
            )
        )
    for note in merge.get("notes") or []:
        lines.append("  " + msg.TOOL_PLEXDETAIL_NOTE(note=str(note)))
    return lines


# -- Duplicate albums (0.7.44; 0.8.37: on the five-step page) ----------------------------------

_ALBUM_CAUSE_WORDS: Final[Mapping[str, Message]] = {
    "album_artist_tag_differs": msg.TOOL_PLEXDETAIL_CODE_ALBUM_ARTIST_TAG_DIFFERS,
    "title_spelling_differs": msg.TOOL_PLEXDETAIL_CODE_TITLE_SPELLING_DIFFERS,
    "disc_suffix_differs": msg.TOOL_PLEXDETAIL_CODE_DISC_SUFFIX_DIFFERS,
    "edition_differs": msg.TOOL_PLEXDETAIL_CODE_EDITION_DIFFERS,
    "year_differs": msg.TOOL_PLEXDETAIL_CODE_YEAR_DIFFERS,
    "year_missing": msg.TOOL_PLEXDETAIL_CODE_YEAR_MISSING,
    "same_agent_match_folders_only": msg.TOOL_PLEXDETAIL_CODE_SAME_AGENT_MATCH_FOLDERS_ONLY,
    "folders_only_no_agent_match": msg.TOOL_PLEXDETAIL_CODE_FOLDERS_ONLY_NO_AGENT_MATCH,
    "no_visible_difference": msg.TOOL_PLEXDETAIL_CODE_NO_VISIBLE_DIFFERENCE,
}
ALBUM_CAUSE_LABELS: Final[Mapping[str, str]] = {
    code: word.text for code, word in _ALBUM_CAUSE_WORDS.items()
}


def album_cause_text(code: str) -> str:
    word = _ALBUM_CAUSE_WORDS.get(code)
    return word() if word is not None else code


_ALBUM_REASON_WORDS: Final[Mapping[str, Message]] = {
    "placeholder_title": msg.TOOL_PLEXDETAIL_CODE_PLACEHOLDER_TITLE,
    "different_agent_releases": msg.TOOL_PLEXDETAIL_CODE_DIFFERENT_AGENT_RELEASES,
    "album_artist_conflict": msg.TOOL_PLEXDETAIL_CODE_ALBUM_ARTIST_CONFLICT,
    "edition_conflict": msg.TOOL_PLEXDETAIL_CODE_EDITION_CONFLICT,
    "release_group_conflict": msg.TOOL_PLEXDETAIL_CODE_RELEASE_GROUP_CONFLICT,
    "year_conflict_unproven": msg.TOOL_PLEXDETAIL_CODE_YEAR_CONFLICT_UNPROVEN,
    "various_artists_unproven": msg.TOOL_PLEXDETAIL_CODE_VARIOUS_ARTISTS_UNPROVEN,
    "too_many_containers": msg.TOOL_PLEXDETAIL_CODE_TOO_MANY_CONTAINERS,
    "container_unreadable": msg.TOOL_PLEXDETAIL_CODE_CONTAINER_UNREADABLE,
}
ALBUM_REASON_LABELS: Final[Mapping[str, str]] = {
    code: word.text for code, word in _ALBUM_REASON_WORDS.items()
}


def _album_reason_text(code: str) -> str:
    word = _ALBUM_REASON_WORDS.get(code)
    return word() if word is not None else code


ALBUM_OUTCOME_LABELS: Final[Mapping[str, str]] = {
    "verified": "merged and verified",
    "unverified": "merged, not verified (see the journal)",
    "failed": "Plex refused the merge",
    "changed": "left out, because Plex changed since the confirmation",
}


def _tracks_or_unknown(count: object) -> str:
    return msg.TOOL_PLEXDETAIL_UNKNOWN_TRACKS() if count is None or count == "" else _tracks(count)


def _files(count: object) -> str:
    number = int(count) if isinstance(count, int | float) and not isinstance(count, bool) else 0
    return msg.TOOL_PLEXDETAIL_FILES(n=number)


def proposal_text(item: Mapping[str, Any]) -> str:
    """ "Merge into 36895" or "Keep separate: different Plex releases"."""

    if item.get("status") == "merged":
        return msg.TOOL_PLEXDETAIL_MERGED(key=str(item.get("primary_rating_key")))
    if item.get("status") == "consolidate":
        duplicates = item.get("duplicate_rating_keys") or []
        return msg.TOOL_PLEXDETAIL_CONSOLIDATE(
            quantity=str(len(duplicates)), key=str(item.get("primary_rating_key"))
        )
    reasons = [_album_reason_text(str(code)) for code in item.get("keep_separate_reasons") or []]
    return msg.TOOL_PLEXDETAIL_SEPARATE(reasons=", ".join(reasons) or msg.TOOL_PLEXDETAIL_UNKNOWN())


def album_group_details_text(item: Mapping[str, Any]) -> str:
    """A readable account of one group: containers, folders, reasons and tag disagreements."""

    artist = item.get("artist") if isinstance(item.get("artist"), Mapping) else {}
    lines = [
        f"{artist.get('title') if isinstance(artist, Mapping) else '?'} — {item.get('title')}",
        msg.TOOL_PLEXDETAIL_GROUP(
            key=str(item.get("group_id")),
            causes=", ".join(album_cause_text(str(cause)) for cause in item.get("causes", [])),
            match=str(item.get("agent_identity", "")).replace("_", " "),
        ),
        proposal_text(item),
    ]
    for message in item.get("keep_separate_messages") or []:
        if isinstance(message, Mapping):
            lines.append(f"  • {message.get('message')}")
    lines.append("")
    for container in item.get("containers") or []:
        if not isinstance(container, Mapping):
            continue
        role = container.get("role")
        marker = (
            f" ({msg.TOOL_PLEXDETAIL_PRIMARY_LABEL()})"
            if role == "primary"
            else f" ({msg.TOOL_PLEXDETAIL_DUPLICATE()})"
            if role
            else ""
        )
        formats = container.get("formats")
        format_text = (
            ", ".join(f"{count} {name}" for name, count in formats.items())
            if isinstance(formats, Mapping)
            else ""
        )
        lines.append(
            msg.TOOL_PLEXDETAIL_CONTAINER(
                key=str(container.get("rating_key")),
                marker=marker,
                title=repr(container.get("title")),
                year=str(container.get("year") or "—"),
                tracks=_tracks_or_unknown(container.get("track_count")),
            )
            + (f" · {format_text}" if format_text else "")
            + f" · {container.get('guid') or msg.TOOL_PLEXDETAIL_MISSING_GUID()}"
        )
        for folder in container.get("folders") or []:
            lines.append(f"    {folder}")
        if container.get("error"):
            lines.append("    " + msg.TOOL_PLEXDETAIL_ERROR(detail=str(container.get("error"))))
    disagreements = item.get("tag_disagreements")
    if isinstance(disagreements, Mapping):
        fields = disagreements.get("fields")
        if isinstance(fields, Mapping) and fields:
            lines.append("")
            lines.append(msg.TOOL_PLEXDETAIL_DIFFERENT())
            for name, field in fields.items():
                if not isinstance(field, Mapping):
                    continue
                values = ", ".join(
                    f"{value.get('value')!r} ({value.get('count')})"
                    for value in field.get("values", [])[:6]
                    if isinstance(value, Mapping)
                )
                lines.append(
                    f"  {name}: {values}"
                    + (
                        ", " + msg.TOOL_PLEXDETAIL_MISSING(quantity=str(field.get("missing")))
                        if field.get("missing")
                        else ""
                    )
                    + " → "
                    + msg.TOOL_PLEXDETAIL_TARGET(
                        value=repr(field.get("target")), files=_files(field.get("files_to_change"))
                    )
                )
    return "\n".join(lines)


__all__ = [
    "ALBUM_CAUSE_LABELS",
    "ALBUM_OUTCOME_LABELS",
    "ALBUM_REASON_LABELS",
    "CLASS_LABELS",
    "CONFIRMATION_ROWS",
    "RELATION_LABELS",
    "album_cause_text",
    "album_group_details_text",
    "artist_names",
    "class_text",
    "forget_plex_lists",
    "item_details_text",
    "merge_text",
    "plan_as_shown",
    "plan_text",
    "proposal_text",
    "relation_text",
    "unchanged",
    "undo_note",
]
