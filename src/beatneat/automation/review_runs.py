"""A single confirmed Review Apply over bounded, independently recoverable transactions."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from itertools import batched
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from sqlalchemy import select

from beatneat.application.apply_failure_text import run_ended_message
from beatneat.application.apply_parts import (
    PartQueue,
    PlannedParts,
    TooManyPlaylistLines,
    WrittenParts,
    approval_mark,
    look_at_later,
)
from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationError
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.playlists_left import playlists_left_in
from beatneat.application.review_tag_history import recovered_part
from beatneat.application.run_capacity import allowed_for_run, offer
from beatneat.application.write_readiness import MEMBER_BUILD_ERRORS, member_build_document
from beatneat.db.models import IdentificationCandidateModel
from beatneat.db.review_runs import Document, ReviewRunStore, digest, forget_reviews
from beatneat.ui import messages_review as run_words

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

PART_SIZE = 256
Rows = list[dict[str, str]]
Progress = Callable[[int, int, str], None]
_WRITER = Lock()


class ShortPart(ValueError):
    """Fewer than two writable songs remain. Use single-file authority for the survivor."""

    def __init__(self, refused: list[Document]) -> None:
        self.refused = refused


def parts(rows: Rows, albums: dict[str, str]) -> Iterator[Rows]:
    groups: dict[tuple[bool, str], Rows] = {}
    for row in rows:
        album = albums.get(row["candidate_id"])
        groups.setdefault((bool(album), album or row["candidate_id"]), []).append(row)
    page: Rows = []
    for group in groups.values():
        if len(group) <= PART_SIZE and len(page) + len(group) > PART_SIZE:
            yield page
            page = []
        for item in group:
            page.append(item)
            if len(page) == PART_SIZE:
                yield page
                page = []
    if page:
        yield page


def _key(path: str) -> str:
    return str(Path(path).absolute()).casefold()


# What goes along with a song. A part plans it again when it is written (``apply_parts``).
_ALONG = {
    "companions",
    "matching_pictures",
    "retains_album_companions",
    "folder_departures",
    "playlist_edits",
    "playlist_departures",
    "playlist_bulk_undo",
    "folder_rest",
}


def _shared_paths(page: Document) -> set[str]:
    """Don't undo an earlier part through a playlist or companion still in use."""
    paths = {_key(row["path"]) for row in page["rows"]}
    for move in page.get("along", ()):
        paths.update(_key(path) for path in move.split("|")[:2])
    for edit, _encoding in page.get("playlists", ()):
        paths.add(_key(edit["original"]["identity"]["path"]))
    return paths


def _effect(preview: Document) -> str:
    """Compare a compensated change after it receives a fresh single-use decision."""
    manifests = []
    for manifest in preview["confirmation_manifests"]:
        values = {
            key: value
            for key, value in manifest.items()
            if key not in {"manifest_id", "decision_id", "staging_path", "backup_path"} | _ALONG
        }
        values["root"] = str(Path(manifest["backup_path"]).parent.parent)
        manifests.append(values)
    return digest(
        [
            manifests,
            preview.get("saved_covers"),
            preview.get("repairs"),
            preview.get("moves_after_navidrome"),
            preview.get("playlist_problems"),
        ]
    )


def independent_tags(preview: Document, rows: Rows) -> Document:
    """Small tag-only Apply. Keep exact manifest proofs, including the decision and paths."""
    if any(
        preview.get(key)
        for key in (
            "refused",
            "write_refusal",
            "saved_covers",
            "repair_count",
            "moves_after_navidrome",
            "navidrome_unread_moves",
            "source_removal_confirmation_id",
            "playlist_exception_confirmation_id",
            "playlist_edits",
            "companions",
            "moving_along",
            "path_change_holds",
            "path_change_hold",
            "skipped_occupied_destination",
            "skipped_occupied_destinations",
        )
    ):
        return {}
    if isinstance(repairs := preview.get("repairs"), dict) and repairs.get("steps"):
        return {}
    manifests = preview["confirmation_manifests"]
    if len(manifests) != len(rows):
        return {}
    candidates = {_key(row["path"]): row["candidate_id"] for row in rows}
    proof = {}
    for manifest in manifests:
        source = manifest["source"]
        key = _key(source["path"])
        if (
            key not in candidates
            or key in proof
            or source["path"] != manifest["target_path"]
            or manifest.get("requires_source_removal")
            or manifest.get("artwork")
            or any(manifest.get(field) for field in _ALONG)
        ):
            return {}
        proof[key] = {
            "source": dict(source),
            "candidate": candidates[key],
            "manifest": digest(manifest),
            "retain": preview["backup_retained"],
        }
    return proof


