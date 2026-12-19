"""Plugins that propose, phase 4: the reviewer's signing step, the packer and the plugin check.

Every key here is made inside the test and kept in a fake keyring (a dictionary); the real
keyring (Windows: the Credential Manager) is never read or written: ``default_backend`` fails the
test if anything reaches it. The packages are synthetic or built from the example folders.
"""

from __future__ import annotations

import base64
import hashlib
import json
import shutil
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from tests.plugin_fixtures import (
    COMPONENT,
    build_package,
    manifest_text,
    public_bytes,
    signature_document,
)

from beatneat.application import plugin_signing
from beatneat.application.plugin_author import (
    PluginCheckError,
    check_folder,
    check_package,
    pack,
    template_files,
)
from beatneat.application.plugin_packages import memory_needs, read_package
from beatneat.application.plugin_signing import (
    KEYRING_SERVICE,
    SigningError,
    SigningKeys,
    list_bytes,
    preview_list,
    read_public_key,
)
from beatneat.application.plugin_trust import (
    PluginTrustError,
    TrustAuthority,
    evaluate_package,
    key_id,
    parse_reviewed_list,
    verify_signature,
)

ROOT = Path(__file__).resolve().parents[3]
EXAMPLES = ROOT / "examples" / "plugins"
COMPONENTS = ROOT / "tests" / "plugin_components"
NAMES = ("library-catalogue-source", "capital-letters-check", "credits-index")


class FakeKeyring:
    """A keyring backend in memory (TEST ONLY)."""

    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service_name: str, username: str) -> str | None:
        return self.values.get((service_name, username))

    def set_password(self, service_name: str, username: str, password: str) -> None:
        self.values[(service_name, username)] = password


class BrokenKeyring(FakeKeyring):
    def get_password(self, service_name: str, username: str) -> str | None:
        raise RuntimeError("the keyring is locked")


