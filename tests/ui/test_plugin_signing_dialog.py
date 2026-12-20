"""Settings > Plugins > Reviewer signing: the reviewer's signing step on the desktop (0.8.62).

The keyring is a fake (a dictionary) and every key is made inside the test; the real keyring
(Windows: the Credential Manager) is never read or written. The packages are synthetic.
"""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from PySide6.QtWidgets import QFileDialog, QMessageBox
from tests.plugin_fixtures import build_package, public_bytes

from beatneat.application import plugin_signing
from beatneat.application.plugin_signing import SigningKeys
from beatneat.application.plugin_trust import key_id, parse_reviewed_list
from beatneat.ui.plugin_signing_dialog import COLUMNS, ROW_NOTE, ReviewerSigningRow


def test_signing_note_identifies_the_reviewer_and_public_export_boundary() -> None:
    assert "designated reviewer" in ROW_NOTE
    assert "keyring" in ROW_NOTE and "public" in ROW_NOTE


class FakeKeyring:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service_name: str, username: str) -> str | None:
        return self.values.get((service_name, username))

    def set_password(self, service_name: str, username: str, password: str) -> None:
        self.values[(service_name, username)] = password


@pytest.fixture
def messages(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    shown: list[tuple[str, str]] = []

    def refuse() -> Any:
        raise AssertionError("a test reached the real keyring")

    monkeypatch.setattr(plugin_signing, "default_backend", refuse)
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes
    )
    for name in ("information", "warning"):
        monkeypatch.setattr(
            QMessageBox,
            name,
            lambda parent, title, text, *rest, _name=name: shown.append((_name, text)),
        )
    return shown


def test_the_row_creates_the_key_once_and_exports_its_public_half(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, messages: list[tuple[str, str]]
) -> None:
    fake = FakeKeyring()
    row = ReviewerSigningRow(lambda: SigningKeys(fake))
    qtbot.addWidget(row.actions)
    assert row.actions.objectName() == "pluginReviewerSigning"
    # Export before a key exists says so in plain words.
    assert row.export_key() is None
    assert messages[-1][0] == "warning" and "create it first" in messages[-1][1]
    public = row.create_key()
    assert public is not None
    [stored] = fake.values.values()
    kind, text = messages[-1]
    assert kind == "information" and public.key_id in text and "REVIEWER_KEYS" in text
    assert stored not in text
    # A second key is refused; the first is kept.
    assert row.create_key() is None
    assert "never replaced" in messages[-1][1]
    assert list(fake.values.values()) == [stored]
    # Cancelling the question creates nothing.
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Cancel
    )
    assert row.create_key() is None
    target = tmp_path / "reviewer-public-key.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(target), ""))
    assert row.export_key() == target
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["key_id"] == public.key_id
    assert base64.b64decode(document["public_key"]) == public.public_key
    assert stored not in target.read_text(encoding="utf-8")


