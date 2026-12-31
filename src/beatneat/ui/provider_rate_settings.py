"""Settings > Providers: per-provider request rates and MusicBrainz id-lookup retention.

MusicBrainz, Deezer, Apple iTunes and AcoustID each have their own rate, bounded by the
provider's limit (MusicBrainz documents 1 request per second, Deezer and iTunes allow 2 and
AcoustID 3), so the one global "Requests per second" rate applies only to the other providers.
A MusicBrainz lookup by a fixed id (a recording, a release group's editions) stays cached for
``musicbrainz_fixed_id_cache_days`` (180 days) while searches keep the cache retention. Batch
research's share of each provider's turns is ``provider_rate_research_share``.

An optional self-hosted MusicBrainz mirror (``musicbrainz_mirror_url``, empty by default) has its
own rate (``musicbrainz_mirror_requests_per_second``); both are machine-local. The rows follow the
MusicBrainz rate.

Ask Deezer (``deezer_enabled``) is above Deezer's rate. While Deezer has refused everything for a
week (``providers.presence``), a line below the switch says since when.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Final

from PySide6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QFormLayout,
    QLineEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from beatneat.config import UserSettings
from beatneat.ui import review_messages as words
from beatneat.ui.exact_values import show_number
from beatneat.ui.settings_workspace import read_only_status, set_search_terms
from beatneat.ui.wrapping_check_box import WrappingCheckBox

# (field, object name, row label, accessible name, maximum, provider note)
RATE_ROWS: Final[tuple[tuple[str, str, str, str, float, str], ...]] = (
    (
        "musicbrainz_requests_per_second",
        "musicbrainzRateSpinBox",
        "MusicBrainz requests per second",
        "MusicBrainz requests per second",
        1.0,
        "MusicBrainz documents a limit of one request per second per client; it is the most "
        "used provider (about 11 requests per researched track).",
    ),
    (
        "deezer_requests_per_second",
        "deezerRateSpinBox",
        "Deezer requests per second",
        "Deezer requests per second",
        2.0,
        "Deezer catalog and cover searches; at most 2 per second.",
    ),
    (
        "itunes_requests_per_second",
        "itunesRateSpinBox",
        "Apple iTunes requests per second",
        "Apple iTunes requests per second",
        2.0,
        "Apple iTunes catalog and cover searches; Apple documents about 20 a minute (0.3 a "
        "second, the default); at most 2 per second.",
    ),
    (
        "acoustid_requests_per_second",
        "acoustidRateSpinBox",
        "AcoustID requests per second",
        "AcoustID requests per second",
        3.0,
        "AcoustID fingerprint lookups; at most 3 per second.",
    ),
)
FIXED_ID_ROW: Final = "MusicBrainz id lookups kept"
# 0.7.90: provider_rate_research_share.
RESEARCH_SHARE_ROW: Final = "Research share of provider rates"
MIRROR_URL_ROW: Final = "MusicBrainz mirror"
MIRROR_RATE_ROW: Final = "MusicBrainz mirror requests per second"


class ProviderRateSettingsGroup:
    """Build, load and read the per-provider rate rows of the Providers form."""

    search_terms: Final[dict[str, tuple[str, ...]]] = {
        "deezer_enabled": ("deezer", "cover source", "provider switch"),
        "provider_requests_per_second": ("rate limit", "requests per second", "provider rate"),
        **{
            field: ("rate limit", "requests per second", "provider rate") for field, *_ in RATE_ROWS
        },
        "musicbrainz_fixed_id_cache_days": (
            "musicbrainz cache",
            "cache retention",
            "recording cache",
        ),
        "provider_rate_research_share": ("rate limit", "research share", "fair share", "discovery"),
        "musicbrainz_mirror_url": ("musicbrainz mirror", "local mirror", "self-hosted"),
        "musicbrainz_mirror_requests_per_second": (
            "musicbrainz mirror",
            "rate limit",
            "requests per second",
        ),
    }

    def __init__(self, settings: UserSettings, deezer_silent_since: datetime | None = None) -> None:
        self.ask_deezer: QCheckBox = WrappingCheckBox(words.ASK_DEEZER_SWITCH())
        self.ask_deezer.setObjectName("askDeezerCheckBox")
        self.ask_deezer.setAccessibleName(words.ASK_DEEZER_SWITCH())
        set_search_terms(self.ask_deezer, *self.search_terms["deezer_enabled"])
        self.deezer_silent = read_only_status("", "deezerSilentStatus")
        self.deezer_row = QWidget()
        self.deezer_row.setObjectName("askDeezerRow")
        row = QVBoxLayout(self.deezer_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(self.ask_deezer)
        row.addWidget(self.deezer_silent)
        self._deezer_silent_since = deezer_silent_since
        self.ask_deezer.toggled.connect(self._show_deezer_silence)
        self.default_rate: QDoubleSpinBox = QDoubleSpinBox()
        self.default_rate.setObjectName("providerRateSpinBox")
        self.default_rate.setRange(0.1, 3.0)
        self.default_rate.setSingleStep(0.1)
        self.default_rate.setToolTip(
            "Limits metadata API request starts of the providers without a rate of their own "
            "(Cover Art Archive, Wikidata, Discogs, Fanart.tv, TheAudioDB, Last.fm, Brave "
            "Search), never above each provider's own ceiling; MusicBrainz, Deezer, Apple iTunes "
            "and AcoustID have their own rows below. Validated artwork image previews "
            "use a separate bounded two-per-second CDN limit so cover choices appear promptly."
        )

        self.rates: dict[str, QDoubleSpinBox] = {}
        for field, object_name, _label, accessible, maximum, note in RATE_ROWS:
            spin = QDoubleSpinBox()
            spin.setObjectName(object_name)
            spin.setAccessibleName(accessible)
            spin.setRange(0.1, maximum)
            spin.setSingleStep(0.1)
            spin.setDecimals(1)
            default = UserSettings.model_fields[field].default
            spin.setToolTip(
                f"{note} Request starts are spaced by the provider's own rate, shared by "
                "every research lane of this process; the global Requests per second applies "
                f"only to providers without a rate of their own. Range 0.1-{maximum:g}. "
                f"Default {default:g}."
            )
            set_search_terms(spin, *self.search_terms[field])
            self.rates[field] = spin
        self.fixed_id_days = QSpinBox()
        self.fixed_id_days.setObjectName("musicbrainzFixedIdCacheDaysSpinBox")
        self.fixed_id_days.setAccessibleName("Days a MusicBrainz lookup by a fixed id is reused")
        self.fixed_id_days.setRange(1, 3650)
        self.fixed_id_days.setSuffix(" days")
        self.fixed_id_days.setToolTip(
            "How long a MusicBrainz lookup by a fixed id (a recording, a release group's "
            "editions, dates and tracklists) is reused before it is asked again. Searches keep "
            "the Cache retention. A recording or release group rarely changes once entered, so "
            "a short retention only fetches unchanged data again. With Cache retention unlimited "
            "these never expire either; shortening the cache retention prunes them only after "
            "this many days. Default 180 days."
        )
        set_search_terms(self.fixed_id_days, *self.search_terms["musicbrainz_fixed_id_cache_days"])
        # 0.7.90: how the shared limiters divide their turns.
        self.research_share = QSpinBox()
        self.research_share.setObjectName("providerRateResearchShareSpinBox")
        self.research_share.setAccessibleName(
            "Share of each provider's rate batch research gets while other callers wait too"
        )
        self.research_share.setRange(10, 90)
        self.research_share.setSuffix(" %")
        self.research_share.setToolTip(
            "When batch research (Deep Research or Process To Approval) and other lookups "
            "wait for the same provider, research gets this share of turns. A search a "
            "person waits for goes first."
        )
        set_search_terms(self.research_share, *self.search_terms["provider_rate_research_share"])
        # 0.7.78: the optional mirror.
        self.mirror_url = QLineEdit()
        self.mirror_url.setObjectName("musicbrainzMirrorUrlEdit")
        self.mirror_url.setAccessibleName("MusicBrainz mirror URL")
        self.mirror_url.setPlaceholderText("Empty: musicbrainz.org (e.g. http://localhost:5000)")
        self.mirror_url.setToolTip(
            "A self-hosted MusicBrainz server that mirrors the public database (for example "
            "musicbrainz-docker on this computer: http://localhost:5000). Every MusicBrainz "
            "request then goes to it at the mirror's own rate instead of musicbrainz.org's one "
            "request per second. Plain http:// only for this computer; https:// elsewhere on "
            "the network. Empty by default (musicbrainz.org). Machine-local."
        )
        set_search_terms(self.mirror_url, *self.search_terms["musicbrainz_mirror_url"])
        self.mirror_rate = QDoubleSpinBox()
        self.mirror_rate.setObjectName("musicbrainzMirrorRateSpinBox")
        self.mirror_rate.setAccessibleName("MusicBrainz mirror requests per second")
        self.mirror_rate.setRange(1.0, 50.0)
        self.mirror_rate.setSingleStep(1.0)
        self.mirror_rate.setDecimals(1)
        self.mirror_rate.setToolTip(
            "Request starts per second to the MusicBrainz mirror, shared by every research "
            "lane of this process; used only while a mirror URL is set (musicbrainz.org keeps "
            "its own limit). Range 1-50. Default 10. Machine-local."
        )
        set_search_terms(
            self.mirror_rate, *self.search_terms["musicbrainz_mirror_requests_per_second"]
        )
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        self.add_rate_rows(form)
        self.add_cache_rows(form)

    def add_rate_rows(self, form: QFormLayout) -> None:
        form.addRow("Requests per second", self.default_rate)
        for field, _object_name, label, *_rest in RATE_ROWS:
            if field == "deezer_requests_per_second":
                form.addRow(words.ASK_DEEZER_FIELD(), self.deezer_row)
            form.addRow(label, self.rates[field])
            if field == "musicbrainz_requests_per_second":
                form.addRow(MIRROR_URL_ROW, self.mirror_url)
                form.addRow(MIRROR_RATE_ROW, self.mirror_rate)
        form.addRow(RESEARCH_SHARE_ROW, self.research_share)

    def show_deezer_silence(self, since: datetime | None) -> None:
        """Say since when Deezer hasn't answered, or nothing (None) while it does."""

        self._deezer_silent_since = since
        self._show_deezer_silence()

    def _show_deezer_silence(self) -> None:
        since = self._deezer_silent_since
        asked = self.ask_deezer.isChecked()
        if since is not None:
            self.deezer_silent.setText(words.ASK_DEEZER_SILENT(date=since.astimezone().date()))
        self.deezer_silent.setVisible(asked and since is not None)

    def add_cache_rows(self, form: QFormLayout) -> None:
        form.addRow(FIXED_ID_ROW, self.fixed_id_days)

    def set_values(self, settings: UserSettings) -> None:
        show_number(self.default_rate, settings.provider_requests_per_second)
        self.ask_deezer.setChecked(settings.deezer_enabled)
        self._show_deezer_silence()
        for field, spin in self.rates.items():
            show_number(spin, getattr(settings, field))
        self.fixed_id_days.setValue(settings.musicbrainz_fixed_id_cache_days)
        self.mirror_url.setText(settings.musicbrainz_mirror_url or "")
        show_number(self.mirror_rate, settings.musicbrainz_mirror_requests_per_second)
        self.research_share.setValue(settings.provider_rate_research_share)

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            **{field: spin.value() for field, spin in self.rates.items()},
            "provider_requests_per_second": self.default_rate.value(),
            "deezer_enabled": self.ask_deezer.isChecked(),
            "musicbrainz_fixed_id_cache_days": self.fixed_id_days.value(),
            "musicbrainz_mirror_url": self.mirror_url.text().strip() or None,
            "musicbrainz_mirror_requests_per_second": self.mirror_rate.value(),
            "provider_rate_research_share": self.research_share.value(),
        }
