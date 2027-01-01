"""Settings > AI providers > AI evidence (0.8.37 part AI).

The rows of the AI research report on hard tracks and of cover image reading, both off by
default (each with its info button, from its settings-reference row and its informational,
``ui/setting_details/ai_evidence.py``):

* the providers (``ai_research_report_provider``, ``ai_cover_reading_provider``), what a report
  sends (``ai_research_report_sends``) and the monthly budgets, shown first;
* the Claude models and the Ollama models (machine-local), the searches per track, the caps per
  item and per run, Ollama's address (machine-local) and whether stored answers join research's
  evidence (``ai_evidence_in_research``), folded.

Claude uses the key the Assistant stores (Settings > AI providers > Assistant key > Change…).
No key is entered
here. The rows that do not apply to a chosen provider are disabled, not hidden.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Final

from PySide6.QtCore import QLocale
from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QWidget,
)

from beatneat.config import UserSettings
from beatneat.domain.ai_evidence import (
    CLAUDE_MODELS,
    COVER_PROVIDER_LABELS,
    DEFAULT_CLAUDE_MODEL,
    MODEL_PRICES,
)
from beatneat.domain.ai_models import DEFAULT_MODELS, LM_STUDIO_BASE
from beatneat.domain.assistant import (
    DEFAULT_OLLAMA_URL,
    endpoint_problem,
    local_endpoint_problem,
    model_name_problem,
)
from beatneat.ui import messages_pages as words
from beatneat.ui.exact_values import show_number
from beatneat.ui.settings_captions import field_caption
from beatneat.ui.settings_workspace import clear_invalid, mark_invalid, set_search_terms
from beatneat.ui.wrapping_check_box import WrappingCheckBox

ROW_LABELS: Final[dict[str, str]] = {
    "ai_evidence_monthly_ceiling_usd": words.PAID_CEILING.text,
    "ai_research_report_provider": "AI report provider",
    "ai_research_report_claude_model": "AI report Claude model",
    "ai_research_report_ollama_model": "AI report Ollama model",
    "ai_research_report_model": "AI report model",
    "ai_research_report_sends": "AI report sends",
    "ai_research_report_searches_per_track": "AI report searches per track",
    "ai_research_report_track_budget_usd": "AI report cap per track",
    "ai_research_report_run_budget_usd": "AI report budget per run",
    "ai_research_report_monthly_budget_usd": "AI report budget per month",
    "ai_cover_reading_provider": "Cover reading provider",
    "ai_cover_reading_claude_model": "Cover reading Claude model",
    "ai_cover_reading_ollama_model": "Cover reading Ollama model",
    "ai_cover_reading_model": "Cover reading model",
    "ai_cover_reading_image_budget_usd": "Cover reading cap per picture",
    "ai_cover_reading_run_budget_usd": "Cover reading budget per run",
    "ai_cover_reading_monthly_budget_usd": "Cover reading budget per month",
    "ai_evidence_ollama_url": "Ollama address",
    "ai_evidence_lm_studio_url": "LM Studio address",
    "ai_evidence_custom_input_price_usd": "Custom endpoint: input price",
    "ai_evidence_custom_output_price_usd": "Custom endpoint: output price",
    "ai_evidence_custom_free": "Custom endpoint: free on this computer",
    "ai_evidence_in_research": "AI answers in research",
    "ai_evidence_tracks": "AI evidence asks about",
}
REPORT_PROVIDERS: Final[tuple[tuple[str, str], ...]] = (
    ("Off · Recommended", "off"),
    ("Claude (Anthropic, with web search)", "claude"),
    ("Ollama (a model on this computer)", "ollama"),
    ("OpenAI (with web search)", "openai"),
    ("Grok (xAI, with web search)", "xai"),
    ("Gemini (Google Search, view once in Review)", "gemini"),
    ("LM Studio (a model on this computer)", "lm_studio"),
    ("Custom OpenAI-compatible endpoint", "openai_compatible"),
)
COVER_PROVIDERS: Final[tuple[tuple[str, str], ...]] = (
    ("Off · Recommended", "off"),
    ("Ollama (a vision model on this computer)", "ollama"),
    ("Claude (Anthropic)", "claude"),
    *((COVER_PROVIDER_LABELS[key], key) for key in DEFAULT_MODELS),
    (COVER_PROVIDER_LABELS["openai_compatible"], "openai_compatible"),
)
MODEL_CHOICES: Final[tuple[tuple[str, str], ...]] = tuple(
    (f"{label} · Recommended" if value == DEFAULT_CLAUDE_MODEL else label, value)
    for value, label in CLAUDE_MODELS
)
SENDS_CHOICES: Final[tuple[tuple[str, str], ...]] = (
    ("Tags, length and research's findings · Recommended", "tags"),
    ("Also the file and folder names", "tags_and_names"),
)
TRACKS_CHOICES: Final[tuple[tuple[str, str], ...]] = (
    ("Hard tracks waiting in Review · Recommended", "in_review"),
    ("Also tracks research found nothing for", "in_review_and_unresolved"),
)
IN_RESEARCH_CHOICES: Final[tuple[tuple[str, str], ...]] = (
    ("On · Recommended", "on"),
    ("Off", "off"),
)
_CUSTOM_PRICES: Final = {
    "ai_evidence_custom_input_price_usd": "aiEvidenceCustomInputPriceEdit",
    "ai_evidence_custom_output_price_usd": "aiEvidenceCustomOutputPriceEdit",
}
# Field -> (object name, accessible name, minimum, maximum, step, decimals).
_MONEY: Final[dict[str, tuple[str, str, float, float, float, int]]] = {
    "ai_research_report_track_budget_usd": (
        "aiResearchReportTrackBudgetSpinBox",
        "The research report's cap per track in US dollars",
        0.01,
        10.0,
        0.05,
        2,
    ),
    "ai_research_report_run_budget_usd": (
        "aiResearchReportRunBudgetSpinBox",
        "The research report's budget per run in US dollars",
        0.0,
        1000.0,
        1.0,
        2,
    ),
    "ai_research_report_monthly_budget_usd": (
        "aiResearchReportMonthlyBudgetSpinBox",
        "The research report's budget per month in US dollars",
        0.0,
        5000.0,
        5.0,
        2,
    ),
    "ai_cover_reading_image_budget_usd": (
        "aiCoverReadingImageBudgetSpinBox",
        "The cover reading's cap per picture in US dollars",
        0.001,
        1.0,
        0.005,
        3,
    ),
    "ai_cover_reading_run_budget_usd": (
        "aiCoverReadingRunBudgetSpinBox",
        "The cover reading's budget per run in US dollars",
        0.0,
        500.0,
        1.0,
        2,
    ),
    "ai_cover_reading_monthly_budget_usd": (
        "aiCoverReadingMonthlyBudgetSpinBox",
        "The cover reading's budget per month in US dollars",
        0.0,
        1000.0,
        1.0,
        2,
    ),
}


def _combo(object_name: str, accessible: str, choices: tuple[tuple[str, str], ...]) -> QComboBox:
    combo = QComboBox()
    combo.setObjectName(object_name)
    combo.setAccessibleName(accessible)
    for label, value in choices:
        combo.addItem(label, value)
    return combo


def _model_edit(object_name: str, accessible: str, example: str) -> QLineEdit:
    edit = QLineEdit()
    edit.setObjectName(object_name)
    edit.setAccessibleName(accessible)
    edit.setPlaceholderText(f"such as {example}")
    edit.setMaxLength(128)
    return edit


def _read_optional_price(edit: QLineEdit) -> float | str | None:
    text = edit.text().strip()
    if not text:
        return None
    price, valid = QLocale.c().toDouble(text)
    return price if valid else text


class AiEvidenceSettingsGroup:
    """Build, load and read the AI evidence rows (AI providers > AI evidence)."""

    def __init__(
        self, settings: UserSettings, *, compare: Callable[[], None] | None = None
    ) -> None:
        self.compare = QPushButton(words.PAID_COMPARE())
        self.compare.setObjectName("paidServiceBudgets")
        self.compare.setAccessibleName(self.compare.text())
        self.compare.setMinimumHeight(28)
        if compare is not None:
            self.compare.clicked.connect(compare)
        self.ceiling = QDoubleSpinBox()
        self.ceiling.setObjectName("paidMonthlyCeiling")
        self.ceiling.setAccessibleName(words.PAID_CEILING())
        self.ceiling.setToolTip(words.PAID_HINT())
        self.ceiling.setPrefix("$")
        self.ceiling.setDecimals(2)
        self.ceiling.setRange(-0.01, 10000)
        self.ceiling.setSingleStep(0.01)
        self.ceiling.setSpecialValueText(words.PAID_OFF())
        for control in (self.compare, self.ceiling):
            set_search_terms(
                control, "AudD", "budget", "limit", "spend", "cost", "monthly", "paid services"
            )
        self.report_provider = _combo(
            "aiResearchReportProviderComboBox",
            "Who writes the AI research report on hard tracks",
            REPORT_PROVIDERS,
        )
        set_search_terms(
            self.report_provider, "AI", "research report", "dossier", "web search", "Claude"
        )
        self.report_model = _combo(
            "aiResearchReportClaudeModelComboBox",
            "Which Claude model writes the research report",
            MODEL_CHOICES,
        )
        set_search_terms(self.report_model, "Claude model", "Opus", "Sonnet", "Haiku")
        self.report_ollama = _model_edit(
            "aiResearchReportOllamaModelEdit",
            "The Ollama model that writes the research report",
            "qwen3:30b-a3b",
        )
        set_search_terms(self.report_ollama, "Ollama model", "local model")
        self.report_sends = _combo(
            "aiResearchReportSendsComboBox", "What the research report sends", SENDS_CHOICES
        )
        set_search_terms(self.report_sends, "what is sent", "privacy", "file names", "folders")
        self.report_searches = QSpinBox()
        self.report_searches.setObjectName("aiResearchReportSearchesSpinBox")
        self.report_searches.setAccessibleName("The most web searches for one track's report")
        self.report_searches.setRange(1, 10)
        set_search_terms(self.report_searches, "web searches", "max uses")
        self.cover_provider = _combo(
            "aiCoverReadingProviderComboBox",
            "Who reads hard tracks' embedded covers",
            COVER_PROVIDERS,
        )
        set_search_terms(
            self.cover_provider, "cover reading", "vision", "image", "OCR", "Gemma", "AI"
        )
        self.cover_model = _combo(
            "aiCoverReadingClaudeModelComboBox", "Which Claude model reads covers", MODEL_CHOICES
        )
        set_search_terms(self.cover_model, "Claude model", "vision")
        self.cover_ollama = _model_edit(
            "aiCoverReadingOllamaModelEdit",
            "The Ollama vision model that reads covers",
            "gemma4:26b",
        )
        set_search_terms(self.cover_ollama, "Ollama vision model", "Gemma")
        self.ollama_url = QLineEdit()
        self.ollama_url.setObjectName("aiEvidenceOllamaUrlEdit")
        self.ollama_url.setAccessibleName("Where Ollama is reached for the AI evidence")
        self.ollama_url.setPlaceholderText(f"empty: {DEFAULT_OLLAMA_URL}")
        self.ollama_url.setMaxLength(300)
        self.ollama_url.setClearButtonEnabled(True)
        self.lm_studio_url = QLineEdit()
        self.lm_studio_url.setObjectName("aiEvidenceLmStudioUrlEdit")
        self.lm_studio_url.setAccessibleName("Local LM Studio address for AI evidence")
        self.lm_studio_url.setPlaceholderText(LM_STUDIO_BASE)
        self.lm_studio_url.setMaxLength(300)
        self.report_other_model = QLineEdit()
        self.report_other_model.setObjectName("aiResearchReportModelEdit")
        self.report_other_model.setAccessibleName("Model for the AI report")
        self.report_other_model.setMaxLength(128)
        self.cover_other_model = QLineEdit()
        self.cover_other_model.setObjectName("aiCoverReadingModelEdit")
        self.cover_other_model.setAccessibleName("Vision model for cover reading")
        self.cover_other_model.setMaxLength(128)
        set_search_terms(self.ollama_url, "Ollama address", "Ollama URL")
        self.in_research = _combo(
            "aiEvidenceInResearchComboBox",
            "Whether stored AI answers join research's evidence",
            IN_RESEARCH_CHOICES,
        )
        set_search_terms(self.in_research, "AI answers", "hard-track evidence")
        self.tracks = _combo(
            "aiEvidenceTracksComboBox",
            "Which tracks an AI evidence run asks about",
            TRACKS_CHOICES,
        )
        set_search_terms(self.tracks, "hard tracks", "unresolved", "which tracks")
        self.money: dict[str, QDoubleSpinBox] = {}
        for field, (name, accessible, low, high, step, decimals) in _MONEY.items():
            spin = QDoubleSpinBox()
            spin.setObjectName(name)
            spin.setAccessibleName(accessible)
            spin.setPrefix("$")
            spin.setDecimals(decimals)
            spin.setRange(low, high)
            spin.setSingleStep(step)
            set_search_terms(spin, "budget", "cost", "spend", "cap", "dollars")
            self.money[field] = spin
        self.custom_prices: dict[str, QLineEdit] = {}
        for field, name in _CUSTOM_PRICES.items():
            edit = QLineEdit()
            edit.setObjectName(name)
            edit.setAccessibleName(ROW_LABELS[field] + " in US dollars per million tokens")
            edit.setPlaceholderText("Not set")
            edit.setToolTip("US dollars per million tokens")
            edit.setClearButtonEnabled(True)
            validator = QDoubleValidator(0, 10_000, 6, edit)
            validator.setNotation(QDoubleValidator.Notation.StandardNotation)
            validator.setLocale(QLocale.c())
            edit.setValidator(validator)
            set_search_terms(edit, "custom endpoint", "price", "tokens")
            self.custom_prices[field] = edit
        self.custom_free = WrappingCheckBox("This endpoint runs here and costs nothing")
        self.custom_free.setObjectName("aiEvidenceCustomFreeCheckBox")
        self.custom_free.setAccessibleName("Mark this local endpoint free for AI evidence")
        self.custom_free.toggled.connect(self._providers_changed)
        self.report_provider.currentIndexChanged.connect(self._providers_changed)
        self.cover_provider.currentIndexChanged.connect(self._providers_changed)
        for edit in (
            self.report_ollama,
            self.cover_ollama,
            self.report_other_model,
            self.cover_other_model,
        ):
            edit.editingFinished.connect(lambda edit=edit: self._validate_model(edit))
        self.ollama_url.editingFinished.connect(self._validate_url)
        self.lm_studio_url.editingFinished.connect(self._validate_lm_studio_url)
        self.set_values(settings)

    def _widgets(self) -> dict[str, QWidget]:
        return {
            "ai_evidence_monthly_ceiling_usd": self.ceiling,
            "ai_research_report_provider": self.report_provider,
            "ai_research_report_claude_model": self.report_model,
            "ai_research_report_ollama_model": self.report_ollama,
            "ai_research_report_model": self.report_other_model,
            "ai_research_report_sends": self.report_sends,
            "ai_research_report_searches_per_track": self.report_searches,
            "ai_research_report_track_budget_usd": self.money[
                "ai_research_report_track_budget_usd"
            ],
            "ai_research_report_run_budget_usd": self.money["ai_research_report_run_budget_usd"],
            "ai_research_report_monthly_budget_usd": self.money[
                "ai_research_report_monthly_budget_usd"
            ],
            "ai_cover_reading_provider": self.cover_provider,
            "ai_cover_reading_claude_model": self.cover_model,
            "ai_cover_reading_ollama_model": self.cover_ollama,
            "ai_cover_reading_model": self.cover_other_model,
            "ai_cover_reading_image_budget_usd": self.money["ai_cover_reading_image_budget_usd"],
            "ai_cover_reading_run_budget_usd": self.money["ai_cover_reading_run_budget_usd"],
            "ai_cover_reading_monthly_budget_usd": self.money[
                "ai_cover_reading_monthly_budget_usd"
            ],
            "ai_evidence_ollama_url": self.ollama_url,
            "ai_evidence_lm_studio_url": self.lm_studio_url,
            **self.custom_prices,
            "ai_evidence_custom_free": self.custom_free,
            "ai_evidence_in_research": self.in_research,
            "ai_evidence_tracks": self.tracks,
        }

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(self.compare)
        for field, widget in self._widgets().items():
            form.addRow(field_caption(field, ROW_LABELS[field]), widget)

    def set_values(self, settings: UserSettings) -> None:
        limit = settings.ai_evidence_monthly_ceiling_usd
        self.ceiling.setValue(self.ceiling.minimum() if limit is None else limit)
        for combo, value in (
            (self.report_provider, settings.ai_research_report_provider),
            (self.report_model, settings.ai_research_report_claude_model),
            (self.report_sends, settings.ai_research_report_sends),
            (self.cover_provider, settings.ai_cover_reading_provider),
            (self.cover_model, settings.ai_cover_reading_claude_model),
            (self.in_research, settings.ai_evidence_in_research),
            (self.tracks, settings.ai_evidence_tracks),
        ):
            combo.setCurrentIndex(max(combo.findData(value), 0))
        self.report_ollama.setText(settings.ai_research_report_ollama_model)
        self.cover_ollama.setText(settings.ai_cover_reading_ollama_model)
        self.ollama_url.setText(settings.ai_evidence_ollama_url)
        self.lm_studio_url.setText(settings.ai_evidence_lm_studio_url)
        self.report_other_model.setText(settings.ai_research_report_model)
        self.cover_other_model.setText(settings.ai_cover_reading_model)
        self.report_searches.setValue(settings.ai_research_report_searches_per_track)
        for field, spin in self.money.items():
            show_number(spin, getattr(settings, field))
        for field, edit in self.custom_prices.items():
            price = getattr(settings, field)
            edit.setText("" if price is None else f"{price:.6f}".rstrip("0").rstrip("."))
            clear_invalid(edit)
        self.custom_free.setChecked(settings.ai_evidence_custom_free)
        for edit in (
            self.report_ollama,
            self.cover_ollama,
            self.ollama_url,
            self.lm_studio_url,
            self.report_other_model,
            self.cover_other_model,
        ):
            clear_invalid(edit)
        self._providers_changed()

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            "ai_evidence_monthly_ceiling_usd": None
            if self.ceiling.value() < 0
            else self.ceiling.value(),
            "ai_research_report_provider": str(self.report_provider.currentData()),
            "ai_research_report_claude_model": str(self.report_model.currentData()),
            "ai_research_report_ollama_model": self.report_ollama.text().strip(),
            "ai_research_report_model": self.report_other_model.text().strip(),
            "ai_research_report_sends": str(self.report_sends.currentData()),
            "ai_research_report_searches_per_track": int(self.report_searches.value()),
            "ai_cover_reading_provider": str(self.cover_provider.currentData()),
            "ai_cover_reading_claude_model": str(self.cover_model.currentData()),
            "ai_cover_reading_ollama_model": self.cover_ollama.text().strip(),
            "ai_cover_reading_model": self.cover_other_model.text().strip(),
            "ai_evidence_ollama_url": self.ollama_url.text().strip(),
            "ai_evidence_lm_studio_url": self.lm_studio_url.text().strip(),
            "ai_evidence_custom_free": self.custom_free.isChecked(),
            "ai_evidence_in_research": str(self.in_research.currentData()),
            "ai_evidence_tracks": str(self.tracks.currentData()),
            **{field: float(spin.value()) for field, spin in self.money.items()},
            **{field: _read_optional_price(edit) for field, edit in self.custom_prices.items()},
        }

    def field_widgets(self) -> dict[str, QWidget]:
        return self._widgets()

    def _providers_changed(self, _index: int = -1) -> None:
        report = str(self.report_provider.currentData())
        cover = str(self.cover_provider.currentData())
        custom = "openai_compatible" in {report, cover}
        free = self.custom_free.isChecked()
        self.custom_free.setEnabled(custom)
        for edit in self.custom_prices.values():
            edit.setEnabled(custom and not free)
        paid = MODEL_PRICES.keys() if free else MODEL_PRICES.keys() | {"openai_compatible"}
        self.report_model.setEnabled(report == "claude")
        self.report_ollama.setEnabled(report == "ollama")
        self.report_sends.setEnabled(report != "off")
        self.report_searches.setEnabled(report in {"claude", "openai", "xai"})
        self.report_other_model.setEnabled(
            report in DEFAULT_MODELS or report == "openai_compatible"
        )
        self.report_other_model.setPlaceholderText(DEFAULT_MODELS.get(report, "Enter a model ID"))
        self.cover_other_model.setEnabled(cover in DEFAULT_MODELS or cover == "openai_compatible")
        self.cover_other_model.setPlaceholderText(DEFAULT_MODELS.get(cover, "Enter a model ID"))
        for field in (
            "ai_research_report_track_budget_usd",
            "ai_research_report_run_budget_usd",
            "ai_research_report_monthly_budget_usd",
        ):
            self.money[field].setEnabled(report in paid)
        self.cover_model.setEnabled(cover == "claude")
        self.cover_ollama.setEnabled(cover == "ollama")
        for field in (
            "ai_cover_reading_image_budget_usd",
            "ai_cover_reading_run_budget_usd",
            "ai_cover_reading_monthly_budget_usd",
        ):
            self.money[field].setEnabled(cover in paid)
        self.ollama_url.setEnabled("ollama" in {report, cover})
        self.lm_studio_url.setEnabled("lm_studio" in {report, cover})
        self.in_research.setEnabled(True)
        self.tracks.setEnabled(report != "off" or cover != "off")

    @staticmethod
    def _validate_model(edit: QLineEdit) -> None:
        problem = model_name_problem(edit.text())
        if problem is None:
            clear_invalid(edit)
        else:
            mark_invalid(edit, problem)

    def _validate_url(self) -> None:
        problem = endpoint_problem(self.ollama_url.text())
        if problem is None:
            clear_invalid(self.ollama_url)
        else:
            mark_invalid(self.ollama_url, problem)

    def _validate_lm_studio_url(self) -> None:
        problem = local_endpoint_problem(self.lm_studio_url.text())
        if problem is None:
            clear_invalid(self.lm_studio_url)
        else:
            mark_invalid(self.lm_studio_url, problem)


__all__ = ["ROW_LABELS", "AiEvidenceSettingsGroup"]
