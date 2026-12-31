"""Tools > Plex > Plex playlist repeats: the adapter of its page.

* **Check** lists the static music playlists and reads each one's order
  (``plex.playlists.repeats.audit`` and ``.preview``): how often a track repeats, which entries
  would go, and whether this Plex server is ready for a removal. It only reads.
* **Apply** removes the repeats of one ticked playlist, after a question that names every entry
  (``.prepare`` and ``.execute``). **Restore** puts them back at their places (``.undo``); it
  belongs to that playlist and is offered while its row is selected. The bar has the newest one;
  a playlist changed before it has its own in More.
* **More** also reads a playlist's full order, and runs the test that removing needs once on a
  server (``.verify.*``, on a scratch playlist). Until it passed, the bar says so beside Apply,
  which is off. The test leaves the playlist and its tick as they are.
* After Apply and Restore only that playlist is read again (``recheck``).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any, Final

from beatneat.application.plex_integration import PlexIntegrationError
from beatneat.application.plex_playlist_repeat_writer import MAX_REPEAT_EDIT_ENTRIES
from beatneat.automation.plex_playlist_repeats import UNVERIFIED, WRITE_DISABLED
from beatneat.messages import (
    Message,
    display_number,
    load_catalog,
    using_catalog,
    viewing_draft,
)
from beatneat.ui import review_messages as msg
from beatneat.ui.program_undo import repeats_answer, repeats_question
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import mapping, plural
from beatneat.ui.tool_left_open import UNREADABLE
from beatneat.ui.tool_model import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolAction,
    ToolFilter,
    ToolRow,
    Why,
)
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

_OPERATIONS: Final = "plex.playlists.repeats"
_WITH: Final = "repeats"
_WITHOUT: Final = "none"
_RESTORE: Final = "restore"
# The states of a removal that can still be put back, also when it or its Undo was interrupted.
_RESTORABLE: Final = frozenset({"STARTED", "EDIT_STEP", "EDITED", "UNDO_STARTED", "UNDO_STEP"})
_CHIPS: Final[tuple[tuple[str, Message], ...]] = (
    (_WITH, msg.PLEX_REPEATS_WITH),
    (_WITHOUT, msg.PLEX_REPEATS_WITHOUT),
)
# What a row says about the server, not about its playlist.
_READINESS: Final = frozenset({"blocked", "untested"})
# The detail pane names at most this many tracks; the question before a change names them all.
_NAMED: Final = 12


def _position(item: Mapping[str, Any], total: int) -> str:
    return msg.TOOL_REPEAT_POSITION(value=str(item["position"]), maximum=str(total))


def _track(item: Mapping[str, Any]) -> str:
    artist = item["artist"] or msg.TOOL_REPEAT_UNKNOWN_ARTIST()
    title = item["title"] or msg.TOOL_REPEAT_UNTITLED()
    return f"{artist} · {title}"


def _entry_ids(item: Mapping[str, Any]) -> str:
    return msg.TOOL_REPEAT_IDS(key=str(item["rating_key"]), entry=str(item["playlist_item_id"]))


def _removal_review(result: Mapping[str, Any]) -> tuple[list[ChangeRow], list[str]]:
    """Render the review; support evidence uses the same positions in English."""
    title = result["playlist"]["title"]
    before, after = result["before"], result["after"]
    entries = {row["playlist_item_id"]: row for row in before}
    changes = []
    count = result["remove_count"]
    lines = [msg.TOOL_REPEAT_OCCURRENCES(title=title, quantity=str(count), n=count)]
    for decision in result["decisions"]:
        kept = entries[decision["kept"]["playlist_item_id"]]
        keep = msg.TOOL_REPEAT_KEEP(position=_position(kept, len(before)))
        lines.append(f"{_track(kept)} · {keep}")
        for removed in decision["removed"]:
            entry = entries[removed["playlist_item_id"]]
            track = _track(entry)
            position = _position(entry, len(before))
            lines.append(f"{track} · {msg.TOOL_REPEAT_DROP(position=position)}")
            changes.append(
                ChangeRow(
                    track,
                    msg.TOOL_REPEAT_ENTRY(),
                    position,
                    msg.TOOL_REPEAT_REMOVED(),
                    _entry_ids(entry),
                )
            )
    lines.extend(
        (
            msg.TOOL_REPEAT_ORIGINAL(),
            *(f"{_position(row, len(before))} · {_track(row)}" for row in before),
            msg.TOOL_REPEAT_PROPOSED(),
            *(f"{_position(row, len(after))} · {_track(row)}" for row in after),
        )
    )
    return changes, lines


def _open_receipts(service: Any) -> dict[str, ApplyOutcome]:
    """The newest removal of each playlist that can still be restored, the newest playlist first.
    An older one of the same playlist opens again once the newer one is restored."""

    try:
        history = service.invoke(f"{_OPERATIONS}.history", {})
    except (PlexIntegrationError, ValueError):
        return {}
    receipts: dict[str, ApplyOutcome] = {}
    for receipt in history["changes"]:
        started = receipt["started"]
        if started.get("kind") != "remove" or receipt["state"] not in _RESTORABLE:
            continue
        key, title = str(started.get("playlist_key") or ""), started["title"]
        # 0.9.8: the playlist it belongs to; the page's Undo acts only while it is selected.
        receipts.setdefault(
            key,
            ApplyOutcome(
                f"Repeat removal receipt for {title}", str(receipt["id"]), context=(key, title)
            ),
        )
    return receipts


def _blocked(result: Mapping[str, Any]) -> str:
    """Why repeats cannot be removed here yet, in plain words ("" when they can)."""

    if result.get("removal_available"):
        return ""
    reason = str(result.get("reason") or "")
    if reason == WRITE_DISABLED:
        return msg.PLEX_REPEATS_BLOCK_SETTING()
    if reason == UNVERIFIED:
        return msg.PLEX_REPEATS_BLOCK_CHECK()
    if len(result.get("before") or ()) > MAX_REPEAT_EDIT_ENTRIES:
        return msg.PLEX_REPEATS_BLOCK_SIZE(n=MAX_REPEAT_EDIT_ENTRIES)
    return msg.PLEX_REPEATS_BLOCK_SERVER()


def _summary(result: Mapping[str, Any]) -> dict[str, Any]:
    """What the page shows of a playlist, without its full order: a library can hold hundreds of
    playlists with thousands of entries."""

    before = result["before"]
    entries = {row["playlist_item_id"]: row for row in before} if result["decisions"] else {}
    return {
        "total": len(before),
        "repeats": result["remove_count"],
        "keep": result.get("keep") or "first",
        "blocked": _blocked(result) if result["remove_count"] else "",
        "untested": result.get("reason") == UNVERIFIED,
        "tracks": [
            (
                _track(entries[decision["kept"]["playlist_item_id"]]),
                entries[decision["kept"]["playlist_item_id"]]["position"],
                [entries[row["playlist_item_id"]]["position"] for row in decision["removed"]],
            )
            for decision in result["decisions"][:_NAMED]
        ],
        "repeated_tracks": len(result["decisions"]),
    }


def _in_chip(row: ToolRow, value: str) -> bool:
    """A playlist whose repeats were removed stays beside the others: Restore needs its row. One
    that Plex did not return is in neither list, because nobody knows its repeats."""

    item = mapping(row.payload)
    if value == _WITHOUT:
        return not item.get("repeats") and not row.unread
    return bool(item.get("repeats")) and not row.unread


def _named(row: ToolRow, text: str) -> bool:
    needle = " ".join(text.split()).casefold()
    return not needle or needle in row.cells[0].casefold()


class PlexPlaylistRepeatsTool:
    key = "plex_playlist_repeats"
    name = "Plex playlist repeats"
    page_style = "scope"
    touches = ("plex", "can_undo")
    apply_kind = "change"
    apply_style = "remove"
    apply_progress = "Removing repeated entries from the Plex playlist…"
    undo_progress = "Restoring the Plex playlist entries…"
    subtitle = msg.PLEX_REPEATS_SUBTITLE.text
    description = msg.PLEX_REPEATS_START.text
    start_text = msg.PLEX_REPEATS_START.text
    help_topic = "plex"
    columns: tuple[str, ...] = (
        msg.PLEX_REPEATS_COL_PLAYLIST.text,
        msg.PLEX_REPEATS_COL_TRACKS.text,
        msg.PLEX_REPEATS_COL_REPEATS.text,
        msg.PLEX_REPEATS_COL_CHANGE.text,
    )
    column_widths = (260, 75, 75, 220)
    change_column = msg.PLEX_REPEATS_COL_CHANGE.text
    why_column = ""  # the detail pane says why
    noun = "playlist"
    cancellable = True
    resumable = False
    has_full_tool = False
    rows_are_files = False
    single_choice = True

    @property
    def apply_text(self) -> str:
        # The tool page translates fixed labels when it draws them, including after an audit.
        return msg.PLEX_REPEATS_TEST.text if self._waits else msg.TOOL_SERVER_REMOVE_REPEATS.text

    undo_text = msg.PLEX_REPEATS_UNDO.text
    tick_all = False  # one playlist is changed at a time
    filters = (
        ToolFilter(
            "show",
            msg.PLEX_REPEATS_SHOW.text,
            kind="chips",
            choices=tuple((label.text, value) for value, label in _CHIPS),
            match=_in_chip,
        ),
        ToolFilter(
            "find",
            msg.PLEX_REPEATS_FIND.text,
            placeholder=msg.PLEX_REPEATS_FIND.text,
            live=True,
            match=_named,
        ),
    )
    actions: tuple[ToolAction, ...] = (
        ToolAction(
            _RESTORE,
            msg.PLEX_REPEATS_RESTORE.text,
            msg.PLEX_REPEATS_RESTORE_TIP.text,
            needs_row=True,
            writes="change",
        ),
        ToolAction(
            "ordered_audit",
            "Read original playlist order",
            "Show the exact original position and Plex entry ID of every track.",
            needs_row=True,
            reads_only=True,
        ),
        ToolAction(
            "verify",
            "Verify repeat restoration…",
            "Preview a scratch playlist check and confirm it separately.",
            needs_row=True,
            writes="change",
        ),
    )

    def __init__(self, *, focus_key: str = "") -> None:
        self._focus_key = focus_key
        # The playlist whose newest removal the bar's own Restore puts back.
        self._in_bar = ""
        self._last_change: str | None = None
        # Every playlist of the last check (its key, title and number of entries).
        self._playlists: dict[str, Mapping[str, Any]] = {}
        # Removing waits for the test on this server. A passed one counts for every playlist.
        self._waits = False
        self.actions = tuple(
            replace(action, applies=self._restores_earlier) if action.key == _RESTORE else action
            for action in type(self).actions
        )

    def _restores_earlier(self, row: ToolRow) -> bool:
        """The bar has one Restore, for the newest removal; the other playlists have theirs in
        More."""

        return bool(mapping(row.payload).get("restorable")) and row.key != self._in_bar

    def scope_text(self, _query: Mapping[str, Any]) -> str:
        return msg.PLEX_REPEATS_EVERY()

    def audit(
        self, service: Any, progress: Progress, is_cancelled: Callable[[], bool]
    ) -> AuditOutcome:
        progress(0, 0, msg.PLEX_REPEATS_READING_LIST())
        playlists = service.invoke(f"{_OPERATIONS}.audit", {})["playlists"]
        self._playlists = {item["rating_key"]: item for item in playlists}
        receipts = _open_receipts(service)
        receipt = next(iter(receipts.values()), None)
        self._in_bar = receipt.context[0] if receipt is not None else ""
        rows: list[ToolRow] = []
        for item in playlists:
            if is_cancelled():
                break
            progress(len(rows), len(playlists), msg.PLEX_REPEATS_READING(title=item["title"]))
            rows.append(self._read(service, item, restorable=item["rating_key"] in receipts))
        stopped = len(rows) < len(playlists)
        with_repeats = [row for row in rows if mapping(row.payload).get("repeats")]
        self._waits = any(row.payload["untested"] for row in with_repeats)
        unread = sum(row.unread for row in rows)
        read_note = msg.PLEX_REPEATS_READ(n=len(rows) - unread)
        # The wait for the test ends on this page, so it stands beside Apply (``apply_blocker``).
        blocked = next(
            (
                str(row.payload["blocked"])
                for row in with_repeats
                if row.payload["blocked"] and not row.payload["untested"]
            ),
            "",
        )
        found = len(with_repeats)
        # The saved record of the last check stays in English.
        none = "No playlist has repeats" if playlists else "Plex has no playlist to check"
        return AuditOutcome(
            tuple(rows),
            f"{plural(found, 'playlist')} with repeats" if found else none,
            msg.PLEX_REPEATS_READ_BLOCKED(read=read_note, reason=blocked) if blocked else read_note,
            found,
            cancelled=stopped,
            read=len(rows),
            total=len(playlists),
            recent_undo=receipt,
            focus_key=self._focus_key,
            counts={_WITH: found, _WITHOUT: sum(_in_chip(row, _WITHOUT) for row in rows)},
            unread_reasons={UNREADABLE: unread},
        )

    def recheck(
        self,
        service: Any,
        keys: Sequence[str],
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        query: Mapping[str, Any] | None = None,
    ) -> list[ToolRow]:
        """These playlists as Plex has them now; the others aren't read. A changed playlist keeps
        its row: its Restore needs it."""

        del query
        receipts = _open_receipts(service)
        rows: list[ToolRow] = []
        for key in keys:
            if is_cancelled():
                break
            item = self._playlists[key]
            progress(len(rows), len(keys), msg.PLEX_REPEATS_READING(title=item["title"]))
            rows.append(self._read(service, item, restorable=key in receipts))
        return rows

    @staticmethod
    def _read(service: Any, item: Mapping[str, Any], *, restorable: bool) -> ToolRow:
        key, title = item["rating_key"], item["title"]
        payload: dict[str, Any] = {"restorable": restorable}
        left_out = ""
        try:
            result = service.invoke(f"{_OPERATIONS}.preview", {"playlist_key": key})
        except (PlexIntegrationError, ValueError) as error:
            payload |= {"unread": str(error), "blocked": ""}
            left_out = msg.PLEX_REPEATS_UNREAD()
            count = item["leaf_count"]
            tracks = "" if count is None else display_number(count)
            repeats, after = "", left_out
        else:
            payload |= _summary(result)
            total, removed = payload["total"], payload["repeats"]
            tracks = display_number(total)
            repeats = display_number(removed) if removed else msg.PLEX_REPEATS_NO_REPEATS()
            after = msg.PLEX_REPEATS_LEAVES(n=total - removed) if removed else ""
            if restorable and not removed:
                after = msg.PLEX_REPEATS_RESTORABLE()
        return ToolRow(
            key,
            (title, tracks, repeats, after),
            "",
            # 0.9.8: one playlist is ticked to change; the others wait for no choice.
            starts_unchecked=True,
            selectable=bool(payload.get("repeats")),
            tooltip=title,
            payload=payload,
            left_out=left_out,
            unread="unread" in payload,
        )

    def apply_blocker(self, rows: Sequence[ToolRow], total: int) -> str:
        """Removing waits for the test on this server, whichever playlist is ticked."""

        del rows, total
        return ""

    def proposal(self, row: ToolRow) -> object:
        """What a tick stands for: the entries that go, not whether the server is ready."""

        payload = mapping(row.payload)
        return {key: value for key, value in payload.items() if key not in _READINESS}

    def found_in(self, rows: Sequence[ToolRow]) -> int:
        return sum(row.selectable for row in rows)

    def found_text(self, found: int) -> str:
        if found:
            return msg.PLEX_REPEATS_FOUND(n=found)
        return (msg.PLEX_REPEATS_NONE if self._playlists else msg.PLEX_REPEATS_NO_PLAYLIST)()

    def why(self, row: ToolRow) -> Why:
        item = mapping(row.payload)
        technical = ((msg.PLEX_REPEATS_KEY(), row.key),)
        if unread := item.get("unread"):
            text = msg.PLEX_REPEATS_WHY_UNREAD(reason=str(unread))
            return Why(row.cells[0], text=text, technical=technical)
        repeats = int(item["repeats"])
        restore = msg.PLEX_REPEATS_WHY_RESTORE() if item.get("restorable") else ""
        if not repeats:
            text = restore or msg.PLEX_REPEATS_WHY_NONE()
            return Why(row.cells[0], text=text, technical=technical)
        more = int(item["repeated_tracks"]) - len(item["tracks"])
        facts = [
            (
                track,
                (msg.PLEX_REPEATS_KEEPS if len(removed) == 1 else msg.PLEX_REPEATS_OTHER_PLACES)(
                    kept=str(kept),
                    removed=", ".join(str(position) for position in removed),
                ),
            )
            for track, kept, removed in item["tracks"]
        ]
        if more > 0:
            facts.append((msg.PLEX_REPEATS_MORE(n=more), msg.PLEX_REPEATS_MORE_WHERE()))
        keeps = (
            msg.PLEX_REPEATS_NOTE_LAST if item["keep"] == "last" else msg.PLEX_REPEATS_NOTE_FIRST
        )
        # A passed test ends only the wait for the test: a list that is too long stays blocked.
        tested = item.get("untested") and not self._waits
        blocked = "" if tested else str(item["blocked"])
        return Why(
            row.cells[0],
            text=" ".join(filter(None, (msg.PLEX_REPEATS_WHY(n=repeats), restore))),
            facts=tuple(facts),
            note=" ".join(filter(None, (blocked, keeps()))),
            technical=technical,
        )

    def preview(self, service: Any, rows: Sequence[ToolRow]) -> PreviewOutcome:
        if len(rows) != 1:
            return PreviewOutcome(None, 0, msg.PLEX_REPEATS_ONE())
        key = rows[0].key
        result = service.invoke(f"{_OPERATIONS}.preview", {"playlist_key": key})
        title = result["playlist"]["title"]
        changes, details = _removal_review(result)
        lines = details
        if viewing_draft():
            with using_catalog(load_catalog("en")):
                _, lines = _removal_review(result)
        test = None
        if changes and result.get("reason") == UNVERIFIED:
            test = self.run_action(service, "verify", rows, {})
            if not isinstance(test, PreviewOutcome) or test.spec is None:
                return PreviewOutcome(None, 0, test.message)
        elif not result["removal_available"]:
            message = _blocked(result) if changes else msg.PLEX_REPEATS_CHANGED()
            return PreviewOutcome(None, 0, message, lines=tuple(lines))
        count = len(changes)
        spec = WriteConfirmationSpec(
            title=msg.TOOL_REPEAT_REMOVE(n=count, quantity=str(count)),
            summary=(
                msg.PLEX_REPEATS_TEST_INFO() + " " + msg.PLEX_REPEATS_TEST_FIRST() + " "
                if test
                else ""
            )
            + msg.TOOL_REPEAT_SUMMARY(title=title),
            rows=tuple(changes),
            steps=(msg.TOOL_REPEAT_VERIFY(),),
            reversibility=msg.TOOL_REPEAT_REVERSIBLE(),
            eyebrow=msg.TOOL_REPEAT_CHANGES(),
            scope=title,
            kind="remove",
            extra_details="\n".join(details),
            extra_details_name=msg.TOOL_REPEAT_ORDER(),
        )
        return PreviewOutcome(
            spec,
            count,
            msg.TOOL_REPEAT_REVIEW(),
            context=(key, result.get("plan_id"), title, test, result),
            lines=tuple(lines),
        )

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        return self.apply_with_stop(service, preview, progress, lambda: False)

    def apply_with_stop(
        self,
        service: Any,
        preview: PreviewOutcome,
        progress: Progress,
        is_cancelled: Callable[[], bool],
    ) -> ApplyOutcome:
        key, plan_id, title, test, reviewed = preview.context
        request = {"playlist_key": key}
        if test is not None:
            if is_cancelled():
                return ApplyOutcome(msg.PLEX_REPEATS_STOPPED(), None, not_reached=(key,))
            tested = self.apply_action(service, "verify", test, progress)
            if tested.problems or is_cancelled():
                return tested
            current = service.invoke(f"{_OPERATIONS}.preview", request)
            fields = ("review_id", "playlist", "before", "after", "keep", "decisions")
            if not current["removal_available"] or any(
                current.get(f) != reviewed.get(f) for f in fields
            ):
                return replace(
                    tested,
                    message=msg.PLEX_REPEATS_CHANGED(),
                    problems=(msg.PLEX_REPEATS_CHANGED(),),
                )
            plan_id = current["plan_id"]
        progress(0, 1, "Checking the reviewed Plex playlist")
        decision = service.invoke(f"{_OPERATIONS}.prepare", {**request, "plan_id": plan_id})
        result = service.execute_plex_playlist_repeats(
            key, decision["confirmation_id"], progress=progress, is_cancelled=is_cancelled
        )
        removed = int(result.get("removed_count", 0))
        unproven = result.get("status") == "interrupted"
        stopped = result.get("status") == "stopped"
        said = [msg.PLEX_REPEATS_DONE(n=removed, title=title)] if removed or unproven else []
        if stopped:
            said.append(msg.PLEX_REPEATS_STOPPED())
        reason = str(result.get("reason") or "")
        if result.get("change_id"):
            self._in_bar = key
            self._last_change = result["change_id"]
        return ApplyOutcome(
            " ".join(said),
            result.get("change_id"),
            removed,
            (msg.PLEX_REPEATS_UNPROVEN(),) if unproven else (),
            lines=(
                f"Removed {plural(removed, 'repeated entry', 'repeated entries')}: {title}",
                *((reason,) if reason else ()),
            ),
            context=(key, title),
            # The row is never done: it stays for Restore, and a stop leaves repeats in it. Its
            # tick stays only when the stop came before the first entry.
            written=(),
            left_out={key: msg.PLEX_REPEATS_STOPPED()} if stopped else {},
            not_reached=(key,) if stopped and not removed else (),
        )

    def undo_row(self, outcome: ApplyOutcome) -> tuple[str, str] | None:
        """History needs selection. The just-confirmed change can leave the filtered list."""
        if self._last_change and outcome.undo_operation_id == self._last_change:
            return None
        return self._target(outcome)

    @staticmethod
    def _target(outcome: ApplyOutcome) -> tuple[str, str] | None:
        context = outcome.context
        if isinstance(context, tuple) and len(context) == 2 and context[0]:
            return str(context[0]), str(context[1])
        return None

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        row = self._target(outcome)
        title = row[1] if row is not None else str(outcome.context)
        return repeats_question(title)

    def undo(self, service: Any, operation_id: str) -> ActionOutcome:
        said = self._restore(service, operation_id)
        self._in_bar = ""
        self._last_change = None
        return ActionOutcome(said, recheck=True)

    @staticmethod
    def _restore(service: Any, change_id: str) -> str:
        return repeats_answer(service.invoke(f"{_OPERATIONS}.undo", {"change_id": change_id}))

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        del service, row, value
        return ""  # nothing here is chosen by hand

    def run_action(
        self, service: Any, key: str, rows: Sequence[ToolRow], _query: Mapping[str, Any]
    ) -> ActionOutcome | PreviewOutcome:
        playlist_key = rows[0].key
        if key == _RESTORE:
            receipt = _open_receipts(service).get(playlist_key)
            if receipt is None:
                return PreviewOutcome(None, 0, msg.PLEX_REPEATS_CHANGED())
            return PreviewOutcome(
                self.undo_spec(receipt), 1, "", context=str(receipt.undo_operation_id)
            )
        request = {"playlist_key": playlist_key}
        if key == "ordered_audit":
            result = service.invoke(f"{_OPERATIONS}.audit", request)
            entries = result["entries"]
            repeated_keys = {group["rating_key"] for group in result["repeat_groups"]}
            lines = tuple(
                f"{_position(item, len(entries))} · {_track(item)} · {_entry_ids(item)}"
                + (" · Repeated track" if item["rating_key"] in repeated_keys else "")
                for item in entries
            )
            return ActionOutcome(f"Read {len(entries):,} Plex playlist entries in order.", lines)
        result = service.invoke(f"{_OPERATIONS}.verify.preview", request)
        if blocked := result.get("write_blocked_reason"):
            return PreviewOutcome(None, 0, str(blocked), lines=tuple(result["actions"]))
        tracks = result["tracks"]
        spec = WriteConfirmationSpec(
            title=msg.PLEX_REPEATS_CHECK(),
            summary=msg.PLEX_REPEATS_TEST_INFO(),
            steps=(),
            rows=tuple(
                ChangeRow(
                    _track(track),
                    msg.TOOL_REPEAT_SOURCE(),
                    _position(track, result["source_entry_count"]),
                    msg.TOOL_REPEAT_TESTED() if index == 0 else msg.TOOL_REPEAT_COMPARISON(),
                )
                for index, track in enumerate(tracks)
            ),
            kind="change",
            unchanged=(msg.PLEX_REPEATS_TEST_LEAVES(),),
        )
        return PreviewOutcome(
            spec,
            1,
            msg.TOOL_REPEAT_SCRATCH_REVIEW(),
            context=(playlist_key, result["confirmation_id"]),
            lines=tuple(result["actions"]),
        )

    def apply_action(
        self, service: Any, action: str, preview: PreviewOutcome, progress: Progress
    ) -> ApplyOutcome:
        if action == _RESTORE:
            progress(0, 1, self.undo_progress)
            return ApplyOutcome(self._restore(service, preview.context), None, 1, written=())
        key, confirmation_id = preview.context
        progress(0, 1, msg.PLEX_REPEATS_TEST_PROGRESS())
        result = service.invoke(
            f"{_OPERATIONS}.verify.execute",
            {"playlist_key": key, "confirmation_id": confirmation_id},
        )
        # The playlist itself was only read: it keeps its row and its tick.
        untouched = ApplyOutcome("", None, written=(), not_reached=(key,))
        if result["status"] == "verified":
            self._waits = False
            return replace(
                untouched,
                message=msg.PLEX_REPEATS_VERIFIED(),
                lines=("Plex verified exact restoration and deleted the scratch playlist.",),
            )
        attention = (
            f"Check the scratch playlist in Plex by title {result['scratch_title']}."
            if not result.get("scratch_deleted")
            else "Plex deleted the scratch playlist."
        )
        return replace(
            untouched, message="Plex did not verify repeat restoration.", problems=(attention,)
        )