class ReviewRuns:
    def __init__(self, service: AutomationService) -> None:
        self.service = service
        self.store = ReviewRunStore(service.session_factory)

    def unchanged_tags(
        self,
        rows: Rows,
        confirmation: str,
        prepared: tuple[Document, list[Document]] | None,
        *,
        progress: Progress | None,
        stop: Callable[[], bool] | None,
        use_history: bool,
    ) -> tuple[Rows, Document, list[Document], list[Document]] | None:
        """Prove a strict subset, including the one-song case, before starting any run."""
        from beatneat.application.external_edits import changed_file
        from beatneat.application.metadata_mutation import capture_source_identity
        from beatneat.application.mutation_plan import SourceIdentity

        if prepared is not None:
            choice, pages = prepared
            if (
                len(pages) != 1
                or digest(choice) != confirmation
                or choice["pages"] != [digest(pages[0])]
                or choice["selection"] != digest(rows)
                or choice["now"]
                or choice.get("use_history", False) != use_history
                or choice["planned"] != len(rows)
                or choice["fits"] < len(rows)
                or choice.get("room")
                or self.store.find(confirmation[:32])
            ):
                return None
            proof = pages[0].get("independent_tags")
        else:
            with self.service._apply_previews_lock:
                saved = self.service._independent_tags.get(confirmation)
            if not saved or saved[0] != digest(rows):
                return None
            proof = saved[1]
        if not proof or len(proof) != len(rows):
            return None
        if self.store.narrowed(confirmation):
            raise ValueError(run_words.RUN_CHECK_LAST())
        remaining: Rows = []
        changed = []
        for index, row in enumerate(rows):
            if stop and stop():
                return None
            source = proof[_key(row["path"])]["source"]
            expected = SourceIdentity(**{**source, "path": Path(source["path"])})
            if progress:
                progress(index, len(rows), expected.path.name)
            try:
                current = capture_source_identity(expected.path)
            except (MetadataMutationError, OSError):
                # Keep the ordinary unavailable-file and storage outage handling.
                return None
            if current == expected:
                remaining.append(row)
            else:
                changed.append(expected)
        # With no independent song left, let the ordinary confirmation check
        # explain which recordings changed, just as for a one-song selection.
        if not changed or (not remaining and prepared is None):
            return None
        settings = self.service._settings()
        refused = [changed_file(settings, self.store.sessions, source) for source in changed]
        if not remaining:
            raise ValueError(refused[0]["message"])
        fresh: list[Document] = []
        preview = self.preview(
            remaining, progress=progress, is_cancelled=stop, use_history=use_history, _pages=fresh
        )
        kept = {_key(row["path"]): proof[_key(row["path"])] for row in remaining}
        if any(item["retain"] != preview.get("backup_retained") for item in kept.values()):
            raise ValueError(run_words.RUN_SETTING_CHANGED())
        if (
            len(fresh) != 1
            or fresh[0].get("independent_tags") != kept
            or preview.get("raise_limits")
            or preview.get("cancelled")
        ):
            raise ValueError(run_words.RUN_MISMATCH())
        return remaining, dict(preview["choice"], narrowed_from=confirmation), fresh, refused

    def _albums(self, rows: Rows, stop: Callable[[], bool] | None = None) -> dict[str, str]:
        candidate = IdentificationCandidateModel
        result: dict[str, str] = {}
        with self.store.sessions() as session:
            for batch in batched(rows, 500):
                if stop and stop():
                    break
                query = select(
                    candidate.id,
                    candidate.provider_release_id,
                    candidate.release_group_id,
                    candidate.album,
                ).where(candidate.id.in_([row["candidate_id"] for row in batch]))
                for cid, release, group, title in session.execute(query):
                    if release or group or title:
                        result[cid] = release or group or (title or "").casefold()
        return result

    def _preview_part(
        self,
        rows: Rows,
        now: bool,
        refused: list[Document],
        progress: Progress | None,
        stop: Callable[[], bool] | None,
    ) -> Document | None:
        """What the part would write. The songs it leaves out are added to ``refused``."""

        if len(rows) > 1:
            try:
                result = self.service.preview_bulk_review_apply(
                    rows, navidrome_write_now=now, _part=True, progress=progress, is_cancelled=stop
                )
                refused.extend(result.get("refused", []))
                return result
            except ShortPart as short:
                refused.extend(short.refused)
                missing = {_key(row["path"]) for row in short.refused}
                rows = [row for row in rows if _key(row["path"]) not in missing]
        if not rows:
            return None
        if len(rows) != 1:
            raise ValueError("Check the approved songs again.")
        path = Path(rows[0]["path"])
        try:
            preview = self.service.preview_review_apply(
                path, rows[0]["candidate_id"], navidrome_write_now=now
            )
        except TooManyPlaylistLines as error:
            refused.append({"path": str(path), "reason": "playlist_lines", "message": str(error)})
            return None
        except MEMBER_BUILD_ERRORS as error:
            refused.append(member_build_document(error, path))
            return None
        if preview.get("write_refusal"):
            refused.append(preview["write_refusal"])
            return None
        return preview

    def preview(
        self,
        rows: Rows,
        *,
        navidrome_write_now: bool = False,
        progress: Progress | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        _pages: list[Document] | None = None,
        use_history: bool = False,
    ) -> Document:
        service = self.service
        full = not use_history and service._settings().backup_strategy == "full_file"
        requirements: list[int] = []
        peak_files = peak_bytes = temporary_files = temporary_bytes = 0
        sources: dict[str, dict[str, str]] = {}
        candidates: set[str] = set()
        for batch in batched(rows, 500):
            if is_cancelled and is_cancelled():
                return {"cancelled": True}
            sources.update((_key(row["path"]), row) for row in batch)
            candidates.update(row["candidate_id"] for row in batch)
        if len(sources) != len(rows) or len(candidates) != len(rows):
            raise ValueError("Choose each approved song only once.")
        occupied = set(sources)
        folders: set[tuple[str, str]] = set()
        warnings: dict[str, None] = {}
        covers: list[Document] = []
        refused: list[Document] = []
        page_ids: list[str] = []
        paths: list[Document] = []
        files = size = checked = planned = repairs = extras = 0
        needs_exception = removal = shared = False
        playlists: set[str] = set()
        approvals: dict[str, str] = {}
        root: Path | None = None

        def report(done: int, total: int, name: str) -> None:
            if progress:
                progress(checked + done, len(rows), name)

        def reserve(name: str) -> None:
            key = _key(name)
            if key in occupied:
                raise ValueError(f"Two changes use the same destination. Check {name}.")
            occupied.add(key)

        albums = self._albums(rows, is_cancelled)
        if is_cancelled and is_cancelled():
            return {"cancelled": True}
        planned_parts = PlannedParts()
        queue = PartQueue(parts(rows, albums), albums, PART_SIZE)
        for group in queue:
            if is_cancelled and is_cancelled():
                return {"cancelled": True}
            report(0, len(group), group[0]["path"])
            out: list[Document] = []
            try:
                with service._batch_settings(use_history=use_history), planned_parts.next_part():
                    preview = self._preview_part(
                        group, navidrome_write_now, out, report, is_cancelled
                    )
            except TooManyPlaylistLines as error:
                queue.split(group, error)
                continue
            except ValueError:
                if is_cancelled and is_cancelled():
                    return {"cancelled": True}
                raise
            refused.extend(out)
            checked += len(group)
            report(0, len(group), group[-1]["path"])
            if not preview:
                continue
            capacity = preview.get("recovery_capacity", {})
            manifests = preview["confirmation_manifests"]
            planned += len(manifests)
            count = capacity.get("planned_file_count", len(manifests))
            amount = capacity.get(
                "planned_bytes", sum(m["source"]["size_bytes"] for m in manifests)
            )
            if full and not preview["backup_retained"]:
                raise ValueError(run_words.RUN_SETTING_CHANGED.text)
            covered = {item["path"] for item in preview.get("saved_covers", ())}
            sizes = [m["source"]["size_bytes"] for m in manifests]
            # The child's capacity includes the cover writer's own verified copy.
            needs = [
                length * (2 if m["source"]["path"] in covered else 1)
                for m, length in zip(manifests, sizes, strict=True)
            ]
            running = size + max(0, amount - sum(needs))
            for length in needs:
                running += length
                requirements.append(max(peak_bytes, running))
            kept = set(preview.get("kept_sources", ()))
            released = [
                m
                for m in manifests
                if not preview["backup_retained"] and m["source"]["path"] not in kept
            ]
            released_size = sum(m["source"]["size_bytes"] for m in released)
            peak_files = max(peak_files, files + count)
            peak_bytes = max(peak_bytes, size + amount)
            temporary_files = max(temporary_files, len(released))
            temporary_bytes = max(temporary_bytes, released_size)
            files += count - len(released)
            size += amount - released_size
            moves = preview.get("moves_after_navidrome") or {}
            selected: Rows = []
            for manifest in manifests:
                source = manifest["source"]["path"]
                target = manifest["target_path"]
                selected.append(sources[_key(source)])
                approvals[_key(source)] = approval_mark(manifest["decision_id"], manifest["source"])
                backup = Path(manifest["backup_path"]).parent.parent
                if root is not None and backup != root:
                    raise ValueError(run_words.RUN_FOLDER_CHANGED.text)
                root = backup
                for destination in {target, moves.get(source, target)}:
                    if _key(destination) != _key(source):
                        reserve(destination)
                    if destination != source:
                        paths.append({"source": source, "target": destination})
                    if Path(destination).parent != Path(source).parent:
                        folders.add((str(Path(source).parent), str(Path(destination).parent)))
            for move in preview.get("companions", []):
                if not move.get("copy"):  # several parts can copy one picture
                    reserve(move["source"]["path"])
                reserve(move["target_path"])
                extras += 1
            for edit in preview.get("playlist_edits", []):
                # Several parts can change one playlist, each the lines of its own songs.
                playlist = _key(edit["original"]["identity"]["path"])
                shared |= playlist in playlists
                playlists.add(playlist)
            queue.fitted(sum(len(edit["entries"]) for edit in preview.get("playlist_edits", [])))
            for field in (
                "warning",
                "saved_covers_note",
                "navidrome_warning",
                "navidrome_wait_note",
                "navidrome_note",
                "plex_note",
            ):
                if note := preview.get(field):
                    warnings[str(note)] = None
            for hold in preview.get("path_change_holds", []):
                warnings[f"{hold['path']} — {hold['reason']}"] = None
            for note in preview.get("folder_image_notes", []):
                warnings[str(note)] = None
            repairs += int(preview.get("repair_count", 0))
            listed = preview.get("saved_covers", [])
            covers.extend(listed)
            exception = preview.get("playlist_exception_confirmation_id")
            if exception:
                needs_exception = True
                warnings[str(preview.get("playlist_problems"))] = None
            child_removal = preview.get("source_removal_confirmation_id")
            removal |= bool(child_removal)
            page = dict(
                rows=selected,
                effect=_effect(preview),
                confirmation_id=preview["confirmation_id"],
                source_removal_confirmation_id=child_removal,
                playlist_exception_confirmation_id=exception,
                covers=[item["decision_id"] for item in listed],
                cover_paths={item["decision_id"]: item["path"] for item in listed},
                **planned_parts.accept(preview),
            )
            if (
                len(rows) <= PART_SIZE
                and not out
                and not navidrome_write_now
                and (proof := independent_tags(preview, selected))
            ):
                page["independent_tags"] = proof
            page_ids.append(digest(page))
            if _pages is not None:
                _pages.append(page)
        if not root or not planned:
            raise ValueError(
                str(refused[0]["message"]) if refused else "No approved songs are ready."
            )
        if planned + len(refused) != len(rows):
            raise ValueError("Check the approved songs again.")
        assessment = service._recovery_capacity(
            root, planned_file_count=peak_files, planned_bytes=peak_bytes, reserve=False
        )
        room = offer(root, assessment)
        fits = sum(needed <= assessment.disk_free_bytes for needed in requirements)
        if not assessment.allowed and not room and fits == planned:
            service._require_recovery_capacity(assessment)
        if assessment.low_disk_warning:
            warnings[assessment.message] = None
        choice = dict(
            use_history=use_history,
            room=room,
            root=str(root),
            peak_files=peak_files,
            peak_bytes=peak_bytes,
            fits=fits,
            history=not full,
            selection=digest(rows),
            pages=page_ids,
            planned=planned,
            total=len(rows),
            now=navidrome_write_now,
            refused=digest(refused),
            removal=removal,
            exception=needs_exception,
            shared=shared,
            approvals=digest([approvals[key] for key in sources if key in approvals]),
        )
        confirmation = digest(choice)
        return dict(
            choice=choice,
            confirmation_id=confirmation,
            source_removal_confirmation_id=confirmation if removal else None,
            playlist_exception_confirmation_id=confirmation if needs_exception else None,
            total=len(rows),
            planned=planned,
            refused=refused,
            refused_count=len(refused),
            path_changes=paths,
            folders=sorted(folders),
            saved_covers=covers,
            repair_count=repairs,
            extra_count=extras + len(playlists),
            warnings=list(warnings),
            raise_limits=room,
            songs_fit=fits,
            file_limit=assessment.maximum_file_count,
            byte_limit=assessment.maximum_bytes,
            backup_retained=full,
            temporary_files=temporary_files,
            temporary_bytes=temporary_bytes,
            kept_files=files,
            kept_bytes=size,
            parts=len(page_ids),
        )

    def execute(
        self,
        rows: Rows,
        *,
        confirmation_id: str,
        source_removal_confirmation_id: str | None = None,
        playlist_exception_confirmation_id: str | None = None,
        saved_cover_decisions: Sequence[str] | None = None,
        withdraw_saved_cover_decisions: Sequence[str] | None = None,
        navidrome_write_now: bool = False,
        navidrome_unread: str = "leave",
        synchronize_plex: bool = True,
        progress: Progress | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        before_write: Callable[[], None] | None = None,
        _prepared: tuple[Document, list[Document]] | None = None,
        use_history: bool = False,
    ) -> Document:
        run = confirmation_id[:32]
        with _WRITER:
            existing = self.store.find(run)
            if existing is None and _prepared is not None:
                choice, pages = _prepared
                if [digest(page) for page in pages] != choice["pages"]:
                    raise ValueError("The saved Apply choice has changed.")
            elif existing is None:
                pages = []
                preview = self.preview(
                    rows,
                    navidrome_write_now=navidrome_write_now,
                    progress=progress,
                    is_cancelled=is_cancelled,
                    _pages=pages,
                    use_history=use_history,
                )
                if preview.get("cancelled"):
                    return preview
                choice = preview["choice"]
            else:
                choice = existing["choice"]
            if (
                digest(choice) != confirmation_id
                or use_history != choice.get("use_history", False)
                or digest(rows) != choice["selection"]
                or choice["now"] != navidrome_write_now
                or (choice["removal"] and source_removal_confirmation_id != confirmation_id)
                or (choice["exception"] and playlist_exception_confirmation_id != confirmation_id)
            ):
                raise ValueError("The approved songs or their changes differ. Preview again.")
            if choice.get("fits", choice["planned"]) < choice["planned"]:
                raise ValueError(
                    run_words.RUN_FIT.text.format(
                        fit=f"{choice['fits']:,}", total=f"{choice['planned']:,}"
                    )
                )
            options = dict(
                write=None if saved_cover_decisions is None else list(saved_cover_decisions),
                withdraw=list(withdraw_saved_cover_decisions or ()),
                unread=navidrome_unread,
                plex=synchronize_plex,
            )
            if existing is None:
                listed = {cover for page in pages for cover in page["covers"]}
                write = set(saved_cover_decisions or ())
                withdraw = set(withdraw_saved_cover_decisions or ())
                if write & withdraw or not (write | withdraw) <= listed:
                    raise ValueError("Choose covers from this preview only.")
                with allowed_for_run(choice.get("room")):
                    check = self.service._recovery_capacity(
                        Path(choice["root"]),
                        planned_file_count=choice["peak_files"],
                        planned_bytes=choice["peak_bytes"],
                        reserve=False,
                    )
                    self.service._require_recovery_capacity(check)
                    if check.disk_free_bytes < choice["peak_bytes"]:
                        raise ValueError(run_words.RUN_SPACE_CHANGED.text)
                self.store.start(choice, pages, options)
            elif options != existing["options"]:
                raise ValueError("The saved Apply choice has changed.")
            return self._resume(run, progress, is_cancelled, before_write)

    def pending(self) -> str | None:
        return self.store.pending()

    def resume(
        self,
        run: str,
        progress: Progress | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> Document:
        with _WRITER:
            return self._resume(run, progress, is_cancelled, None)

    def _resume_covers(self, run: str, header: Document, stop: Callable[[], bool] | None) -> None:
        # Rebuild the selection from the checked pages and durable members.
        # The mutable checkpoint is a reminder, never authority for a write.
        pending = {item["index"] for item in header.get("covers_owed", ())}
        if not pending:
            return
        remaining = []
        for part in self.store.groups.chunks(run):
            if part.position not in pending:
                continue
            args = (run, header, part.position, part.chunk_operation_id, part.file_count)
            debt = self.store.cover_debt(*args)
            sealed = {item["decision_id"]: item["member"] for item in debt if item["member"]}
            if sealed and not (stop and stop()):
                self.service._write_saved_covers_after_apply(
                    [Path(item["path"]) for item in debt if item["member"]],
                    only=list(sealed),
                    backup_retained=True,
                    sealed_applies=sealed,
                )
                debt = self.store.cover_debt(*args)
            remaining.extend(debt)
        header["covers_owed"] = remaining
        self.store.save(run, header)

    def _resume(
        self,
        run: str,
        progress: Progress | None,
        stop: Callable[[], bool] | None,
        before_write: Callable[[], None] | None,
    ) -> Document:
        header = self.store.find(run)
        if not header or header["state"] != "running":
            raise ValueError("This Apply has ended. Preview again.")
        self.store.reconcile(run, header)
        choice = header["choice"]
        total = choice["total"]
        options = header["options"]
        write = None if options["write"] is None else set(options["write"])
        withdrawn = set(options["withdraw"])
        if self.store.groups.undone_chunks(run):
            raise ValueError("Undo has started. Preview the remaining songs again.")
        if before_write:
            before_write()

        self._resume_covers(run, header, stop)

        def report(done: int, count: int, name: str) -> None:
            if progress:
                progress(header["written"] + done, total, name)

        def remember(what: Document) -> None:
            header.update(what)
            self.store.save(run, header)

        written = WrittenParts(self.store.sessions, header, remember)
        for index in range(header["next"] if choice.get("shared") else 0):
            written.passed(self.store.page(run, index, choice["pages"][index]))
        for index in range(header["next"], len(choice["pages"])):
            if header["state"] != "running" or (stop and stop()):
                header["state"] = "cancelled"
                break
            page = self.store.page(run, index, choice["pages"][index])
            rows = page["rows"]
            if header.get("renew") == index:
                from beatneat.db.review_repository import (
                    IdentificationReviewRepository,
                    ReviewDecisionTarget,
                )

                targets = tuple(
                    ReviewDecisionTarget(path=Path(row["path"]), candidate_id=row["candidate_id"])
                    for row in rows
                )
                with self.store.sessions.begin() as session:
                    IdentificationReviewRepository(session).renew_approved_candidates(
                        targets, reuse_unused=True
                    )
                with (
                    self.service._batch_settings(use_history=choice.get("use_history", False)),
                    written.writing(page, renew=True),
                ):
                    fresh = self._preview_part(rows, choice["now"], [], None, stop)
                if fresh and not choice.get("history") and not fresh["backup_retained"]:
                    raise ValueError(run_words.RUN_SETTING_CHANGED.text)
                if not fresh or _effect(fresh) != page["effect"]:
                    raise self._ended(
                        run, header, ValueError("The restored songs changed. Preview again.")
                    )
                for key in (
                    "confirmation_id",
                    "source_removal_confirmation_id",
                    "playlist_exception_confirmation_id",
                ):
                    page[key] = fresh.get(key)
            report(0, len(rows), rows[0]["path"])
            header["child"] = uuid4().hex
            self.store.save(run, header)
            arguments: dict[str, Any] = {
                key: page[key]
                for key in (
                    "confirmation_id",
                    "source_removal_confirmation_id",
                    "playlist_exception_confirmation_id",
                )
            }
            covers = page["covers"]
            arguments.update(
                _run_operation=header["child"],
                use_history=choice.get("use_history", False),
                synchronize_plex=options["plex"],
                navidrome_write_now=choice["now"],
                navidrome_unread=options["unread"],
                saved_cover_decisions=[
                    c for c in covers if c not in withdrawn and (write is None or c in write)
                ],
                withdraw_saved_cover_decisions=[c for c in covers if c in withdrawn],
                is_cancelled=stop,
            )
            try:
                with allowed_for_run(choice.get("room")), written.writing(page):
                    if len(rows) == 1:
                        row = rows[0]
                        result = self.service.execute_review_apply(
                            Path(row["path"]), row["candidate_id"], **arguments
                        )
                    else:
                        result = self.service.execute_bulk_review_apply(
                            rows, progress=report, **arguments
                        )
            except ValueError as error:
                if str(error) != "Cancelled before anything was written." or not stop or not stop():
                    if written.as_confirmed:
                        raise
                    raise self._ended(run, header, error) from error
                header["state"] = "cancelled"
                break
            except (MetadataMutationError, OSError) as error:
                if written.as_confirmed:
                    raise
                raise self._ended(run, header, error) from error
            except BulkMetadataMutationError as error:
                if error.stopped is None:
                    raise
                self.store.finish_part(run, header, len(error.stopped.kept))
                header["state"] = "cancelled"
                self.store.save(run, header)
                if not stop or not stop():
                    raise
                break
            if result.get("cancelled"):
                stopped = result.get("stopped")
                if stopped:
                    self.store.finish_part(run, header, len(stopped["kept"]))
                    forget_reviews(self.store.sessions, result["operation_id"])
                header["state"] = "cancelled"
                break
            if result.get("operation_id") != header["child"]:
                raise ValueError(run_words.RUN_CHECK_LAST.text)
            self.store.finish_part(run, header, len(rows))
            forget_reviews(self.store.sessions, result["operation_id"])
            if choice.get("shared"):
                written.passed(page)
        if header["state"] == "running":
            header["state"] = "partial" if header.get("covers_owed") else "done"
        self.store.save(run, header)
        look_at_later(self.store.sessions, header)
        return dict(
            operation_id=run,
            chunk_run_id=run,
            written=header["written"],
            total=total,
            cancelled=header["state"] == "cancelled",
            media_changed=bool(header["written"]),
            remaining_count=total
            - header["written"]
            + sum(bool(item["member"]) for item in header.get("covers_owed", ())),
            covers_owed=header.get("covers_owed", []),
            **({"status": "partial"} if header.get("covers_owed") else {}),
            **written.document(),
        )

    def _ended(self, run: str, header: Document, error: Exception) -> ValueError:
        """The plan of a part isn't the confirmed one any more, so Continue could never write it.
        What was written keeps its Undo, and the other songs wait in Review."""

        header["state"] = "cancelled"
        header["child"] = None
        self.store.save(run, header)
        look_at_later(self.store.sessions, header)
        return ValueError(run_ended_message(header["written"], header["choice"]["total"], error))

    def is_auto(self, run: str) -> bool:
        chunks = self.store.groups.chunks(run)
        return bool(chunks and chunks[0].provider.startswith("auto/"))

    def changed_after_apply(self, operation: str) -> Document:
        """Explain a refused Undo using only the committed song, never the backup."""
        from beatneat.application.external_edits import changed_file
        from beatneat.application.metadata_mutation import (
            capture_source_identity,
            receipt_from_event,
        )
        from beatneat.db.file_transaction_repository import FileTransactionEventStore

        try:
            events = FileTransactionEventStore(self.store.sessions).load_transaction(operation)
            if not events or events[-1].event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}:
                return {}
            receipt = receipt_from_event(events[-1], verify_current_files=False)
            now = capture_source_identity(receipt.target_path)
            after = receipt.after
            if (now.size_bytes, now.sha256_hex) == (after.size_bytes, after.sha256_hex):
                return {}
            return changed_file(self.service._settings(), self.store.sessions, after)
        except Exception:
            # Comparison is optional. A missing receipt or file never masks the Undo error.
            return {}

    def _undo_auto(self, run: str, **kwargs: Any) -> Document:
        from beatneat.db.full_auto_runs import writes

        pending = [
            change
            for change in reversed(writes(self.service.session_factory, run))
            if not change.back
        ]
        if not pending:
            raise ValueError("No Full Auto changes remain to restore.")
        started = {_key(path) for change in pending for path in change.paths}

        def restored_count(*, cancelled: bool = False) -> int:
            # Count only songs with a durable reversal of every required write.
            outstanding = set()
            for change in writes(self.service.session_factory, run):
                if not change.back:
                    for path in change.paths:
                        outstanding.add(_key(path))
                        if not cancelled:
                            blocked.setdefault(path, run_words.RUN_CHECK_UNDO.text)
            return len(started - outstanding)

        blocked: dict[str, str] = {}
        comparisons: dict[str, Document] = {}
        results: list[Document] = []
        for change in pending:
            if any(path in blocked for path in change.paths):
                continue
            if (cancel := kwargs.get("is_cancelled")) and cancel():
                return dict(
                    cancelled=True,
                    undone_count=restored_count(cancelled=True),
                    **playlists_left_in(results),
                )
            if progress := kwargs.get("progress"):
                progress(Path(change.paths[0]).name)
            op = change.operation
            try:
                if change.kind == "filename_apply":
                    answer = self.service.undo_filename_rename(op, synchronize_plex=False)
                elif change.kind == "artwork_apply":
                    answer = self.service.undo_artwork(op)
                else:
                    with recovered_part(self.store.sessions, op, single=True):
                        answer = self.service.undo_review_apply(op, **kwargs)
                if answer.get("status") == "cancelled":
                    return dict(
                        cancelled=True,
                        undone_count=restored_count(cancelled=True),
                        **playlists_left_in(results),
                    )
                results.append(answer)
            except Exception as error:
                if change.kind == "file_apply" and len(change.paths) == 1:
                    comparisons[change.paths[0]] = (
                        error.refused_target
                        if isinstance(error, MetadataMutationError)
                        and error.refused_target is not None
                        else self.changed_after_apply(op)
                    )
                for path in change.paths:
                    blocked[path] = (
                        str(error) or "The file or its recovery copy could not be checked."
                    )
        count = restored_count()
        return dict(
            operation_id=run,
            undone_count=count,
            restored_count=count,
            status="partial" if blocked else "undone",
            left_out=[
                {**comparisons.get(path, {}), "path": path, "reason": reason}
                for path, reason in blocked.items()
            ],
            **playlists_left_in(results),
        )

    def _undo_part(self, op: str, stopped: bool, single: bool, **kwargs: Any) -> Document:
        if stopped:
            with recovered_part(self.store.sessions, op, single=False):
                preview = self.service.preview_stopped_batch_undo(op)
                if not preview["offered"]:
                    raise ValueError(preview["reason"])
                return self.service.execute_stopped_batch_undo(
                    op, preview["confirmation_id"], with_repairs=True
                )
        # The ordinary writers recover their own history, after delayed moves.
        if single:
            return self.service.undo_review_apply(op, **kwargs)
        return self.service.undo_bulk_review_apply(op, **kwargs)

    def undo(self, run: str, **kwargs: Any) -> Document:
        with _WRITER:
            if self.is_auto(run):
                return self._undo_auto(run, **kwargs)
            header = self.store.find(run)
            if not header:
                raise ValueError("Choose a recorded Apply in Activity.")
            self.store.reconcile(run, header)
            groups = self.store.groups
            chunks = groups.chunks(run)
            if sum(part.file_count for part in chunks) != header["written"] or any(
                part.position != i for i, part in enumerate(chunks)
            ):
                raise ValueError(run_words.RUN_CHECK_UNDO.text)
            header["state"] = "undoing"
            self.store.save(run, header)
            already = groups.undone_chunks(run)
            count = 0
            left: list[Document] = []
            refused = False
            blocked: set[str] = set()
            results: list[Document] = []
            for part in reversed(chunks):
                op = part.chunk_operation_id
                if op in already:
                    continue
                page = self.store.page(run, part.position, header["choice"]["pages"][part.position])
                rows = page["rows"]
                stopped = part.file_count != len(rows)
                members = groups.member_operations([op])[: part.file_count] if stopped else [op]
                prior = groups.undone_operations(members) if stopped else set()
                if stopped and len(prior) == part.file_count:
                    continue
                shared = _shared_paths(page)
                reason = ""
                try:
                    if shared & blocked:
                        raise ValueError(run_words.RUN_SHARED_FILE.text)
                    result = self._undo_part(op, stopped, len(rows) == 1, **kwargs)
                    if result.get("status") == "cancelled":
                        header["undo_left"] = left
                        self.store.save(run, header)
                        return dict(
                            cancelled=True,
                            undone_count=count,
                            left_out=left,
                            **playlists_left_in(results),
                        )
                    results.append(result)
                except (
                    ValueError,
                    MetadataMutationError,
                    BulkMetadataMutationError,
                    OSError,
                ) as exc:
                    refused = True
                    reason = str(exc) or run_words.RUN_CHECK_UNDO.text
                back = groups.undone_operations(members)
                if stopped:
                    count += len(back - prior)
                elif op in back:
                    count += part.file_count
                if len(back) != (part.file_count if stopped else 1) or reason:
                    blocked.update(shared)
                    for i, row in enumerate(rows[: part.file_count]):
                        if stopped and i < len(members) and members[i] in back:
                            continue
                        left.append(
                            dict(path=row["path"], reason=reason or run_words.RUN_CHECK_UNDO.text)
                        )
            header["undo_left"] = left
            header["state"] = "undoing" if left else "undone"
            self.store.save(run, header)
            if refused and left and not count:
                raise ValueError(
                    "\n".join(f"{item['path']} · {item['reason']}" for item in left)
                    + "\n"
                    + run_words.RUN_RETRY_UNDO.text
                )
            return dict(
                operation_id=run,
                undone_count=count,
                status="partial" if left else "undone",
                left_out=left,
                **playlists_left_in(results),
            )
