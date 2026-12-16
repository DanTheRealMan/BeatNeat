"""Review local album cover files for one mapped Kodi device in Tools."""

from __future__ import annotations

import base64
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from beatneat.application.kodi_cover_guidance import SAVED_GUIDANCE, UNDO_GUIDANCE
from beatneat.application.plex_poster_state import image_size
from beatneat.ui.album_picture_undo import (
    GROUP,
    REVIEW,
    UNDO,
    PictureControls,
    PictureReview,
    picture_review,
    verified_pictures,
)
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import plural
from beatneat.ui.tool_run import (
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolAction,
    ToolFilter,
    ToolRow,
)
from beatneat.ui.write_confirmation import ChangeRow, CoverPicture, WriteConfirmationSpec

_OPERATIONS: Final = "media_servers.kodi.album_covers"
_SCAN: Final = f"{_OPERATIONS}.scan"
_ACTIONS: Final = {
    "new": "Save new cover",
    "replace": "Replace existing cover",
    "unchanged": "Already matches",
    "held": "Cannot save",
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
        )

    @property
    def selectable(self) -> bool:
        return bool(self.path and self.target and self.size > 0) and (
            (self.state == "new" and self.existing_size is None)
            or (self.state == "replace" and self.existing_size is not None)
        )

    def change(self) -> ChangeRow:
        before = "No picture" if self.existing_size is None else f"{self.existing_size:,} bytes"
        if self.ignored_names:
            kept = f"Keep {', '.join(self.ignored_names)}"
            before = kept if self.existing_size is None else f"{before} · {kept}"
        return ChangeRow(
            self.album,
            "Album cover",
            before,
            f"{self.target} · {self.size:,} bytes",
            tooltip=f"{self.path} → {self.target} · {before} → {self.size:,} bytes",
        )


@dataclass(frozen=True, slots=True)
class _Plan:
    cover: _Cover
    confirmation_id: str = field(repr=False)
    group: str | None = field(default=None, repr=False)


def _device(query: Mapping[str, Any] | None) -> str:
    return str((query or {}).get("device") or "").strip()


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


