"""Tools > Media servers > Kodi > Album covers: the shared cover file of each album's folder.

**Check** compares each album's saved picture with the cover file in its folder, for the folders one
Kodi sees. New covers are saved together, after one confirmation; a picture that is there already is
replaced on its own, with both pictures side by side. Every write is backed up, verified and has an
Undo. **More > Scan saved folders in Kodi** then asks that Kodi to look at the folders with new
covers. Artist pictures are not part of this: Artist images saves them."""

from __future__ import annotations

import base64
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from beatneat.application.plex_poster_state import image_size
from beatneat.automation.desktop_server import DesktopRunUnconfirmed, DesktopServerDisconnected
from beatneat.ui import review_messages as words
from beatneat.ui.album_picture_undo import (
    GROUP,
    REVIEW,
    UNDO,
    PictureControls,
    PictureReview,
    picture_review,
    verified_pictures,
)
from beatneat.ui.kodi_library_tool import job_outcome
from beatneat.ui.media_servers_page import KODI_COVERS, OUTSIDE, KodiTask, ServerPlaces, device_of
from beatneat.ui.path_words import path_end
from beatneat.ui.server_job_watch import JobEnd
from beatneat.ui.service_task import Progress
from beatneat.ui.storage_sizes import storage_size
from beatneat.ui.tool_common import mapping, plural
from beatneat.ui.tool_left_open import UNREADABLE
from beatneat.ui.tool_model import (
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolAction,
    ToolFilter,
    ToolRow,
    Why,
)
from beatneat.ui.tool_server_service import submit_run
from beatneat.ui.write_confirmation import ChangeRow, CoverPicture, WriteConfirmationSpec

if TYPE_CHECKING:
    from beatneat.ui.tool_run import ToolRunPage

_OPERATIONS: Final = "media_servers.kodi.album_covers"
_SCAN: Final = f"{_OPERATIONS}.scan"
# Albums that the confirmation names when it leaves some out; it counts them all.
_NAMED: Final = 8
# The chips, by the state the check gives a folder.
_CHIPS: Final = (
    ("new", words.KODI_COVERS_NEW),
    ("replace", words.KODI_COVERS_REPLACE),
    ("unchanged", words.KODI_COVERS_RIGHT),
    ("held", words.KODI_COVERS_HELD),
)
_ACTIONS: Final = {
    "new": words.KODI_SAVES,
    "replace": words.KODI_REPLACES,
    "unchanged": words.KODI_COVERS_RIGHT,
    "held": words.KODI_COVERS_HELD,
}
_WHY: Final = {
    "new": words.KODI_WHY_NEW,
    "replace": words.KODI_WHY_REPLACE,
    "unchanged": words.KODI_WHY_RIGHT,
}


@dataclass(frozen=True, slots=True)
class _Cover:
    device: str
    path: str
    album: str
    target: str
    state: str
    size: int
    existing_size: int | None
    ignored_names: tuple[str, ...] = ()
    reason: str = field(default="", compare=False)
    # Whether nobody could look at the folder, as when its drive is off.
    unread: bool = field(default=False, compare=False)

    @classmethod
    def read(cls, device: str, item: Mapping[str, Any]) -> _Cover:
        return cls(
            device,
            item["path"],
            item["album"],
            item["target"],
            item["state"],
            item["size_bytes"],
            item["existing_size_bytes"],
            tuple(item.get("ignored_names", ())),
            str(item.get("reason") or ""),
            bool(item.get("unread")),
        )

    @property
    def selectable(self) -> bool:
        return bool(self.path and self.target and self.size > 0) and (
            (self.state == "new" and self.existing_size is None)
            or (self.state == "replace" and self.existing_size is not None)
        )

    def change(self) -> ChangeRow:
        before = (
            words.TOOL_KODI_NO_PICTURE()
            if self.existing_size is None
            else storage_size(self.existing_size)
        )
        after = storage_size(self.size)
        if self.ignored_names:
            # Other pictures in the folder stay. Under "Now" they would be struck through.
            after += " · " + words.TOOL_KODI_KEEP(names=", ".join(self.ignored_names))
            if self.existing_size is None:
                # There is a picture, only not under the name that Kodi reads.
                before = words.KODI_COVERS_NO_FILE(file=Path(self.target).name)
        return ChangeRow(
            self.album,
            words.TOOL_KODI_COVER(),
            before,
            f"{path_end(self.target)} · {after}",
            tooltip=f"{self.path} → {self.target} · {before} → {after}",
        )


