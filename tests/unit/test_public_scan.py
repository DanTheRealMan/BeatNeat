"""Exercise release privacy checks on invented Git objects only."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "public_scan.py"
RESOURCE = "src/beatneat/assets/acoustid-application.txt"
EXPECTED = "packaged AcoustID application key: 1 (expected)"
SAMPLE = "Test012345"


def _git(root: Path, *args: str, data: bytes | None = None) -> bytes:
    return subprocess.check_output(["git", *args], cwd=root, input=data).strip()


def _scan(root: Path, *args: str, expected: int) -> str:
    result = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), *args], cwd=root, capture_output=True, text=True
    )
    assert result.returncode == expected
    if expected == 2:
        assert not result.stdout
        assert result.stderr.startswith("Scan incomplete")
        assert "Traceback" not in result.stderr
        return result.stderr
    assert not result.stderr
    return result.stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "test repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "example")
    return root


def test_scans_specified_tree_not_index_worktree_or_replacements(repo: Path) -> None:
    path = repo / "scratch.txt"
    path.write_bytes(b"safe\nreport@example.invalid\nanother@example.invalid\n")
    _git(repo, "add", "scratch.txt")
    _git(
        repo, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "a"
    )
    tree = _git(repo, "rev-parse", "HEAD^{tree}").decode()
    path.write_text("safe", encoding="utf-8")
    _git(repo, "add", "scratch.txt")
    clean = _git(repo, "write-tree").decode()
    _git(repo, "replace", tree, clean)
    nested = repo / "nested"
    nested.mkdir()
    (nested / "other").write_text("localhost", encoding="utf-8")
    out = _scan(nested, tree, expected=1)
    assert out == _scan(repo, expected=1)
    assert "email 2" in out and "network 0" in out
    assert "scratch.txt:2" in out and "scratch.txt:3" in out
    assert "example.invalid" not in out and "other" not in out
    path.write_text("localhost", encoding="utf-8")
    assert "email 0" in _scan(repo, clean, expected=0)


@pytest.mark.parametrize(
    ("rule", "value"),
    [
        ("email", "Write to <first.last+list@example.invalid>."),
        ("network", "http://localhost:8888"),
        ("network", "https://storage:8080/"),
        ("network", "https://media.home.arpa/"),
        ("network", "music.local"),
        ("network", "server.lan"),
        ("network", "10.4.5.6:80"),
        ("network", "172.31.9.1"),
        ("network", "192.168.255.254"),
        ("network", "127.0.0.2"),
        ("network", "169.254.8.42"),
        ("network", "https://[::1]:8443/path"),
        ("network", "fd72:1234::abcd"),
        ("network", "fe80::7%eth0"),
        ("network", "::ffff:192.168.99.1"),
        ("network", "Use the local address ::1."),
        ("network", "Use [::ffff:c0a8:1] locally."),
        ("windows-user", r"Q:\Users\Example\Documents"),
        ("windows-user", r"Q:\\USERS\\Example\\Desktop"),
        ("windows-user", "c:/users/Example"),
        ("unc", r"\\files\example\track.mp3"),
        ("unc", r"\\\\files\\example"),
        ("unc", "//files/example"),
        ("drive", "Q:/Project/notes"),
        ("drive", r"Q:\\Project\\notes"),
        ("drive", r"M:\Music\Private\test.mp3"),
        ("credential", "ghp_" + "x" * 36),
        ("credential", "github_pat_" + "x" * 82),
        ("credential", "sk-proj-" + "a" * 40),
        ("credential", "sk_live_" + "x" * 24),
        ("credential", "hf_" + "a" * 34),
        ("credential", "-----BEGIN OPENSSH PRIVATE KEY-----"),
        ("credential", "Authorization: Bearer " + "x" * 15),
        ("credential", '"apiKey": "' + "a" * 12 + '"'),
        ("credential", "EXAMPLE_ACCESS_TOKEN=" + "a" * 10),
        ("entropy", "A7hM4Cz2uT6sWq9pK8eGRa5mBj3XdL1N"),
        ("entropy", "A7HM4CZ2UT6SWQ9PK8EGRA5MBJ3XDL1N"),
    ],
)
def test_detects_each_kind_of_poison(rule: str, value: str) -> None:
    from scripts.public_scan import rules

    assert rule in rules(value, ())


def test_public_urls_digests_and_generic_examples_are_quiet() -> None:
    from scripts.public_scan import rules

    for text in (
        r"M:\Music\Albums\Artist\Album\01 Title.mp3",
        "M:/Music/Artist/Album/Track.mp3",
        "https://github.com/example/project",
        "https://8.8.8.8/example",
        "https://[2606:4700:4700::1111]/example",
        "0.8.69",
        "a_long_lower_case_identifier_in_a_document",
        "sha256:" + "0123456789abcdef" * 4,
    ):
        assert not rules(text, ()), text


def test_terms_are_literal_casefolded_and_never_disclosed(repo: Path) -> None:
    term = "Hidden+Label(42)"
    terms_file = repo.parent / "private list"
    terms_file.write_text("\n" + term + "\nStraße\n#literal\n", encoding="utf-8-sig")
    (repo / "clean.txt").write_text(
        "HiddenLabel42\nSTRASSE\n#literal\n" + term * 2, encoding="utf-16"
    )
    (repo / f"{term}.bin").write_bytes(b"\0\xff" + term.lower().encode() + b"\x00")
    _git(repo, "add", ".")
    tree = _git(repo, "write-tree").decode()
    out = _scan(repo, tree, "--terms-file", str(terms_file), expected=1)
    assert "private-term 5" in out  # three lines, one filename and one binary line
    assert "clean.txt:2" in out and "clean.txt:1" not in out
    assert "[entry 1]:path" in out and "[entry 1]:1" in out
    for secret in (term, terms_file.name, "Straße", "#literal"):
        assert secret.casefold() not in out.casefold()


def test_git_names_cannot_forge_output_or_leak_and_symlinks_are_not_followed(repo: Path) -> None:
    target = b"person@example.invalid"
    oid = _git(repo, "hash-object", "-w", "--stdin", data=target)
    listing = b"120000 blob " + oid + b"\t" + target + b"\n\tfake\x1b[31m\0"
    tree = _git(repo, "mktree", "-z", data=listing).decode()
    out = _scan(repo, tree, expected=1)
    assert "email 2" in out
    assert "[entry 1]:path" in out and "[entry 1]:1" in out
    assert "example" not in out and "fake" not in out and "\x1b" not in out


def test_private_terms_in_bomless_text_and_binary_data_are_still_found(repo: Path) -> None:
    term = "hidden-recording"
    terms = repo.parent / "needles"
    terms.write_text(term, encoding="utf-8")
    for encoding in ("utf-16-le", "utf-16-be"):
        (repo / encoding).write_bytes(("first\n" + term).encode(encoding))
    (repo / "mixed.bin").write_bytes(b"\xff\xfe\x00" + term.encode())
    _git(repo, "add", ".")
    tree = _git(repo, "write-tree").decode()
    out = _scan(repo, tree, "--terms-file", str(terms), expected=1)
    assert "private-term 3" in out and term not in out
    assert "utf-16-le:2" in out and "utf-16-be:2" in out and "mixed.bin:1" in out


def test_unreadable_git_objects_bad_arguments_and_term_errors_are_not_clean(repo: Path) -> None:
    secret = "SyntheticPrivateName"
    empty = _git(repo, "mktree", data=b"").decode()
    terms = repo.parent / secret
    for args in ((secret,), ("--" + secret,), (empty, "--terms-file", str(terms))):
        assert secret not in _scan(repo, *args, expected=2)
    for payload in (b"\xff", b"  \n"):
        terms.write_bytes(payload)
        assert secret not in _scan(repo, empty, "--terms-file", str(terms), expected=2)
    for mode in (b"100644 blob", b"160000 commit"):
        record = mode + b" " + b"1" * len(empty) + b"\t" + secret.encode() + b"\0"
        tree = _git(repo, "mktree", "--missing", "-z", data=record).decode()
        assert secret not in _scan(repo, tree, expected=2)


def _resource_tree(repo: Path, data: bytes, *, mode: str = "100644") -> str:
    oid = _git(repo, "hash-object", "-w", "--stdin", data=data).decode()
    _git(repo, "update-index", "--add", "--cacheinfo", mode, oid, RESOURCE)
    return _git(repo, "write-tree").decode()


@pytest.mark.parametrize("ending", [b"", b"\n", b"\r\n"])
def test_one_packaged_identifier_in_git_is_expected_and_redacted(repo: Path, ending: bytes) -> None:
    tree = _resource_tree(repo, SAMPLE.encode() + ending)
    _resource_tree(repo, b"")
    out = _scan(repo, tree, expected=0)
    assert EXPECTED in out and RESOURCE in out
    assert SAMPLE not in out and "credential 0" in out


def test_empty_resource_needs_no_exception(repo: Path) -> None:
    out = _scan(repo, _resource_tree(repo, b""), expected=0)
    assert "packaged AcoustID application key: 0" in out


def test_packaged_identifier_detected_in_any_other_path_or_blob_in_tree_order(repo: Path) -> None:
    (repo / f"first-{SAMPLE}.md").write_bytes(b"ordinary text")
    (repo / "before.txt").write_bytes(b"note\nprefix" + SAMPLE.encode() + b"suffix")
    (repo / "binary").write_bytes(b"\xff\0" + SAMPLE.encode() + b"\0")
    (repo / "second.txt").write_text(SAMPLE, encoding="utf-16")
    (repo / "z-last.txt").write_bytes(SAMPLE.encode())
    (repo / "unrelated.txt").write_text("ghp_" + "x" * 36, encoding="utf-8")
    _git(repo, "add", ".")
    out = _scan(repo, _resource_tree(repo, SAMPLE.encode()), expected=1)
    assert EXPECTED in out and SAMPLE not in out
    assert "credential 6" in out
    for location in (
        "before.txt:2",
        "binary:1",
        "[entry 3]:path",
        "second.txt:1",
        "unrelated.txt:1",
        "z-last.txt:1",
    ):
        assert location in out


@pytest.mark.parametrize(
    ("data", "mode"),
    [
        (b"bad", "100644"),
        (b"abc-012345", "100644"),
        (SAMPLE.encode() + b"\n\n", "100644"),
        (SAMPLE.encode() + b"\napi_key=" + b"x" * 20, "100644"),
        (SAMPLE.encode(), "120000"),
    ],
)
def test_malformed_resource_and_symlink_are_never_exempt(
    repo: Path, data: bytes, mode: str
) -> None:
    out = _scan(repo, _resource_tree(repo, data, mode=mode), expected=1)
    assert EXPECTED not in out and SAMPLE not in out and "x" * 20 not in out
    assert f"{RESOURCE}:1" in out
    if b"api_key=" in data:
        assert f"{RESOURCE}:2" in out
