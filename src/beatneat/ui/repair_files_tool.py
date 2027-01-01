"""Tools > Audio files > Repair files: the four audio repairs on one page (0.9.10).

It took in Repair final frames, Repair duration header, FLAC repair and MP4 container repair. Their
names, links and older operations still work, and their old changes can still be undone.

* **Scope**: the Library's selection, the files that the integrity check flagged, or a folder, and
  which of the four repairs to look for.
* **Check** reads the preview evidence in batches without making a plan. It also runs
  while another program writes. It walks one fixed list, so Continue goes on where it stopped.
  "Nothing to repair here" is said only when every file of the scope was really looked at. What
  could not be read, or what no chosen repair fits, is counted and named.
* **Review**: one row a file, with every repair it needs. A repair that may lose audio is never
  ticked for the person: a gap where music may have been, or a FLAC that doesn't match its own
  checksum.
* **Apply** looks at the ticked files once more. What is no longer as the row showed it is left out
  and named. Then it asks once and runs ``audio.repair_files.execute``; each repair keeps its own
  original. If a file changes while the question is open, only that file is left out: each other
  one still has the bytes and the repairs that the person confirmed.
* **A lost answer** (the server stopped, or the connection broke) is not "nothing happened". The
  journals say which files were repaired, those have their Undo, and the rest is named as unknown.
* **Undo** gives back every original of the last Apply, newest first.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final

from beatneat.application.repair_candidates import (
    count_by_fit,
    count_out_of_reach,
    count_repair_candidates,
    repair_candidates,
    still_in_library,
)
from beatneat.application.restored_file import shown_notices
from beatneat.messages import Message, display_number
from beatneat.ui import lossless_repair_flow, run_capacity
from beatneat.ui import review_messages as words
from beatneat.ui.audio_file_labels import copy_labels
from beatneat.ui.audio_problems import audio_problem
from beatneat.ui.messages_tools_audio import SOUND_MISSING
from beatneat.ui.named_files import (
    NAMED,
    all_listed,
    files_text,
    folder_answers,
    why_answer,
    with_all,
)
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import entries, mapping, plural
from beatneat.ui.tool_left_open import MISSING, UNREACHABLE, UNREADABLE
from beatneat.ui.tool_model import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    Change,
    PreviewOutcome,
    ToolFilter,
    ToolOption,
    ToolRow,
    Why,
)
from beatneat.ui.tool_server_service import ToolService
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

if TYPE_CHECKING:
    from beatneat.automation.repair_files import JournaledRepair

type Item = Mapping[str, Any]
type Cancelled = Callable[[], bool]

# The scope cards, and the filter with which an old name asks for its one repair.
SELECTED: Final = "selected"
FLAGGED: Final = "flagged"
PLACE: Final = "folder"
ONLY: Final = "repairs"

_REPAIR: Final = "repair"
_CHOICE: Final = "choice"
_CANNOT: Final = "refused"
_UNREAD: Final = "unread"
_FINE: Final = "fine"
# Files looked at together: each waits for its file or its decoder most of the time.
_LANES: Final = 4
# A check counts every file that needs nothing and lists the first of them.
_FINE_LISTED: Final = 1_000
# The least time between two reports of the progress, in seconds.
_REPORT_EVERY: Final = 0.05
# How often a plan is made anew because a file changed meanwhile.
_ROUNDS: Final = 3
# In place of a result's state, when only the journals say that a repair is undone.
_UNDONE_BY_SOMEONE: Final = "undone_by_someone"

_NAMES: Final[dict[str, Message]] = {
    "final_frames": words.REPAIR_FILES_FRAME,
    "duration_header": words.REPAIR_FILES_HEADER,
    "flac_rebuild": words.REPAIR_FILES_FLAC,
    "mp4_container": words.REPAIR_FILES_MP4,
    "hidden_songs": words.REPAIR_FILES_HIDDEN,
}
_CHECKS: Final[dict[str, tuple[Message, Message]]] = {
    "final_frames": (words.REPAIR_FILES_FRAMES, words.REPAIR_FILES_FRAMES_TIP),
    "duration_header": (words.REPAIR_FILES_HEADERS, words.REPAIR_FILES_HEADERS_TIP),
    "flac_rebuild": (words.REPAIR_FILES_FLACS, words.REPAIR_FILES_FLACS_TIP),
    "mp4_container": (words.REPAIR_FILES_MP4S, words.REPAIR_FILES_MP4S_TIP),
    "hidden_songs": (words.REPAIR_FILES_HIDDEN, words.REPAIR_FILES_HIDDEN_TIP),
}
KINDS: Final = tuple(kind for kind in _CHECKS if kind != "hidden_songs")
# One confirmation holds this many files (``automation/repair_files.py``).
_CARDS: Final[tuple[tuple[str, Message, Message], ...]] = (
    (SELECTED, words.REPAIR_FILES_SELECTED, words.REPAIR_FILES_SELECTED_NOTE),
    (FLAGGED, words.REPAIR_FILES_FLAGGED, words.REPAIR_FILES_FLAGGED_NOTE),
    (PLACE, words.REPAIR_FILES_PLACE, words.REPAIR_FILES_PLACE_NOTE),
)
_CHIPS: Final[tuple[tuple[str, Message], ...]] = (
    (_REPAIR, words.REPAIR_FILES_ALL),
    ("duration_header", words.REPAIR_FILES_HEADER),
    ("final_frames", words.REPAIR_FILES_FRAME),
    ("flac_rebuild", words.REPAIR_FILES_FLAC),
    ("mp4_container", words.REPAIR_FILES_MP4),
    ("hidden_songs", words.REPAIR_FILES_HIDDEN),
    ("hidden_by_name", words.REPAIR_FILES_HIDDEN_GROUP),
    (_CHOICE, words.REPAIR_FILES_CHOICE),
    (_CANNOT, words.REPAIR_FILES_CANNOT),
    (_UNREAD, words.REPAIR_FILES_UNREAD),
    (_FINE, words.REPAIR_FILES_FINE),
)
_OTHER_KIND: Final = "other_kind"
# Why a look says nothing about the file's audio, and the reason that the page counts it under
# ("": only "not checked").
_NOT_LOOKED_AT: Final[dict[str, str]] = {
    "changed_while_read": UNREADABLE,
    "decode_unavailable": "",
    "ffmpeg_unavailable": "",
    "no_repair_for_format": _OTHER_KIND,
    "not_a_regular_file": UNREADABLE,
    "not_in_library": MISSING,
    "preview_copy_failed": "",
    "repair_not_chosen": _OTHER_KIND,
    "unreadable": UNREADABLE,
}
# What M's preview says besides the reasons that ``lossless_repair_flow`` words.
_REASONS: Final[dict[str, Message]] = {
    "not_a_regular_file": words.REPAIR_FILES_REASON_FRAME,
    "preview_copy_failed": words.REPAIR_FILES_REASON_COPY,
    "not_in_library": words.REPAIR_FILES_REASON_GONE,
    "hidden_by_name": words.REPAIR_FILES_HIDDEN_PLACE,
    "system_file": words.REPAIR_FILES_HIDDEN_SYSTEM,
    "online_only": words.REPAIR_FILES_HIDDEN_ONLINE,
}
# Damage that only another copy of the song can make good.
_NEEDS_COPY: Final = frozenset(
    {
        "audio_missing",
        "box_truncated",
        "damaged_audio_frames",
        "header_claims_longer_stream",
        "no_audio",
        "no_frame_stream",
        "samples_missing",
    }
)


@dataclass(frozen=True, slots=True)
class Look:
    """What the check found of one file. ``status`` is the chip that holds it."""

    item: Item
    status: str
    kinds: frozenset[str]

    def in_chip(self, value: str) -> bool:
        if value == _REPAIR:
            return bool(self.kinds)
        if value == "hidden_by_name":
            return self.item.get("reason") == value
        return value == self.status or value in self.kinds

    @property
    def unread_reason(self) -> str:
        """The page's reason for a file that could not be looked at ("": none of its own)."""

        steps = (self.item, *entries(self.item.get("repairs")))
        reasons = (_NOT_LOOKED_AT.get(str(step.get("reason"))) for step in steps)
        return next((reason for reason in reasons if reason), "")