class KodiAlbumCoverTool:
    key = "kodi_album_covers"
    name = "Kodi album covers"
    description = (
        "Use the saved album picture as the shared cover in its folder. "
        "For artist.jpg, choose Artist images > Kodi artist picture."
    )
    help_topic = "media-servers"
    columns: tuple[str, ...] = ("Album", "Cover file", "Action", "Source track")
    why_column = "What the check found"
    noun = "cover"
    progress_unit = "covers"
    cancellable = True
    takes_query = True
    preview_progress = True
    pages = True
    apply_kind = "write"
    apply_text = "Save covers…"
    undo_text = "Undo cover file…"
    full_tool_key = "media_servers_settings"
    full_tool_label = "Set up Kodi"
    actions = (
        ToolAction(
            "scan",
            "Scan saved folders in Kodi…",
            "Preview the folders with new pictures from the last save on this device.",
            progress_text="Checking the saved folders…",
        ),
    )
    _saved: tuple[_Plan, ...] = ()
    filters = (
        ToolFilter(
            "device",
            "Kodi device",
            placeholder="Saved Kodi device name",
            tooltip="Use Kodi for an unnamed device.",
        ),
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
        # The check returns every folder. Tools pages the rows locally.
        if offset:
            raise ValueError("Check the whole device again.")
        device = _device(query)
        if not device:
            return AuditOutcome((), "Choose a Kodi device", "Enter its saved device name.", 0)
        result = service.check_kodi_album_covers(
            device, progress=progress, is_cancelled=is_cancelled
        )
        rows: list[ToolRow] = []
        for index, item in enumerate(result["items"]):
            cover = _Cover.read(device, item)
            rows.append(
                ToolRow(
                    f"{index}:{cover.path}",
                    (cover.album, cover.target, _ACTIONS[cover.state], cover.path),
                    item["reason"],
                    selectable=cover.selectable,
                    needs_choice=cover.selectable,
                    payload=cover,
                )
            )
        count = sum(row.selectable for row in rows)
        return AuditOutcome(
            tuple(rows),
            f"{plural(count, 'cover')} available",
            "Select new covers together or one replacement on its own.",
            count,
            cancelled=bool(result.get("cancelled")),
            read=len(rows),
            total=result.get("total", len(rows)),
            lines=(SAVED_GUIDANCE,),
        )

    def preview(
        self,
        service: Any,
        rows: Sequence[ToolRow],
        *,
        query: Mapping[str, Any] | None = None,
        progress: Progress | None = None,
    ) -> PreviewOutcome:
        if not rows or not all(row.selectable for row in rows):
            return PreviewOutcome(None, 0, "Select a cover available to save.")
        covers: list[_Cover] = [row.payload for row in rows]
        device = _device(query) if query is not None else covers[0].device
        if (
            not all(cover.selectable and cover.device == device for cover in covers)
            or len({cover.target for cover in covers}) != len(covers)
            or len({cover.path for cover in covers}) != len(covers)
        ):
            return PreviewOutcome(None, 0, "The selection changed. Check the device again.")
        replace = any(cover.state == "replace" for cover in covers)
        if replace and len(covers) != 1:
            return PreviewOutcome(None, 0, "Select one replacement at a time, on its own.")

        plans: list[_Plan] = []
        pictures = None
        group = None
        selected = None
        if len(covers) > 1:
            arguments = {"device": device, "paths": [cover.path for cover in covers]}
            selection = service.invoke(
                GROUP + "preview",
                arguments,
                controls=PictureControls(progress) if progress else None,
            )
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
                return PreviewOutcome(None, 0, "The selection changed. Check the device again.")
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
                return PreviewOutcome(None, 0, "A cover or folder changed. Check the device again.")
            if cover.existing_size is not None:
                current = _picture(
                    result.get("current_picture"),
                    f"Current picture · {cover.existing_size:,} bytes",
                )
                new = _picture(result.get("new_picture"), f"New picture · {cover.size:,} bytes")
                if current is None or new is None:
                    return PreviewOutcome(None, 0, "Both pictures are needed. Preview again.")
                pictures = (current, new)
            plans.append(_Plan(cover, confirmation, group))

        if len({plan.confirmation_id for plan in plans}) != len(plans):
            return PreviewOutcome(None, 0, "The cover confirmations are not unique. Preview again.")
        summary = (
            "Replace this folder's shared picture with the saved album cover."
            if replace
            else f"Save {plural(len(covers), 'new cover')} in the listed folders."
        )
        spec = WriteConfirmationSpec(
            title="Replace album cover" if replace else "Save album covers",
            scope=f"{device} · {covers[0].path}" if len(covers) == 1 else device,
            summary=summary,
            rows=tuple(cover.change() for cover in covers),
            steps=(
                "Check each source and folder again. Back up any replaced picture.",
                SAVED_GUIDANCE,
            ),
            unchanged=("music files", "artist pictures", "Kodi's cache"),
            reversibility=(
                "Undo restores the verified original picture."
                if replace
                else "Undo the saved pictures together or one at a time in Activity. "
                "Undo moves matching pictures into managed recovery."
                if group
                else "Undo moves the picture into managed recovery."
            ),
            confirm_label="Replace cover" if replace else "Save covers",
            required_acknowledgement="Replace the existing shared cover" if replace else "",
            picture_comparison=pictures,
        )
        return PreviewOutcome(spec, len(plans), summary, context=tuple(plans))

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
            raise ValueError("Preview the exact covers before writing.")
        if group := plans[0].group:
            if any(plan.group != group for plan in plans):
                raise ValueError("Preview the exact selection again.")
            result = service.invoke(
                GROUP + "execute",
                {"confirmation_id": group},
                controls=PictureControls(progress, is_cancelled),
            )
            count, issues = verified_pictures(
                group, tuple(p.confirmation_id for p in plans), result, undo=False
            )
            message = f"Saved {count:,} of {plural(len(plans), 'picture')}."
            if count:
                message += f" Undo together or individually in Activity. {SAVED_GUIDANCE}"
            return ApplyOutcome(
                message,
                group if count else None,
                count,
                problems=issues,
                lines=tuple(
                    f"{plan.cover.album} · {plan.cover.target} · Saved." for plan in plans[:count]
                ),
                context=plans[:count],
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
            "Cover write result unavailable. Check Activity."
            if problems and not done
            else f"Saved and verified {done:,} of {plural(len(plans), 'cover')}."
        )
        if done:
            message += f" Undo each cover in Activity. {SAVED_GUIDANCE}"
        return ApplyOutcome(
            message,
            receipts[0] if done == 1 else None,
            done,
            problems=problems,
            lines=tuple(lines),
            context=plans[:done],
        )

    def on_applied(self, outcome: ApplyOutcome) -> None:
        # Preserve the verified subset across the page's automatic check after a partial save.
        self._saved = tuple(plan for plan in outcome.context if plan.cover.state == "new")

    def run_action(
        self,
        service: Any,
        key: str,
        rows: Sequence[ToolRow],
        query: Mapping[str, Any],
    ) -> PreviewOutcome:
        plans = self._saved
        device = _device(query)
        if key != "scan" or not plans or any(plan.cover.device != device for plan in plans):
            return PreviewOutcome(
                None,
                0,
                "Save new pictures here first. For earlier saves, use Kodi's Update library.",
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
            return PreviewOutcome(None, 0, "The saved folders changed. Check the device again.")
        summary = f"Ask {device} to scan {plural(len(plans), 'folder')} for new album pictures."
        spec = WriteConfirmationSpec(
            title="Scan saved folders in Kodi",
            kind="change",
            eyebrow="Updates Kodi's library",
            summary=summary,
            scope=device,
            rows=tuple(
                ChangeRow(plan.cover.album, "Folder", folder, "Scan in Kodi", tooltip=folder)
                for plan, folder in zip(plans, folders, strict=True)
            ),
            steps=("Wait for Kodi to finish any current scan. Scan one folder at a time.",),
            unchanged=("music files", "saved pictures"),
            reversibility="The pictures keep their own Undo in Activity. Kodi scans have no Undo.",
            confirm_label="Scan folders",
        )
        return PreviewOutcome(spec, len(plans), summary, context=confirmation)

    def apply_action(
        self, service: Any, key: str, preview: PreviewOutcome, progress: Progress
    ) -> ApplyOutcome:
        if key != "scan" or not preview.spec or not preview.context:
            raise ValueError("Preview the saved folders again.")
        run = service.submit_operation_run(
            _SCAN, {"confirmation_id": preview.context}, transport="desktop"
        )
        if not isinstance(run, Mapping) or not run.get("run_id"):
            return ApplyOutcome("The scan could not start. The saved pictures stay in place.", None)
        return ApplyOutcome(
            "Kodi scan requested. Follow progress in Activity, or pause or cancel it there. "
            "The saved pictures stay in place even if Kodi is offline.",
            None,
        )

    def needs_undo_review(self, outcome: ApplyOutcome) -> bool:
        return bool(outcome.context and outcome.context[0].group)

    def review_undo(
        self, service: Any, outcome: ApplyOutcome, progress: Progress
    ) -> PreviewOutcome:
        group = outcome.undo_operation_id
        if not group:
            raise ValueError("Choose the saved pictures in Activity.")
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
            "Restore the original picture from its verified backup."
            if cover.state == "replace"
            else "Move the new picture into managed recovery."
        )
        return WriteConfirmationSpec(
            title="Undo album cover file",
            summary=action,
            scope=cover.target,
            rows=(ChangeRow(cover.album, "Cover file", cover.target, action),),
            steps=("Verify the picture still matches the one written.", UNDO_GUIDANCE),
            unchanged=("music files", "Kodi's cache"),
            confirm_label="Undo cover file",
        )

    def undo(self, service: Any, operation_id: str) -> str:
        result = service.invoke(f"{_OPERATIONS}.undo", {"operation_id": operation_id})
        if result.get("status") != "undone" or result.get("operation_id") != operation_id:
            raise ValueError("Undo result unavailable. Check Activity.")
        return str(result["message"])

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        return "Choose Artist images > Kodi artist picture to save artist.jpg."