@pytest.fixture(autouse=True)
def no_real_keyring(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse() -> Any:
        raise AssertionError("a test reached the real keyring")

    monkeypatch.setattr(plugin_signing, "default_backend", refuse)


@pytest.fixture
def keyring() -> FakeKeyring:
    return FakeKeyring()


@pytest.fixture
def author() -> Iterator[tuple[Ed25519PrivateKey, dict[str, bytes]]]:
    key = Ed25519PrivateKey.generate()
    yield key, {key_id(public_bytes(key)): public_bytes(key)}


def _package(folder: Path, key: Ed25519PrivateKey, **manifest: Any) -> Any:
    return build_package(folder, key, manifest=manifest_text(**manifest))


def test_a_key_of_an_earlier_version_is_used_copied_and_never_replaced(
    keyring: FakeKeyring,
) -> None:
    made = SigningKeys(keyring).create("reviewer")
    [(entry, stored)] = keyring.values.items()
    assert entry == ("BeatNeat plugin signing", "reviewer-ed25519")
    earlier = ("MP3 Cleaner plugin signing", "reviewer-ed25519")
    keyring.values = {earlier: stored}

    keys = SigningKeys(keyring)
    with pytest.raises(SigningError, match="never replaced"):
        keys.create("reviewer")
    assert keys.export("reviewer") == made
    assert set(keyring.values) == {entry, earlier}
    assert keyring.values[entry] == keyring.values[earlier] == stored


def test_a_key_is_made_once_in_the_keyring_and_only_its_public_half_leaves(
    keyring: FakeKeyring,
) -> None:
    keys = SigningKeys(keyring)
    assert not keys.exists("reviewer")
    with pytest.raises(SigningError, match="create it first"):
        keys.export("reviewer")
    public = keys.create("reviewer")
    [(service, user)] = keyring.values
    assert (service, user) == (KEYRING_SERVICE, "reviewer-ed25519")
    stored = keyring.values[(service, user)]
    document = public.document()
    assert set(document) == {"role", "key_id", "public_key", "pin"}
    assert stored not in json.dumps(document)
    assert base64.b64decode(document["public_key"]) == public.public_key
    assert document["key_id"] == key_id(public.public_key) == public.key_id
    assert document["pin"].startswith(f'"{public.key_id}": base64.b64decode(')
    # It is never replaced, and exporting gives the same public key again.
    with pytest.raises(SigningError, match="never replaced"):
        keys.create("reviewer")
    assert keys.export("reviewer") == public
    assert keyring.values[(service, user)] == stored
    # The author key is a key of its own.
    assert keys.create("author").key_id != public.key_id
    # A signature verifies with the public key, and the keyring's errors are plain words.
    signature = json.loads(keys.signature("reviewer", b"message"))
    assert signature["key_id"] == public.key_id
    assert verify_signature(public.public_key, base64.b64decode(signature["signature"]), b"message")
    with pytest.raises(SigningError, match="could not be read"):
        SigningKeys(BrokenKeyring()).export("reviewer")
    with pytest.raises(SigningError, match="reviewer's or the author's"):
        keys.export("owner")  # type: ignore[arg-type]


def test_an_exported_public_key_reads_back_and_a_wrong_one_is_refused(
    keyring: FakeKeyring, tmp_path: Path
) -> None:
    public = SigningKeys(keyring).create("author")
    path = tmp_path / "author.json"
    path.write_text(json.dumps(public.document()), encoding="utf-8")
    assert read_public_key(path) == (public.key_id, public.public_key)
    wrong = dict(public.document(), key_id="0" * 16)
    path.write_text(json.dumps(wrong), encoding="utf-8")
    with pytest.raises(SigningError, match="not an exported public key"):
        read_public_key(path)
    path.write_text("not json", encoding="utf-8")
    with pytest.raises(SigningError, match="not an exported public key"):
        read_public_key(path)


def test_the_preview_shows_exactly_what_signing_covers(
    tmp_path: Path, author: tuple[Ed25519PrivateKey, dict[str, bytes]]
) -> None:
    key, keys = author
    second = _package(tmp_path, key, plugin_id="b-second", name="B Second", version="2.0.0")
    first = _package(tmp_path, key, plugin_id="a-first", name="A First")
    preview = preview_list(
        [second.path, first.path], author_keys=keys, sequence=3, issued="2026-11-27"
    )
    assert [(item["id"], item["version"]) for item in preview["plugins"]] == [
        ("a-first", "1.2.0"),
        ("b-second", "2.0.0"),
    ]
    shown = preview["plugins"][0]
    assert shown == {
        "id": "a-first",
        "version": "1.2.0",
        "package": first.path.name,
        "package_sha256": first.sha256,
        "component_sha256": first.component_sha256,
        "files_sha256": hashlib.sha256(first.files_bytes).hexdigest(),
        "author_key_id": key_id(public_bytes(key)),
        "permissions": {
            "library_metadata": "tags",
            "network": [],
            "propose_covers": False,
            "propose_tags": ["title"],
            "read_audio": False,
            "write_reports": True,
        },
    }
    assert (preview["sequence"], preview["issued"], preview["revoked"]) == (3, "2026-11-27", 0)
    digest = hashlib.sha256(list_bytes(preview["document"])).hexdigest()
    assert preview["list_sha256"] == preview["confirmation_id"] == digest
    # The same packages give the same list, in any order.
    again = preview_list(
        [first.path, second.path], author_keys=keys, sequence=3, issued="2026-11-27"
    )
    assert again["confirmation_id"] == digest


def test_signing_needs_the_previews_digest_and_writes_a_list_the_app_trusts(
    keyring: FakeKeyring, tmp_path: Path, author: tuple[Ed25519PrivateKey, dict[str, bytes]]
) -> None:
    key, keys = author
    package = _package(tmp_path, key)
    signer = SigningKeys(keyring)
    reviewer = signer.create("reviewer")
    preview = preview_list([package.path], author_keys=keys, sequence=1, issued="2026-11-27")
    out = tmp_path / "list"
    digest = str(preview["confirmation_id"])
    # Another list's digest, and this one's with its last digit changed.
    for wrong in ("0" * 64, digest[:-1] + ("1" if digest[-1] == "0" else "0")):
        with pytest.raises(SigningError, match="Preview again"):
            signer.sign_list(
                [package.path],
                author_keys=keys,
                sequence=1,
                issued="2026-11-27",
                confirmation_id=wrong,
                output=out,
            )
    assert not out.exists()
    # Another sequence is another list.
    with pytest.raises(SigningError, match="Preview again"):
        signer.sign_list(
            [package.path],
            author_keys=keys,
            sequence=2,
            issued="2026-11-27",
            confirmation_id=preview["confirmation_id"],
            output=out,
        )
    signed = signer.sign_list(
        [package.path],
        author_keys=keys,
        sequence=1,
        issued="2026-11-27",
        confirmation_id=preview["confirmation_id"],
        output=out,
    )
    data = (out / "reviewed.json").read_bytes()
    signature = (out / "reviewed.json.sig").read_bytes()
    assert signed["list_sha256"] == hashlib.sha256(data).hexdigest() == preview["list_sha256"]
    assert signed["reviewer_key_id"] == reviewer.key_id
    assert sorted(path.name for path in out.iterdir()) == ["reviewed.json", "reviewed.json.sig"]
    parsed = parse_reviewed_list(data, signature, {reviewer.key_id: reviewer.public_key})
    assert parsed.sequence == 1
    authority = TrustAuthority(
        keys={reviewer.key_id: reviewer.public_key}, source=lambda: (data, signature)
    )
    read = read_package(package.path)
    assert read.signature is not None
    verdict = evaluate_package(
        plugin_id=read.manifest.id,
        version=read.manifest.version,
        package_sha256=read.sha256,
        component_sha256=read.component_sha256,
        files_bytes=read.files_bytes,
        signature=read.signature,
        requested=read.manifest.permissions,
        reviewed=authority.reviewed_list(),
    )
    assert verdict.entry.package_sha256 == package.sha256
    # A package changed after the preview is another list.
    build_package(tmp_path, key, files={"README.md": b"# Changed after the review\n"})
    with pytest.raises(SigningError, match="Preview again"):
        signer.sign_list(
            [package.path],
            author_keys=keys,
            sequence=1,
            issued="2026-11-27",
            confirmation_id=preview["confirmation_id"],
            output=tmp_path / "again",
        )
    with pytest.raises(SigningError, match="A reviewer key is already"):
        signer.create("reviewer")


def test_a_package_the_review_cannot_vouch_for_is_refused(
    tmp_path: Path, author: tuple[Ed25519PrivateKey, dict[str, bytes]]
) -> None:
    key, keys = author
    package = _package(tmp_path, key)
    dated = {"sequence": 1, "issued": "2026-11-27"}
    with pytest.raises(SigningError, match="author key you did not give"):
        preview_list([package.path], author_keys={}, **dated)
    # A signature under the author's key id that the author's key did not make.
    forged = json.loads(signature_document(Ed25519PrivateKey.generate(), package.files_bytes))
    forged["key_id"] = key_id(public_bytes(key))
    other = build_package(
        tmp_path,
        key,
        name="forged.mp3cplugin",
        tamper={"signature.json": json.dumps(forged).encode("utf-8")},
    )
    with pytest.raises(SigningError, match="does not match"):
        preview_list([other.path], author_keys=keys, **dated)
    copy = build_package(tmp_path, key, name="copy.mp3cplugin")
    with pytest.raises(SigningError, match="named twice"):
        preview_list([package.path, copy.path], author_keys=keys, **dated)
    with pytest.raises(SigningError, match="whole number"):
        preview_list([package.path], author_keys=keys, sequence=0, issued="2026-11-27")
    with pytest.raises(SigningError, match="whole number"):
        preview_list([package.path], author_keys=keys, sequence=True, issued="2026-11-27")
    with pytest.raises(SigningError, match="YYYY-MM-DD"):
        preview_list([package.path], author_keys=keys, sequence=1, issued="27-11-2026")
    with pytest.raises(SigningError, match="at least one"):
        preview_list([], author_keys=keys, **dated)
    with pytest.raises(SigningError, match="not-a-package"):
        (tmp_path / "not-a-package.mp3cplugin").write_bytes(b"not a zip")
        preview_list([tmp_path / "not-a-package.mp3cplugin"], author_keys=keys, **dated)


def _example(tmp_path: Path, name: str) -> Path:
    folder = tmp_path / name
    shutil.copytree(EXAMPLES / name, folder)
    (folder / "src" / "__pycache__").mkdir(exist_ok=True)
    (folder / "src" / "__pycache__" / "app.cpython-312.pyc").write_bytes(b"cache")
    return folder


def test_pack_builds_the_same_signed_package_from_the_same_files(
    keyring: FakeKeyring, tmp_path: Path
) -> None:
    folder = _example(tmp_path, "capital-letters-check")
    keys = SigningKeys(keyring)
    public = keys.create("author")
    files = template_files(folder)
    assert "plugin.toml" in files and "src/app.py" in files and "tests/" in "".join(files)
    assert not any("__pycache__" in name or name.endswith(".pyc") for name in files)
    one = pack(
        folder, COMPONENT, tmp_path / "one.mp3cplugin", lambda data: keys.signature("author", data)
    )
    two = pack(
        folder, COMPONENT, tmp_path / "two.mp3cplugin", lambda data: keys.signature("author", data)
    )
    assert (tmp_path / "one.mp3cplugin").read_bytes() == (tmp_path / "two.mp3cplugin").read_bytes()
    assert one["package_sha256"] == two["package_sha256"]
    assert one["component_sha256"] == hashlib.sha256(COMPONENT).hexdigest()
    package = read_package(tmp_path / "one.mp3cplugin")
    assert package.manifest.id == "capital-letters-check"
    assert package.signature is not None and package.signature.key_id == public.key_id
    assert verify_signature(public.public_key, package.signature.signature, package.files_bytes)
    assert hashlib.sha256(package.files_bytes).hexdigest() == one["files_sha256"]
    with pytest.raises(PluginCheckError, match=r"no plugin.toml"):
        template_files(tmp_path)


@pytest.mark.parametrize("name", NAMES)
def test_every_example_passes_the_plugin_check(name: str) -> None:
    report = check_folder(EXAMPLES / name)
    assert report.passed, report.problems
    assert report.manifest is not None and report.manifest.id == name
    assert any("No component was given" in line for line in report.warnings)


def test_the_check_names_what_a_folder_is_missing(tmp_path: Path) -> None:
    folder = _example(tmp_path, "library-catalogue-source")
    readme = (folder / "README.md").read_text(encoding="utf-8")
    (folder / "README.md").write_text(
        readme.replace("services.dnb.de", "the catalogue").replace("## Permissions", "## Rights"),
        encoding="utf-8",
    )
    (folder / "CHANGELOG.md").write_text("# Changelog\n\n## 0.9.0\n\n- Older.\n", encoding="utf-8")
    shutil.rmtree(folder / "tests")
    report = check_folder(folder)
    assert not report.passed
    problems = "\n".join(report.problems)
    assert "no tests in tests/" in problems
    assert "does not say what it sends to services.dnb.de" in problems
    assert "no section Permissions" in problems
    assert "no entry for version 1.0.0" in problems
    (folder / "plugin.toml").write_text("schema = 1\n", encoding="utf-8")
    assert any("manifest is refused" in line for line in check_folder(folder).problems)


def _memory_component(pages: int) -> bytes:
    """``big-memory.wasm`` (one memory of 160 pages) with its memory starting at ``pages``."""

    data = (COMPONENTS / "big-memory.wasm").read_bytes()
    original = bytes([5, 4, 1, 0, 0xA0, 0x01])
    assert data.count(original) == 1
    low, high = 0x80 | (pages & 0x7F), pages >> 7
    assert 0 < high < 0x80
    return data.replace(original, bytes([5, 4, 1, 0, low, high]))


def test_the_memory_a_component_needs_is_counted_and_a_shortfall_said_plainly() -> None:
    small = memory_needs((COMPONENTS / "big-memory.wasm").read_bytes(), 256)
    assert small == {
        "setting_mb": 256,
        "memories": 1,
        "start_mb": 10,
        "fits": True,
        "warning": None,
    }
    two = memory_needs((COMPONENTS / "two-memories.wasm").read_bytes(), 256)
    assert two["memories"] == 2 and two["fits"] is True
    large = memory_needs(_memory_component(5000), 256)  # 312.5 MiB to start
    assert (large["start_mb"], large["fits"]) == (313, False)
    assert large["warning"] == (
        "This plugin needs at least 313 MB of Memory per plugin to start (its memory needs "
        "313 MB), and Memory per plugin is 256 MB. Raise Memory per plugin in Settings > "
        "Plugins, or it will not start."
    )
    assert memory_needs(_memory_component(5000), 512)["warning"] is None
    unknown = memory_needs(COMPONENT, 512)
    assert unknown["fits"] is None and "cannot be counted" in unknown["warning"]


def test_the_check_of_a_package_warns_of_its_memory(keyring: FakeKeyring, tmp_path: Path) -> None:
    folder = _example(tmp_path, "capital-letters-check")
    keys = SigningKeys(keyring)
    keys.create("author")
    path = tmp_path / "big.mp3cplugin"
    pack(folder, _memory_component(5000), path, lambda data: keys.signature("author", data))
    report = check_package(path, memory_mb=256)
    assert report.component is not None
    assert report.component["memory"]["start_mb"] == 313
    assert any("needs at least 313 MB" in line for line in report.warnings)
    # A component that cannot start under the setting is not run.
    assert report.contract == []
    assert any("was not run" in line for line in report.warnings)
    assert report.manifest is not None and report.manifest.id == "capital-letters-check"


# -- the phase 4 review ----------------------------------------------------------------------

BACKEND_DETAIL = "backend-detail-0123: the vault at C:/secret said no"


class FailingKeyring(FakeKeyring):
    """A backend whose errors carry its own words (which must never reach the app's output)."""

    def __init__(self, *, read: bool = False, write: bool = True) -> None:
        super().__init__()
        self._read, self._write = read, write

    def get_password(self, service_name: str, username: str) -> str | None:
        if self._read:
            raise RuntimeError(BACKEND_DETAIL)
        return super().get_password(service_name, username)

    def set_password(self, service_name: str, username: str, password: str) -> None:
        if self._write:
            raise RuntimeError(BACKEND_DETAIL)
        super().set_password(service_name, username, password)


def test_the_keyring_s_own_words_never_reach_the_message(tmp_path: Path) -> None:
    with pytest.raises(SigningError) as unreadable:
        SigningKeys(FailingKeyring(read=True), lock_path=tmp_path / "lock").export("reviewer")
    assert str(unreadable.value) == plugin_signing.KEYRING_UNREADABLE
    with pytest.raises(SigningError) as refused:
        SigningKeys(FailingKeyring(write=True), lock_path=tmp_path / "lock").create("reviewer")
    assert str(refused.value) == plugin_signing.KEYRING_REFUSED
    for error in (unreadable.value, refused.value):
        assert BACKEND_DETAIL not in str(error)


class SlowKeyring(FakeKeyring):
    """Reads slowly, so two creations that were not serialized would both see an empty slot."""

    def get_password(self, service_name: str, username: str) -> str | None:
        time.sleep(0.05)
        return super().get_password(service_name, username)


def test_two_creations_at_once_keep_exactly_one_key(tmp_path: Path) -> None:
    backend = SlowKeyring()
    lock = tmp_path / "signing.lock"
    results: list[object] = []
    start = threading.Barrier(4)

    def create() -> None:
        start.wait()
        try:
            results.append(SigningKeys(backend, lock_path=lock).create("reviewer"))
        except SigningError as exc:
            results.append(exc)

    threads = [threading.Thread(target=create) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    made = [item for item in results if not isinstance(item, SigningError)]
    refused = [item for item in results if isinstance(item, SigningError)]
    assert len(made) == 1 and len(refused) == 3
    assert all("never replaced" in str(item) for item in refused)
    [stored] = backend.values.values()
    assert SigningKeys(backend, lock_path=lock).export("reviewer") == made[0]
    assert stored  # the one key kept is the one returned


def _signed_inputs(
    tmp_path: Path, keyring: FakeKeyring
) -> tuple[SigningKeys, Any, dict[str, bytes], str]:
    key = Ed25519PrivateKey.generate()
    keys = {key_id(public_bytes(key)): public_bytes(key)}
    package = _package(tmp_path, key)
    signer = SigningKeys(keyring, lock_path=tmp_path / "lock")
    signer.create("reviewer")
    preview = preview_list([package.path], author_keys=keys, sequence=1, issued="2026-11-27")
    return signer, package, keys, str(preview["confirmation_id"])


def test_a_signed_pair_is_published_only_whole_and_only_into_a_new_folder(
    keyring: FakeKeyring, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    signer, package, keys, confirmation = _signed_inputs(tmp_path, keyring)
    common = {
        "author_keys": keys,
        "sequence": 1,
        "issued": "2026-11-27",
        "confirmation_id": confirmation,
    }
    # A folder that already holds a list is never mixed into.
    old = tmp_path / "old"
    old.mkdir()
    (old / "reviewed.json").write_bytes(b"an earlier list")
    with pytest.raises(SigningError, match="already holds files"):
        signer.sign_list([package.path], output=old, **common)
    assert sorted(path.name for path in old.iterdir()) == ["reviewed.json"]
    # A failure while the pair is checked leaves no folder and no staging behind.
    real = plugin_signing.parse_reviewed_list
    calls = {"n": 0}

    def fail_second(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 2:
            raise PluginTrustError("interrupted")
        return real(*args, **kwargs)

    monkeypatch.setattr(plugin_signing, "parse_reviewed_list", fail_second)
    target = tmp_path / "out" / "list"
    with pytest.raises(PluginTrustError):
        signer.sign_list([package.path], output=target, **common)
    assert not target.exists()
    assert list((tmp_path / "out").iterdir()) == []
    monkeypatch.setattr(plugin_signing, "parse_reviewed_list", real)
    # An empty folder, or a new one, gets exactly the pair, which verifies.
    target.mkdir()
    signer.sign_list([package.path], output=target, **common)
    assert sorted(path.name for path in target.iterdir()) == ["reviewed.json", "reviewed.json.sig"]
    assert [path.name for path in (tmp_path / "out").iterdir()] == ["list"]
