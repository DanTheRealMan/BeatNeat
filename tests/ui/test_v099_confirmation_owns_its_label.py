"""0.9.9: a write confirmation without covers to choose still owns its unused cover label.

The label had no parent then, so only Python's garbage collection deleted it, some time after the
confirmation was gone."""

from __future__ import annotations

from typing import Any

import shiboken6

from beatneat.ui.write_confirmation import SAMPLE_CONFIRMATION, WriteConfirmationPanel


def test_the_unused_cover_label_goes_with_its_confirmation(qtbot: Any) -> None:
    assert not SAMPLE_CONFIRMATION.cover_sections
    panel = WriteConfirmationPanel(SAMPLE_CONFIRMATION, interactive=False)
    label = panel.tie_pending_label
    assert label.window() is panel
    assert label.isHidden()
    shiboken6.delete(panel)
    assert not shiboken6.isValid(label)