@dataclass(frozen=True, slots=True)
class _Planned:
    """The ticked files looked at once more: what is still as its row showed it."""

    answer: Item
    # The rows' own items: exactly what the person saw.
    items: Mapping[Path, Item]
    accepted: tuple[Path, ...]
    changed: tuple[Path, ...]
    gone: tuple[Path, ...]


@dataclass(frozen=True, slots=True)
class _Plan:
    """Exactly what one confirmation covers."""

    items: Mapping[Path, Item]
    accepted: tuple[Path, ...]
    kinds: tuple[str, ...]
    confirmation_id: str
    settings: Item
    changed: tuple[Path, ...] = ()
    gone: tuple[Path, ...] = ()

    @property
    def paths(self) -> tuple[Path, ...]:
        return tuple(self.items)


@dataclass(frozen=True, slots=True)
class _Receipt:
    operation_id: str
    path: str
    hidden: bool = False


class _Stop:
    """Cancel of work that the background server does: end it, and don't keep it paused."""

    discard_requested = True

    def __init__(self, asked: Cancelled) -> None:
        self._asked = asked

    def is_cancelled(self) -> bool:
        return self._asked()


def _planned(item: Item) -> list[Item]:
    """The repairs that run once the file is ticked."""

    return [step for step in entries(item.get("repairs")) if step["status"] in _TAKEN]


_TAKEN: Final = ("ready", "needs_choice")


def seen(item: Item) -> Look:
    status = str(item["status"])
    kinds = frozenset(str(step["kind"]) for step in _planned(item))
    if not kinds:
        steps = (item, *entries(item.get("repairs")))
        if any(str(step.get("reason")) in _NOT_LOOKED_AT for step in steps):
            return Look(item, _UNREAD, kinds)
        return Look(item, _CANNOT if status == "refused" else _FINE, kinds)
    choice = status == "needs_choice" or bool(kinds & {"final_frames", "hidden_songs"})
    return Look(item, _CHOICE if choice else _REPAIR, kinds)


def _same(before: Item, now: Item) -> bool:
    """Whether the file and every repair of it are as the row showed them."""

    def bound(item: Item) -> str:
        steps = [
            [step["kind"], step.get("action"), step.get("plan"), step.get("after_repair")]
            for step in _planned(item)
        ]
        return json.dumps([item.get("sha256"), steps], sort_keys=True, default=str)

    return bool(_planned(now)) and bound(before) == bound(now)


def _time(seconds: object) -> str:
    if not isinstance(seconds, (int, float)) or seconds <= 0:
        return words.AUDIO_REPAIR_NONE()
    minutes, rest = divmod(round(float(seconds)), 60)
    return f"{minutes}:{rest:02d}"


def _header_changes(step: Item) -> list[tuple[str, Change]]:
    """Everything a header repair changes, the most telling change first."""

    plan = mapping(step.get("plan"))
    name = words.REPAIR_FILES_HEADER()
    found: list[tuple[str, Change]] = []
    before = _time(mapping(step.get("reader_before")).get("seconds"))
    after = _time(mapping(step.get("reader_after")).get("seconds"))
    if before != after:
        found.append((name, Change(before, after)))
    if plan.get("manual_repair") == "remove_zero_gaps":
        gaps = words.REPAIR_FILES_GAPS_NOW(n=len(entries(plan.get("damage"))))
        found.append((name, Change(gaps, words.REPAIR_FILES_GAPS_AFTER())))
    elif plan.get("manual_repair") == "drop_leading_frame":
        first = Change(words.REPAIR_FILES_FIRST_NOW(), words.REPAIR_FILES_FIRST_AFTER())
        found.append((name, first))
    if wrong := int(plan.get("mpeg_checksums_repaired") or 0):
        now = words.REPAIR_FILES_CHECKSUMS_NOW(n=wrong)
        found.append((name, Change(now, words.REPAIR_FILES_CHECKSUMS_AFTER())))
    old, new = plan.get("tlen_before_ms"), plan.get("tlen_after_ms")
    if old != new and isinstance(new, int):
        was = words.AUDIO_REPAIR_MS(value=old) if isinstance(old, int) else ""
        found.append(
            (words.REPAIR_FILES_LENGTH_TAG(), Change(was, words.AUDIO_REPAIR_MS(value=new)))
        )
    if not found:
        found.append(
            (name, Change(words.REPAIR_FILES_HEADER_NOW(), words.REPAIR_FILES_HEADER_AFTER()))
        )
    return found


def _history(step: Item) -> str:
    day = step.get("changed_on")
    return (
        words.REPAIR_FILES_HIDDEN_KNOWN(day=str(day))
        if day
        else words.REPAIR_FILES_HIDDEN_UNKNOWN()
    )


def _changes(step: Item) -> list[tuple[str, Change]]:
    kind = str(step["kind"])
    if kind == "duration_header":
        return _header_changes(step)
    if kind == "hidden_songs":
        return [
            (
                _NAMES[kind](),
                Change(words.REPAIR_FILES_HIDDEN_NOW(), words.REPAIR_FILES_HIDDEN_AFTER()),
            )
        ]
    if kind == "final_frames":
        now, after = SOUND_MISSING, words.REPAIR_FILES_FRAME_AFTER
    elif kind == "mp4_container":
        now, after = words.REPAIR_FILES_MP4_NOW, words.REPAIR_FILES_MP4_AFTER
    elif mapping(step.get("plan")).get("method") == "metadata_block_repair":
        now, after = words.REPAIR_FILES_PADDING_NOW, words.REPAIR_FILES_PADDING_AFTER
    else:
        now, after = words.REPAIR_FILES_FLAC_NOW, words.REPAIR_FILES_FLAC_AFTER
    return [(_NAMES[kind](), Change(now(), after()))]


