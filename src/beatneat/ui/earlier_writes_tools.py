"""Tools > Tags and names > Credits and Copied comments: two repairs of what older writes did.

* **Credits** (``library.credits``): until 0.7.54 a write could drop credits or join several into
  one. Where something of the file from before the write is left, this tool writes them back.
* **Copied comments** (``library.comment_frames``, "Comment frames" until 0.9.8): until 0.7.56 a
  write saved the old-style comment (ID3v1) as a second comment. This tool removes the copy.

Both read the files BeatNeat wrote and are ``WrittenFilesTool`` (``whole_check_tool.py`` has what
Release IDs does the same way):

* **Check** runs the audit over the whole scope (``whole``): every file BeatNeat wrote, or those
  in one folder. It only reads, and it can be paused.
* **Apply** plans the ticked files with ``.repair.preview``, asks once, and writes them with
  ``.repair.execute`` (at most ``MAX_FILES`` at a time). **Undo** is ``.repair.undo``.

0.9.9: moved to the redesigned page (``page_style = "scope"``) as Release IDs was.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import Path, PureWindowsPath
from typing import Any, Final

from beatneat.application.comment_frames import STATUSES as COMMENT_STATUSES
from beatneat.application.credits_audit import STATUSES as CREDIT_STATUSES
from beatneat.audio.id3_writer import COPIED_V1_COMMENT_KEY
from beatneat.messages import Message
from beatneat.ui import review_messages as words
from beatneat.ui.credit_details import field_label, refusal_text
from beatneat.ui.named_files import NAMED, files_text, why_answer, with_all
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import entries, mapping, plural, status_note
from beatneat.ui.tool_left_open import CHANGED, SETTING
from beatneat.ui.tool_model import AuditOutcome, Change, ToolFilter, ToolRow, Why
from beatneat.ui.whole_check_tool import (
    NO_PROOF,
    WholeCheckTool,
    left_out_badge,
    why_left_out,
)
from beatneat.ui.write_confirmation import ChangeRow
from beatneat.ui.write_results import failed_unchanged, files_in_doubt

# A value of a file, its name on the page, now and after.
type _Named = tuple[str, Change]


def _written_on(value: object) -> date | None:
    """The day of a write, in local time."""

    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    return aware.astimezone().date()


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def _values(value: object) -> list[str]:
    return [str(entry) for entry in value if str(entry)] if isinstance(value, (list, tuple)) else []


def _change(before: object, after: object) -> Change:
    """Several values side by side ("Ann · Bob"), so that two are not one joined value."""

    return Change(" · ".join(_values(before)), " · ".join(_values(after)) or None)


def _pairs(value: object) -> list[tuple[str, str]]:
    return [
        (str(entry[0]), str(entry[1]))
        for entry in (value if isinstance(value, (list, tuple)) else ())
        if isinstance(entry, (list, tuple)) and len(entry) == 2
    ]


class WrittenFilesTool(WholeCheckTool):
    """What the two tools share: the chips and their counts, the pane and the confirmation."""

    subtitle = ""
    start_text = ""
    # The chips above the results: value, words. The first holds the files a repair changes.
    chips: tuple[tuple[str, Message], ...] = ()
    done_words: Message
    confirm_words: Message

    def _counts(self, summary: Mapping[str, Any]) -> dict[str, int]:
        """How many files each chip holds, of every file read."""

        raise NotImplementedError

    def _chip(self, item: Mapping[str, Any]) -> str:
        """The chip of a file."""

        raise NotImplementedError

    # The chip of the files nothing tells anything about.
    no_proof_chip = ""

    def _unsolved(self, summary: Mapping[str, Any], counts: Mapping[str, int]) -> dict[str, int]:
        """The files that are not right and that a repair leaves as they are, by reason. One the
        page has no words for says only that they can't be put right here."""

        raise NotImplementedError

    def _is_unsolved(self, item: Mapping[str, Any]) -> bool:
        """Whether ``_unsolved`` counts this file."""

        raise NotImplementedError

    def _named(self, changes: Sequence[Mapping[str, Any]]) -> list[_Named]:
        """The planned changes with the names a person knows, for the pane and the question."""

        raise NotImplementedError

    # Scope and check ---------------------------------------------------------------------------

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        offset: int = 0,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        result = self._check(service, progress, is_cancelled, offset=offset, query=query)
        summary = mapping(result.get("summary"))
        counts = self._counts(summary)
        return self._outcome(
            service,
            result,
            self._ticked([self._row(item) for item in self._items(result)], result),
            query,
            found=counts[self.chips[0][0]],
            counts=counts,
            # What somebody changed and a scan has seen since is no open question.
            unread={
                CHANGED: int(mapping(summary.get("by_status")).get("changed_since_scan") or 0),
                NO_PROOF: counts[self.no_proof_chip],
            },
            unsolved=self._unsolved(summary, counts),
        )

    def found_in(self, rows: Sequence[ToolRow]) -> int:
        return sum(row.selectable for row in rows)

    # Results -----------------------------------------------------------------------------------

    def _cell(self, item: Mapping[str, Any]) -> str:
        """The second column of a file."""

        raise NotImplementedError

    def _row(self, item: Mapping[str, Any]) -> ToolRow:
        path = str(item.get("path") or "")
        return ToolRow(
            key=path,
            cells=(PureWindowsPath(path).name, self._cell(item)),
            why="",
            selectable=bool(item.get("repairable")),
            tooltip=path,
            payload=item,
            left_out=left_out_badge(item),
            unread=item.get("status") == "changed_since_scan"
            or self._chip(item) in {"unreadable", self.no_proof_chip},
            unsolved=self._is_unsolved(item),
        )

    def _reason(self, item: Mapping[str, Any]) -> str:
        raise NotImplementedError

    # The chip of the files that are right.
    right_chip = "right"

    def _is_right(self, row: ToolRow) -> bool:
        return self._chip(mapping(row.payload)) == self.right_chip

    def why(self, row: ToolRow) -> Why:
        item = mapping(row.payload)
        if row.answer and not item:
            return self._why_answer(row)
        evidence = mapping(item.get("evidence"))
        technical = [
            (label(), text)
            for label, value in (
                (words.CREDITS_COMPARED, evidence.get("path")),
                (words.RELEASE_IDS_OPERATION, evidence.get("operation_id")),
            )
            if (text := str(value or ""))
        ]
        return Why(
            title=row.cells[0],
            path=row.key,
            text=why_left_out(item) or self._reason(item),
            changes=tuple(self._detail(item)),
            technical=tuple(technical),
        )

    def _detail(self, item: Mapping[str, Any]) -> list[_Named]:
        return self._named(entries(mapping(item.get("planned")).get("changes")))

    # Apply and Undo ----------------------------------------------------------------------------

    def _done_text(self, count: int, result: Mapping[str, Any]) -> str:
        del result
        return self.done_words(n=count)

    def _summary(self, count: int) -> str:
        return self.confirm_words(n=count)

    def _confirm_rows(self, files: Sequence[Mapping[str, Any]]) -> tuple[ChangeRow, ...]:
        named = [
            {
                **item,
                "changes": [
                    {"label": label, "before": change.now or None, "after": change.after}
                    for label, change in self._named(entries(item.get("changes")))
                ],
            }
            for item in files
        ]
        return super()._confirm_rows(named)

    def _refused_problems(self, refused: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
        lines = [
            words.COVERS_CREDIT_LEFT_OUT(
                name=PureWindowsPath(str(item.get("path") or "")).name
                or words.COVERS_CREDIT_ONE_FILE(),
                why=str(item.get("message") or "") or refusal_text(item, display=True),
            )
            for item in refused[:20]
        ]
        if len(refused) > 20:
            lines.append(words.COVERS_CREDIT_MORE(n=len(refused) - 20))
        return tuple(lines)

    def _apply_lines(self, result: Mapping[str, Any]) -> tuple[str, ...]:
        """Every written, failed, isolated, refused or not written file, for the list of steps."""

        isolated = entries(result.get("isolated_failures"))
        not_written = entries(result.get("not_written"))
        undo = mapping(result.get("undo"))
        failed, doubt = failed_unchanged(result), files_in_doubt(result)
        lines = [
            f"Repaired {plural(int(result.get('file_count') or 0), 'file')} · "
            + (f"{doubt:,} may have changed · " if doubt else "")
            + (f"{failed:,} failed (left unchanged) · " if failed or not doubt else "")
            + f"{plural(len(isolated), 'isolated failure')} · {len(not_written):,} not written"
            f"{status_note(result.get('status'))}"
        ]
        if result.get("message"):
            lines.append(f"  {result.get('message')}")
        for item in entries(result.get("files")):
            lines.append(
                f"  {item.get('path')}: {plural(len(item.get('changes') or []), 'change')}"
            )
        for name, items in (
            ("failed", entries(result.get("failed_files"))),
            ("not written", not_written),
            ("refused", entries(result.get("refused"))),
        ):
            lines.extend(
                f"  {name}, may have changed: {item.get('path')} · {item.get('message')}"
                if item.get("recovery_required")
                else f"  {name}: {item.get('path')} · {refusal_text(item)} · {item.get('message')}"
                for item in items
            )
        for item in isolated:
            lines.append(
                f"  isolated failure (round {item.get('round')}): {item.get('path')} · "
                f"{refusal_text(item)} · "
                f"{plural(int(item.get('files_restored') or 0), 'file')} restored"
            )
        available = bool(undo.get("available") and undo.get("operation_id"))
        if not available and result.get("file_count"):
            lines.append(f"  Undo is not available. {undo.get('note') or ''}".rstrip())
        return tuple(lines)


def _filters(
    chips: Sequence[tuple[str, Message]], chip: Callable[[Mapping[str, Any]], str]
) -> tuple[ToolFilter, ...]:
    """The folder in the Scope part and the chips above the results."""

    return (
        ToolFilter(
            "folder",
            words.RELEASE_IDS_LOOK_IN.text,
            placeholder=words.RELEASE_IDS_LOOK_IN_HINT.text,
            tooltip=words.RELEASE_IDS_LOOK_IN_TIP.text,
            browse="folder",
        ),
        ToolFilter(
            "show",
            words.RELEASE_IDS_SHOW.text,
            kind="chips",
            choices=with_all([(label.text, value) for value, label in chips]),
            match=lambda row, value: bool(row.payload) and chip(mapping(row.payload)) == value,
            named=NAMED,
        ),
    )


# Credits -----------------------------------------------------------------------------------------

_LOST: Final = "lost"
_CREDIT_CHIPS: Final[tuple[tuple[str, Message], ...]] = (
    (_LOST, words.CREDITS_LOST),
    ("beyond", words.CREDITS_BEYOND),
    ("unknown", words.CREDITS_UNKNOWN),
    ("changed", words.RELEASE_IDS_CHANGED),
    ("unreadable", words.RELEASE_IDS_UNREADABLE),
    ("right", words.RELEASE_IDS_RIGHT),
)
_CREDIT_CHIP_OF: Final = {
    "lost": _LOST,
    "unverifiable": "unknown",
    "changed_since_scan": "changed",
    "changed_since_write": "changed",
    "unreadable": "unreadable",
    "ok": "right",
}
_SOURCES: Final[Mapping[str, Message]] = {
    "journal_before_state": words.CREDITS_FROM_RECORD,
    "retained_backup": words.CREDITS_FROM_BACKUP,
    "byte_identical_copy": words.CREDITS_FROM_COPY,
}
# Text frames whose several values an old save joined with "/", and the old-style comment.
_FRAMES: Final[Mapping[str, Message]] = {
    "TCON": words.CREDITS_NAME_GENRES,
    "ID3v1:comment": words.CREDITS_NAME_OLD_COMMENT,
    "TPE3": words.CREDITS_NAME_CONDUCTOR,
    "TPE4": words.CREDITS_NAME_REMIXER,
    "TEXT": words.CREDITS_NAME_LYRICIST,
    "TLAN": words.CREDITS_NAME_LANGUAGE,
    "TMOO": words.CREDITS_NAME_MOOD,
    "TIT1": words.CREDITS_NAME_GROUPING,
}
_LEFT: Final[Mapping[str, Message]] = {
    "joined_frame_not_writable": words.CREDITS_LEFT_JOINED,
    "joined_frame_not_representable": words.CREDITS_LEFT_SIGNS,
    "genre_values_not_writable": words.CREDITS_LEFT_GENRES,
    "genre_values_translated": words.CREDITS_LEFT_GENRES,
    "genre_values_not_representable": words.CREDITS_LEFT_GENRES,
    "genre_values_joined": words.CREDITS_LEFT_GENRES_OFF,
    "id3v1_comment": words.CREDITS_LEFT_COMMENT_OFF,
    "id3v1_comment_not_writable": words.CREDITS_LEFT_COMMENT,
    "id3v1_trailer_missing": words.CREDITS_LEFT_NO_OLD_TAG,
}


def _credit_chip(item: Mapping[str, Any]) -> str:
    """The chip of a file. One that holds every credit but lost something the repair leaves as it
    is stands apart from those that are right."""

    status = str(item.get("status") or "")
    if status == "ok" and item.get("not_repaired"):
        return "beyond"
    return _CREDIT_CHIP_OF.get(status, "unreadable")


def _frame_name(key: str) -> str:
    """A value of a file by the name a person knows; "ISRC" and a custom field name themselves."""

    if label := _FRAMES.get(key):
        return label()
    if key == "TSRC":
        return "ISRC"
    frame, _separator, name = key.partition(":")
    if frame == "TXXX" and name:
        return name
    if frame == "COMM":
        return words.CREDITS_NAME_COMMENT()
    return words.CREDITS_NAME_TAG(name=key)


def _roles(change: Mapping[str, Any]) -> list[tuple[str, list[str], list[str]]]:
    """The roles of an involved-people list that change: the people now and after."""

    before, after = _pairs(change.get("before")), _pairs(change.get("after"))
    names: dict[str, str] = {}
    for role, _person in (*after, *before):
        names.setdefault(role.strip().casefold(), role.strip())
    found = []
    for key, name in names.items():
        now = [person for role, person in before if role.strip().casefold() == key]
        then = [person for role, person in after if role.strip().casefold() == key]
        if now != then:
            found.append((name, now, then))
    return found


def _role_name(role: str) -> str:
    return field_label("producer") if role.casefold() == "producer" else role


class CreditsTool(WrittenFilesTool):
    key = "credits"
    name = "Credits"
    subtitle = words.CREDITS_SUBTITLE.text
    description = words.CREDITS_START.text
    start_text = words.CREDITS_START.text
    help_topic = "tool-credits"
    columns = (words.RELEASE_IDS_FILE.text, words.CREDITS_BRINGS.text)
    change_column = words.CREDITS_BRINGS.text
    repair_noun = words.TOOL_ADAPTER_UNDO_NOUN_CREDITS
    statuses = CREDIT_STATUSES
    chips = _CREDIT_CHIPS
    filters = _filters(_CREDIT_CHIPS, _credit_chip)
    found_words = words.CREDITS_FOUND
    none_words = words.CREDITS_NONE
    no_proof_chip = "unknown"
    done_words = words.CREDITS_DONE
    confirm_words = words.CREDITS_CONFIRM

    def _read(self, service: Any) -> Callable[..., Any]:
        return service.audit_credits  # type: ignore[no-any-return]

    def _counts(self, summary: Mapping[str, Any]) -> dict[str, int]:
        by_status = mapping(summary.get("by_status"))
        counts = dict.fromkeys(_CREDIT_CHIP_OF.values(), 0)
        for status, chip in _CREDIT_CHIP_OF.items():
            counts[chip] += int(by_status.get(status) or 0)
        beyond = int(summary.get("beyond_repair") or 0)
        return {**counts, "beyond": beyond, "right": counts["right"] - beyond}

    def _chip(self, item: Mapping[str, Any]) -> str:
        return _credit_chip(item)

    def _unsolved(self, summary: Mapping[str, Any], counts: Mapping[str, int]) -> dict[str, int]:
        return {"beyond": counts["beyond"]}

    def _is_unsolved(self, item: Mapping[str, Any]) -> bool:
        return _credit_chip(item) == "beyond"

    def _cell(self, item: Mapping[str, Any]) -> str:
        """What a repair brings back, in a few words: "2 producers, composer, label"."""

        chip = _credit_chip(item)
        if chip == "beyond":
            return words.CREDITS_CANNOT()
        if chip == "unknown":
            return words.CREDITS_CANNOT_TELL()
        if chip != _LOST:
            return words.RELEASE_IDS_NO_CHANGE()
        parts: list[str] = []
        for change in entries(mapping(item.get("planned")).get("changes")):
            field = str(change.get("field"))
            if field == "involved_people":
                roles = _roles(change)
                producers = [then for name, _now, then in roles if name.casefold() == "producer"]
                others = [name for name, _now, _then in roles if name.casefold() != "producer"]
                parts.extend(words.CREDITS_PRODUCERS(n=len(then)) for then in producers if then)
                parts.extend(others if len(others) < 3 else [words.CREDITS_ROLES(n=len(others))])
            elif field == "producer":
                parts.append(words.CREDITS_PRODUCERS(n=len(_values(change.get("after")))))
            elif field in {"composer", "publisher"}:
                parts.append(field_label(field))
            else:
                parts.append(_frame_name(field))
        return _capital(", ".join(dict.fromkeys(parts)))

    def _named(self, changes: Sequence[Mapping[str, Any]]) -> list[_Named]:
        named: list[_Named] = []
        for change in changes:
            field = str(change.get("field"))
            if field == "involved_people":
                named.extend(
                    (_capital(_role_name(name)), _change(now, then))
                    for name, now, then in _roles(change)
                )
                continue
            known = field in {"producer", "composer", "publisher"}
            label = field_label(field) if known else _frame_name(field)
            named.append((_capital(label), _change(change.get("before"), change.get("after"))))
        return named

    def _reason(self, item: Mapping[str, Any]) -> str:
        chip = _credit_chip(item)
        said: list[str] = []
        if chip == _LOST:
            said.append(words.CREDITS_WHY_LOST())
            evidence = mapping(item.get("evidence"))
            source = _SOURCES.get(str(evidence.get("kind")))
            day = _written_on(evidence.get("occurred_at"))
            if source is not None and day is not None:
                said.append(source(date=day))
            if mapping(item.get("comparison")).get("producer_changed_by_an_approved_write"):
                said.append(words.CREDITS_PRODUCER_STAYS())
        elif chip == "unknown":
            said.append(words.CREDITS_WHY_UNKNOWN())
            if item.get("probable_collapse"):
                said.append(words.CREDITS_WHY_JOINED())
        elif chip == "changed":
            unseen = item.get("status") == "changed_since_scan"
            said.append((words.CREDITS_WHY_CHANGED_NOW if unseen else words.CREDITS_WHY_CHANGED)())
        elif chip == "unreadable":
            said.append(words.RELEASE_IDS_WHY_UNREADABLE())
        elif mapping(item.get("comparison")).get("producer_changed_by_an_approved_write"):
            said.append(words.CREDITS_WHY_RIGHT_PRODUCER())
        else:
            said.append(words.CREDITS_WHY_RIGHT())
        left = (
            _LEFT.get(str(code), words.CREDITS_LEFT_OTHER)()
            for code in item.get("not_repaired") or ()
        )
        return " ".join((*said, *dict.fromkeys(left)))

    def _preview_call(
        self, service: Any, paths: list[Path], query: Mapping[str, Any] | None = None
    ) -> Any:
        return service.preview_credits_repair(paths=paths)

    def _execute_call(
        self,
        service: Any,
        confirmation_id: str,
        paths: list[Path],
        progress: Progress,
        query: Mapping[str, Any] | None = None,
    ) -> Any:
        return service.execute_credits_repair(
            confirmation_id=confirmation_id, paths=paths, progress=progress
        )

    def _undo_call(self, service: Any, operation_id: str) -> Any:
        return service.undo_credits_repair(operation_id)


# Copied comments ---------------------------------------------------------------------------------

_COPIED: Final = "copied"
_COMMENT_CHIPS: Final[tuple[tuple[str, Message], ...]] = (
    (_COPIED, words.COPIED_COMMENTS_COPIED),
    ("unproven", words.COPIED_COMMENTS_UNPROVEN),
    ("kept", words.COPIED_COMMENTS_KEPT),
    ("changed", words.RELEASE_IDS_CHANGED),
    ("unreadable", words.RELEASE_IDS_UNREADABLE),
)
# Why a comment is no copy of the old-style one: it is the person's own.
_NO_COPY: Final[Mapping[str, Message]] = {
    "different_comment": words.COPIED_COMMENTS_WHY_DIFFERENT,
    "not_a_copied_comment": words.COPIED_COMMENTS_WHY_NO_COPY,
}
_SETTING_OFF: Final = "trailer_comment_emptied"
_ONLY_ONE: Final[Mapping[str, Message]] = {
    _SETTING_OFF: words.COPIED_COMMENTS_WHY_ONLY_OFF,
    "id3v1_trailer_missing": words.COPIED_COMMENTS_WHY_ONLY,
    "id3v1_comment_not_writable": words.COPIED_COMMENTS_WHY_ONLY,
}


def _comment_chip(item: Mapping[str, Any]) -> str:
    status = str(item.get("status") or "")
    if status == "copied":
        return _COPIED if item.get("repairable") else "kept"
    if status == "already_present" or str(item.get("reason")) in _NO_COPY:
        return "kept"
    if status in {"changed_since_scan", "changed_since_write"}:
        return "changed"
    return "unproven" if status == "unproven" else "unreadable"


def _quoted(value: object) -> str:
    text = str(value or "")
    return words.COPIED_COMMENTS_QUOTED(comment=text) if text else ""


class CommentFramesTool(WrittenFilesTool):
    """Copied comments; the key and the operations keep the name Comment frames."""

    key = "comment_frames"
    name = words.COPIED_COMMENTS_NAME.text
    subtitle = words.COPIED_COMMENTS_SUBTITLE.text
    description = words.COPIED_COMMENTS_START.text
    start_text = words.COPIED_COMMENTS_START.text
    help_topic = "tool-comment-frames"
    # A file without a copied comment has no line in the answer. One that can't be read has.
    recheck_names_all = False
    columns = (words.RELEASE_IDS_FILE.text, words.COPIED_COMMENTS_COLUMN.text)
    change_column = words.COPIED_COMMENTS_COLUMN.text
    repair_noun = words.COPIED_COMMENTS_UNDO_NOUN
    statuses = COMMENT_STATUSES
    # A comment of the person's own is listed with its words, and it is right as it is.
    right_chip = ""
    unlisted = None
    chips = _COMMENT_CHIPS
    filters = _filters(_COMMENT_CHIPS, _comment_chip)
    found_words = words.COPIED_COMMENTS_FOUND
    none_words = words.COPIED_COMMENTS_NONE
    no_proof_chip = "unproven"
    done_words = words.COPIED_COMMENTS_DONE
    confirm_words = words.COPIED_COMMENTS_CONFIRM

    def answers_text(self, rows: Sequence[ToolRow], _counts: Mapping[str, int]) -> str:
        if rows and rows[0].answer == "other":
            return super().answers_text(rows, _counts)
        return files_text(rows)

    def _why_answer(self, row: ToolRow) -> Why:
        if row.answer == "other":
            return super()._why_answer(row)
        return why_answer(row, words.COPIED_COMMENTS_WHY_RIGHT())

    def _read(self, service: Any) -> Callable[..., Any]:
        return service.audit_comment_frames  # type: ignore[no-any-return]

    def _counts(self, summary: Mapping[str, Any]) -> dict[str, int]:
        by_status = mapping(summary.get("by_status"))
        by_reason = mapping(summary.get("by_reason"))

        def files(status: str) -> int:
            return int(by_status.get(status) or 0)

        copied = int(summary.get("repairable") or 0)
        own = sum(int(by_reason.get(reason) or 0) for reason in _NO_COPY)
        return {
            _COPIED: copied,
            "unproven": files("unproven") - own,
            "kept": files("already_present") + own + files("copied") - copied,
            "changed": files("changed_since_scan") + files("changed_since_write"),
            "unreadable": files("unreadable"),
        }

    def _chip(self, item: Mapping[str, Any]) -> str:
        return _comment_chip(item)

    def _unsolved(self, summary: Mapping[str, Any], counts: Mapping[str, int]) -> dict[str, int]:
        """The copies whose old-style comment a save emptied, while the setting that puts it back
        is off. Another copy that stays is the only comment its file had."""

        off = mapping(summary.get("not_repaired")).get(_SETTING_OFF)
        return {SETTING: int(off or 0)}

    def _is_unsolved(self, item: Mapping[str, Any]) -> bool:
        return _SETTING_OFF in (item.get("not_repaired") or ())

    def _cell(self, item: Mapping[str, Any]) -> str:
        return _quoted(mapping(item.get("frame")).get("value"))

    def _named(self, changes: Sequence[Mapping[str, Any]]) -> list[_Named]:
        """The copy goes; an old-style comment that a write emptied comes back."""

        return [
            (
                _capital(words.CREDITS_NAME_OLD_COMMENT())
                if str(change.get("field")).startswith("ID3v1")
                else words.COPIED_COMMENTS_COLUMN(),
                _change(change.get("before"), change.get("after")),
            )
            for change in changes
        ]

    def _shown_changes(self, row: ToolRow) -> list[Mapping[str, Any]]:
        planned = mapping(mapping(row.payload).get("planned"))
        changes: list[Mapping[str, Any]] = [
            {"field": COPIED_V1_COMMENT_KEY, "before": [planned.get("value")], "after": []}
        ]
        if (restored := planned.get("restore_trailer_comment")) is not None:
            changes.append({"field": "ID3v1:comment", "before": [], "after": [restored]})
        return changes

    def _detail(self, item: Mapping[str, Any]) -> list[_Named]:
        planned = mapping(item.get("planned"))
        value = str(planned.get("value") or "")
        if not value:
            return []
        if restored := str(planned.get("restore_trailer_comment") or ""):
            return [
                (words.COPIED_COMMENTS_COLUMN(), Change(_quoted(value), None)),
                (_capital(words.CREDITS_NAME_OLD_COMMENT()), Change("", _quoted(restored))),
            ]
        twice = words.COPIED_COMMENTS_TWICE(comment=value)
        return [(words.COPIED_COMMENTS_COMMENT(), Change(twice, _quoted(value)))]

    def _reason(self, item: Mapping[str, Any]) -> str:
        status = str(item.get("status") or "")
        if status == "changed_since_scan":
            return words.CREDITS_WHY_CHANGED_NOW()
        if status == "changed_since_write":
            return words.CREDITS_WHY_CHANGED()
        if status == "already_present":
            return words.COPIED_COMMENTS_WHY_YOURS()
        if status == "unproven":
            reason = str(item.get("reason") or "")
            if own := _NO_COPY.get(reason):
                return own()
            if reason == "ambiguous_evidence":
                return words.COPIED_COMMENTS_WHY_UNCLEAR()
            return words.COPIED_COMMENTS_WHY_NOTHING()
        if status != "copied":
            return words.RELEASE_IDS_WHY_UNREADABLE()
        if not item.get("repairable"):
            codes = [str(code) for code in item.get("not_repaired") or ()]
            only = next((_ONLY_ONE[code] for code in codes if code in _ONLY_ONE), None)
            return (only or words.COPIED_COMMENTS_WHY_ONLY)()
        day = _written_on(mapping(item.get("evidence")).get("occurred_at"))
        emptied = mapping(item.get("planned")).get("restore_trailer_comment")
        if day is None:
            return ""
        return (words.COPIED_COMMENTS_WHY_EMPTIED if emptied else words.COPIED_COMMENTS_WHY_COPIED)(
            date=day
        )

    def _preview_call(
        self, service: Any, paths: list[Path], query: Mapping[str, Any] | None = None
    ) -> Any:
        return service.preview_comment_frames_repair(paths=paths)

    def _preview_note(self, preview: Mapping[str, Any]) -> str:
        restored = int(preview.get("trailer_comments_restored") or 0)
        return words.COPIED_COMMENTS_CONFIRM_BACK(n=restored) if restored else ""

    def _execute_call(
        self,
        service: Any,
        confirmation_id: str,
        paths: list[Path],
        progress: Progress,
        query: Mapping[str, Any] | None = None,
    ) -> Any:
        return service.execute_comment_frames_repair(
            confirmation_id=confirmation_id, paths=paths, progress=progress
        )

    def _undo_call(self, service: Any, operation_id: str) -> Any:
        return service.undo_comment_frames_repair(operation_id)


__all__ = ["CommentFramesTool", "CreditsTool", "WrittenFilesTool"]
