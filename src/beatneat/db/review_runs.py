"""Review run checkpoints. A checkpoint never replaces a Review decision or a receipt."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.bulk_write_runs import BulkWriteRuns
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import AppSettingModel
from beatneat.db.review_state_checkpoint import (
    CHECKPOINT_COLUMNS,
    ReviewStateCheckpoint,
    capture,
    restore,
)

PREFIX = "review.run."
PROVIDER = "review-apply"
Document = dict[str, Any]


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _row(key: str, value: Document) -> AppSettingModel:
    return AppSettingModel(key=key, value=json.dumps(value), updated_at=datetime.now(UTC))


def read_header(session: Session, run: str) -> Document | None:
    if len(run) != 32:
        return None
    row = session.get(AppSettingModel, PREFIX + run)
    if row is None:
        return None
    plan = session.get(AppSettingModel, "review.plan." + run)
    if plan is None:
        raise ValueError("The saved Apply choice is missing.")
    header: Document = {**json.loads(row.value), **json.loads(plan.value)}
    if digest(header["choice"])[:32] != run:
        raise ValueError("The saved Apply choice has changed.")
    return header


def remember_reviews(sessions: sessionmaker[Session], child: str, paths: list[Path]) -> str:
    """Keep the compensation checkpoints only while this child can still roll back."""
    records = [asdict(value) if (value := capture(sessions, path)) else None for path in paths]
    encoded = json.dumps(records, default=lambda value: {"datetime": value.isoformat()})
    with sessions.begin() as session:
        session.add(_row("review.restore." + child, {"records": encoded}))
    return digest(encoded)


def recover_reviews(
    sessions: sessionmaker[Session], child: str, expected: object, count: int
) -> None:
    if not expected or not count:
        return
    with sessions() as session:
        row = session.get(AppSettingModel, "review.restore." + child)
        if not row:
            raise ValueError("The interrupted Apply is missing its saved approvals.")
        encoded = json.loads(row.value)["records"]
    if digest(encoded) != expected:
        raise ValueError("The saved approvals changed.")
    records = json.loads(encoded)
    for item in records[:count]:
        if item is None:
            continue
        columns = tuple(
            (name, datetime.fromisoformat(value["datetime"]) if isinstance(value, dict) else value)
            for name, value in item["columns"]
        )
        if tuple(name for name, _ in columns) != CHECKPOINT_COLUMNS or not restore(
            sessions,
            ReviewStateCheckpoint(
                item["record_id"],
                item["normalized_path"],
                item["size_bytes"],
                columns,
                tuple(item["selected_candidate_ids"]),
            ),
        ):
            raise ValueError("Check the restored songs in Review.")


def forget_reviews(sessions: sessionmaker[Session], child: str) -> None:
    with sessions.begin() as session:
        session.execute(
            delete(AppSettingModel).where(AppSettingModel.key == "review.restore." + child)
        )


def confirmed_cover(sessions: sessionmaker[Session], member: str, path: str) -> str | None:
    """A settled picture supersedes the confirmed decision and names both writes."""
    from beatneat.application.saved_cover_writes import cover_written_with
    from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
    from beatneat.db.reviewer_decision_repository import EMBEDDED_BY_KEY

    with sessions() as session:
        written = cover_written_with(session, member, Path(path))
    if written:
        embedded = written[1].document[EMBEDDED_BY_KEY]
        op = embedded["operation_id"]
        art = ArtworkTransactionEventStore(sessions)
        if art.committed_apply(op) and not art.undo_committed(op):
            return written[1].supersedes_id
    return None


class ReviewRunStore:
    """Small mutable cursor and immutable, individually checked pages of the confirmed plan."""

    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self.sessions = sessions
        self.groups = BulkWriteRuns(sessions)

    def find(self, run: str) -> Document | None:
        with self.sessions() as session:
            return read_header(session, run)

    def narrowed(self, confirmation: str) -> bool:
        """A partial Apply spends its parent even if the omitted file is later put back."""
        with self.sessions() as session:
            return session.get(AppSettingModel, "review.narrowed." + confirmation[:32]) is not None

    def settle(self) -> None:
        """After ordinary startup recovery, attach any receipt left between commits."""
        from beatneat.application.review_tag_history import forget_undone

        forget_undone(self.sessions)
        for run in self._open():
            header = self.find(run)
            if header and header["child"]:
                self.reconcile(run, header, startup=True)

    def pending(self) -> str | None:
        return next(iter(self._open()), None)

    def _open(self) -> list[str]:
        with self.sessions() as session:
            query = (
                select(AppSettingModel.key)
                .where(
                    AppSettingModel.key.startswith(PREFIX),
                )
                .order_by(AppSettingModel.updated_at.desc())
            )
            from sqlalchemy import func

            return [
                key[len(PREFIX) :]
                for key in session.scalars(
                    query.where(func.json_extract(AppSettingModel.value, "$.state") == "running")
                )
            ]

    def start(self, choice: Document, pages: list[Document], options: Document) -> str:
        run = digest(choice)[:32]
        header = dict(state="running", next=0, child=None, written=0)
        with self.sessions.begin() as session:
            if parent := choice.get("narrowed_from"):
                # The unique key and the child plan commit together before any media I/O.
                session.add(_row("review.narrowed." + parent[:32], {"run": run}))
            session.add(_row("review.plan." + run, dict(choice=choice, options=options)))
            session.add(_row(PREFIX + run, header))
            for index, page in enumerate(pages):
                session.add(_row(f"review.part.{run}.{index}", page))
                if index % 32 == 31:
                    session.flush()
        return run

    def page(self, run: str, index: int, expected: str) -> Document:
        with self.sessions() as session:
            row = session.get(AppSettingModel, f"review.part.{run}.{index}")
            if row is None:
                raise ValueError("The saved Apply choice is missing.")
            page: Document = json.loads(row.value)
        if digest(page) != expected:
            raise ValueError("The saved Apply choice has changed.")
        return page

    def save(self, run: str, header: Document) -> None:
        with self.sessions.begin() as session:
            row = session.get(AppSettingModel, PREFIX + run)
            if row is None:
                raise ValueError("The saved Apply choice is missing.")
            row.value = json.dumps(
                {k: v for k, v in header.items() if k not in {"choice", "options"}}
            )
            row.updated_at = datetime.now(UTC)

    def cover_debt(
        self, run: str, header: Document, index: int, child: str, count: int
    ) -> list[Document]:
        """A tag commit alone says nothing about a separately confirmed cover."""
        page = self.page(run, index, header["choice"]["pages"][index])
        options = header["options"]
        wanted = set(page["covers"]) - set(options["withdraw"])
        if options["write"] is not None:
            wanted.intersection_update(options["write"])
        if not wanted:
            return []
        files = FileTransactionEventStore(self.sessions)
        locations: dict[str, tuple[str, str]] = {}
        for member in self.groups.member_operations([child])[:count]:
            events = files.load_transaction(member)
            if not events or events[-1].event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}:
                continue
            payload = events[-1].payload
            path = str(payload["target"])
            locations[str(payload["source"])] = (path, member)
            if original := confirmed_cover(self.sessions, member, path):
                wanted.discard(original)
        debt = []
        for decision in sorted(wanted):
            # A legacy page has only decision ids. Name its songs, but never
            # infer which one a missing decision authorized us to change.
            source = page.get("cover_paths", {}).get(decision)
            if count < len(page["rows"]) and source and source not in locations:
                # A stopped part has not applied this song. It already counts as remaining.
                continue
            path, member = locations.get(source, (source or ", ".join(locations), ""))
            debt.append(dict(index=index, decision_id=decision, path=path, member=member))
        return debt

    def finish_part(self, run: str, header: Document, count: int) -> None:
        child = header["child"]
        if count and self.groups.run_of(child) is None:
            self.groups.record(
                run_id=run,
                position=header["next"],
                chunk_operation_id=child,
                provider=PROVIDER,
                file_count=count,
            )
        if count:
            owed = self.cover_debt(run, header, header["next"], child, count)
            if owed:
                header.setdefault("covers_owed", []).extend(owed)
        header["written"] += count
        header["next"] += 1
        header["child"] = None
        self.save(run, header)

    def reconcile(self, run: str, header: Document, *, startup: bool = False) -> None:
        """Only an actual journal commitment can advance the cursor after a power cut."""
        child = header["child"]
        if not child:
            return
        index = header["next"]
        page = self.page(run, index, header["choice"]["pages"][index])
        count = len(page["rows"])
        if count == 1:
            events = FileTransactionEventStore(self.sessions).load_transaction(child)
            event: str | None = events[-1].event_type if events else None
        else:
            batch = BulkFileTransactionEventStore(self.sessions).load_transaction(child)
            event = batch[-1].event_type if batch else None
            if batch and batch[-1].payload.get("stopped"):
                self.finish_part(run, header, int(str(batch[-1].payload["completed_members"])))
                header["state"] = "cancelled"
                self.save(run, header)
                return
        if event in {"COMMITTED", "RECOVERED_COMMITTED"}:
            self.finish_part(run, header, count)
        elif event in {"ROLLED_BACK", "RECOVERED_ROLLED_BACK", "ABORTED", "RECOVERED_NOT_PROMOTED"}:
            header["renew"] = index
            self.save(run, header)
        elif event is not None:
            if startup:
                return
            raise ValueError("Finish recovering the interrupted Apply in Activity first.")
        forget_reviews(self.sessions, child)
        if header["next"] == len(header["choice"]["pages"]) and not header.get("covers_owed"):
            header["state"] = "done"
            self.save(run, header)
