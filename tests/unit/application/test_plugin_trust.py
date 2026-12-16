"""Plugins that propose: signatures and the reviewed list (phase 1, the guards).

Keys are generated at test time; nothing here is a real signing key.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from tests.plugin_fixtures import (
    Reviewer,
    build_package,
    manifest_text,
    public_bytes,
    reviewed_entry,
    signature_document,
)

from beatneat.application.plugin_packages import read_package
from beatneat.application.plugin_trust import (
    REVIEWER_KEYS,
    TRUST_LEVELS,
    PluginTrustError,
    TrustAuthority,
    evaluate_package,
    key_id,
    parse_reviewed_list,
    verify_signature,
)
from beatneat.domain.plugin_package import PluginPackageError


def _evaluate(path: Path, reviewer: Reviewer) -> object:
    package = read_package(path)
    assert package.signature is not None
    return evaluate_package(
        plugin_id=package.manifest.id,
        version=package.manifest.version,
        package_sha256=package.sha256,
        component_sha256=package.component_sha256,
        files_bytes=package.files_bytes,
        signature=package.signature,
        requested=package.manifest.permissions,
        reviewed=reviewer.authority().reviewed_list(),
    )


def test_version_one_trusts_the_reviewed_list_alone_and_ships_no_key_yet() -> None:
    assert TRUST_LEVELS == ("reviewed_list",)
    assert REVIEWER_KEYS == {}
    with pytest.raises(PluginTrustError, match="no reviewed list yet"):
        TrustAuthority().reviewed_list()


def test_a_reviewed_signed_package_is_trusted(tmp_path: Path) -> None:
    author = Ed25519PrivateKey.generate()
    package = build_package(tmp_path, author)
    reviewer = Reviewer(entries=[reviewed_entry(package)])
    verdict = _evaluate(package.path, reviewer)
    assert verdict.entry.package_sha256 == package.sha256  # type: ignore[attr-defined]


def test_ed25519_rejects_a_changed_message_or_key() -> None:
    key = Ed25519PrivateKey.generate()
    signature = key.sign(b"FILES")
    assert verify_signature(public_bytes(key), signature, b"FILES")
    assert not verify_signature(public_bytes(key), signature, b"FILES2")
    assert not verify_signature(public_bytes(Ed25519PrivateKey.generate()), signature, b"FILES")
    assert not verify_signature(public_bytes(key)[:31], signature, b"FILES")


@pytest.mark.parametrize(
    "case", ["not_listed", "sha", "author", "revoked", "key_revoked", "permissions"]
)
def test_the_reviewed_list_refuses_what_it_did_not_review(tmp_path: Path, case: str) -> None:
    author = Ed25519PrivateKey.generate()
    package = build_package(tmp_path, author)
    entry = reviewed_entry(package)
    reviewer = Reviewer(entries=[entry])
    message = {
        "not_listed": "not on the reviewed list",
        "sha": "not the reviewed package",
        "author": "not signed by the author key",
        "revoked": "revoked this plugin: Sends titles to an undeclared host.",
        "key_revoked": "revoked this plugin: The author's key was stolen.",
        "permissions": "permissions the review did not cover",
    }[case]
    if case == "not_listed":
        entry["version"] = "1.1.0"
    elif case == "sha":
        entry["package_sha256"] = "0" * 64
    elif case == "author":
        other = Ed25519PrivateKey.generate()
        entry["author_public_key"] = reviewed_entry(
            build_package(tmp_path, other, name="x.mp3cplugin")
        )["author_public_key"]
        entry["author_key_id"] = key_id(public_bytes(other))
    elif case == "revoked":
        reviewer.revoked.append(
            {
                "id": "example-tag-tidy",
                "version": "1.2.0",
                "reason": "Sends titles to an undeclared host.",
            }
        )
    elif case == "key_revoked":
        reviewer.revoked.append(
            {"author_key_id": entry["author_key_id"], "reason": "The author's key was stolen."}
        )
    else:
        entry["permissions"] = {"library_metadata": "tags", "propose_tags": []}
    with pytest.raises(PluginTrustError, match=message):
        _evaluate(package.path, reviewer)


def test_a_tampered_or_resigned_package_is_refused(tmp_path: Path) -> None:
    author = Ed25519PrivateKey.generate()
    tampered = build_package(
        # The same size as the signed file, other bytes.
        tmp_path,
        author,
        tamper={"src/example_tag_tidy/__init__.py": b"import os  # evil!\n"},
    )
    with pytest.raises(PluginPackageError, match="does not match the SHA-256"):
        read_package(tampered.path)
    resized = build_package(
        tmp_path,
        author,
        name="resized.mp3cplugin",
        tamper={"src/example_tag_tidy/__init__.py": b"import os\n"},
    )
    with pytest.raises(PluginPackageError, match="size"):
        read_package(resized.path)
    # A file FILES does not list.
    extra = build_package(
        tmp_path, author, name="extra.mp3cplugin", extra_entries={"src/extra.py": b"x = 1\n"}
    )
    with pytest.raises(PluginPackageError, match="exactly the files"):
        read_package(extra.path)
    # A signature by another key over the same FILES.
    honest = build_package(tmp_path, author, name="honest.mp3cplugin")
    forged = build_package(
        tmp_path,
        author,
        name="forged.mp3cplugin",
        tamper={
            "signature.json": signature_document(Ed25519PrivateKey.generate(), honest.files_bytes)
        },
    )
    reviewer = Reviewer(entries=[{**reviewed_entry(honest), "package_sha256": forged.sha256}])
    with pytest.raises(PluginTrustError, match="not signed by the author key"):
        _evaluate(forged.path, reviewer)


def test_the_list_must_carry_a_pinned_reviewers_signature(tmp_path: Path) -> None:
    reviewer = Reviewer()
    data, signature = reviewer.document()
    pinned = {key_id(public_bytes(reviewer.key)): public_bytes(reviewer.key)}
    assert parse_reviewed_list(data, signature, pinned).sequence == 1
    with pytest.raises(PluginTrustError, match="pinned reviewer key"):
        parse_reviewed_list(data, signature, {})
    changed = data.replace(b'"sequence": 1', b'"sequence": 2')
    with pytest.raises(PluginTrustError, match="does not match"):
        parse_reviewed_list(changed, signature, pinned)
    unknown = json.loads(data)
    unknown["extra"] = True
    body = json.dumps(unknown).encode()
    with pytest.raises(PluginTrustError, match="not one this version reads"):
        parse_reviewed_list(body, signature_document(reviewer.key, body), pinned)


def test_a_manifest_the_package_reader_refuses_never_reaches_trust(tmp_path: Path) -> None:
    author = Ed25519PrivateKey.generate()
    package = build_package(
        tmp_path,
        author,
        manifest=manifest_text().replace('runtime = "wasm-component"', 'runtime = "python"'),
    )
    with pytest.raises(PluginPackageError, match="WebAssembly components only"):
        read_package(package.path)