def _why_step(step: Item) -> list[str]:
    """Why one repair is there, and why it waits for a choice."""

    kind, plan = str(step["kind"]), mapping(step.get("plan"))
    texts: list[str] = []
    if kind == "final_frames":
        texts.append(words.REPAIR_FILES_WHY_FRAME())
    elif kind == "hidden_songs":
        texts.extend((_history(step), words.REPAIR_FILES_HIDDEN_CHANGE()))
    elif kind == "mp4_container":
        texts.append(words.REPAIR_FILES_WHY_MP4())
    elif kind == "duration_header":
        if plan.get("manual_repair") == "remove_zero_gaps":
            texts.append(words.REPAIR_FILES_WHY_GAPS())
        elif plan.get("manual_repair") == "drop_leading_frame":
            texts.append(words.REPAIR_FILES_WHY_FIRST())
        elif plan.get("mpeg_checksums_repaired"):
            texts.append(words.REPAIR_FILES_WHY_CHECKSUMS())
        else:
            before = _time(mapping(step.get("reader_before")).get("seconds"))
            after = _time(mapping(step.get("reader_after")).get("seconds"))
            # With other audio in the file, the longer time is not simply wrong.
            other = before == after or plan.get("other_audio_seconds")
            texts.append(
                (words.REPAIR_FILES_WHY_HEADER if other else words.REPAIR_FILES_WHY_LENGTH)()
            )
        if step["status"] == "needs_choice":
            texts += _why_choice(step)
    elif plan.get("method") == "metadata_block_repair":
        texts.append(words.REPAIR_FILES_WHY_PADDING())
    else:
        texts.append(words.REPAIR_FILES_WHY_FLAC())
        if lost := plan.get("dropped_seconds"):
            shown = display_number(float(lost), decimals=1 if float(lost) >= 0.1 else 3)
            texts.append(words.REPAIR_FILES_WHY_FLAC_LOST(seconds=shown))
        if step["status"] == "needs_choice":
            texts.append(words.REPAIR_FILES_CHOICE_FLAC())
    return texts


def _why_choice(step: Item) -> list[str]:
    """Why a header repair waits for a choice."""

    plan = mapping(step.get("plan"))
    texts: list[str] = []
    longer, other = plan.get("tlen_warning"), plan.get("other_audio_seconds")
    if plan.get("manual_repair") == "remove_zero_gaps" or not (longer or other):
        texts.append(words.REPAIR_FILES_CHOICE_GAPS())
    if longer:
        texts.append(words.REPAIR_FILES_CHOICE_LENGTH())
    if other:
        after = _time(mapping(step.get("reader_after")).get("seconds"))
        seconds = display_number(float(other), decimals=0 if float(other) >= 10 else 1)
        texts.append(words.REPAIR_FILES_CHOICE_OTHER(seconds=seconds, after=after))
    return texts


def _reason(step: Item) -> str:
    code = str(step.get("reason") or "")
    label = _REASONS.get(code) or lossless_repair_flow.reason_label(code)
    return label().rstrip(".") if label is not None else words.REPAIR_FILES_REASON_OTHER()


def _refused(item: Item) -> list[Item]:
    return [step for step in entries(item.get("repairs")) if step["status"] == "refused"]


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


def _calm(progress: Progress) -> Progress:
    """``progress`` at a pace a window can show. Every file of 10,000 quick ones reported alone
    held the window up for 0.8 seconds. The first and the last report always come."""

    last = float("-inf")

    def report(done: int, total: int, text: str) -> None:
        nonlocal last
        now = time.monotonic()
        if done >= total or now - last >= _REPORT_EVERY:
            last = now
            progress(done, total, text)

    return report


def _name(path: object) -> str:
    return PureWindowsPath(str(path)).name


