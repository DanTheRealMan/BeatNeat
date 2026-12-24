"""The Plex tools on the five-step page (0.8.37, part RD2).

**Plex artist items** (``plex.artists``) opened a window of its own until 0.8.37
(``ui/plex_artists_dialog.py``, 0.7.62; the merge of duplicate items 0.7.63). Every function of it
is here, on the five-step page (``ui/tool_run.py``), and the window retired:

* **Audit** (read-only, a page of artist items at a time, Load more for the next): each Plex
  artist item compared with its tracks' tags (``plex.artists.audit``); the class filter as the
  window had it ("Repairable items" asks for the repairable ones); the title filter narrows the
  listed items at once; Pause, Continue and Cancel (a paused page is read again);
* **Selected row**: the item in full (the artists of its tracks, the planned repair or merge, why
  it is not repaired);
* **Preview / Apply…**: the repair of the checked repairable items (``plex.artists.repair.*``),
  each verified by reading Plex again; **Undo…** puts back the titles, locks and matches;
* **More > Merge duplicate items…** (a write action): the checked duplicate items folded into their
  artist's primary item (``plex.artists.merge.*``), verified, with no automatic Undo.

**Duplicate albums** (``plex.album_duplicates``; until 0.8.37 its own window,
``ui/plex_album_duplicates_dialog.py``, 0.7.44): Plex keeps one album per folder, so the same
album in several folders (or with tags that disagree) shows several times under one artist.

* **Audit** (read-only, a page of 100 groups, Load more): the artists to audit (``;`` between
  names; Library's selection fills it) and which groups to list; each group with its cause and
  proposal, the group in full in the Selected row tab;
* **Preview / Apply…**: the checked groups that can be consolidated merge into their primary
  album in Plex (``.consolidate.*``), verified, with no automatic Undo (the confirmation says so);
* **More**: Show the merge journal; Show Various Artists splits (read-only); Repair Various
  Artists splits, a pilot of whole folder albums up to 50 tracks or all (write actions:
  ``plex.various_artists_splits.repair.*``, confirmed once, journaled per track).

Only Plex changes; media files never change. Every call goes through the shared automation
service, the same operations as the HTTP API, MCP and the CLI.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from beatneat.domain.plex_artist_merge import MAX_MERGE_ITEMS, MERGE_UNDO_NOTE
from beatneat.domain.plex_artist_repair import CLASSES, MAX_REPAIR_ITEMS
from beatneat.ui import review_messages as msg
from beatneat.ui.audit_controls import AuditInterrupted
from beatneat.ui.credit_details import code_text
from beatneat.ui.plex_details import (
    ALBUM_CAUSE_LABELS,
    ALBUM_OUTCOME_LABELS,
    CLASS_LABELS,
    RELATION_LABELS,
    album_cause_text,
    album_group_details_text,
    class_text,
    item_details_text,
    plan_text,
    proposal_text,
    relation_text,
)
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import AUDIT_PAGE, entries, mapping, plural, short_id, status_note
from beatneat.ui.tool_run import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolAction,
    ToolFilter,
    ToolRow,
)
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

REPAIRABLE: Final = "__repairable__"
# The class filter, as the retired window listed it: (words, the audit's classes; None: the
# items that disagree with their tags; REPAIRABLE: the repairable items).
ARTIST_CLASS_FILTERS: Final[tuple[tuple[str, tuple[str, ...] | None], ...]] = (
    ("Items that disagree with their tags", None),
    ("Repairable items", (REPAIRABLE,)),
    ("Title differs", ("title_differs",)),
    ("Another act's tracks", ("unrelated",)),
    ("Several acts", ("mixed",)),
    ("Duplicate items", ("duplicate_items",)),
    ("Every item", CLASSES),
)
# A confirmation lists at most this many items (the Results tab has them all).
CONFIRMATION_ROWS: Final = 200


def _unchanged() -> tuple[str, ...]:
    return (msg.TOOL_PLEXPLAN_MEDIA(), msg.TOOL_PLEXPLAN_TAGS(), msg.TOOL_PLEXPLAN_OTHER())


def _undo_note(preview: Mapping[str, Any], fallback: str = "") -> str:
    """Translate only built-in notices. Leave custom server guidance verbatim."""
    note = str(mapping(preview.get("undo")).get("note") or fallback)
    if note == msg.TOOL_PLEXPLAN_REPAIR_REVERSIBLE.text:
        return msg.TOOL_PLEXPLAN_REPAIR_REVERSIBLE()
    if note == msg.TOOL_PLEXPLAN_MERGE_SEPARATE.text:
        return msg.TOOL_PLEXPLAN_MERGE_SEPARATE()
    if note == msg.TOOL_PLEXPLAN_ALBUM_UNDO.text:
        return msg.TOOL_PLEXPLAN_ALBUM_UNDO(id="{id}")
    return note


def _title_contains(row: ToolRow, words: str) -> bool:
    needle = " ".join(words.split()).casefold()
    return not needle or needle in (row.cells[0] if row.cells else "").casefold()


def _mergeable(row: ToolRow) -> bool:
    item = mapping(row.payload)
    return bool(item.get("mergeable")) and item.get("class") == "duplicate_items"


def _repairable(row: ToolRow) -> bool:
    return bool(mapping(row.payload).get("repairable"))


def _artist_text(row: ToolRow) -> tuple[tuple[str, ...], str, str]:
    item = mapping(row.payload)
    count = int(item.get("track_count") or 0)
    unknown = int(item.get("unknown_track_count") or 0)
    relation = str(item.get("relation") or "")
    cells = (
        row.cells[0],
        class_text(str(item.get("class"))),
        relation_text(relation) if relation else "-",
        msg.TOOL_SERVERAUDIT_UNKNOWN_TRACKS(count=count, missing=unknown)
        if unknown
        else row.cells[3],
        msg.TOOL_SERVERAUDIT_AGENT() if item.get("agent_matched") else msg.TOOL_SERVERAUDIT_LOCAL(),
    )
    return cells, plan_text(item), msg.TOOL_PLEXPLAN_TOOLTIP(title=row.cells[0], key=row.key)


def _album_text(row: ToolRow) -> tuple[tuple[str, ...], str, str]:
    item = mapping(row.payload)
    cause = album_cause_text(str(item.get("cause")))
    return (*row.cells[:4], cause, row.cells[5]), proposal_text(item), row.tooltip


class _PlexAudit:
    """An audit that stops at a progress report (its operation reads a whole page before it
    analyses it): the page is set aside and Continue reads it again."""

    @staticmethod
    def _interrupted(offset: int, total: int) -> AuditOutcome:
        return AuditOutcome(
            rows=(),
            headline="",
            read_note="",
            found=0,
            cancelled=True,
            next_offset=offset,
            read=offset,
            total=max(total, offset),
        )


class PlexArtistsTool(_PlexAudit):
    """Plex artist items that disagree with their tracks' tags, their repair and merge."""

    key = "plex_artists"
    apply_kind = "change"
    apply_progress = "Repairing artists in Plex…"
    undo_progress = "Restoring artists in Plex…"
    name = "Plex artist items"
    description = (
        "Plex can show an artist under another spelling, file another act's tracks under it, "
        "or list one artist twice. This tool compares every Plex artist item with its tracks' "
        "tags, sets the artist's spelling as the item's title (locked), removes an agent match "
        "that names another act, re-files other acts' tracks, and merges duplicate items. Only "
        "Plex changes; media files never change."
    )
    help_topic = "plex"
    columns = ("Plex artist", "Class", "Title is", "Tracks", "Match")
    why_column = "Repair / why not"
    noun = "artist item"
    # 0.9.8: Preview plans at most this many repairs (the page says so).
    preview_limit = MAX_REPAIR_ITEMS
    cancellable = True
    resumable = True
    has_full_tool = False
    takes_query = True
    pages = True
    has_details = True
    rows_are_files = False
    filters = (
        ToolFilter(
            "classes",
            "Show artist items by class",
            kind="choice",
            choices=ARTIST_CLASS_FILTERS,
            tooltip="Which Plex artist items the audit lists. Applies when you audit.",
        ),
        ToolFilter(
            "title",
            "Show only listed artist items whose title contains",
            placeholder="Show only artists whose title contains (empty: all)",
            tooltip="Narrows the listed items to titles containing these words, at once.",
            live=True,
            match=_title_contains,
        ),
    )
    actions = (
        ToolAction(
            "merge",
            "Merge duplicate items…",
            "Merge the checked duplicate items of an artist into its primary item: verified by "
            "reading Plex again, with no automatic Undo. It plans first and asks before Plex "
            "changes; media files never change.",
            progress_text="Reading the artists' Plex items again…",
            writes="change",
            on_checked=True,
            applies=_mergeable,
        ),
    )

    def previews(self, row: ToolRow) -> bool:
        """0.9.8: Preview repairs the repairable items; a duplicate item stays checked for
        More > Merge duplicate items but is not counted in "Preview N"."""

        return _repairable(row)

    def details_text(self, row: ToolRow) -> str:
        return item_details_text(mapping(row.payload))

    def _row(self, item: Mapping[str, Any]) -> ToolRow:
        item_class = str(item.get("class"))
        relation = str(item.get("relation") or "")
        unknown = int(item.get("unknown_track_count") or 0)
        repairable = bool(item.get("repairable"))
        mergeable = bool(item.get("mergeable")) and item_class == "duplicate_items"
        title = str(item.get("title") or "")
        return ToolRow(
            key=str(item.get("rating_key")),
            cells=(
                title,
                CLASS_LABELS.get(item_class, item_class),
                RELATION_LABELS.get(relation, relation) if relation else "-",
                f"{int(item.get('track_count') or 0):,}"
                + (f" ({unknown:,} unknown)" if unknown else ""),
                "agent" if item.get("agent_matched") else "local",
            ),
            why=plan_text(item),
            selectable=repairable or mergeable,
            tooltip=f"{title} · rating key {item.get('rating_key')}",
            display_text=_artist_text,
            payload=item,
        )

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        offset: int = 0,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        values = mapping(query)
        classes = values.get("classes")
        # A choice's value may come back from the combo box as a list.
        repairable_only = classes is not None and tuple(classes) == (REPAIRABLE,)
        seen = {"total": 0}

        def report(done: int, total: int | None, text: str) -> None:
            if is_cancelled():
                raise AuditInterrupted
            seen["total"] = int(total or 0)
            progress(done, total or 0, text)

        try:
            result = mapping(
                service.audit_plex_artists(
                    classes=None if classes is None or repairable_only else list(classes),
                    repairable_only=repairable_only,
                    limit=AUDIT_PAGE,
                    offset=offset,
                    refresh=bool(values.get("refresh", True)) and offset == 0,
                    progress=report,
                )
            )
        except AuditInterrupted:
            return self._interrupted(offset, seen["total"])
        rows = tuple(self._row(item) for item in entries(result.get("items")))
        summary = mapping(result.get("summary"))
        counts = mapping(summary.get("class_counts"))
        repairable = int(summary.get("repairable_items") or 0)
        items = int(summary.get("items") or 0)
        listed = int(result.get("total") or len(rows))
        next_offset = result.get("next_offset")
        line = (
            f"Audit: {plural(items, 'Plex artist item')}: "
            f"{int(counts.get('title_differs') or 0):,} title differs, "
            f"{int(counts.get('unrelated') or 0):,} another act's tracks, "
            f"{int(counts.get('mixed') or 0):,} several acts, "
            f"{int(counts.get('duplicate_items') or 0):,} duplicates, "
            f"{int(counts.get('ok') or 0):,} agree · {repairable:,} repairable · this page "
            f"{offset + 1:,}-{offset + len(rows):,} of {listed:,}"
        )
        disagree = items - int(counts.get("ok") or 0)
        size = len(rows)
        return AuditOutcome(
            rows=rows,
            headline=(
                f"{plural(len(rows), 'artist item')} listed, {repairable:,} repairable"
                if rows
                else "Every artist item agrees with its tags"
            ),
            read_note=(
                f"{plural(items, 'Plex artist item')} read, {disagree:,} disagree with their tags"
            ),
            found=sum(row.selectable for row in rows),
            more_available=next_offset is not None,
            next_offset=next_offset if isinstance(next_offset, int) else None,
            read=offset + len(rows),
            total=listed,
            lines=(line,),
            display_summary=lambda: (
                msg.TOOL_SERVERAUDIT_ARTISTS(n=size, repairable=repairable)
                if size
                else msg.TOOL_SERVERAUDIT_AGREE(),
                msg.TOOL_SERVERAUDIT_ARTIST_READ(n=items, count=disagree),
            ),
        )

    # -- repair -----------------------------------------------------------------------------------

    def preview(
        self, service: Any, rows: Sequence[ToolRow], query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        del query
        repairable = [row.key for row in rows if _repairable(row)]
        keys = repairable[:MAX_REPAIR_ITEMS]
        lines: list[str] = []
        if not keys:
            return PreviewOutcome(
                None,
                0,
                msg.TOOL_PLEXPLAN_BLOCKED(),
            )
        if len(repairable) > len(keys):
            lines.append(
                f"A repair names at most {MAX_REPAIR_ITEMS} items; planning the first "
                f"{len(keys):,} of {len(repairable):,}."
            )
        preview = mapping(service.preview_plex_artist_repair(keys))
        items = entries(preview.get("items"))
        refused = entries(preview.get("refused"))
        for item in refused:
            codes = [str(entry.get("code")) for entry in entries(item.get("blockers"))]
            lines.append(
                f"  not repaired: {item.get('title') or item.get('rating_key')} · "
                + (", ".join(code_text(code) for code in codes) or code_text(item.get("reason")))
            )
        if not items or not preview.get("confirmation_id"):
            return PreviewOutcome(
                None,
                0,
                msg.TOOL_PLEXPLAN_NOTHING(n=len(refused)),
                lines=tuple(lines),
            )
        steps = mapping(preview.get("step_counts"))
        reasons = Counter(
            code_text(code)
            for item in refused
            for code in (
                [str(entry.get("code")) for entry in entries(item.get("blockers"))]
                or [str(item.get("reason"))]
            )
        )
        count = len(items)
        title = msg.TOOL_PLEXPLAN_REPAIR(n=count)
        spec = WriteConfirmationSpec(
            title=title,
            kind="change",
            eyebrow=msg.TOOL_PLEXPLAN_CHANGES(),
            summary=msg.TOOL_PLEXPLAN_SUMMARY(
                titles=int(steps.get("retitle") or 0),
                matches=int(steps.get("unmatch") or 0),
                tracks=int(preview.get("refile_track_count") or 0),
            ),
            rows=tuple(
                ChangeRow(
                    str(item.get("title") or item.get("rating_key")),
                    msg.TOOL_PLEXPLAN_FIELD(),
                    str(item.get("title") or "") or None,
                    plan_text(item),
                    tooltip=msg.TOOL_PLEXPLAN_TOOLTIP(
                        title=str(item.get("title")), key=str(item.get("rating_key"))
                    ),
                )
                for item in items[:CONFIRMATION_ROWS]
            ),
            steps=(
                msg.TOOL_PLEXPLAN_VERIFY(),
                msg.TOOL_PLEXPLAN_UNLOCK(),
                msg.TOOL_PLEXPLAN_REFILE(),
                msg.TOOL_PLEXPLAN_JOURNAL(),
            ),
            problems=tuple(
                msg.TOOL_PLEXPLAN_REASON(reason=reason, n=n) for reason, n in reasons.items()
            )
            + (
                (msg.TOOL_PLEXPLAN_LIMIT(limit=CONFIRMATION_ROWS),)
                if count > CONFIRMATION_ROWS
                else ()
            ),
            unchanged=_unchanged(),
            reversibility=_undo_note(preview),
            confirm_label=title,
        )
        return PreviewOutcome(
            spec,
            count,
            msg.TOOL_PLEXPLAN_READY(n=count),
            context={"confirmation_id": str(preview["confirmation_id"]), "rating_keys": keys},
            lines=(
                f"Repair preview: {plural(count, 'item')}; confirmation "
                f"{short_id(preview.get('confirmation_id'))}…",
                *(f"  {item.get('title')}: {plan_text(item)}" for item in items),
                *lines,
            ),
        )

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        context = mapping(preview.context)
        result = mapping(
            service.execute_plex_artist_repair(
                [str(key) for key in context.get("rating_keys") or []],
                confirmation_id=str(context["confirmation_id"]),
                progress=progress,
            )
        )
        undo = mapping(result.get("undo"))
        verified = int(result.get("verified_count") or 0)
        lines = [
            f"Repaired {plural(verified, 'artist item')} (verified) · "
            f"{int(result.get('unverified_count') or 0):,} not verified · "
            f"{int(result.get('failed_count') or 0):,} failed{status_note(result.get('status'))}"
        ]
        for outcome in entries(result.get("items")):
            lines.append(
                f"  {outcome.get('title_before')} ({outcome.get('rating_key')}): "
                f"{outcome.get('outcome')} · {outcome.get('remedy')}"
                + (f" · {outcome.get('message')}" if outcome.get("message") else "")
            )
        refiled = result.get("refiled_paths") or []
        problems: tuple[str, ...] = ()
        if refiled:
            lines.append(
                f"  {plural(len(refiled), 're-filed track')}: run a Plex sync of those files to "
                "set their new albums' date and poster."
            )
        failed = int(result.get("failed_count") or 0)
        if failed:
            problems = (f"{plural(failed, 'item')} failed and stayed as it was.",)
        return ApplyOutcome(
            f"Repaired {plural(verified, 'artist item')} in Plex (verified).",
            str(undo.get("batch_id")) if undo.get("batch_id") else None,
            verified,
            problems,
            lines=tuple(lines),
        )

    def undo(self, service: Any, operation_id: str) -> ActionOutcome:
        result = mapping(service.undo_plex_artist_repair(operation_id))
        undone = int(result.get("undone_count") or 0)
        return ActionOutcome(
            f"Undo: {undone:,} of {plural(int(result.get('item_count') or 0), 'artist item')} "
            "back as they were.",
            tuple(
                f"  {outcome.get('rating_key')}: {outcome.get('outcome')}"
                + (f" · {outcome.get('message')}" if outcome.get("message") else "")
                for outcome in entries(result.get("items"))
            ),
        )

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        count = max(1, outcome.count)
        title = msg.TOOL_PLEXPLAN_UNDO_TITLE(n=count)
        return WriteConfirmationSpec(
            title=title,
            kind="change",
            eyebrow=msg.TOOL_PLEXPLAN_CHANGES(),
            summary=(msg.TOOL_PLEXPLAN_UNDO_SUMMARY()),
            rows=(),
            steps=(
                msg.TOOL_PLEXPLAN_UNDO_VERIFY(),
                msg.TOOL_PLEXPLAN_UNDO_RESTORE(),
                msg.TOOL_PLEXPLAN_UNDO_JOURNAL(),
            ),
            unchanged=_unchanged(),
            confirm_label=title,
        )

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        del service, row, value
        return "This tool has no choices to make."

    # -- merge (a write action) -------------------------------------------------------------------

    def run_action(
        self, service: Any, key: str, rows: Sequence[ToolRow], query: Mapping[str, Any]
    ) -> ActionOutcome | PreviewOutcome:
        del query
        if key != "merge":
            return ActionOutcome("Nothing to do.")
        mergeable = [row.key for row in rows if _mergeable(row)]
        keys = mergeable[:MAX_MERGE_ITEMS]
        if not keys:
            return PreviewOutcome(None, 0, msg.TOOL_PLEXPLAN_MERGE_BLOCKED())
        lines: list[str] = []
        if len(mergeable) > len(keys):
            lines.append(
                f"A merge names at most {MAX_MERGE_ITEMS} items; planning the first "
                f"{len(keys):,} of {len(mergeable):,}."
            )
        preview = mapping(service.preview_plex_artist_merge(keys))
        return merge_preview(preview, keys, lines)

    def apply_action(
        self, service: Any, key: str, preview: PreviewOutcome, progress: Progress
    ) -> ApplyOutcome:
        if key != "merge":
            return ApplyOutcome("Nothing to do.", None)
        context = mapping(preview.context)
        result = mapping(
            service.execute_plex_artist_merge(
                [str(key) for key in context.get("rating_keys") or []],
                confirmation_id=str(context["confirmation_id"]),
                progress=progress,
            )
        )
        verified = int(result.get("verified_count") or 0)
        lines = [
            f"Merged {plural(verified, 'artist')} (verified) · "
            f"{int(result.get('unverified_count') or 0):,} not verified · "
            f"{int(result.get('failed_count') or 0):,} failed · "
            f"{plural(int(result.get('merged_count') or 0), 'item')} merged"
            f"{status_note(result.get('status'))}"
        ]
        for outcome in entries(result.get("groups")):
            lines.append(
                f"  {outcome.get('canonical')} ({outcome.get('primary_rating_key')}): "
                f"{outcome.get('outcome')}"
                + (f" · {outcome.get('message')}" if outcome.get("message") else "")
            )
        lines.append(f"  {MERGE_UNDO_NOTE}")
        return ApplyOutcome(
            f"Merged the duplicate Plex items of {plural(verified, 'artist')} (verified).",
            None,
            verified,
            lines=tuple(lines),
        )


def merge_preview(
    preview: Mapping[str, Any], keys: Sequence[str], lines: Sequence[str] = ()
) -> PreviewOutcome:
    """A merge plan's one confirmation (no automatic Undo; the confirmation says so)."""

    groups = entries(preview.get("groups"))
    refused = entries(preview.get("refused"))
    notes = list(lines)
    for entry in refused:
        notes.append(
            f"  not merged: {entry.get('canonical') or entry.get('rating_key')} · "
            + str(entry.get("message") or code_text(entry.get("reason")))
        )
    if not groups or not preview.get("confirmation_id"):
        return PreviewOutcome(
            None,
            0,
            msg.TOOL_PLEXPLAN_MERGE_NONE(n=len(refused)),
            lines=tuple(notes),
        )
    rows: list[ChangeRow] = []
    for group in groups[:CONFIRMATION_ROWS]:
        primary = mapping(group.get("primary"))
        retitle = mapping(group.get("retitle"))
        target = f"{primary.get('title')} ({primary.get('rating_key')})"
        if retitle:
            target = msg.TOOL_PLEXPLAN_TITLED(primary=target, title=str(retitle.get("title")))
        for duplicate in entries(group.get("duplicates")):
            rows.append(
                ChangeRow(
                    str(group.get("canonical") or primary.get("title") or ""),
                    msg.TOOL_PLEXPLAN_MERGED(),
                    f"{duplicate.get('title')} ({duplicate.get('rating_key')})",
                    target,
                )
            )
    title = msg.TOOL_PLEXPLAN_MERGE_TITLE(n=len(groups))
    spec = WriteConfirmationSpec(
        title=title,
        kind="change",
        eyebrow=msg.TOOL_PLEXPLAN_CHANGES(),
        summary=msg.TOOL_PLEXPLAN_MERGE_SUMMARY(
            items=int(preview.get("duplicate_count") or 0),
            tracks=int(preview.get("track_count") or 0),
            titles=int(preview.get("retitle_count") or 0),
        ),
        rows=tuple(rows),
        steps=(
            msg.TOOL_PLEXPLAN_MERGE_READ(),
            msg.TOOL_PLEXPLAN_MERGE(),
            msg.TOOL_PLEXPLAN_MERGE_CHECK(),
        ),
        problems=((msg.TOOL_PLEXPLAN_MERGE_REFUSED(n=len(refused)),) if refused else ())
        + (
            (msg.TOOL_PLEXPLAN_LIMIT(limit=CONFIRMATION_ROWS),)
            if len(groups) > CONFIRMATION_ROWS
            else ()
        ),
        unchanged=_unchanged(),
        reversibility=_undo_note(preview, MERGE_UNDO_NOTE),
        no_undo=True,
        confirm_label=title,
    )
    return PreviewOutcome(
        spec,
        len(groups),
        msg.TOOL_PLEXPLAN_MERGE_READY(n=len(groups)),
        context={"confirmation_id": str(preview["confirmation_id"]), "rating_keys": list(keys)},
        lines=(
            f"Merge preview: {plural(len(groups), 'artist')}; confirmation "
            f"{short_id(preview.get('confirmation_id'))}…",
            *notes,
        ),
    )


# -- Duplicate albums ---------------------------------------------------------------------------

# Which groups the audit lists, as the retired window offered it.
ALBUM_STATUS_FILTERS: Final[tuple[tuple[str, str], ...]] = (
    ("All groups", "all"),
    ("Can be consolidated", "consolidate"),
    ("Keep separate", "keep_separate"),
)
ALBUM_PAGE: Final = 100
MAX_ALBUM_GROUPS: Final = 256
# 0.7.89: the tracks of a pilot repair of Various Artists splits (whole folder albums).
VA_PILOT_TRACKS: Final = 50


def _artist_list(text: object) -> list[str] | None:
    """Semicolons part the names: an artist name can hold a comma ("Beatles, The")."""

    names = [name.strip() for name in str(text or "").split(";") if name.strip()]
    return names or None


def va_splits_message(counts: Mapping[str, Any]) -> str:
    return (
        f"{plural(int(counts.get('split_tracks') or 0), 'Various Artists album track')} Plex "
        f"files under another artist: {plural(int(counts.get('split_albums') or 0), 'Plex album')}"
        f", {plural(int(counts.get('split_album_titles') or 0), 'title')}, "
        f"{plural(int(counts.get('split_folders') or 0), 'folder album')} · "
        f"{int(counts.get('va_tagged_under_various_artists') or 0):,} already under Various Artists"
    )


class AlbumDuplicatesTool:
    """The same album listed more than once under one Plex artist, merged into one."""

    key = "album_duplicates"
    # 0.9.8: a Plex merge has no automatic Undo: no Undo step on the step rail.
    has_undo = False
    apply_kind = "change"
    apply_progress = "Merging albums in Plex…"
    name = "Duplicate albums"
    description = (
        "Plex keeps one album per folder, so the same album in several folders, or with tags "
        "that disagree, shows several times under one artist. This tool lists each group with its "
        "cause and merges the groups that can be consolidated into their primary album in Plex. "
        "Different releases, artists or editions stay separate; media files never change, and a "
        "Plex merge has no automatic Undo."
    )
    help_topic = "plex"
    columns = ("Artist", "Album", "Albums", "Tracks", "Cause", "Tags that differ")
    why_column = "Proposal"
    noun = "group"
    # 0.9.8: Preview plans at most this many groups (the page says so; it was silent).
    preview_limit = MAX_ALBUM_GROUPS
    # Pause and Cancel take effect at the next progress report; Continue reads that page again.
    cancellable = True
    resumable = True
    has_full_tool = False
    takes_query = True
    pages = True
    has_details = True
    rows_are_files = False
    filters = (
        ToolFilter(
            "artists",
            "Artists to audit, separated by semicolons",
            placeholder=(
                'Artists, separated by ; ("Beatles, The; Eagles"); empty: the whole library'
            ),
            tooltip="Audits only these artists. Applies when you audit (Enter audits).",
        ),
        ToolFilter(
            "status",
            "Show groups by proposal",
            kind="choice",
            choices=ALBUM_STATUS_FILTERS,
            tooltip="Which groups the audit lists. Applies when you audit.",
        ),
    )
    actions = (
        ToolAction(
            "journal",
            "Show the merge journal",
            "List the newest journaled Plex album merges, in the Results tab.",
            progress_text="Reading the merge journal…",
            reads_only=True,
        ),
        ToolAction(
            "va_splits",
            "Show Various Artists splits",
            "Find Various Artists albums Plex files under their track artists (reads every Plex "
            "track; read-only), in the Results tab.",
            progress_text="Reading every Plex track and comparing it with the Library's tags…",
            reads_only=True,
        ),
        ToolAction(
            "va_pilot",
            f"Repair Various Artists splits: a pilot ({VA_PILOT_TRACKS} tracks)…",
            "File whole folder albums of up to 50 tracks under Various Artists in Plex. It plans "
            "first and asks before Plex changes; media files never change.",
            progress_text="Planning the pilot repair of Various Artists splits…",
            writes="change",
        ),
        ToolAction(
            "va_all",
            "Repair Various Artists splits: all…",
            "File every split Various Artists album under Various Artists in Plex, in batches. It "
            "plans first and asks before Plex changes; media files never change.",
            progress_text="Planning the repair of every Various Artists split…",
            writes="change",
        ),
    )

    def details_text(self, row: ToolRow) -> str:
        return album_group_details_text(mapping(row.payload))

    def _row(self, item: Mapping[str, Any]) -> ToolRow:
        artist = mapping(item.get("artist"))
        disagreements = mapping(item.get("tag_disagreements"))
        fields = ", ".join(str(name) for name in disagreements.get("disagreeing_fields") or [])
        title = str(item.get("title") or "")
        return ToolRow(
            key=str(item.get("group_id")),
            cells=(
                str(artist.get("title") or ""),
                title,
                f"{int(item.get('container_count') or 0):,}",
                f"{item.get('track_count', '')}",
                ALBUM_CAUSE_LABELS.get(str(item.get("cause")), str(item.get("cause"))),
                fields,
            ),
            why=proposal_text(item),
            selectable=item.get("status") == "consolidate",
            tooltip=f"{artist.get('title')} — {title}",
            display_text=_album_text,
            payload=item,
        )

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        offset: int = 0,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        values = mapping(query)
        seen = {"total": 0}

        def report(done: int, total: int | None, text: str) -> None:
            if is_cancelled():
                raise AuditInterrupted
            seen["total"] = int(total or 0)
            progress(done, total or 0, text)

        try:
            result = mapping(
                service.audit_plex_album_duplicates(
                    artists=_artist_list(values.get("artists")),
                    status=str(values.get("status") or "all"),
                    limit=ALBUM_PAGE,
                    offset=offset,
                    progress=report,
                )
            )
        except AuditInterrupted:
            return _PlexAudit._interrupted(offset, seen["total"])
        rows = tuple(self._row(item) for item in entries(result.get("items")))
        catalog = mapping(result.get("catalog"))
        counts = mapping(catalog.get("status_counts"))
        groups = int(catalog.get("groups") or 0)
        next_offset = result.get("next_offset")
        line = (
            f"Audit: {plural(int(result.get('albums_total') or 0), 'Plex album')} · "
            f"{plural(groups, 'duplicate group')} ({int(counts.get('consolidate') or 0):,} can be "
            f"consolidated, {int(counts.get('keep_separate') or 0):,} keep separate, by the "
            f"catalog) · this page {offset + 1:,}-{offset + len(rows):,} of "
            f"{int(result.get('total') or len(rows)):,}"
        )
        mergeable = sum(row.selectable for row in rows)
        size = len(rows)
        albums = int(result.get("albums_total") or 0)
        return AuditOutcome(
            rows=rows,
            headline=(
                f"{plural(len(rows), 'group')} listed, {mergeable:,} can be consolidated"
                if rows
                else "No album is listed twice"
            ),
            read_note=f"{plural(int(result.get('albums_total') or 0), 'Plex album')} read",
            found=mergeable,
            display_summary=lambda: (
                msg.TOOL_SERVERAUDIT_GROUPS(n=size, count=mergeable)
                if size
                else msg.TOOL_SERVERAUDIT_NO_DUPLICATES(),
                msg.TOOL_SERVERAUDIT_ALBUM_READ(n=albums),
            ),
            more_available=next_offset is not None,
            next_offset=next_offset if isinstance(next_offset, int) else None,
            lines=(line,),
        )

    def preview(
        self, service: Any, rows: Sequence[ToolRow], query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        del query
        checked = [row.key for row in rows if row.selectable]
        group_ids = checked[:MAX_ALBUM_GROUPS]
        if not group_ids:
            return PreviewOutcome(None, 0, msg.TOOL_PLEXPLAN_UNCHECKED())
        preview = mapping(service.preview_plex_album_consolidation(group_ids))
        groups = entries(preview.get("groups"))
        refused = entries(preview.get("refused"))
        lines = [
            f"  not merged: {item.get('group_id')} · {item.get('message')}" for item in refused
        ]
        if len(checked) > len(group_ids):
            lines.append(
                f"A merge names at most {MAX_ALBUM_GROUPS} groups; planning the first "
                f"{len(group_ids):,} of {len(checked):,}."
            )
        if not groups or not preview.get("confirmation_id"):
            return PreviewOutcome(
                None,
                0,
                msg.TOOL_PLEXPLAN_NO_GROUPS(n=len(refused)),
                lines=tuple(lines),
            )
        duplicates = int(preview.get("duplicate_count") or 0)
        title = msg.TOOL_PLEXPLAN_ALBUM_TITLE(n=duplicates)
        spec = WriteConfirmationSpec(
            title=title,
            kind="change",
            eyebrow=msg.TOOL_PLEXPLAN_CHANGES(),
            summary=msg.TOOL_PLEXPLAN_ALBUM_SUMMARY(
                duplicates=msg.TOOL_PLEXPLAN_DUPLICATES(n=duplicates),
                groups=msg.TOOL_PLEXPLAN_GROUPS(n=len(groups)),
                tracks=msg.TOOL_PLEXPLAN_TRACKS(n=int(preview.get("track_count") or 0)),
            ),
            rows=tuple(
                ChangeRow(
                    f"{mapping(group.get('artist')).get('title')} — {group.get('title')}",
                    msg.TOOL_PLEXPLAN_MERGED(),
                    msg.TOOL_PLEXPLAN_ALBUMS(n=len(group.get("duplicates") or [])),
                    str(mapping(group.get("primary")).get("rating_key") or ""),
                )
                for group in groups[:CONFIRMATION_ROWS]
            ),
            steps=(
                msg.TOOL_PLEXPLAN_ALBUM_READ(),
                msg.TOOL_PLEXPLAN_ALBUM_MERGE(),
                msg.TOOL_PLEXPLAN_MERGE_CHECK(),
            ),
            problems=((msg.TOOL_PLEXPLAN_ALBUM_SKIPPED(n=len(refused)),) if refused else ()),
            unchanged=_unchanged(),
            reversibility=_undo_note(preview, msg.TOOL_PLEXPLAN_NO_UNDO()),
            no_undo=True,
            confirm_label=title,
        )
        return PreviewOutcome(
            spec,
            len(groups),
            msg.TOOL_PLEXPLAN_ALBUM_READY(n=len(groups)),
            context={
                "confirmation_id": str(preview["confirmation_id"]),
                "group_ids": [str(group.get("group_id")) for group in groups],
            },
            lines=(
                f"Consolidation preview: {plural(len(groups), 'group')}, "
                f"{plural(duplicates, 'duplicate')}; confirmation "
                f"{short_id(preview.get('confirmation_id'))}…",
                *lines,
            ),
        )

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        context = mapping(preview.context)
        result = mapping(
            service.execute_plex_album_consolidation(
                [str(group) for group in context.get("group_ids") or []],
                confirmation_id=str(context["confirmation_id"]),
                progress=progress,
            )
        )
        verified = int(result.get("verified_count") or 0)
        lines = [
            f"Merged and verified {plural(verified, 'group')} · "
            f"{int(result.get('unverified_count') or 0):,} not verified · "
            f"{int(result.get('failed_count') or 0):,} refused{status_note(result.get('status'))}"
        ]
        for outcome in entries(result.get("groups")):
            state = str(outcome.get("outcome"))
            lines.append(
                f"  {outcome.get('artist')} — {outcome.get('title')} (into "
                f"{outcome.get('primary_rating_key')}): {ALBUM_OUTCOME_LABELS.get(state, state)}"
                + (f" · {outcome.get('message')}" if outcome.get("message") else "")
            )
        failed = int(result.get("failed_count") or 0)
        return ApplyOutcome(
            f"Merged and verified {plural(verified, 'group')} in Plex.",
            None,
            verified,
            (f"{plural(failed, 'group')} refused by Plex.",) if failed else (),
            lines=tuple(lines),
        )

    def undo(self, service: Any, operation_id: str) -> str:
        del service, operation_id
        return "A Plex album merge has no automatic Undo."

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        del outcome
        raise NotImplementedError("A Plex album merge has no automatic Undo.")

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        del service, row, value
        return "This tool has no choices to make."

    # -- More -------------------------------------------------------------------------------------

    def run_action(
        self, service: Any, key: str, rows: Sequence[ToolRow], query: Mapping[str, Any]
    ) -> ActionOutcome | PreviewOutcome:
        del rows, query
        if key == "journal":
            items = entries(mapping(service.plex_album_merge_journal(limit=50)).get("items"))
            return ActionOutcome(
                f"{plural(len(items), 'journaled merge')} · listed in Results.",
                (
                    f"Merge journal ({len(items):,} newest):",
                    *(
                        f"  {item.get('updated_at')} · {item.get('artist')} — "
                        f"{item.get('title')}: {item.get('state')} · "
                        f"{len(item.get('duplicate_rating_keys') or [])} into "
                        f"{item.get('primary_rating_key')}"
                        + (" · interrupted" if item.get("interrupted") else "")
                        for item in items
                    ),
                ),
            )
        if key == "va_splits":
            result = mapping(service.audit_plex_various_artists_splits(limit=50, refresh=True))
            message = va_splits_message(mapping(result.get("counts")))
            lines = [f"Various Artists splits: {message}"]
            for album in entries(result.get("albums"))[:15]:
                lines.append(
                    f"  {album.get('title')}: {plural(int(album.get('track_count') or 0), 'track')}"
                    f" in {plural(int(album.get('plex_album_count') or 0), 'Plex album')} under "
                    f"{plural(int(album.get('plex_artist_count') or 0), 'artist')}, "
                    f"{plural(int(album.get('folder_count') or 0), 'folder')}"
                )
            if result.get("attention"):
                lines.append(f"  {result.get('attention')}")
            return ActionOutcome(f"{message} · listed in Results.", tuple(lines))
        if key in {"va_pilot", "va_all"}:
            return va_repair_preview(
                mapping(
                    service.preview_plex_various_artists_splits_repair(
                        limit=VA_PILOT_TRACKS if key == "va_pilot" else None
                    )
                )
            )
        return ActionOutcome("Nothing to do.")

    def apply_action(
        self, service: Any, key: str, preview: PreviewOutcome, progress: Progress
    ) -> ApplyOutcome:
        if key not in {"va_pilot", "va_all"}:
            return ApplyOutcome("Nothing to do.", None)
        context = mapping(preview.context)
        result = mapping(
            service.execute_plex_various_artists_splits_repair(
                [Path(str(path)) for path in context.get("paths") or []],
                confirmation_id=str(context["confirmation_id"]),
                progress=progress,
            )
        )
        counts = mapping(result.get("counts"))
        repaired = int(counts.get("repaired") or 0)
        return ApplyOutcome(
            f"Filed {plural(repaired, 'track')} under Various Artists in Plex.",
            None,
            repaired,
            lines=(
                f"Various Artists repair {result.get('status')}: {repaired:,} repaired, "
                f"{int(counts.get('unverified') or 0):,} not verified, "
                f"{int(counts.get('failed') or 0):,} failed, "
                f"{int(counts.get('already_under_various_artists') or 0):,} already under Various "
                "Artists",
                f"  Activity journal for run {result.get('run_id')}",
            ),
        )


def va_repair_preview(preview: Mapping[str, Any]) -> PreviewOutcome:
    """0.7.89: a Various Artists repair's batches and its one confirmation."""

    paths = [str(path) for path in preview.get("paths") or []]
    confirmation = preview.get("confirmation_id")
    if not paths or not confirmation:
        return PreviewOutcome(None, 0, msg.TOOL_PLEXPLAN_VA_NONE())
    folders = entries(preview.get("folders"))
    batches = int(preview.get("batch_count") or 0)
    title = msg.TOOL_PLEXPLAN_VA_TITLE(n=len(paths))
    track_count = msg.TOOL_PLEXPLAN_TRACKS(n=len(paths))
    batch_count = msg.TOOL_PLEXPLAN_BATCHES(n=batches)
    spec = WriteConfirmationSpec(
        title=title,
        kind="change",
        eyebrow=msg.TOOL_PLEXPLAN_CHANGES(),
        summary=msg.TOOL_PLEXPLAN_VA_SUMMARY(
            tracks=track_count,
            albums=msg.TOOL_PLEXPLAN_FOLDERS(n=len(folders)),
            batches=batch_count,
            pause=str(preview.get("pause_seconds", 0)),
            note=str(preview.get("note") or ""),
        ).strip(),
        rows=tuple(
            ChangeRow(
                str(item.get("album") or ""),
                msg.TOOL_PLEXPLAN_ARTIST(),
                None,
                "Various Artists",
                tooltip=msg.TOOL_PLEXPLAN_VA_FOLDER(
                    n=int(item.get("track_count") or 0), folder=str(item.get("folder"))
                ),
            )
            for item in folders[:CONFIRMATION_ROWS]
        ),
        steps=(
            msg.TOOL_PLEXPLAN_VA_FILE(),
            msg.TOOL_PLEXPLAN_VA_READ(),
        ),
        unchanged=_unchanged(),
        confirm_label=title,
        # 0.9.8 (review): the repair merges Plex albums; a Plex merge has no automatic Undo.
        reversibility=msg.TOOL_PLEXPLAN_NO_UNDO(),
        no_undo=True,
    )
    return PreviewOutcome(
        spec,
        len(paths),
        msg.TOOL_PLEXPLAN_VA_READY(tracks=track_count, batches=batch_count),
        context={"confirmation_id": str(confirmation), "paths": paths},
        lines=(
            f"Various Artists repair preview: {plural(len(paths), 'track')}, "
            f"{plural(batches, 'batch', 'batches')}; confirmation {short_id(confirmation)}…",
        ),
    )


__all__ = [
    "ALBUM_STATUS_FILTERS",
    "ARTIST_CLASS_FILTERS",
    "REPAIRABLE",
    "VA_PILOT_TRACKS",
    "AlbumDuplicatesTool",
    "PlexArtistsTool",
    "merge_preview",
    "va_repair_preview",
]
