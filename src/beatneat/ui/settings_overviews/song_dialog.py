"""A read-only explanation for a snapshot of the Library selection."""

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from beatneat.automation.album_overview import Song, read_songs
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.ui import messages_settings_overviews as msg
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.settings_overviews.albums import explain


class SongDialog(QDialog):
    def __init__(
        self,
        parent: QWidget,
        factory: SessionFactory,
        selection: Callable[[], tuple[tuple[int, Path], ...]],
        count: int,
        saved: UserSettings,
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(msg.ALBUMS())
        self.resize(620, 420)
        layout = QVBoxLayout(self)
        intro = QLabel(msg.SONG_SCOPE())
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.songs = QComboBox()
        self.songs.setAccessibleName(msg.SONG_BUTTON())
        self.songs.setMinimumHeight(24)
        self.songs.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        layout.addWidget(self.songs)
        self.details = QPlainTextEdit(msg.LOADING())
        self.details.setAccessibleName(msg.ALBUMS())
        self.details.setReadOnly(True)
        layout.addWidget(self.details)
        self.songs.currentIndexChanged.connect(self._show_song)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        layout.addWidget(close)
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._arrived)
        self._runner.failed.connect(self._failed)

        def work(_: Progress) -> tuple[Song, ...]:
            records = selection()
            if len(records) != count:
                raise ValueError
            return read_songs(factory, records, saved)

        self._runner.start("songs", work)

    def done(self, result: int) -> None:
        self._runner.discard()
        super().done(result)

    def _arrived(self, _phase: str, songs: tuple[Song, ...]) -> None:
        for index, song in enumerate(songs, 1):
            self.songs.addItem(f"{index} · {song.artist} · {song.title}", explain(song))

    def _show_song(self, index: int) -> None:
        self.details.setPlainText(self.songs.itemData(index))

    def _failed(self, _phase: str, _reason: str) -> None:
        self.details.setPlainText(msg.SONG_FAILED())