class RepairFilesTool:
    """The tool as one opening of its page has it: with the selection it was opened over."""

    key = "repair_files"
    name = words.REPAIR_FILES_NAME.text
    page_style = "scope"
    touches = ("files", "undo")
    subtitle = words.REPAIR_FILES_SUBTITLE.text
    description = words.REPAIR_FILES_START.text
    start_text = words.REPAIR_FILES_START.text
    help_topic = "audio-integrity"
    columns: tuple[str, ...] = (
        words.REPAIR_FILES_FILE.text,
        words.REPAIR_FILES_REPAIR.text,
        words.REPAIR_FILES_CHANGES.text,
    )
    change_column = words.REPAIR_FILES_CHANGES.text
    why_column = ""  # the detail pane says why
    noun = "file"
    rows_are_files = True
    has_full_tool = False

    takes_query = True
    cancellable = True
    resumable = True
    preview_cancellable = True
    preview_progress = True

    def __init__(
        self,
        paths: tuple[Path, ...],
        count: int,
        *,
        kinds: Sequence[str] = KINDS,
        service_factory: Callable[[], ToolService],
        blocker: Callable[[bool], str | None],
    ) -> None:
        """``paths`` are the ``count`` selected tracks (none when they are too many). ``kinds``
        are the repairs whose check boxes start ticked. ``blocker(fresh)`` says why nothing may
        be written now; ``fresh`` looks for the writer anew, else it must be the plan's own."""

        # A track that is listed twice is one file.
        self._paths = tuple({os.path.normcase(path): path for path in paths}.values())
        self._count = count - len(paths) + len(self._paths)
        self.targeted = False
        self.write_service_factory = service_factory
        self._blocker = blocker
        # A plan is made with one writer, and only that one may carry it out.
        self._bound = False
        self._list: tuple[Path, ...] = ()
        self._labels: dict[str, str] = {}
        # How many of them it looked at so far, and how many files of the scope no chosen repair
        # fits: those were left out before the start.
        self._looked_at = self._others_left = self._away = 0
        self._windows_only = False
        self._stopped = False  # the last check did not reach its end
        self._hopeless = False  # it found a file that can't be repaired
        # The receipts of the last Apply that Undo still takes, and the name the page has for it.
        self._receipts: tuple[_Receipt, ...] = ()
        self._undo_name = ""
        cards = _CARDS if count else _CARDS[1:]
        self.filters = (
            ToolFilter(
                "scope",
                words.REPAIR_FILES_SCOPE.text,
                kind="cards",
                choices=tuple((title.text, value) for value, title, _note in cards),
                notes=tuple(note.text for _value, _title, note in cards),
            ),
            ToolFilter(
                "folder",
                words.REPAIR_FILES_FOLDER.text,
                placeholder=words.REPAIR_FILES_FOLDER_HINT.text,
                tooltip=words.REPAIR_FILES_FOLDER_TIP.text,
                browse="folder",
            ),
            ToolFilter(
                "show",
                words.REPAIR_FILES_SHOW.text,
                kind="chips",
                choices=with_all([(label.text, value) for value, label in _CHIPS]),
                match=_in_chip,
                named=NAMED,
                waiting=_CHOICE,
            ),
        )
        self.options = tuple(
            ToolOption(kind, label.text, tip.text, default=kind in kinds)
            for kind, (label, tip) in _CHECKS.items()
        )

    # Scope -------------------------------------------------------------------------------------

    def _kinds(self, query: Item) -> tuple[str, ...]:
        kinds = tuple(kind for kind in _CHECKS if query.get(kind))
        if "hidden_songs" in kinds and query.get("scope") == FLAGGED and os.name == "nt":
            raise ValueError(words.REPAIR_FILES_HIDDEN_FOLDER())
        if not kinds:
            raise ValueError(words.REPAIR_FILES_NO_KIND())
        return kinds

    def _incomplete_selection(self) -> str:
        if self._count == len(self._paths):
            return ""
        return words.REPAIR_FILES_INCOMPLETE(n=self._count)

    @staticmethod
    def _place(query: Item) -> dict[str, Any]:
        folder = str(query.get("folder") or "").strip()
        if query.get("scope") == FLAGGED:
            return {"flagged": True}
        return {"flagged": False, "folder": Path(folder) if folder else None}

    @staticmethod
    def whole_scope(query: Item) -> bool:
        """Only a check of the whole Library for all four repairs is saved as the tool's result."""

        folder = str(query.get("folder") or "").strip()
        return query.get("scope") == PLACE and not folder and all(map(query.get, KINDS))

    def scope_text(self, query: Item) -> str:
        """The folder's name on the first step; the page names any other card itself."""

        folder = str(query.get("folder") or "").strip()
        return folder if query.get("scope") == PLACE else ""

    def coverage(self, service: Any, query: Item) -> str:
        try:
            kinds = self._kinds(query)
        except ValueError as error:
            return str(error)
        if kinds == ("hidden_songs",) and os.name != "nt":
            return words.REPAIR_FILES_HIDDEN_WINDOWS()
        if query.get("scope") == SELECTED:
            if reason := self._incomplete_selection():
                return reason
            count, others = len(self._paths), 0
        elif query.get("scope") == PLACE:
            count, others = self._by_fit(service, query, kinds)
        else:
            count = count_repair_candidates(service.session_factory, kinds, **self._place(query))
            others = 0
        texts = [
            words.REPAIR_FILES_COVERAGE(n=count) if count else words.REPAIR_FILES_COVERAGE_NONE()
        ]
        if others:
            texts.append(words.REPAIR_FILES_OTHERS(n=others))
        if away := self._out_of_reach(service, query, kinds):
            texts.append(words.TOOL_PAGE_UNREAD_UNREACHABLE(n=away) + ".")
        return " · ".join(texts)

    def _out_of_reach(self, service: Any, query: Item, kinds: Sequence[str]) -> int:
        """The files of the scope that the last scan could not reach (0.9.9: not checked). A file
        of the selection is looked at by name."""

        if query.get("scope") == SELECTED:
            return 0
        return count_out_of_reach(service.session_factory, kinds, **self._place(query))

    @staticmethod
    def _by_fit(service: Any, query: Item, kinds: Sequence[str]) -> tuple[int, int]:
        """The files of a folder that a chosen repair fits, and those that none fits."""

        folder = str(query.get("folder") or "").strip()
        return count_by_fit(service.session_factory, kinds, folder=Path(folder) if folder else None)

    def _others(self, service: Any, query: Item, kinds: Sequence[str]) -> int:
        """The files of a folder that no chosen repair fits. The selection's own are listed, and
        the integrity check flagged none for these repairs."""

        return self._by_fit(service, query, kinds)[1] if query.get("scope") == PLACE else 0

    def _files(self, service: Any, query: Item, kinds: Sequence[str]) -> tuple[Path, ...]:
        if query.get("scope") != SELECTED:
            return repair_candidates(service.session_factory, kinds, **self._place(query))
        if reason := self._incomplete_selection():
            raise ValueError(reason)
        return self._paths

    # Check -------------------------------------------------------------------------------------

    @staticmethod
    def _looks(
        service: Any, paths: Sequence[Path], kinds: Sequence[str], is_cancelled: Cancelled
    ) -> Iterable[Look]:
        from beatneat.automation.repair_files import RepairFiles

        items = RepairFiles(service).check(paths, kinds, workers=_LANES, is_cancelled=is_cancelled)
        return map(seen, items)

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Cancelled,
        *,
        offset: int = 0,
        query: Item | None = None,
    ) -> AuditOutcome:
        query = mapping(query)
        kinds = self._kinds(query)
        from beatneat.application import hidden_songs

        self._windows_only = kinds == ("hidden_songs",) and not hidden_songs.WINDOWS
        if self._windows_only:
            return AuditOutcome((), words.REPAIR_FILES_HIDDEN_WINDOWS.text, "", 0)
        if not offset:
            # Continue walks this same list, whatever the Library does meanwhile.
            self._list = self._files(service, query, kinds)
            self._labels = copy_labels(map(str, self._list))
            self._looked_at, self._others_left = 0, self._others(service, query, kinds)
            self._away = self._out_of_reach(service, query, kinds)
            self._hopeless = False
        progress = _calm(progress)
        rest, total = self._list[offset:], len(self._list)
        counts = dict.fromkeys((value for value, _label in _CHIPS), 0)
        rows: list[ToolRow] = []
        done, fine = offset, 0
        reasons: Counter[str] = Counter()
        progress(done, total, "")
        for path, look in zip(
            rest,
            self._looks(service, rest, kinds, is_cancelled),
            strict=False,
        ):
            done += 1
            for value in counts:
                counts[value] += look.in_chip(value)
            if look.status == _UNREAD:
                reasons[look.unread_reason] += 1
            fine += look.status == _FINE
            if look.status != _FINE or fine <= _FINE_LISTED:
                rows.append(_row(look, self._labels))
            progress(done, total, path.name)
        found, others = counts[_REPAIR], self._others_left
        self._looked_at += done - offset - reasons.total()
        self._hopeless = self._hopeless or bool(counts[_CANNOT])
        stopped = self._stopped = done < total
        if not stopped:
            # They belong to the scope, too: without them the check would say too much.
            for reason, count in ((_OTHER_KIND, others), (UNREACHABLE, self._away)):
                if count:
                    reasons[reason] += count
                    done, total = done + count, total + count
        outcome = AuditOutcome(
            rows=tuple(rows),
            # The saved record of the check. It stays in English.
            headline=f"{plural(found, 'file')} to repair"
            if found
            else (
                words.REPAIR_FILES_HIDDEN_INCOMPLETE.text
                if stopped or reasons or self._hopeless
                else "Nothing to repair"
            ),
            read_note=words.REPAIR_FILES_READ(n=self._looked_at),
            found=found,
            cancelled=stopped,
            next_offset=done if stopped else None,
            read=done,
            total=total,
            counts=counts,
            unread=reasons.total(),
            unread_reasons={reason: n for reason, n in reasons.items() if reason},
            unsolved=counts[_CANNOT],
        )
        return outcome if offset else self._answered(outcome, service, query)

    def _answered(self, outcome: AuditOutcome, service: Any, query: Item) -> AuditOutcome:
        """0.9.10: every selected file has its line, and so has every file of a chosen folder."""

        if query.get("scope") == SELECTED:
            return all_listed(outcome)
        return folder_answers(
            outcome,
            service,
            str(query.get("folder") or "").strip() if query.get("scope") == PLACE else "",
            is_right=lambda _row: False,  # they have their mark already
            columns=len(self.columns),
            column=self.columns.index(self.change_column),
            rest=words.REPAIR_FILES_OTHER_FORMAT,
        )

    def answers_text(self, rows: Sequence[ToolRow], _counts: Mapping[str, int]) -> str:
        """How the chosen files came out. One that the last scan could not reach has no line in
        the list, so it is counted here."""

        said = files_text(rows, rest=words.REPAIR_FILES_OTHER_KIND)
        if said and self._away:
            said = f"{said.rstrip('.')} · {words.TOOL_PAGE_UNREAD_UNREACHABLE(n=self._away)}"
        return said

    recheck_names_all = True  # it returns every file that is in the Library, also the right ones

    def recheck(
        self,
        service: Any,
        keys: Sequence[str],
        progress: Progress,
        is_cancelled: Cancelled,
        *,
        query: Item | None = None,
    ) -> tuple[ToolRow, ...]:
        """The files of the last Apply or Undo as they are now."""

        kinds = self._kinds(mapping(query))
        progress = _calm(progress)
        listed = still_in_library(service.session_factory, [Path(key) for key in keys])
        paths = [Path(key) for key in keys if Path(key) in listed]
        rows = []
        for look in self._looks(service, paths, kinds, is_cancelled):
            rows.append(_row(look, self._labels))
            progress(len(rows), len(paths), _name(look.item["path"]))
        return tuple(rows)

    def found_in(self, rows: Sequence[ToolRow]) -> int:
        return sum(_in_chip(row, _REPAIR) for row in rows)

    def found_text(self, found: int) -> str:
        if self._windows_only:
            return words.REPAIR_FILES_HIDDEN_WINDOWS()
        if found:
            return words.REPAIR_FILES_FOUND(n=found)
        if not self._looked_at:
            return words.REPAIR_FILES_NONE_CHECKED()
        # A check that stopped says nothing about the rest, also after an Apply.
        if self._stopped:
            return words.REPAIR_FILES_NONE_IN(n=self._looked_at)
        return words.REPAIR_FILES_NONE()

    # What the page counts as not checked, besides its own reasons.
    reason_words: Final = {_OTHER_KIND: words.REPAIR_FILES_OTHER_KIND}

    def open_text(self, found: int, checked: int, left: str) -> str:
        """The heading when some files were not checked, or can't be repaired: how far the good
        news goes, then ``left`` (the page's own words for the rest)."""

        if self._hopeless and not found:
            return left  # "1 can't be put right here": then nothing about "Nothing to repair"
        if found:
            return f"{words.REPAIR_FILES_FOUND(n=found)} · {left}"
        if not checked:
            return f"{words.REPAIR_FILES_NONE_CHECKED()} · {left}"
        return f"{words.REPAIR_FILES_NONE_IN(n=checked)} · {left}"

    def why(self, row: ToolRow) -> Why:
        if not isinstance(row.payload, Look):
            return why_answer(row, words.REPAIR_FILES_WHY_FORMAT())
        look: Look = row.payload
        item, planned = look.item, _planned(look.item)
        texts = [text for step in planned for text in _why_step(step)]
        refused = _refused(item)
        # A hidden song that stays as it is was not read, so nothing is known of its past.
        read = [step for step in refused if step["kind"] == "hidden_songs" and step.get("plan")]
        texts.extend(map(_history, read))
        texts += [
            words.REPAIR_FILES_WHY_CANNOT(repair=_NAMES[kind](), reason=_reason(step))
            if (kind := str(step["kind"])) in _NAMES
            else _sentence(_reason(step)) + "."
            for step in refused
        ]
        note = ""
        if any(step.get("reason") in _NEEDS_COPY for step in refused):
            note = words.REPAIR_FILES_NOTE_COPY()
        elif planned and "hidden_songs" not in look.kinds:
            note = words.REPAIR_FILES_NOTE_UNDO()
        if not texts:
            skipped = item.get("status") == "skipped"
            texts.append(
                (words.REPAIR_FILES_WHY_FORMAT if skipped else words.REPAIR_FILES_WHY_FINE)()
            )
        found = [
            str(message)
            for step in (*planned, *refused)
            for message in (*(step.get("messages") or ()), step.get("error"))
            if message
        ]
        return Why(
            title=row.cells[0],
            path=row.key,
            text=" ".join(texts),
            changes=tuple(change for step in planned for change in _changes(step)),
            note=note,
            technical=tuple((words.REPAIR_FILES_FACT_FOUND(), text) for text in found),
        )

    # Apply -------------------------------------------------------------------------------------

    def apply_label(self, count: int) -> str:
        return words.REPAIR_FILES_APPLY(n=count)

    @staticmethod
    def row_paths(row: ToolRow) -> tuple[Path, ...]:
        return (Path(row.key),)

    def write_blocker(self, paths: Sequence[Path]) -> str | None:
        del paths
        reason = self._blocker(not self._bound)
        if reason:
            self._bound = False
        return reason

    def preview(
        self,
        service: Any,
        rows: Sequence[ToolRow],
        *,
        query: Item | None = None,
        progress: Progress = lambda *_: None,
        is_cancelled: Cancelled = lambda: False,
    ) -> PreviewOutcome:
        """Look at the ticked files again, leave out what is not as its row showed it, and bind
        the rest into one confirmation."""

        self._bound = True
        kinds = self._kinds(mapping(query))
        chosen = {Path(row.key): row.payload.item for row in rows}
        found = self._still_so(service, chosen, kinds, progress, is_cancelled)
        if found is None:
            return PreviewOutcome(None, 0, words.TOOL_PAGE_PLAN_CANCELLED())
        if found.items:
            return self._confirmation(found, kinds)
        return PreviewOutcome(
            None,
            0,
            words.REPAIR_FILES_CHANGED_ALL(),
            lines=_left_out_lines(found.changed, found.gone),
        )

    @staticmethod
    def _still_so(
        service: Any,
        chosen: Mapping[Path, Item],
        kinds: Sequence[str],
        progress: Progress,
        is_cancelled: Cancelled,
    ) -> _Planned | None:
        """The ``chosen`` files whose bytes and repairs are still as the person saw them, bound
        into one confirmation; None after a cancel."""

        listed = still_in_library(service.session_factory, chosen)
        gone = [path for path in chosen if path not in listed]
        changed: list[Path] = []
        left = {path: item for path, item in chosen.items() if path in listed}
        answer: Item = {}

        def look(paths: Sequence[Path], accepted: Sequence[Path] = ()) -> dict[str, Item] | None:
            nonlocal answer
            answer = service.preview_repair_files(
                list(paths),
                repairs=list(kinds),
                accept_possible_loss=list(accepted),
                is_cancelled=_Stop(is_cancelled).is_cancelled,
                progress=progress,
            )
            if answer.get("cancelled") or is_cancelled():
                return None
            return {str(item["path"]): item for item in entries(answer.get("items"))}

        def leave_changed(found: Mapping[str, Item], paths: Iterable[Path]) -> bool:
            """Drop those of ``paths`` that differ from their rows; whether any did."""

            different = [
                path for path in paths if not _same(left[path], mapping(found.get(str(path))))
            ]
            changed.extend(different)
            for path in different:
                del left[path]
            return bool(different)

        # Taking a possible loss is only allowed for a file that still has it.
        if lossy := [path for path, item in left.items() if item["status"] == "needs_choice"]:
            now = look(lossy)
            if now is None:
                return None
            leave_changed(now, lossy)
        for _round in range(_ROUNDS):
            if not left:
                break
            accepted = [path for path in lossy if path in left]
            now = look(tuple(left), accepted)
            if now is None:
                return None
            if not leave_changed(now, tuple(left)):
                return _Planned(answer, left, tuple(accepted), tuple(changed), tuple(gone))
        # Files that change in every round are left out like any other that changed.
        return _Planned(answer, {}, (), (*changed, *left), tuple(gone))

    def _confirmation(self, found: _Planned, kinds: tuple[str, ...]) -> PreviewOutcome:
        answer, accepted, changed, gone = found.answer, found.accepted, found.changed, found.gone
        # A file that may lose audio stands first, so the question never hides one.
        first = {str(path) for path in accepted}
        items = sorted(entries(answer.get("items")), key=lambda item: item["path"] not in first)
        capacity = mapping(answer.get("recovery_capacity"))
        detail = str(capacity.get("message"))
        lines = _left_out_lines(changed, gone)
        if capacity.get("allowed") is False and not answer.get("raise_limits"):
            return PreviewOutcome(
                None, 0, words.TOOL_ADAPTER_NO_CAPACITY(detail=detail), None, lines
            )
        token = str(run_capacity.token(answer) or "")
        if not token:
            return PreviewOutcome(None, 0, words.REPAIR_FILES_CHANGED_ALL(), None, lines)
        notes = [
            said(n=len(files))
            for said, files in (
                (words.REPAIR_FILES_CONFIRM_CHOICE, accepted),
                (words.REPAIR_FILES_CONFIRM_CHANGED, changed),
                (words.REPAIR_FILES_CONFIRM_GONE, gone),
            )
            if files
        ]
        if any(step["kind"] == "final_frames" for item in items for step in _planned(item)):
            notes.append(SOUND_MISSING())
        if capacity.get("low_disk_warning"):
            notes.append(words.TOOL_ADAPTER_LOW_CAPACITY(detail=detail))
        hidden = [step["kind"] == "hidden_songs" for item in items for step in _planned(item)]
        if any(hidden) and not all(hidden):
            notes.append(words.REPAIR_FILES_HIDDEN_CHANGE())
        title = words.REPAIR_FILES_TITLE(n=len(items))
        spec = WriteConfirmationSpec(
            title=title,
            summary=words.REPAIR_FILES_HIDDEN_CHANGE()
            if all(hidden)
            else words.REPAIR_FILES_CONFIRM(),
            rows=tuple(
                ChangeRow(
                    self._labels.get(str(item["path"]), _name(item["path"])),
                    words.REPAIR_FILES_MARKED(repair=name) if step.get("may_lose_audio") else name,
                    change.shown_now(),
                    change.shown_after(),
                    item["path"],
                )
                for item in items
                for step in _planned(item)
                for name, change in _changes(step)
            ),
            steps=(words.AUDIO_REPAIR_COMPARE(),)
            if all(hidden)
            else (
                words.AUDIO_REPAIR_COMPARE(),
                words.AUDIO_REPAIR_VERIFY(),
                words.AUDIO_REPAIR_RECOVERY(),
                words.AUDIO_REPAIR_RECORD(),
            ),
            problems=tuple(notes),
            unchanged=(words.AUDIO_REPAIR_COVERS(), words.AUDIO_TRIM_NAMES()),
            reversibility=words.AUDIO_REPAIR_UNDO_HERE(),
            can_undo=True,
            confirm_label=title,
        ).for_files(item["path"] for item in items)
        return PreviewOutcome(
            run_capacity.recovery_question(spec, answer),
            len(items),
            title,
            _Plan(
                found.items,
                accepted,
                kinds,
                token,
                mapping(answer.get("settings")),
                changed,
                gone,
            ),
            (*(words.REPAIR_FILES_LINE_CHOICE(file=_name(path)) for path in accepted), *lines),
            planned=tuple(str(path) for path in found.items),
        )

    @staticmethod
    def holds_between_items(preview: PreviewOutcome) -> bool:
        """Pause works between two repairs; each is whole or not started."""

        del preview
        return True

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        return self.apply_with_stop(service, preview, progress, lambda: False)

    def apply_with_stop(
        self, service: Any, preview: PreviewOutcome, progress: Progress, stopped: Cancelled
    ) -> ApplyOutcome:
        self._bound = False
        plan = preview.context
        if not isinstance(plan, _Plan):
            raise ValueError(words.REPAIR_FILES_CHANGED_ALL())
        for _round in range(_ROUNDS):
            # Only this window knows this name, so only its own repairs are credited to it: another
            # window can hold the same confirmation, and repair the same files.
            run_id = uuid.uuid4().hex
            try:
                result = service.execute_repair_files(
                    list(plan.paths),
                    confirmation_id=plan.confirmation_id,
                    repairs=list(plan.kinds),
                    accept_possible_loss=list(plan.accepted),
                    is_cancelled=_Stop(stopped).is_cancelled,
                    progress=progress,
                    operation_run_id=run_id,
                )
            except ValueError as error:  # refused before anything was written
                if _made_elsewhere(error):
                    self._receipts, self._undo_name = (), ""
                    return ApplyOutcome(
                        words.REPAIR_FILES_ELSEWHERE(),
                        None,
                        0,
                        written=(),
                        left_out={
                            str(path): words.REPAIR_FILES_LEFT_UNKNOWN() for path in plan.items
                        },
                    )
                if _never_arrived(error):
                    raise
                again = self._without_changed(service, plan, progress, stopped)
                if again is None or again.confirmation_id == plan.confirmation_id:
                    raise
                plan = again
                if not plan.items:
                    return self._applied({"results": []}, plan)
                continue
            except Exception as error:
                lost = _answer_lost(error)
                if (told := _from_journals(service, plan, run_id, lost=lost)) is None:
                    raise  # the journals say that this run wrote nothing
                return self._applied(told, plan)
            if "results" not in result:
                # Another window or program ended the server's run, so it gave no list.
                told = _from_journals(service, plan, run_id, lost=False, ended=True)
                if told is None:
                    self._receipts, self._undo_name = (), ""
                    return ApplyOutcome(words.REPAIR_FILES_ENDED(), None, 0, written=())
                result = told
            return self._applied(result, plan)
        raise ValueError(words.REPAIR_FILES_CHANGED_ALL())

    def _without_changed(
        self, service: Any, plan: _Plan, progress: Progress, stopped: Cancelled
    ) -> _Plan | None:
        """``plan`` for the files that are still exactly as the person confirmed them, when one of
        them changed while the question was open; None when something else changed."""

        found = self._still_so(service, plan.items, plan.kinds, progress, stopped)
        if found is None:
            return None
        token = str(found.answer.get("confirmation_id") or "")
        if found.items and (not token or mapping(found.answer.get("settings")) != plan.settings):
            return None  # the backup folder, for example: the question said another one
        return replace(
            plan,
            items=found.items,
            accepted=found.accepted,
            confirmation_id=token,
            changed=(*plan.changed, *found.changed),
            gone=(*plan.gone, *found.gone),
        )

    def _applied(self, result: Item, plan: _Plan) -> ApplyOutcome:
        files = entries(result.get("results"))
        self._receipts = _receipts(files, mapping(mapping(result.get("undo")).get("arguments")))
        self._undo_name = self._receipts[0].operation_id if self._receipts else ""
        by_state = {
            state: [item for item in files if item["state"] == state]
            for state in (
                "repaired",
                "partly_repaired",
                "stopped",
                "failed",
                "unfinished",
                "unknown",
            )
        }
        waiting = [item for item in files if item["state"] == "not_started"]
        partly = [*by_state["partly_repaired"], *by_state["stopped"]]
        problems = [
            said(n=len(some))
            for said, some in (
                (words.REPAIR_FILES_FAILED, by_state["failed"]),
                (words.REPAIR_FILES_UNFINISHED, by_state["unfinished"]),
                (words.REPAIR_FILES_UNKNOWN, by_state["unknown"]),
            )
            if some
        ]
        if by_state["unknown"]:
            problems.append(words.REPAIR_FILES_LOST())
        message = []
        if by_state["repaired"] or not by_state["unknown"]:
            message.append(words.REPAIR_FILES_DONE(n=len(by_state["repaired"])))
        message += [
            said(n=len(some))
            for said, some in (
                (words.REPAIR_FILES_PARTLY, partly),
                (words.REPAIR_FILES_NOT_STARTED, waiting),
                (words.REPAIR_FILES_CONFIRM_CHANGED, plan.changed),
                (words.REPAIR_FILES_CONFIRM_GONE, plan.gone),
            )
            if some
        ]
        if not message:
            message, problems = problems[:1], problems[1:]
        left_out = {str(path): words.REPAIR_FILES_LEFT_CHANGED() for path in plan.changed}
        left_out.update({str(path): words.REPAIR_FILES_LEFT_GONE() for path in plan.gone})
        left_out.update(
            {str(item["path"]): why for item in files if (why := _why_left(item)) is not None}
        )
        return ApplyOutcome(
            " ".join(message),
            self._undo_name or None,
            len(by_state["repaired"]) + len(partly),
            tuple(problems),
            (
                *(_result_line(item) for item in files),
                *_left_out_lines(plan.changed, plan.gone),
            ),
            written=tuple(str(item["path"]) for item in by_state["repaired"]),
            result_files=tuple(str(item["path"]) for item in by_state["repaired"]),
            left_out=left_out,
            not_reached=tuple(str(item["path"]) for item in waiting),
        )

    # Undo --------------------------------------------------------------------------------------

    def undo_paths(self) -> tuple[Path, ...]:
        return tuple(dict.fromkeys(Path(receipt.path) for receipt in self._receipts))

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        del outcome
        paths = self.undo_paths()
        marks = {Path(r.path) for r in self._receipts if r.hidden}
        title = words.REPAIR_FILES_UNDO_TITLE(n=len(paths))
        from beatneat.ui import messages_activity as activity

        return WriteConfirmationSpec(
            title=title,
            summary=activity.HIDDEN_UNDO()
            if marks and len(marks) == len(paths)
            else words.REPAIR_FILES_UNDO_TEXT(),
            rows=tuple(
                ChangeRow(
                    self._labels.get(str(path), path.name),
                    words.REPAIR_FILES_HIDDEN() if path in marks else words.AUDIO_REPAIR_AUDIO(),
                    words.REPAIR_FILES_HIDDEN_AFTER()
                    if path in marks
                    else words.REPAIR_FILES_UNDO_NOW(),
                    words.REPAIR_FILES_HIDDEN_NOW()
                    if path in marks
                    else words.REPAIR_FILES_UNDO_AFTER(),
                    str(path),
                )
                for path in paths
            ),
            steps=(words.AUDIO_REPAIR_COMPARE(),),
            confirm_label=title,
        ).for_files(paths, undo=True)

    def undo(self, service: Any, operation_id: str) -> ActionOutcome:
        if not self._receipts or operation_id != self._undo_name:
            raise ValueError(words.TOOL_RUN_NO_UNDO())
        before, lost = self._receipts, False
        try:
            # With ``progress`` the background server does it as a job: hundreds of files take
            # longer than one request may.
            result = service.undo_repair_files(
                [receipt.operation_id for receipt in before], progress=lambda *_: None
            )
        except ValueError:
            raise  # refused, or it never arrived: this Undo changed nothing
        except Exception as error:
            lost, result = _answer_lost(error), {}
            if not (lost or _undone_in_journals(service, before)):
                raise
        told = {str(item["operation_id"]): item for item in entries(result.get("results"))}
        if listed := "results" in result:
            states = {name: str(item["state"]) for name, item in told.items()}
        else:  # the journals say what is undone, but not by whom
            states = dict.fromkeys(_undone_in_journals(service, before), _UNDONE_BY_SOMEONE)
        gone = {"undone", "already_undone", _UNDONE_BY_SOMEONE}
        left = self._receipts = tuple(
            receipt for receipt in before if states.get(receipt.operation_id) not in gone
        )
        waiting = {receipt.path for receipt in left}
        ours = {r.path for r in before if states.get(r.operation_id) == "undone"} - waiting
        # Another window may have put these back, and repaired them once more since.
        rest = [receipt for receipt in before if receipt.path not in ours | waiting]
        now = _files_now(service, rest)
        same, again, unsure = (
            sum(state is value for state in now.values()) for value in (False, True, None)
        )
        said = [
            text(n=count)
            for text, count in (
                (words.REPAIR_FILES_UNDONE, len(ours)),
                (words.REPAIR_FILES_ALREADY_BACK if listed else words.REPAIR_FILES_IS_UNDONE, same),
                (words.REPAIR_FILES_REPAIRED_AGAIN, again),
                (words.REPAIR_FILES_BACK_UNSURE, unsure),
                (words.REPAIR_FILES_UNDO_LEFT, 0 if lost else len(waiting)),
            )
            if count
        ]
        if waiting and lost:
            said.append(words.REPAIR_FILES_LOST())
        lines = [
            words.REPAIR_FILES_LINE_PROBLEM(
                file=_name(item["path"]), reason=audio_problem(str(item["error"]))
            )
            for item in told.values()
            if item.get("error")
        ]
        lines += shown_notices(
            [
                words.REPAIR_FILES_LINE_PROBLEM(
                    file=_name(item["path"]), reason=audio_problem(str(notice))
                )
                for item in told.values()
                if (notice := item.get("notice"))
            ]
        )
        return ActionOutcome(
            " ".join(said), tuple(lines), keep_undo=bool(left), result_files=tuple(sorted(ours))
        )

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        raise RuntimeError("Repair files has no other values to choose.")


