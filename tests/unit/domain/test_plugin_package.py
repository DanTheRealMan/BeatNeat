"""Plugins that propose: the package rules, one test per kind of zip attack (phase 1)."""

from __future__ import annotations

import hashlib

import pytest

from beatneat.domain.plugin_package import (
    FileRecord,
    PackageEntry,
    PluginPackageError,
    check_entries,
    check_listing,
    check_name,
    parse_files,
    render_files,
)

_BASE = (
    PackageEntry("plugin.toml", 400, 300),
    PackageEntry("plugin.wasm", 1000, 900),
    PackageEntry("FILES", 200, 150),
    PackageEntry("signature.json", 150, 140),
    PackageEntry("src/", 0, 0, is_directory=True),
    PackageEntry("src/tidy/__init__.py", 50, 40),
)


def test_a_well_formed_package_passes_and_lists_its_files() -> None:
    files = check_entries(_BASE)
    assert {entry.name for entry in files} == {
        "plugin.toml",
        "plugin.wasm",
        "FILES",
        "signature.json",
        "src/tidy/__init__.py",
    }


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        (PackageEntry("../evil.py", 1, 1), "leaves its folder"),
        (PackageEntry("src/../../evil.py", 1, 1), "leaves its folder"),
        (PackageEntry("/etc/evil.py", 1, 1), "absolute"),
        (PackageEntry("C:/evil.py", 1, 1), "drive"),
        (PackageEntry("src\\evil.py", 1, 1), "backslashes"),
        (PackageEntry("src/notes.txt:hidden", 1, 1), "data stream"),
        (PackageEntry("src/CON.py", 1, 1), "reserved by Windows"),
        (PackageEntry("src/aux", 1, 1), "reserved by Windows"),
        (PackageEntry("src/name. ", 1, 1), "dot or a space"),
        (PackageEntry("src/e\u0301.py", 1, 1), "normal form C"),
        (PackageEntry("src/evil\x07.py", 1, 1), "control characters"),
        (PackageEntry("src/link.py", 1, 1, is_link=True), "link"),
        (PackageEntry("src/secret.py", 1, 1, encrypted=True), "encrypted"),
        (PackageEntry("src/native.dll", 1, 1), "kind of file"),
        (PackageEntry("src/run.exe", 1, 1), "kind of file"),
        (PackageEntry("src/second.wasm", 10, 10), "plugin.wasm"),
        (PackageEntry("src/bomb.py", 10_000_000, 1_000), "compressed suspiciously"),
        (PackageEntry("src/big.py", 41 * 1024 * 1024, 41 * 1024 * 1024), "40 MB"),
        (PackageEntry("src/a.py", 1, 1, method=12), "compression"),
        (PackageEntry("PLUGIN.TOML", 1, 1), "only in case"),
        (PackageEntry("icon.png", 70_000, 70_000), "icon"),
    ],
)
def test_each_zip_attack_is_refused(entry: PackageEntry, message: str) -> None:
    with pytest.raises(PluginPackageError, match=message):
        check_entries((*_BASE, entry))


def test_too_many_files_and_missing_parts_are_refused() -> None:
    many = tuple(PackageEntry(f"src/f{index}.py", 1, 1) for index in range(2001))
    with pytest.raises(PluginPackageError, match="2,000"):
        check_entries((*_BASE, *many))
    with pytest.raises(PluginPackageError, match=r"lacks signature\.json"):
        check_entries(tuple(entry for entry in _BASE if entry.name != "signature.json"))
    with pytest.raises(PluginPackageError, match="exactly one component"):
        check_entries(tuple(entry for entry in _BASE if entry.name != "plugin.wasm"))


def test_files_is_sorted_unique_and_matches_the_package() -> None:
    body = b"print('hello')\n"
    records = [
        FileRecord("src/b.py", len(body), hashlib.sha256(body).hexdigest()),
        FileRecord("plugin.toml", 3, "0" * 64),
    ]
    text = render_files(records)
    assert text.splitlines()[0].endswith(" plugin.toml")
    parsed = parse_files(text)
    assert [record.path for record in parsed] == ["plugin.toml", "src/b.py"]
    with pytest.raises(PluginPackageError, match="sorted"):
        parse_files(text.splitlines()[1] + "\n" + text.splitlines()[0] + "\n")
    with pytest.raises(PluginPackageError, match="line feed"):
        parse_files(text.replace("\n", "\r\n"))
    with pytest.raises(PluginPackageError, match="exactly the files"):
        check_listing(parsed, (PackageEntry("plugin.toml", 3, 3),))
    with pytest.raises(PluginPackageError, match="size"):
        check_listing(
            parsed,
            (PackageEntry("plugin.toml", 4, 4), PackageEntry("src/b.py", len(body), len(body))),
        )


def test_safe_names_pass() -> None:
    assert check_name("src/example_tag_tidy/checks.py") == "src/example_tag_tidy/checks.py"
    assert check_name("README.md") == "README.md"
