"""Settings editors for the local AudD prepaid pilot."""

from __future__ import annotations

from decimal import Decimal

from PySide6.QtWidgets import (
    QDoubleSpinBox,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.recognition_preflight import RecognitionPricing
from beatneat.config import AUDD_DESKTOP_CONSENT_FIELDS, UserSettings
from beatneat.providers.audd_prepaid import (
    AUDD_PREPAID_KEY_REFERENCE,
    valid_prepaid_credential,
)
from beatneat.providers.credentials import (
    CredentialStorageError,
    delete_keyring_secret,
    store_keyring_secret,
)
from beatneat.ui import messages_pages as words
from beatneat.ui.notices import show_notice
from beatneat.ui.settings_credentials import CredentialStatusLabel, mark_key_control

INVOICE_FIELD = "commercial_recognition_invoice_microunits"
SPENDING_LIMIT_FIELD = "commercial_recognition_spending_limit_microunits"
_USD_MICROUNITS = 1_000_000


def dollar_editor(
    object_name: str, label: str, *, decimal_places: int, empty: str = ""
) -> QDoubleSpinBox:
    control = QDoubleSpinBox()
    control.setObjectName(object_name)
    control.setAccessibleName(label)
    control.setRange(0, 1_000_000)
    control.setDecimals(decimal_places)
    control.setSingleStep(10**-decimal_places)
    control.setPrefix("US$")
    if empty:
        control.setSpecialValueText(empty)
    control.setMinimumHeight(24)
    return control


def microdollars(control: QDoubleSpinBox) -> int:
    return round(control.value() * _USD_MICROUNITS)


def recognition_consent_values(settings: UserSettings) -> dict[str, object]:
    return {field: getattr(settings, field) for field in AUDD_DESKTOP_CONSENT_FIELDS}


def _usd(microunits: int) -> str:
    amount = Decimal(microunits).scaleb(-6)
    dollars, cents = f"{amount:,.6f}".split(".")
    return f"US${dollars}.{cents.rstrip('0').ljust(2, '0')}"


def confirm_recognition_settings(
    parent: QWidget, settings: UserSettings, *, held_microunits: int
) -> bool:
    """Ask the operator to confirm the paid recognition choices shown on Save."""

    pricing = RecognitionPricing.from_settings(
        invoice_microunits=settings.commercial_recognition_invoice_microunits,
        limit_microunits=settings.commercial_recognition_spending_limit_microunits,
    )
    quote = _usd(pricing.quote_microunits)
    limit = _usd(pricing.limit_microunits)
    available = max(0, pricing.limit_microunits - held_microunits)
    lookups = available // pricing.quote_microunits
    lookup_word = "lookup" if lookups == 1 else "lookups"
    coverage = (
        f"The remaining budget covers {lookups:,} more {lookup_word} at this quote."
        if settings.ai_evidence_monthly_ceiling_usd is None
        else words.PAID_AUDD()
    )
    mode = "Offer in the Library menu" if settings.commercial_recognition == "on" else "Off"
    answer = show_notice(
        "question",
        parent,
        "Confirm AudD recognition settings",
        f"AudD prepaid recognition · {mode}\n"
        f"Total spending limit · {limit}\n"
        f"Quote · {quote} per lookup\n"
        f"{coverage}\n\n"
        "The limit counts past confirmed and uncertain charges. Each excerpt still needs "
        "your separate approval. Save these choices?",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return answer == QMessageBox.StandardButton.Yes


class AudDKeyControls(QWidget):
    """The prepaid key belongs to the operating-system store, separate from Settings."""

    def __init__(self, toggle: QWidget) -> None:
        super().__init__()
        self.setObjectName("commercialRecognitionControls")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(toggle)
        self.key_actions = keys = QHBoxLayout()
        change = QPushButton("Store prepaid key…", self)
        change.setAccessibleName("Store an AudD prepaid key")
        remove = QPushButton("Remove key…", self)
        remove.setAccessibleName("Remove the AudD prepaid key")
        mark_key_control(change, remove)
        for button in (change, remove):
            button.setMinimumHeight(24)
            keys.addWidget(button)
        keys.addStretch()
        layout.addLayout(keys)
        self.status = CredentialStatusLabel("auddPrepaidKeyStatus", "AudD prepaid key")
        self.status.setParent(self)
        layout.addWidget(self.status)
        change.clicked.connect(self._store)
        remove.clicked.connect(self._remove)

    def _show(self, message: str) -> None:
        self.status.show_test(message)

    def _store(self) -> None:
        entered, accepted = QInputDialog.getText(
            self,
            "Store an AudD prepaid key",
            "Prepaid key from AudD",
            QLineEdit.EchoMode.Password,
        )
        if not accepted:
            return
        if not valid_prepaid_credential(entered):
            self._show("Enter the prepaid key supplied by AudD.")
            return
        try:
            store_keyring_secret(AUDD_PREPAID_KEY_REFERENCE, entered)
        except CredentialStorageError:
            self._show("The system credential store could not save the key.")
            return
        self.status.credential_changed.emit()
        self.status.set_available(True)
        self._show("Stored in the system credential store.")

    def _remove(self) -> None:
        yes = QMessageBox.StandardButton.Yes
        answer = show_notice(
            "question",
            self,
            "Remove the AudD prepaid key?",
            "Remove the key from the system credential store?",
            yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != yes:
            return
        try:
            removed = delete_keyring_secret(AUDD_PREPAID_KEY_REFERENCE)
        except CredentialStorageError:
            self._show("The system credential store could not remove the key.")
            return
        self.status.set_available(False)
        self._show("Removed the stored key." if removed else "There was no stored key.")