def _answer_lost(error: BaseException) -> bool:
    """Whether the server may have gone on although this window got no answer."""

    from beatneat.automation.desktop_server import DesktopRunUnconfirmed, DesktopServerDisconnected

    return isinstance(error, (DesktopRunUnconfirmed, DesktopServerDisconnected))


def _made_elsewhere(error: ValueError) -> bool:
    """Whether another window or program carries out this very confirmation now."""

    from beatneat.automation.repair_files import ALREADY_RUNNING

    return ALREADY_RUNNING in str(error)


def _never_arrived(error: ValueError) -> bool:
    """Whether the server says that it never got the request."""

    from beatneat.automation.desktop_server import DesktopRequestNeverArrived

    return isinstance(error, DesktopRequestNeverArrived)


def _journaled(
    service: Any, paths: Sequence[Path], run_id: str | None = None
) -> dict[str, JournaledRepair] | None:
    """The recorded repairs of these files, or only those of one run; None when they can't be
    read."""

    from beatneat.automation.repair_files import journaled_repairs

    try:
        return journaled_repairs(service, paths, run_id=run_id)
    except Exception:
        return None


def _undone_in_journals(service: Any, receipts: Sequence[_Receipt]) -> tuple[str, ...]:
    """Which of these repairs the journals hold as undone, whoever undid them."""

    now = _journaled(service, [Path(receipt.path) for receipt in receipts]) or {}
    return tuple(
        name
        for receipt in receipts
        if (repair := now.get(name := receipt.operation_id)) is not None
        and repair.state in {"undone", "failed"}
    )


