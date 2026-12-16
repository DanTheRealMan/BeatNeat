"""Save an approval's chosen cover after the approval (0.8.65 review).

Before, an approval whose chosen cover was shown only as a preview downloaded the full picture
inside the approval's job. A slow cover source therefore held the approval, and every Review
decision after it, for as long as the source's own timeouts lasted, and nothing could cancel it.

Now the tags are approved at once. The picture is downloaded off the window's thread and saved
with the approval when it arrives (``saved_covers.save_cover_after_approval``: only while that
approval still stands). Meanwhile:
* the activity strip shows **Saving the chosen cover**, "X of Y done", with Cancel;
* the wait is bounded (``WAIT_SECONDS``);
* the reviewer can go on deciding other rows.

A cover that times out, fails or is cancelled is not saved, and the status line says so. The
approval stands and nothing about the file changes; choosing the cover again saves it. A cover
saved after its track was already applied is owed, and only Activity's **Write them now** writes
it, after its confirmation (0.8.65 verification). The approval records the picture as pending
(``saved_cover_marks``): only that approval's picture is saved, while it stands.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QObject, QTimer

from beatneat.application.artwork_mutation import ArtworkProvenance
from beatneat.application.saved_covers import (
    chosen_cover_document,
    keep_picture,
    save_cover_after_approval,
)
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.window_jobs import JobControls, WindowJob

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.review_records import ArtworkSelectionSnapshot

# The longest an approval's cover is waited for. A source that answers later is not saved.
WAIT_SECONDS: Final = 60.0

SAVING: Final = (
    "Approved · saving the chosen cover; you can go on deciding (Cancel is in the activity strip)"
)
SAVED: Final = "Approved · the chosen cover is saved; ready to Apply"
NOT_SAVED: Final = (
    "Approved · the cover could not be downloaded, so it is not saved. Choose it again when its "
    "source answers."
)
TIMED_OUT: Final = (
    "Approved · the cover's source did not answer within {seconds} s, so the cover is not saved. "
    "Choose it again when its source answers."
)
SAVED_OWED: Final = (
    "Approved · the chosen cover is saved. Its track was applied meanwhile, so the cover waits "
    "to be written (Activity: Write them now)."
)
CANCELLED: Final = "Approved · saving the cover was cancelled; the cover is not saved."
NOT_APPROVED: Final = (
    "The approval was changed while its cover was downloading, so the cover is not saved."
)
# 0.8.65 verification: a Cancel or a timeout after the picture went to the server: the server is
# asked what it saved once that request has ended, and the answer is said.
ASKING: Final = "Approved · checking with the automation server whether it saved the cover…"
SAVED_AFTER_ALL: Final = (
    "Approved · the automation server had already saved the chosen cover; ready to Apply"
)
NOT_SAVED_ON_SERVER: Final = "Approved · the automation server did not save the cover."
UNKNOWN_ON_SERVER: Final = (
    "Approved · the automation server could not be asked whether it saved the cover; see the "
    "track's row in Review."
)

Picture = tuple[ArtworkImageBytes, ArtworkProvenance]


@dataclass(eq=False)
class _Save:
    path: Path
    candidate_id: str
    snapshot: ArtworkSelectionSnapshot
    runner: TaskRunner
    deadline: QTimer
    # The automation server holds writing: the picture is saved through it.
    via_server: bool = False
    ended: bool = field(default=False)
    # 0.8.65 verification: the picture went to the server (its SHA-256), so a Cancel or a timeout
    # asks the server what it saved.
    sent_sha256: str | None = None


class ApprovalCoverSaves(QObject):
    """The approvals whose chosen cover is still being downloaded and saved."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self._window = window
        self._saves: dict[tuple[Path, str], _Save] = {}
        self._done = 0
        # 0.8.65 verification: the server asked after a Cancel or a timeout (kept until answered).
        self._asking: list[tuple[_Save, QTimer, TaskRunner]] = []
        self.job: WindowJob[QObject] = WindowJob(
            "approval_cover_save",
            label="Saving the chosen cover",
            unit="covers",
            busy=lambda: bool(self._saves),
            on_cancel=self.cancel_all,
            controls=JobControls(
                stop=True,
                pause_note=(
                    "A cover's download can't hold part-way. Cancel saves no cover; the "
                    "approval stands."
                ),
            ),
        )
        window.register_tool_job(self.job)

    @property
    def busy(self) -> bool:
        return bool(self._saves)

    def pending(self, path: Path, candidate_id: str) -> bool:
        """Whether the cover chosen with this approval is still being saved."""

        return (path, candidate_id) in self._saves

    def start(
        self,
        path: Path,
        candidate_id: str,
        snapshot: ArtworkSelectionSnapshot,
        *,
        via_server: bool = False,
    ) -> None:
        """Download the chosen cover's full picture and save it with the approval of
        ``candidate_id`` (a later approval of the same proposal replaces this one's save).
        ``via_server``: the automation server holds writing, so it saves the cover
        (``review.saved_covers.save``) from the picture kept in the reviewed-cover store."""

        key = (path, candidate_id)
        earlier = self._saves.pop(key, None)
        if earlier is not None:
            self._end(earlier)
        window = self._window
        lookup = window.artwork_lookup_controller
        store = window.artwork_apply_controller.saved_cover_store()
        runner = TaskRunner(window)
        deadline = QTimer(self)
        deadline.setSingleShot(True)
        deadline.setInterval(int(WAIT_SECONDS * 1000))
        save = _Save(path, candidate_id, snapshot, runner, deadline, via_server=via_server)

        def fetch(_progress: object) -> tuple[Picture, dict[str, Any] | None] | None:
            picture = lookup.picture_for_approval(snapshot)
            if picture is None:
                return None
            keep_picture(store, snapshot.candidate.image, picture[0])
            if not via_server:
                return picture, None
            if save.ended:  # cancelled or timed out meanwhile: nothing is saved
                return None
            writer = window.writer_lease_controller.connect_tool_server()
            if writer is None:
                raise RuntimeError("The database writer changed.")
            save.sent_sha256 = hashlib.sha256(picture[0].data).hexdigest()
            answer = writer.call(
                "review.saved_covers.save",
                {
                    "path": str(path),
                    "candidate_id": candidate_id,
                    "cover": chosen_cover_document(snapshot.candidate.image, picture[0]),
                },
            )
            return picture, dict(answer)

        runner.succeeded.connect(lambda _phase, result: self._fetched(save, result))
        runner.failed.connect(lambda _phase, _message: self._fetched(save, None))
        deadline.timeout.connect(lambda: self._timed_out(save))
        if not self._saves:
            self._done = 0
            self.job.begin(1)
        self._saves[key] = save
        self.job.advance(self._done, self._done + len(self._saves))
        deadline.start()
        if not runner.start("approval cover", fetch):
            self._fetched(save, None)

    def cancel_all(self) -> None:
        """Cancel: every cover still downloading is left unsaved (its approval stands)."""

        saves = list(self._saves.values())
        self._saves.clear()
        for save in saves:
            self._end(save)
        if saves:
            self._say(CANCELLED, saves[-1])
        self._finish_job()
        for save in saves:
            self._ask_server_after(save)

    def shutdown(self) -> None:
        """The window is closing: the downloads still running save nothing."""

        for save in list(self._saves.values()):
            self._end(save)
        self._saves.clear()
        for _save, timer, runner in self._asking:
            timer.stop()
            runner.discard()
        self._asking.clear()

    def _ask_server_after(self, save: _Save) -> None:
        """0.8.65 verification: a save cancelled or timed out after its picture went to the
        server may still have been saved there. Once that request has ended (its runner is idle),
        the server's decisions for the track are read and the outcome is said."""

        if not save.via_server or save.sent_sha256 is None:
            return
        self._say(ASKING, save)
        timer = QTimer(self)
        timer.setInterval(250)
        runner = TaskRunner(self._window)
        entry = (save, timer, runner)
        self._asking.append(entry)
        window = self._window

        def ask(_progress: object) -> bool:
            writer = window.writer_lease_controller.connect_tool_server()
            if writer is None:
                raise RuntimeError("The database writer changed.")
            answer = writer.call(
                "review.decisions.list",
                {"paths": [str(save.path)], "kinds": ["cover"], "statuses": ["active"]},
            )
            for decision in answer.get("items") or ():
                cover = decision.get("cover") if isinstance(decision, dict) else None
                chosen = decision.get("approved_with") if isinstance(decision, dict) else None
                if (
                    isinstance(cover, dict)
                    and isinstance(chosen, dict)
                    and chosen.get("candidate_id") == save.candidate_id
                    and str(cover.get("sha256") or "").lower() == save.sent_sha256
                ):
                    return True
            return False

        def finished(saved: object) -> None:
            self._forget(entry)
            if saved is True:
                window.review_queue_controller.reload_review_queue(changed_paths=(save.path,))
            self._say(SAVED_AFTER_ALL if saved is True else NOT_SAVED_ON_SERVER, save)

        def failed() -> None:
            self._forget(entry)
            self._say(UNKNOWN_ON_SERVER, save)

        def when_ended() -> None:
            if save.runner.busy:
                return  # its request to the server has not ended yet
            timer.stop()
            if not runner.start("approval cover check", ask):
                failed()

        runner.succeeded.connect(lambda _phase, saved: finished(saved))
        runner.failed.connect(lambda _phase, _message: failed())
        timer.timeout.connect(when_ended)
        timer.start()

    def _forget(self, entry: tuple[_Save, QTimer, TaskRunner]) -> None:
        if entry in self._asking:
            self._asking.remove(entry)

    # -- outcomes --------------------------------------------------------------------------------

    def _fetched(self, save: _Save, result: object) -> None:
        if save.ended or self._saves.get((save.path, save.candidate_id)) is not save:
            return
        self._settle(save)
        if not isinstance(result, tuple):
            self._say(NOT_SAVED, save)
            return
        (payload, provenance), answer = result
        applied = False
        if answer is not None:  # saved by the server
            if not answer.get("saved"):
                self._say(NOT_APPROVED, save)
                return
            applied = bool(answer.get("applied"))
        else:
            try:
                with self._window._session_factory.begin() as session:
                    saved = save_cover_after_approval(
                        session,
                        path=save.path,
                        candidate_id=save.candidate_id,
                        image=save.snapshot.candidate.image,
                        payload=payload,
                    )
            except Exception:  # the approval stands; the cover is not saved
                self._say(NOT_SAVED, save)
                return
            if saved is None:
                self._say(NOT_APPROVED, save)
                return
            applied = saved.applied
        # The track's row is read again ("Approved · Cover"); the selection stays.
        self._window.review_queue_controller.reload_review_queue(changed_paths=(save.path,))
        selection = self._window.review_selection
        if (
            selection.review_path == save.path
            and selection.candidate_id == save.candidate_id
            and selection.artwork_candidate == save.snapshot.candidate
            and selection.artwork_payload is None
        ):
            # The picture saved is the one shown and applied from here on.
            selection.artwork_payload = payload
            selection.artwork_provenance = provenance
        if applied:
            # 0.8.65 verification: its tags were applied meanwhile, so the cover is owed; only a
            # person's confirmation (Activity: Write them now) writes it.
            self._say(SAVED_OWED, save)
            return
        self._say(SAVED, save)

    def _timed_out(self, save: _Save) -> None:
        if save.ended or self._saves.get((save.path, save.candidate_id)) is not save:
            return
        self._settle(save)
        self._say(TIMED_OUT.format(seconds=round(WAIT_SECONDS)), save)
        self._ask_server_after(save)

    # -- bookkeeping -----------------------------------------------------------------------------

    def _settle(self, save: _Save) -> None:
        self._saves.pop((save.path, save.candidate_id), None)
        self._end(save)
        self._done += 1
        if self._saves:
            self.job.advance(self._done, self._done + len(self._saves))
        else:
            self._finish_job()

    def _finish_job(self) -> None:
        self.job.advance(self._done, self._done)
        self.job.release()  # finished; after a Cancel, its progress is discarded

    @staticmethod
    def _end(save: _Save) -> None:
        save.ended = True
        save.deadline.stop()
        # A download still running finishes on its own; its result is not used.
        save.runner.discard()

    def _say(self, words: str, save: _Save) -> None:
        """The outcome on Review's status line while that track (or no track) is shown; the
        row's state says it either way ("Approved · Cover" once saved)."""

        selection = self._window.review_selection
        if selection.review_path == save.path or selection.review_path is None:
            self._window.review_page.review_action_status.setText(words)


__all__ = [
    "ASKING",
    "CANCELLED",
    "NOT_APPROVED",
    "NOT_SAVED",
    "NOT_SAVED_ON_SERVER",
    "SAVED",
    "SAVED_AFTER_ALL",
    "SAVED_OWED",
    "SAVING",
    "TIMED_OUT",
    "UNKNOWN_ON_SERVER",
    "WAIT_SECONDS",
    "ApprovalCoverSaves",
]