def test_the_dialog_previews_exactly_what_it_signs_then_signs_only_that(
    qtbot: Any, tmp_path: Path, messages: list[tuple[str, str]]
) -> None:
    fake = FakeKeyring()
    keys = SigningKeys(fake)
    reviewer = keys.create("reviewer")
    author = Ed25519PrivateKey.generate()
    package = build_package(tmp_path, author)
    author_file = tmp_path / "author.json"
    author_file.write_text(
        json.dumps(
            {
                "key_id": key_id(public_bytes(author)),
                "public_key": base64.b64encode(public_bytes(author)).decode("ascii"),
            }
        ),
        encoding="utf-8",
    )
    row = ReviewerSigningRow(lambda: keys)
    qtbot.addWidget(row.actions)
    dialog = row.open_signing()
    qtbot.addWidget(dialog)
    dialog.add_packages([package.path])
    dialog.issued.setText("2026-11-27")
    out = tmp_path / "signed"
    dialog.output.setText(str(out))
    # Without the author's key the preview is refused.
    dialog.start_preview()
    qtbot.waitUntil(lambda: not dialog.busy and dialog.status.text().startswith("Refused"))
    assert "author key you did not give" in dialog.status.text()
    assert not dialog.sign_button.isEnabled()
    dialog.add_author_keys([author_file])
    dialog.start_preview()
    qtbot.waitUntil(lambda: dialog.sign_button.isEnabled(), timeout=10_000)
    assert dialog.table.rowCount() == 1
    assert [dialog.table.horizontalHeaderItem(i).text() for i in range(len(COLUMNS))] == list(
        COLUMNS
    )
    shown = [dialog.table.item(0, column).text() for column in range(len(COLUMNS))]
    assert shown[:6] == [
        "example-tag-tidy",
        "1.2.0",
        package.sha256,
        package.component_sha256,
        hashlib.sha256(package.files_bytes).hexdigest(),
        key_id(public_bytes(author)),
    ]
    assert "proposes: title" in shown[6] and "writes reports" in shown[6]
    digest = dialog.digest.text().split("List SHA-256: ", 1)[1].split(" ", 1)[0]
    assert len(digest) == 64
    # Any change needs a new preview.
    dialog.issued.setText("2026-11-28")
    assert not dialog.sign_button.isEnabled()
    dialog.issued.setText("2026-11-27")
    dialog.start_preview()
    qtbot.waitUntil(lambda: dialog.sign_button.isEnabled(), timeout=10_000)
    dialog.start_signing()
    qtbot.waitUntil(lambda: dialog.status.text().startswith("Signed"), timeout=10_000)
    assert digest in dialog.status.text() and reviewer.key_id in dialog.status.text()
    # The pair is published as a new folder inside the chosen one, never mixed with older files.
    published = out / "reviewed-list-1"
    assert dialog.target() == published
    assert sorted(path.name for path in out.iterdir()) == ["reviewed-list-1"]
    data = (published / "reviewed.json").read_bytes()
    signature = (published / "reviewed.json.sig").read_bytes()
    reviewed = parse_reviewed_list(data, signature, {reviewer.key_id: reviewer.public_key})
    entry = reviewed.entry("example-tag-tidy", "1.2.0")
    assert entry is not None and entry.package_sha256 == package.sha256
    assert not dialog.sign_button.isEnabled()
    dialog.close()


def test_a_preview_of_earlier_choices_never_enables_sign(
    qtbot: Any, tmp_path: Path, messages: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A preview that was still reading when the choices changed answers for the old choices:
    its table and Sign stay off (the review's finding 5)."""

    import threading

    from beatneat.ui import plugin_signing_dialog as module

    keys = SigningKeys(FakeKeyring(), lock_path=tmp_path / "lock")
    keys.create("reviewer")
    author = Ed25519PrivateKey.generate()
    package = build_package(tmp_path, author)
    author_file = tmp_path / "author.json"
    author_file.write_text(
        json.dumps(
            {
                "key_id": key_id(public_bytes(author)),
                "public_key": base64.b64encode(public_bytes(author)).decode("ascii"),
            }
        ),
        encoding="utf-8",
    )
    release = threading.Event()
    real = module.preview_list

    def slow(*args: Any, **kwargs: Any) -> Any:
        assert release.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(module, "preview_list", slow)
    dialog = module.ReviewedListDialog(keys)
    qtbot.addWidget(dialog)
    dialog.add_packages([package.path])
    dialog.add_author_keys([author_file])
    dialog.issued.setText("2026-11-27")
    dialog.output.setText(str(tmp_path / "signed"))
    dialog.start_preview()
    dialog.issued.setText("2026-11-28")  # an edit while the preview reads
    release.set()
    qtbot.waitUntil(lambda: not dialog.busy, timeout=10_000)
    assert not dialog.sign_button.isEnabled()
    assert dialog.table.rowCount() == 0
    assert "preview again" in dialog.status.text()


class FailingKeyring(FakeKeyring):
    def get_password(self, service_name: str, username: str) -> str | None:
        raise RuntimeError("backend-detail-0123: the vault said no")


def test_a_failing_keyring_shows_the_app_s_own_words(
    qtbot: Any, messages: list[tuple[str, str]], tmp_path: Path
) -> None:
    from beatneat.application.plugin_signing import KEYRING_UNREADABLE

    row = ReviewerSigningRow(lambda: SigningKeys(FailingKeyring(), lock_path=tmp_path / "lock"))
    qtbot.addWidget(row.actions)
    assert row.create_key() is None
    assert row.export_key() is None
    assert [text for _kind, text in messages] == [KEYRING_UNREADABLE, KEYRING_UNREADABLE]
    assert not any("backend-detail" in text for _kind, text in messages)