def _files_now(service: Any, undone: Sequence[_Receipt]) -> dict[str, bool | None]:
    """The files of these undone repairs: whether each was repaired once more since; None when
    nobody knows."""

    from beatneat.automation.repair_files import repaired_since

    if not undone:
        return {}
    journaled = _journaled(service, list({Path(receipt.path) for receipt in undone})) or {}
    since = repaired_since(journaled, {receipt.operation_id for receipt in undone})
    states: dict[str, set[bool | None]] = {}
    for receipt in undone:
        states.setdefault(receipt.path, set()).add(since[receipt.operation_id])
    return {
        path: True if True in found else None if None in found else False
        for path, found in states.items()
    }


def _from_journals(
    service: Any,
    plan: _Plan,
    run_id: str,
    *,
    lost: bool,
    ended: bool = False,
) -> dict[str, Any] | None:
    """What a write without an answer did, in the words of ``audio.repair_files.execute``: from the
    repairs that the journals hold under its own ``run_id``. ``lost``: it may still go on. None: it
    wrote nothing, or nobody knows."""

    now = _journaled(service, plan.paths, run_id)
    if now is None and not lost:
        return None
    new = [repair for repair in (now or {}).values() if repair.state in {"repaired", "unfinished"}]
    if not new and not lost and not ended:
        return None
    results: list[dict[str, Any]] = []
    for path, item in plan.items.items():
        steps = [
            {"kind": repair.kind, "state": repair.state, "operation_id": repair.operation_id}
            for repair in new
            if repair.path == str(path)
        ]
        done = {str(step["kind"]) for step in steps if step["state"] == "repaired"}
        if done and done >= {str(step["kind"]) for step in _planned(item)}:
            state = "repaired"
        elif lost:
            state = "unknown"
        elif len(done) < len(steps):
            state = "unfinished"
        else:
            state = "partly_repaired" if done else "not_started"
        results.append({"path": str(path), "state": state, "repairs": steps})
    # An open one is still the server's work, if that goes on.
    undo = [repair.operation_id for repair in new if repair.state == "repaired" or not lost]
    return {"results": results, "undo": {"arguments": {"operation_ids": undo}}}