@dataclass(frozen=True, slots=True)
class _Plan:
    cover: _Cover
    confirmation_id: str = field(repr=False)
    group: str | None = field(default=None, repr=False)
    row: str = field(default="", compare=False)  # the listed row it saves


def _picture(encoded: object, caption: str) -> CoverPicture | None:
    """Only bounded thumbnails go to the confirmation, never the full-size files."""

    if not isinstance(encoded, str) or not encoded or len(encoded) > 4_000_000:
        return None
    try:
        data = base64.b64decode(encoded, validate=True)
    except ValueError:
        return None
    dimensions = image_size(data)
    if not dimensions or max(dimensions) > 2048:
        return None
    return CoverPicture(data, caption)


def _in_chip(row: ToolRow, value: str) -> bool:
    return bool(row.payload.state == value)


class KodiAlbumCoverTool(KodiTask):
    key = "kodi_album_covers"
    task = KODI_COVERS
    description = words.KODI_COVERS_START.text
    start_text = words.KODI_COVERS_START.text
    touches = ("server", "undo")
    columns: tuple[str, ...] = (
        words.KODI_ALBUM.text,
        words.KODI_COVER_FILE.text,
        words.KODI_PICTURES_CHANGE.text,
    )
    change_column = words.KODI_PICTURES_CHANGE.text
    column_widths = (240, 420, 190)
    item_heading = words.KODI_ALBUM.text
    noun = "cover"
    progress_unit = "covers"
    cancellable = True
    preview_progress = True
    apply_kind = "write"
    actions = (
        ToolAction(
            "scan",
            words.KODI_SCAN.text,
            words.KODI_SCAN_TIP.text,
            progress_text=words.KODI_SCAN_PLAN.text,
            progress_unit="folders",
            writes="change",
        ),
    )
    _saved: tuple[_Plan, ...] = ()
    other_filters = (
        ToolFilter(
            "show",
            words.SERVERS_SHOW.text,
            kind="chips",
            choices=tuple((label.text, state) for state, label in _CHIPS),
            match=_in_chip,
            tooltip=words.KODI_COVERS_CHIPS_TIP.text,
        ),
    )

    @property
    def server_name(self) -> str:
        return words.KODI_FOLDERS()

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        device = device_of(query)
        if not device:
            raise ValueError(words.KODI_DEVICE_FIRST())
        result = service.check_kodi_album_covers(
            device, progress=progress, is_cancelled=is_cancelled
        )
        stopped = bool(result.get("cancelled"))
        actions = {state: label() for state, label in _ACTIONS.items()}
        rows = tuple(
            self._row(index, _Cover.read(device, item), stopped, actions)
            for index, item in enumerate(result["items"])
        )
        states = Counter(row.payload.state for row in rows)
        counts = {state: states[state] for state, _label in _CHIPS}
        count = sum(row.selectable for row in rows)
        unread, unsolved = sum(row.unread for row in rows), sum(row.unsolved for row in rows)
        outside = int(result.get("not_mapped") or 0)
        notes = [words.KODI_COVERS_READ(n=len(rows) - unread, device=device)]
        if unread:
            notes.append(words.KODI_COVERS_UNREAD(n=unread))
        if outside:
            notes.append(words.KODI_COVERS_OUTSIDE(n=outside, device=device))
        return self.ended(
            AuditOutcome(
                rows,
                # The saved record of the last check stays in English.
                f"{plural(count, 'cover')} available",
                " ".join(notes),
                count,
                cancelled=stopped,
                read=len(rows) + (0 if stopped else outside),
                total=result.get("total", len(rows)) + outside,
                counts=counts,
            ),
            unread={UNREADABLE: unread, OUTSIDE: outside},
            unsolved=unsolved,
            compared=len(rows) > unread,
        )

    @staticmethod
    def _row(index: int, cover: _Cover, stopped: bool, actions: Mapping[str, str]) -> ToolRow:
        action = actions[cover.state]
        selectable = cover.selectable
        return ToolRow(
            f"{index}:{cover.path}",
            (cover.album, path_end(cover.target), action),
            "",
            tooltip=cover.target,
            selectable=selectable,
            # A picture that is there already is replaced on its own: nobody ticks it by default.
            needs_choice=selectable and cover.state == "replace",
            starts_unchecked=stopped,  # a check that was stopped ticks nothing for you
            payload=cover,
            left_out=""
            if selectable
            else action
            if cover.state == "unchanged"
            else actions["held"],
            unread=cover.unread,
            unsolved=not selectable and cover.state != "unchanged" and not cover.unread,
        )

    def found_text(self, found: int) -> str:
        if found:
            return words.KODI_COVERS_FOUND(n=found)
        return self.nothing_found(words.KODI_COVERS_NONE)

    def why(self, row: ToolRow) -> Why:
        cover: _Cover = row.payload
        reason = _WHY.get(cover.state)
        facts = [(words.KODI_PICTURE_FROM(), cover.path)]
        if cover.ignored_names:
            facts.append((words.KODI_LEFT_THERE(), ", ".join(cover.ignored_names)))
        return Why(
            title=cover.album,
            path=cover.target,
            text=reason() if reason is not None else cover.reason,
            facts=tuple(facts),
        )

    def apply_label(self, count: int) -> str:
        return words.KODI_COVERS_APPLY(n=count)

    def preview(
        self,
        service: Any,
        rows: Sequence[ToolRow],
        *,
        query: Mapping[str, Any] | None = None,
        progress: Progress | None = None,
    ) -> PreviewOutcome:
        if not rows or not all(row.selectable for row in rows):
            return PreviewOutcome(None, 0, words.TOOL_KODI_AVAILABLE())
        covers: list[_Cover] = [row.payload for row in rows]
        device = device_of(query) if query is not None else covers[0].device
        if (
            not all(cover.selectable and cover.device == device for cover in covers)
            or len({cover.target for cover in covers}) != len(covers)
            or len({cover.path for cover in covers}) != len(covers)
        ):
            return PreviewOutcome(None, 0, words.TOOL_KODI_CHANGED())
        replace = any(cover.state == "replace" for cover in covers)
        if replace and len(covers) != 1:
            return PreviewOutcome(None, 0, words.TOOL_KODI_SINGLE())

        keys = {row.payload.path: row.key for row in rows}
        plans: list[_Plan] = []
        pictures = None
        group = None
        selected = None
        left: list[_Cover] = []
        if len(covers) > 1:
            covers, left, selection = self._as_shown(service, device, covers, progress)
            if not covers:
                return PreviewOutcome(None, 0, words.KODI_COVERS_ALL_CHANGED())
            if selection.get("cancelled"):
                return PreviewOutcome(None, 0, words.SERVERS_CANCELLED())
            group = selection.get("confirmation_id")
            selected = selection.get("items")
            if (
                not isinstance(group, str)
                or not group.strip()
                or selection.get("status") != "ready"
                or selection.get("group_id") != group
                or selection.get("device") != device
                or selection.get("count") != len(covers)
                or not isinstance(selected, list)
                or len(selected) != len(covers)
            ):
                return PreviewOutcome(None, 0, words.TOOL_KODI_CHANGED())
        for index, cover in enumerate(covers):
            if selected is not None:
                result = selected[index]
                confirmation = result.get("operation_id")
            else:
                result = service.invoke(
                    f"{_OPERATIONS}.preview",
                    {"device": device, "path": cover.path, "replace_existing": replace},
                )
                confirmation = result.get("confirmation_id")
            if (
                not isinstance(confirmation, str)
                or not confirmation.strip()
                or _Cover.read(device, result) != cover
            ):
                return PreviewOutcome(None, 0, words.TOOL_KODI_FOLDER_CHANGED())
            if cover.existing_size is not None:
                current = _picture(
                    result.get("current_picture"),
                    words.TOOL_KODI_CURRENT(size=storage_size(cover.existing_size)),
                )
                new = _picture(
                    result.get("new_picture"), words.TOOL_KODI_NEW(size=storage_size(cover.size))
                )
                if current is None or new is None:
                    return PreviewOutcome(None, 0, words.TOOL_KODI_BOTH())
                pictures = (current, new)
            plans.append(_Plan(cover, confirmation, group, keys[cover.path]))

        if len({plan.confirmation_id for plan in plans}) != len(plans):
            return PreviewOutcome(None, 0, words.TOOL_KODI_UNIQUE())
        summary = (
            words.TOOL_KODI_REPLACE_NOTE() if replace else words.TOOL_KODI_SAVE_NOTE(n=len(covers))
        )
        spec = WriteConfirmationSpec(
            title=words.TOOL_KODI_REPLACE_TITLE() if replace else words.TOOL_KODI_SAVE_TITLE(),
            scope=f"{device} · {covers[0].path}" if len(covers) == 1 else device,
            summary=summary,
            problems=(
                (
                    words.KODI_COVERS_LEFT_OUT(
                        n=len(left),
                        names=", ".join(cover.album for cover in left[:_NAMED])
                        + (" …" if len(left) > _NAMED else ""),
                    ),
                )
                if left
                else ()
            ),
            rows=tuple(cover.change() for cover in covers),
            steps=(
                words.TOOL_KODI_BACKUP(),
                (words.KODI_COVERS_CACHED if replace else words.KODI_COVERS_SCAN)(),
            ),
            unchanged=(
                words.TOOL_KODI_MUSIC(),
                words.TOOL_KODI_ARTIST_IMAGES(),
                words.TOOL_KODI_CACHE(),
            ),
            reversibility=(
                words.TOOL_KODI_RESTORE()
                if replace
                else words.TOOL_KODI_RECOVER_TOGETHER()
                if group
                else words.TOOL_KODI_RECOVER()
            ),
            confirm_label=words.TOOL_KODI_REPLACE_COVER()
            if replace
            else words.TOOL_KODI_SAVE_COVERS(),
            required_acknowledgement=words.TOOL_KODI_ACKNOWLEDGE() if replace else "",
            picture_comparison=pictures,
        )
        return PreviewOutcome(spec, len(plans), summary, context=tuple(plans))

    @staticmethod
    def _as_shown(
        service: Any, device: str, covers: list[_Cover], progress: Progress | None
    ) -> tuple[list[_Cover], list[_Cover], Mapping[str, Any]]:
        """The covers a new look finds exactly as the list shows them, those it doesn't, and
        the service's plan for the first ones. Only what the person saw is saved."""

        def plan(chosen: list[_Cover]) -> Mapping[str, Any]:
            result: Mapping[str, Any] = service.invoke(
                GROUP + "preview",
                {"device": device, "paths": [cover.path for cover in chosen]},
                controls=PictureControls(progress) if progress else None,
            )
            return result

        def split(items: Sequence[Mapping[str, Any]]) -> tuple[list[_Cover], list[_Cover]]:
            now = {item["path"]: _Cover.read(device, item) for item in items}
            same: list[_Cover] = []
            changed: list[_Cover] = []
            for cover in covers:
                (same if now.get(cover.path) == cover else changed).append(cover)
            return same, changed

        try:
            selection = plan(covers)
        except (DesktopServerDisconnected, DesktopRunUnconfirmed):
            raise  # no answer says nothing about the folders
        except (ValueError, RuntimeError):
            # One folder that can't be saved refuses them all, without a name. Look which.
            same, changed = split(service.check_kodi_album_covers(device)["items"])
            if not changed:
                raise
        else:
            items = selection.get("items")
            if not isinstance(items, list) or len(items) != len(covers):
                return covers, [], selection
            same, changed = split(items)
            if not changed:
                return covers, [], selection
        return same, changed, plan(same) if same else {}

    def holds_between_items(self, preview: PreviewOutcome) -> bool:
        return bool(preview.context and preview.context[0].group)

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        return self.apply_with_stop(service, preview, progress, lambda: False)

    def apply_with_stop(
        self,
        service: Any,
        preview: PreviewOutcome,
        progress: Progress,
        is_cancelled: Callable[[], bool],
    ) -> ApplyOutcome:
        plans: tuple[_Plan, ...] = preview.context
        if preview.spec is None or not plans or preview.count != len(plans):
            raise ValueError(words.SERVERS_CHECK_AGAIN())
        if group := plans[0].group:
            if any(plan.group != group for plan in plans):
                raise ValueError(words.SERVERS_CHECK_AGAIN())
            result = service.invoke(
                GROUP + "execute",
                {"confirmation_id": group},
                controls=PictureControls(progress, is_cancelled),
            )
            count, issues = verified_pictures(
                group, tuple(p.confirmation_id for p in plans), result, undo=False
            )
            return ApplyOutcome(
                self._saved_words(plans, count),
                group if count else None,
                count,
                problems=issues,
                lines=tuple(
                    # The whole path: a line of a result has no hover text.
                    f"{plan.cover.album} · {plan.cover.target} · Saved."
                    for plan in plans[:count]
                ),
                context=plans[:count],
                written=tuple(plan.row for plan in plans[:count]),
            )
        receipts: list[str] = []
        lines: list[str] = []
        problems: tuple[str, ...] = ()
        progress(0, len(plans), "Checking the confirmed covers")
        for plan in plans:
            if is_cancelled():
                break
            try:
                result = service.invoke(
                    f"{_OPERATIONS}.execute", {"confirmation_id": plan.confirmation_id}
                )
                receipt = result.get("operation_id")
                if result.get("status") != "written" or receipt != plan.confirmation_id:
                    raise ValueError("The confirmed cover receipt could not be verified.")
            except Exception as error:
                # A reply can be lost after a commit. Never retry it or claim nothing changed.
                problems = (f"Stopped at {plan.cover.target}. {error} Check Activity.",)
                break
            receipts.append(receipt)
            message = result.get("message") or "Saved cover."
            lines.append(f"{plan.cover.album} · {plan.cover.target} · {message}")
            progress(len(receipts), len(plans), "Saved and verified the cover")
        done = len(receipts)
        message = (
            words.KODI_COVERS_UNKNOWN() if problems and not done else self._saved_words(plans, done)
        )
        return ApplyOutcome(
            message,
            receipts[0] if done == 1 else None,
            done,
            problems=problems,
            lines=tuple(lines),
            context=plans[:done],
            written=tuple(plan.row for plan in plans[:done]),
        )

    @staticmethod
    def _saved_words(plans: Sequence[_Plan], done: int) -> str:
        """What was saved, and how Kodi comes to show it."""

        count = len(plans)
        text = (
            words.KODI_COVERS_SAVED(n=done)
            if done == count
            else words.KODI_COVERS_PART(done=done, n=count)
        )
        if done:
            replaced = plans[0].cover.state == "replace"
            text += " " + (words.KODI_COVERS_CACHED if replaced else words.KODI_COVERS_SCAN)()
        return text

    def on_applied(self, outcome: ApplyOutcome) -> None:
        # The covers that More > Scan offers: only those this save verified.
        self._saved = tuple(plan for plan in outcome.context if plan.cover.state == "new")

    def run_action(
        self,
        service: Any,
        key: str,
        rows: Sequence[ToolRow],
        query: Mapping[str, Any],
    ) -> PreviewOutcome:
        plans = self._saved
        device = device_of(query)
        if key != "scan" or not plans or any(plan.cover.device != device for plan in plans):
            return PreviewOutcome(
                None,
                0,
                words.TOOL_KODI_SAVE_FIRST(),
            )
        receipts = [plan.confirmation_id for plan in plans]
        folders = [str(Path(plan.cover.target).parent) for plan in plans]
        result = service.invoke(f"{_SCAN}.preview", {"device": device, "operation_ids": receipts})
        confirmation = result.get("confirmation_id")
        if (
            result.get("status") != "ready"
            or str(result.get("device")).casefold() != device.casefold()
            or result.get("operation_ids") != receipts
            or result.get("folders") != folders
            or not isinstance(confirmation, str)
            or not confirmation.strip()
        ):
            return PreviewOutcome(None, 0, words.TOOL_KODI_SAVED_CHANGED())
        summary = words.TOOL_KODI_SCAN_SUMMARY(n=len(plans), device=device)
        spec = WriteConfirmationSpec(
            title=words.TOOL_KODI_SCAN_TITLE(),
            kind="change",
            eyebrow=words.TOOL_KODI_UPDATES(),
            summary=summary,
            scope=device,
            rows=tuple(
                ChangeRow(
                    plan.cover.album,
                    words.TOOL_KODI_FOLDER(),
                    None,
                    folder,
                    tooltip=folder,
                )
                for plan, folder in zip(plans, folders, strict=True)
            ),
            steps=(words.TOOL_KODI_WAIT(),),
            unchanged=(words.TOOL_KODI_MUSIC(), words.TOOL_KODI_PICTURES()),
            reversibility=words.TOOL_KODI_SCAN_UNDO(),
            no_undo=True,
            confirm_label=words.TOOL_KODI_SCAN_CONFIRM(),
        )
        return PreviewOutcome(spec, len(plans), summary, context=confirmation)

    def apply_action(
        self, service: Any, key: str, preview: PreviewOutcome, progress: Progress
    ) -> ApplyOutcome:
        if key != "scan" or not preview.spec or not preview.context:
            raise ValueError(words.SERVERS_CHECK_AGAIN())
        progress(0, preview.count, words.KODI_SCAN_WAIT(n=preview.count))
        run = submit_run(service, _SCAN, {"confirmation_id": preview.context})
        if not isinstance(run, Mapping) or not run.get("run_id"):
            return ApplyOutcome(words.KODI_SCAN_NOT_STARTED(), None)
        return job_outcome(str(run["run_id"]), words.KODI_SCAN_STARTED())

    def on_action_applied(self, page: ToolRunPage, result: ApplyOutcome) -> None:
        ServerPlaces.of(page).scan_requested(result)

    def job_progress(self, progress: Mapping[str, Any]) -> str:
        total = int(progress.get("total") or len(self._saved))
        if progress.get("message") == "Kodi is scanning a folder":
            return words.KODI_SCANNING_FOLDER(at=int(progress.get("done") or 0) + 1, total=total)
        return words.KODI_SCAN_WAIT(n=total)

    def job_ended(self, page: ToolRunPage, run: Mapping[str, Any]) -> JobEnd:
        result = mapping(run.get("result"))
        if run.get("status") == "completed" and result.get("status") == "completed":
            if result.get("scan_status") == "finished":
                return JobEnd(words.KODI_SCAN_FINISHED(n=int(result["done_count"])), "ok")
            return JobEnd(words.KODI_SCAN_UNCONFIRMED(), "neutral")
        return super().job_ended(page, run)

    def needs_undo_review(self, outcome: ApplyOutcome) -> bool:
        return bool(outcome.context and outcome.context[0].group)

    def review_undo(
        self, service: Any, outcome: ApplyOutcome, progress: Progress
    ) -> PreviewOutcome:
        group = outcome.undo_operation_id
        if not group:
            raise ValueError(words.KODI_COVERS_IN_ACTIVITY())
        result = service.invoke(REVIEW, {"group_id": group}, controls=PictureControls(progress))
        expected = {p.confirmation_id: p.cover.target for p in outcome.context}
        review = picture_review(group, expected, result)
        return PreviewOutcome(
            review.spec, len(review.operations), review.spec.summary, context=review
        )

    def undo_reviewed(
        self,
        service: Any,
        review: PictureReview,
        progress: Progress,
        is_cancelled: Callable[[], bool],
    ) -> str:
        result = service.invoke(
            UNDO,
            {"confirmation_id": review.confirmation},
            controls=PictureControls(progress, is_cancelled),
        )
        return review.result(result)

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        cover: _Cover = outcome.context[0].cover
        action = (
            words.TOOL_KODI_RESTORE_BACKUP()
            if cover.state == "replace"
            else words.TOOL_KODI_MOVE_PICTURE()
        )
        return WriteConfirmationSpec(
            title=words.TOOL_KODI_UNDO_TITLE(),
            summary=action,
            scope=cover.target,
            rows=(
                ChangeRow(
                    cover.album,
                    words.TOOL_KODI_COVER_FILE(),
                    path_end(cover.target),
                    action,
                    tooltip=f"{cover.target} · {action}",
                ),
            ),
            steps=(words.TOOL_KODI_VERIFY_PICTURE(), words.KODI_COVERS_UNDONE()),
            unchanged=(words.TOOL_KODI_MUSIC(), words.TOOL_KODI_CACHE()),
            confirm_label=words.TOOL_KODI_UNDO_COVER(),
        )

    def undo(self, service: Any, operation_id: str) -> str:
        result = service.invoke(f"{_OPERATIONS}.undo", {"operation_id": operation_id})
        if result.get("status") != "undone" or result.get("operation_id") != operation_id:
            raise ValueError("Undo result unavailable. Check Activity.")
        return str(result["message"])

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        return words.TOOL_KODI_SINGLE()


__all__ = ["KodiAlbumCoverTool"]
