"""One linked credit beside a group of Last.fm covers, with no automatic browsing."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from html import escape

from PySide6.QtCore import Qt, QUrl, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QLabel

from beatneat.application.artwork_service import ArtworkCandidate
from beatneat.providers import lastfm_credit


def preview_source(preview: Mapping[str, object]) -> str | None:
    if preview.get("provider_key") != "lastfm":
        return None
    credit = preview.get("credit")
    return lastfm_credit.catalog_link(credit.get("url") if isinstance(credit, Mapping) else None)


def credit_links(source: str) -> tuple[tuple[str, str], ...]:
    return (
        (lastfm_credit.CREDIT, lastfm_credit.catalog_link(source)),
        (lastfm_credit.ATTRIBUTION, lastfm_credit.HOME),
    )


class LastFmCoverCredit(QLabel):
    def __init__(self) -> None:
        super().__init__()
        self._source: str | None = None
        self.setObjectName("lastfmCoverCredit")
        self.setAccessibleName(f"{lastfm_credit.CREDIT}. {lastfm_credit.ATTRIBUTION}")
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.setMinimumHeight(24)
        self.setWordWrap(True)
        self.linkActivated.connect(self._open)
        self.hide()

    def set_candidates(self, candidates: Iterable[ArtworkCandidate]) -> None:
        # Results for one album may include several sizes. Don't credit a mixed
        # gallery to the wrong album if it includes different Last.fm pages.
        sources = {
            lastfm_credit.catalog_link(candidate.image.provider_url)
            for candidate in candidates
            if candidate.image.provider_key == "lastfm"
        }
        self.set_source(
            next(iter(sources)) if len(sources) == 1 else lastfm_credit.HOME if sources else None
        )

    def set_source(self, source: str | None) -> None:
        if source is None:
            self.reset_credit()
            return
        self._source = lastfm_credit.catalog_link(source)
        self.setText(
            " · ".join(
                f'<a href="{escape(link, quote=True)}">{text}</a>'
                for text, link in credit_links(self._source)
            )
        )
        self.show()

    @Slot()
    def reset_credit(self) -> None:
        self._source = None
        self.clear()
        self.hide()

    @Slot(str)
    def _open(self, link: str) -> None:
        if self._source is not None and link in {self._source, lastfm_credit.HOME}:
            QDesktopServices.openUrl(QUrl(link))
