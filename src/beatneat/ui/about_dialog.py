"""About BeatNeat (0.8.x, unreleased; part Y8): the version and the license notice.

Opened from Help's About button. BeatNeat is licensed under the GNU General Public License,
version 3 or later (previously MIT); the notice is the one README.md and THIRD_PARTY_NOTICES.md
state (``beatneat.LICENSE_NOTICE``), and LICENSE.md, installed beside the program, holds the
license's text.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from beatneat import (
    LICENSE_NOTICE,
    LICENSE_SPDX,
    RELEASE_ADVICE,
    RELEASE_STAGE,
    __version__,
)
from beatneat.installer.install_details import guided_install_details
from beatneat.optional_addons import ESSENTIA_LICENSE, ESSENTIA_MODEL_PAGE, ESSENTIA_NOTICE
from beatneat.ui import review_messages as words
from beatneat.ui.brand import Wordmark

THIRD_PARTY: Final = (
    "The license's full text is in LICENSE.md and the third-party components and their licenses "
    "are listed in THIRD_PARTY_NOTICES.md, both installed with BeatNeat. fpcalc (Chromaprint) "
    "and ffmpeg are installed separately and are not distributed with it."
)


class AboutDialog(QDialog):
    """The name, the version, the license (GPL-3.0-or-later) and its notice."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("aboutDialog")
        self.setWindowTitle(words.SETTINGS_ACTION_ABOUT())
        self.setAccessibleName(words.SETTINGS_ACTION_ABOUT())
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)
        title = Wordmark(height=32, with_icon=True)
        title.setObjectName("aboutTitle")
        title.setProperty("typeStyle", "title")
        layout.addWidget(title)
        version = QLabel(f"Version {__version__} · License {LICENSE_SPDX}")
        version.setObjectName("aboutVersion")
        layout.addWidget(version)
        if RELEASE_STAGE:
            stage = QLabel(f"{RELEASE_STAGE} · {RELEASE_ADVICE}")
            stage.setObjectName("aboutReleaseNotice")
            stage.setTextFormat(Qt.TextFormat.PlainText)
            stage.setAccessibleName(stage.text())
            stage.setWordWrap(True)
            stage.setToolTip("Icon beside the clock > Health and logs > Logs > Make a report…")
            layout.addWidget(stage)
        install_details = guided_install_details(Path(os.path.abspath(__file__)).parents[1])
        if install_details is not None:
            programs = QLabel(install_details)
            programs.setObjectName("aboutProgramsRoute")
            programs.setTextFormat(Qt.TextFormat.PlainText)
            layout.addWidget(programs)
        self.notice = QLabel(LICENSE_NOTICE)
        self.notice.setObjectName("aboutNotice")
        self.notice.setWordWrap(True)
        self.notice.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.notice)
        more = QLabel(THIRD_PARTY)
        more.setObjectName("aboutThirdParty")
        more.setWordWrap(True)
        layout.addWidget(more)
        essentia = QLabel(
            f"<p>Essentia by the Music Technology Group, Universitat Pompeu Fabra.</p>"
            f"<p>{ESSENTIA_NOTICE}</p>"
            f'<p><a href="{ESSENTIA_MODEL_PAGE}">Essentia model page</a> · '
            f'<a href="{ESSENTIA_LICENSE}">Essentia licence file</a></p>'
        )
        essentia.setObjectName("aboutEssentiaModels")
        essentia.setAccessibleName("Essentia model licence and attribution")
        essentia.setTextFormat(Qt.TextFormat.RichText)
        essentia.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        essentia.setOpenExternalLinks(True)
        essentia.setWordWrap(True)
        layout.addWidget(essentia)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        close = QPushButton("Close")
        close.setObjectName("aboutCloseButton")
        close.setProperty("kind", "quiet")
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        layout.addLayout(buttons)


__all__ = ["THIRD_PARTY", "AboutDialog"]
