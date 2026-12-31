"""Settings > Providers > Assistant: the AI Assistant side panel's settings and its keys.

The section's rows (each with its info button, from its settings-reference row and its
informational, ``ui/setting_details/assistant.py``):

* Assistant (``assistant_enabled``): whether the window offers the Assistant;
* Assistant provider (``assistant_provider``): none, Claude, an OpenAI-compatible endpoint or
  Ollama;
* Claude model (``assistant_claude_model``);
* Assistant model and Assistant endpoint (``assistant_model``, ``assistant_endpoint_url``;
  machine-local): the OpenAI-compatible endpoint's or Ollama's;
* Assistant privacy (``assistant_privacy``): what may be sent;
* Assistant key (not a setting): whether a key is stored for the chosen provider, with Change…
  (a password dialog; the key goes to the Windows Credential Manager only) and Remove key (after a
  confirmation). Keys are never shown, saved in settings, logged or exported.

The rows that do not apply to the chosen provider are disabled, not hidden, so the section keeps
its shape at every Text size.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Final

from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QWidget,
)

from beatneat.application import assistant_setup
from beatneat.application.assistant_setup import AssistantKeyStore, takes_key
from beatneat.config import UserSettings
from beatneat.domain.ai_models import DEFAULT_MODELS, LM_STUDIO_BASE
from beatneat.domain.assistant import (
    CLAUDE_MODELS,
    DEFAULT_OLLAMA_URL,
    PRIVACY_LABELS,
    endpoint_problem,
    local_endpoint_problem,
    model_name_problem,
    provider_label,
)
from beatneat.ui.assistant_controller import ask_secret
from beatneat.ui.notices import show_notice
from beatneat.ui.settings_credentials import (
    CHANGE_CREDENTIAL,
    CredentialStatusLabel,
    mark_key_control,
    set_key_control_enabled,
)
from beatneat.ui.settings_workspace import (
    clear_invalid,
    mark_invalid,
    set_search_terms,
)
from beatneat.ui.wrapping_check_box import WrappingCheckBox

SECTION_TITLE: Final = "Assistant"
ROW_LABELS: Final[dict[str, str]] = {
    "assistant_enabled": "Assistant",
    "assistant_provider": "Assistant provider",
    "assistant_claude_model": "Claude model",
    "assistant_model": "Assistant model",
    "assistant_endpoint_url": "Assistant endpoint",
    "assistant_privacy": "Assistant privacy",
    "assistant_send_full_folder_paths": "Assistant full folder paths",
}
KEY_ROW: Final = "Assistant key"
PROVIDER_CHOICES: Final[tuple[tuple[str, str], ...]] = (
    ("Not chosen", "none"),
    ("Claude (Anthropic)", "claude"),
    ("OpenAI-compatible endpoint", "openai_compatible"),
    ("Ollama (a model on this computer)", "ollama"),
    *((provider_label(key), key) for key in DEFAULT_MODELS),
)
MODEL_CHOICES: Final[tuple[tuple[str, str], ...]] = tuple(
    (f"{label} · Recommended" if value == "claude-sonnet-5-5" else label, value)
    for value, label in CLAUDE_MODELS
)
PRIVACY_CHOICES: Final[tuple[tuple[str, str], ...]] = (
    (f"{PRIVACY_LABELS['tags']} · Recommended", "tags"),
    (PRIVACY_LABELS["tags_and_paths"], "tags_and_paths"),
)


def _combo(
    object_name: str, accessible: str, choices: tuple[tuple[str, str], ...], *terms: str
) -> QComboBox:
    combo = QComboBox()
    combo.setObjectName(object_name)
    combo.setAccessibleName(accessible)
    for label, value in choices:
        combo.addItem(label, value)
    set_search_terms(combo, *terms)
    return combo


class AssistantSettingsGroup:
    """Build, load and read the Assistant's rows; Settings shows them in the Assistant section
    of AI providers (``ui/settings_layout.py``), under that section's heading."""

    def __init__(
        self,
        settings: UserSettings,
        *,
        key_store: AssistantKeyStore | None = None,
        on_key_changed: Callable[[], None] | None = None,
    ) -> None:
        self.key_store = key_store or assistant_setup.key_store_factory()
        self._on_key_changed = on_key_changed
        self.ask_secret: Callable[[QWidget, str], tuple[str, bool]] = ask_secret
        self.confirm_removal: Callable[[QWidget, str], bool] = _confirm_removal
        self.enabled = WrappingCheckBox("Offer the Assistant (top bar and Ctrl+Shift+A)")
        self.enabled.setObjectName("assistantEnabledCheckBox")
        self.enabled.setAccessibleName("Whether the window offers the Assistant")
        set_search_terms(self.enabled, "assistant", "AI", "chat", "Claude", "LLM")
        self.provider = _combo(
            "assistantProviderComboBox",
            "Which AI service answers the Assistant",
            PROVIDER_CHOICES,
            "assistant provider",
            "AI provider",
            "Claude",
            "Anthropic",
            "OpenAI",
            "Ollama",
            "LLM",
        )
        self.claude_model = _combo(
            "assistantClaudeModelComboBox",
            "Which Claude model the Assistant uses",
            MODEL_CHOICES,
            "Claude model",
            "Sonnet",
            "Opus",
            "Haiku",
        )
        self.model = QLineEdit()
        self.model.setObjectName("assistantModelEdit")
        self.model.setAccessibleName("The OpenAI-compatible endpoint's or Ollama's model name")
        self.model.setPlaceholderText("such as llama3.1:8b or gpt-4.1-mini")
        self.model.setMaxLength(128)
        set_search_terms(self.model, "assistant model", "model name", "Ollama model")
        self.endpoint = QLineEdit()
        self.endpoint.setObjectName("assistantEndpointEdit")
        self.endpoint.setAccessibleName("The OpenAI-compatible endpoint's or Ollama's address")
        self.endpoint.setPlaceholderText(f"empty: {DEFAULT_OLLAMA_URL} (Ollama), or https://…/v1")
        self.endpoint.setMaxLength(300)
        self.endpoint.setClearButtonEnabled(True)
        set_search_terms(self.endpoint, "assistant endpoint", "base URL", "Ollama address")
        self.privacy = _combo(
            "assistantPrivacyComboBox",
            "What the Assistant may send to its provider",
            PRIVACY_CHOICES,
            "assistant privacy",
            "folder paths",
            "what is sent",
        )
        self.full_folder_paths = WrappingCheckBox("Share full folder paths with the Assistant")
        self.full_folder_paths.setObjectName("assistantFullFolderPathsCheckBox")
        self.full_folder_paths.setAccessibleName("Share full folder paths with the Assistant")
        self.full_folder_paths.setToolTip(
            "Includes drive or share and parent folder names in the paths sent to the provider."
        )
        self.privacy.currentIndexChanged.connect(self._privacy_changed)
        self.key_row = QWidget()
        self.key_row.setObjectName("assistantKeyRow")
        self.key_layout = key_layout = QHBoxLayout(self.key_row)
        key_layout.setContentsMargins(0, 0, 0, 0)
        key_layout.setSpacing(8)
        self.key_status = CredentialStatusLabel("assistantKeyStatusLabel", "Assistant")
        key_layout.addWidget(self.key_status, 1)
        self.store_key_button = QPushButton(CHANGE_CREDENTIAL)
        self.store_key_button.setObjectName("storeAssistantKeyButton")
        self.store_key_button.setProperty("actionIcon", "shield")
        self.store_key_button.setAccessibleName("Store the Assistant's key securely")
        self.store_key_button.setToolTip(
            "Asks for the chosen provider's API key (hidden as you type) and keeps it in the "
            "Windows Credential Manager; it is sent only to that provider."
        )
        self.store_key_button.clicked.connect(self._store_key)
        key_layout.addWidget(self.store_key_button)
        self.remove_key_button = QPushButton("Remove key")
        self.remove_key_button.setObjectName("removeAssistantKeyButton")
        self.remove_key_button.setAccessibleName("Remove the Assistant's key")
        self.remove_key_button.setToolTip(
            "Removes the chosen provider's key from the Windows Credential Manager after a "
            "confirmation."
        )
        self.remove_key_button.clicked.connect(self._remove_key)
        key_layout.addWidget(self.remove_key_button)
        mark_key_control(self.store_key_button, self.remove_key_button)
        self.provider.currentIndexChanged.connect(self._provider_changed)
        self.model.editingFinished.connect(self._validate_model)
        self.endpoint.editingFinished.connect(self._validate_endpoint)
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(ROW_LABELS["assistant_enabled"], self.enabled)
        form.addRow(ROW_LABELS["assistant_provider"], self.provider)
        form.addRow(ROW_LABELS["assistant_claude_model"], self.claude_model)
        form.addRow(ROW_LABELS["assistant_model"], self.model)
        form.addRow(ROW_LABELS["assistant_endpoint_url"], self.endpoint)
        form.addRow(ROW_LABELS["assistant_privacy"], self.privacy)
        form.addRow(KEY_ROW, self.key_row)
        form.addRow(ROW_LABELS["assistant_send_full_folder_paths"], self.full_folder_paths)

    def set_values(self, settings: UserSettings) -> None:
        self.enabled.setChecked(settings.assistant_enabled)
        for combo, value in (
            (self.provider, settings.assistant_provider),
            (self.claude_model, settings.assistant_claude_model),
            (self.privacy, settings.assistant_privacy),
        ):
            combo.setCurrentIndex(max(combo.findData(value), 0))
        self.model.setText(settings.assistant_model)
        self.endpoint.setText(settings.assistant_endpoint_url)
        self.full_folder_paths.setChecked(settings.assistant_send_full_folder_paths)
        self._privacy_changed()
        clear_invalid(self.model)
        clear_invalid(self.endpoint)
        self._provider_changed()

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            "assistant_enabled": self.enabled.isChecked(),
            "assistant_provider": str(self.provider.currentData()),
            "assistant_claude_model": str(self.claude_model.currentData()),
            "assistant_model": self.model.text().strip(),
            "assistant_endpoint_url": self.endpoint.text().strip(),
            "assistant_privacy": str(self.privacy.currentData()),
            "assistant_send_full_folder_paths": self.full_folder_paths.isChecked(),
        }

    def field_widgets(self) -> dict[str, QWidget]:
        return {
            "assistant_enabled": self.enabled,
            "assistant_provider": self.provider,
            "assistant_claude_model": self.claude_model,
            "assistant_model": self.model,
            "assistant_endpoint_url": self.endpoint,
            "assistant_privacy": self.privacy,
            "assistant_send_full_folder_paths": self.full_folder_paths,
        }

    def _privacy_changed(self, _index: int = -1) -> None:
        self.full_folder_paths.setEnabled(self.privacy.currentData() == "tags_and_paths")

    @property
    def chosen_provider(self) -> str:
        return str(self.provider.currentData())

    def _provider_changed(self, _index: int = -1) -> None:
        provider = self.chosen_provider
        self.claude_model.setEnabled(provider == "claude")
        self.model.setEnabled(provider not in {"none", "claude"})
        self.model.setPlaceholderText(DEFAULT_MODELS.get(provider, "Enter a model ID"))
        self.endpoint.setEnabled(provider in {"openai_compatible", "ollama", "lm_studio"})
        self.endpoint.setPlaceholderText(
            LM_STUDIO_BASE
            if provider == "lm_studio"
            else DEFAULT_OLLAMA_URL
            if provider == "ollama"
            else "https://…/v1"
        )
        self.key_status.credential_changed.emit()
        self.refresh_key_status()

    def refresh_key_status(self) -> None:
        provider = self.chosen_provider
        keyed = takes_key(provider)
        set_key_control_enabled(self.store_key_button, keyed)
        set_key_control_enabled(self.remove_key_button, keyed)
        if not keyed:
            message = {
                "ollama": "Ollama takes no key.",
                "lm_studio": "LM Studio takes no key.",
            }.get(provider, "Choose a provider to see its key requirements.")
            self.key_status.set_available(False, message)
            return
        try:
            stored = self.key_store.has_key(provider)
        except Exception:  # an unavailable credential store is a status, never an error
            stored = False
        name = provider_label(provider)
        if stored:
            self.key_status.set_available(True, f"The key is sent only to {name}.")
        elif provider != "openai_compatible":
            self.key_status.set_available(False, f"Choose Change… to store a key for {name}.")
        else:
            self.key_status.set_available(False, "Set a key if the endpoint requires one.")

    def _validate_model(self) -> None:
        problem = model_name_problem(self.model.text())
        if problem is None:
            clear_invalid(self.model)
        else:
            mark_invalid(self.model, problem)

    def _validate_endpoint(self) -> None:
        validate = (
            local_endpoint_problem if self.chosen_provider == "lm_studio" else endpoint_problem
        )
        problem = validate(self.endpoint.text())
        if problem is None:
            clear_invalid(self.endpoint)
        else:
            mark_invalid(self.endpoint, problem)

    def _store_key(self) -> None:
        provider = self.chosen_provider
        if not takes_key(provider):
            return
        secret, accepted = self.ask_secret(self.key_row.window(), provider)
        if not accepted:
            return
        try:
            self.key_store.store(provider, secret)
        except ValueError as error:
            self.key_status.show_detail(f"The key was not stored. {error}")
            return
        self.key_status.credential_changed.emit()
        self.refresh_key_status()
        if self._on_key_changed is not None:
            self._on_key_changed()

    def _remove_key(self) -> None:
        provider = self.chosen_provider
        if not takes_key(provider) or not self.confirm_removal(self.key_row.window(), provider):
            return
        try:
            removed = self.key_store.remove(provider)
        except ValueError as error:
            self.key_status.show_detail(f"The key could not be removed. {error}")
            return
        self.key_status.credential_changed.emit()
        self.refresh_key_status()
        if not removed:
            self.key_status.set_available(False)
        if self._on_key_changed is not None:
            self._on_key_changed()


def _confirm_removal(parent: QWidget, provider: str) -> bool:
    answer = show_notice(
        "question",
        parent,
        "Remove the Assistant's key?",
        f"Remove the {provider_label(provider)} key from the Windows Credential Manager?\n\n"
        "The Assistant cannot use this provider until a key is stored again.",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return answer == QMessageBox.StandardButton.Yes


__all__ = ["KEY_ROW", "ROW_LABELS", "SECTION_TITLE", "AssistantSettingsGroup"]
