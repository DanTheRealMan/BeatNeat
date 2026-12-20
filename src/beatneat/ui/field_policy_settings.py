"""Settings > Tags and names > Field write policies (0.8.37 part RP).

One row per managed field (``field_policy_<field>``): Propose changes (the default), Fill only if
empty, Strong evidence only, Never change (``domain/field_policies``); and whether the policies
cover a value the reviewer types (``field_policy_reviewer_values``). The rows' info buttons and
search text come from their settings-reference rows and their informationals
(``ui/setting_details/field_policies.py``).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtWidgets import QComboBox, QFormLayout, QWidget

from beatneat.config import UserSettings
from beatneat.domain.field_policies import (
    FIELD_LABELS,
    FIELDS,
    POLICIES,
    POLICY_LABELS,
    setting_key,
)
from beatneat.ui.settings_captions import choice_caption, field_caption
from beatneat.ui.settings_workspace import set_search_terms

POLICY_CHOICES: Final = (
    ("Propose changes · Recommended", "propose"),
    ("Fill only if empty", "fill_if_empty"),
    ("Strong evidence only", "strong_evidence_only"),
    ("Never change", "never_change"),
)
REVIEWER_CHOICES: Final = (
    ("Write the values I type · Recommended", "exempt"),
    ("Apply the policies to them too", "apply"),
)
REVIEWER_ROW: Final = "Field policies: values you type"
_ANALYSIS_FIELD_LABELS = {"bpm": "BPM", "initial_key": "Initial key"}
_ANALYSIS_POLICY_CHOICES = tuple(
    (
        POLICY_LABELS[policy] + (" · Recommended" if policy == "fill_if_empty" else ""),
        policy,
    )
    for policy in POLICIES
)
_FIELD_NAMES = (*FIELDS, "cover", *_ANALYSIS_FIELD_LABELS)
_FIELD_LABELS = {**FIELD_LABELS, "cover": "Cover", **_ANALYSIS_FIELD_LABELS}
ROW_LABELS: Final[dict[str, str]] = {
    **{setting_key(name): f"Field policy: {_FIELD_LABELS[name]}" for name in _FIELD_NAMES},
    "field_policy_reviewer_values": REVIEWER_ROW,
}


def _object_name(name: str) -> str:
    label = "InitialKey" if name == "initial_key" else _FIELD_LABELS[name]
    return f"fieldPolicy{label}ComboBox"


class FieldPolicySettingsGroup:
    """Build, load and read the field write policy rows."""

    def __init__(self, settings: UserSettings) -> None:
        self.policies: dict[str, QComboBox] = {}
        for name in _FIELD_NAMES:
            combo = QComboBox()
            analyzed = name in _ANALYSIS_FIELD_LABELS
            choices = _ANALYSIS_POLICY_CHOICES if analyzed else POLICY_CHOICES
            policy = "analysis" if analyzed else "policy"
            for label, value in choices:
                combo.addItem(choice_caption(policy, value, label), value)
            combo.setObjectName(_object_name(name))
            combo.setAccessibleName(
                f"What audio analysis may do with the {_FIELD_LABELS[name]}"
                if analyzed
                else f"What a proposal may do with the {name}"
            )
            set_search_terms(combo, "field policy", "keep current", "never change", name)
            self.policies[name] = combo
        self.reviewer = QComboBox()
        for label, reviewer_value in REVIEWER_CHOICES:
            self.reviewer.addItem(label, reviewer_value)
        self.reviewer.setObjectName("fieldPolicyReviewerValuesComboBox")
        self.reviewer.setAccessibleName("Whether the field policies cover the values you type")
        set_search_terms(self.reviewer, "field policy", "values you type", "manual values")
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        for name in _FIELD_NAMES:
            field = setting_key(name)
            form.addRow(field_caption(field, ROW_LABELS[field]), self.policies[name])
        form.addRow(REVIEWER_ROW, self.reviewer)

    def set_values(self, settings: UserSettings) -> None:
        for name, combo in self.policies.items():
            combo.setCurrentIndex(max(combo.findData(getattr(settings, setting_key(name))), 0))
        self.reviewer.setCurrentIndex(
            max(self.reviewer.findData(settings.field_policy_reviewer_values), 0)
        )

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        found: dict[str, Any] = {
            setting_key(name): str(combo.currentData()) for name, combo in self.policies.items()
        }
        found["field_policy_reviewer_values"] = str(self.reviewer.currentData())
        return found

    def field_widgets(self) -> dict[str, QWidget]:
        widgets: dict[str, QWidget] = {
            setting_key(name): combo for name, combo in self.policies.items()
        }
        widgets["field_policy_reviewer_values"] = self.reviewer
        return widgets


__all__ = ["POLICY_CHOICES", "REVIEWER_CHOICES", "ROW_LABELS", "FieldPolicySettingsGroup"]