def _why_left(item: Item) -> str | None:
    """Why a file that was not repaired as planned lost its tick."""

    said = {
        "partly_repaired": words.REPAIR_FILES_LEFT_PARTLY,
        "stopped": words.REPAIR_FILES_LEFT_PARTLY,
        "unfinished": words.REPAIR_FILES_LEFT_UNFINISHED,
        "unknown": words.REPAIR_FILES_LEFT_UNKNOWN,
    }.get(str(item["state"]))
    if said is not None:
        return said()
    return (
        audio_problem(str(item.get("error") or "")) or None if item["state"] == "failed" else None
    )


def _in_chip(row: ToolRow, value: str) -> bool:
    return isinstance(row.payload, Look) and row.payload.in_chip(value)


def _row(look: Look, labels: Mapping[str, str]) -> ToolRow:
    item, path = look.item, str(look.item["path"])
    changes = [change for step in _planned(item) for _name_, change in _changes(step)]
    left_out, change = "", None
    if changes:
        repairs = ", ".join(_NAMES[str(step["kind"])]() for step in _planned(item))
        change = changes[0]
        shown = change.text()
        if "hidden_songs" in look.kinds:
            shown += " · " + _history(_planned(item)[0])
    elif look.status == _UNREAD:
        repairs = words.REPAIR_FILES_UNREAD()
        left_out = shown = _why_unread(item)
    elif look.status == _CANNOT:
        repairs = words.REPAIR_FILES_CANNOT()
        left_out = shown = _sentence(_reason(_refused(item)[0]))
        if item.get("reason") == "hidden_by_name":
            repairs = words.REPAIR_FILES_HIDDEN_GROUP()
    else:
        repairs, shown = "", words.REPAIR_FILES_FINE()
    return ToolRow(
        key=path,
        cells=(labels.get(path, _name(path)), repairs, shown),
        why="",
        selectable=bool(changes),
        needs_choice=look.status == _CHOICE,
        tooltip=path,
        payload=look,
        change=change,
        left_out=left_out,
        unread=look.status == _UNREAD,
        unsolved=look.status == _CANNOT,
        answer="right" if look.status == _FINE else "",
    )


def _why_unread(item: Item) -> str:
    if refused := _refused(item):
        return _sentence(_reason(refused[0]))
    return words.REPAIR_FILES_WHY_FORMAT().rstrip(".")


def _left_out_lines(changed: Iterable[Path], gone: Iterable[Path]) -> tuple[str, ...]:
    return (
        *(words.REPAIR_FILES_LINE_CHANGED(file=path.name) for path in changed),
        *(words.REPAIR_FILES_LINE_GONE(file=path.name) for path in gone),
    )


def _receipts(files: Sequence[Item], undo: Item) -> tuple[_Receipt, ...]:
    paths = {
        str(step["operation_id"]): _Receipt(
            str(step["operation_id"]), str(item["path"]), step.get("kind") == "hidden_songs"
        )
        for item in files
        for step in entries(item.get("repairs"))
        if step.get("operation_id")
    }
    return tuple(
        paths[str(operation)]
        for operation in undo.get("operation_ids") or ()
        if str(operation) in paths
    )


def _result_line(item: Item) -> str:
    name, state = _name(item["path"]), str(item["state"])
    if state == "repaired":
        return words.REPAIR_FILES_LINE_DONE(file=name)
    if state == "not_started":
        return words.REPAIR_FILES_LINE_WAITING(file=name)
    reason = audio_problem(str(item.get("error") or ""))
    return words.REPAIR_FILES_LINE_PROBLEM(file=name, reason=reason or _why_left(item) or state)


__all__ = ["FLAGGED", "ONLY", "PLACE", "SELECTED", "RepairFilesTool"]
