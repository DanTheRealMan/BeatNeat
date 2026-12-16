"""Find possible disclosures in one Git tree without printing the matching text."""

from __future__ import annotations

import argparse
import io
import math
import os
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Iterator, Sequence
from ipaddress import ip_address
from pathlib import Path
from typing import NoReturn

RULES = (
    "email",
    "network",
    "windows-user",
    "unc",
    "drive",
    "credential",
    "entropy",
    "private-term",
)
_EMAIL = re.compile(r"[\w.+%-]@[\w-]+(?:\.[\w-]+)+")
_HOST = re.compile(
    r"\blocalhost\b|\b[\w-]{1,63}\.(?:local|lan|home(?:\.arpa)?|internal|localdomain|corp|intranet)\b"
    r"|\b(?:https?|smb|ftp|ssh|wss?)://(?:[^/\s@]+@)?[\w-]+(?=[:/?#\s'\"<>)]|$)",
    re.I,
)
_IP = re.compile(
    r"(?<![\w.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?!\w)"
    r"|(?<![\w:])(?:[\da-fA-F]{0,4}:){2,8}[\da-fA-F]{0,4}(?![\w:]|\.\d)"
)
_USER = re.compile(r"[\\/](?:users|documents and settings)[\\/]", re.I)
_UNC = re.compile(r"(?<![\w:\\/])(?:\\{2,}|//)[^\\/\s'\"<>]+[\\/]")
_DRIVE = re.compile(r"(?<![a-z0-9])[a-z]:[\\/]+", re.I)
# Permit complete sample paths only. A personal subfolder under the example root still counts.
_EXAMPLE = re.compile(
    r"M:[\\/]+Music[\\/]+(?:Albums[\\/]+)?Artist[\\/]+Album[\\/]+(?:01 Title|Track)\.mp3"
    r"(?=[\s'\"<>)\x60,]|$)",
    re.I,
)
_CREDENTIAL = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"
    r"|\b(?:gh[pousr]_|github_pat_|sk-|xai-|glpat-|hf_|sk_live_|xox[baprs]-|AIza|AKIA|ASIA)"
    r"[\w-]{12,}"
    r"|\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}"
    r"|\b(?:bearer|basic)\s+[a-z0-9_+/=.-]{10,}"
    r"|(?:api[ _-]?key|token|secret|password|passwd)\b['\"]?\s*[:=]\s*['\"]?[a-z0-9_+/=.-]{8,}",
    re.I,
)
_TOKEN = re.compile(r"[a-zA-Z0-9+/_-]{28,}")
_HEX = re.compile("[a-fA-F0-9]+")
_APPLICATION_PATH = "src/beatneat/assets/acoustid-application.txt"
# Match providers.acoustid_keys._packaged_application_key without importing the installed app.
_APPLICATION_ID = re.compile(rb"[A-Za-z0-9]{10}(?:\r?\n)?")


def _local_address(text: str) -> bool:
    if _HOST.search(text):
        return True
    for match in _IP.finditer(text):
        try:
            address = ip_address(match[0])
        except ValueError:
            continue
        if not address.is_global or address.is_multicast:
            return True
    return False


def _high_entropy(text: str) -> bool:
    """Flag dense strings while avoiding ordinary identifiers and labelled digests."""
    for match in _TOKEN.finditer(text):
        token = match[0]
        if _HEX.fullmatch(token):
            prefix = text[max(0, match.start() - 7) : match.start()]
            if re.search(r"sha(?:1|256|384|512):$", prefix, re.I):
                continue
            threshold = 3.5
        elif token.islower() or token.isupper():
            threshold = 4.6
        else:
            threshold = 4.3
        counts = Counter(token)
        size = len(token)
        entropy = math.log2(size) - sum(n * math.log2(n) for n in counts.values()) / size
        if entropy >= threshold:
            return True
    return False


def rules(text: str, terms: tuple[str, ...], packaged: str | None = None) -> set[str]:
    """Count each distinct rule once per path or line, regardless of repetitions."""
    found = set()
    if "@" in text and _EMAIL.search(text):
        found.add("email")
    if ("." in text or ":" in text or "localhost" in text.lower()) and _local_address(text):
        found.add("network")
    if "/" in text or "\\" in text:
        if _USER.search(text):
            found.add("windows-user")
        if _UNC.search(text):
            found.add("unc")
        if any(not _EXAMPLE.match(text, m.start()) for m in _DRIVE.finditer(text)):
            found.add("drive")
    if (packaged and packaged in text) or _CREDENTIAL.search(text):
        found.add("credential")
    if len(text) >= 28 and _high_entropy(text):
        found.add("entropy")
    if terms:
        folded = text.casefold()
        if any(term in folded for term in terms):
            found.add("private-term")
    return found


def _terms(path: Path | None) -> tuple[str, ...]:
    if path is None:
        return ()
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    terms = tuple(line.strip().casefold() for line in lines if line.strip())
    if not terms:
        raise ValueError
    return terms


def _blobs(revision: str) -> Iterator[tuple[int, str, bool, bytes]]:
    # Resolve once. Ref updates and local replacement objects must not change the snapshot.
    env = dict(os.environ, GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="")

    def git(*args: str) -> bytes:
        return subprocess.check_output(
            ["git", *args], env=env, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )

    tree = git("rev-parse", "--verify", "--end-of-options", revision + "^{tree}").strip()
    if not re.fullmatch(rb"[a-f0-9]{40}|[a-f0-9]{64}", tree):
        raise ValueError
    listing = git("ls-tree", "-r", "-z", "--full-tree", tree.decode("ascii"))
    # Learn the packaged identifier before checking any other name or blob. Keep the original
    # one-based position so a masked path can still be found in the private Git listing.
    records = list(enumerate(listing.split(b"\0"), 1))
    records.sort(key=lambda item: item[1].partition(b"\t")[2] != _APPLICATION_PATH.encode())
    # NUL separates entries. Only object IDs enter the batch protocol, never untrusted paths.
    with subprocess.Popen(
        ["git", "cat-file", "--batch"],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as proc:
        assert proc.stdin and proc.stdout
        for index, record in records:
            if not record:
                continue
            header, name = record.split(b"\t", 1)
            mode, kind, oid = header.split()
            if kind != b"blob" or len(oid) != len(tree) or not re.fullmatch(b"[a-f0-9]+", oid):
                raise ValueError
            proc.stdin.write(oid + b"\n")
            proc.stdin.flush()
            actual, kind, size = proc.stdout.readline().split()
            if actual != oid or kind != b"blob" or not size.isdigit() or int(size) > 64 * 1024**2:
                raise ValueError
            data = proc.stdout.read(int(size))
            if len(data) != int(size) or proc.stdout.read(1) != b"\n":
                raise ValueError
            yield index, name.decode("utf-8", "replace"), mode in (b"100644", b"100755"), data
    if proc.returncode:
        raise ValueError


def _encodings(data: bytes) -> Iterator[str]:
    # Keep plain text searchable even inside binary files with a misleading prefix.
    yield "utf-8-sig"
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        yield "utf-16"
    elif b"\0" in (sample := data[:4096]):
        even, odd = sample[::2].count(0), sample[1::2].count(0)
        if max(even, odd) > len(sample) // 8:
            yield "utf-16-le" if odd > even else "utf-16-be"


def scan(revision: str, terms: tuple[str, ...]) -> tuple[dict[str, list[str]], str | None]:
    places: dict[str, list[str]] = {name: [] for name in RULES}
    expected_path = None
    packaged = None
    for index, path, regular, data in _blobs(revision):
        hits = rules(path, terms, packaged)
        # Hide the entire path on any match. Also prevent terminal controls and forged lines.
        label = (
            path if not hits and re.fullmatch(r"[a-zA-Z0-9_./ -]+", path) else f"[entry {index}]"
        )
        for rule in hits:
            places[rule].append(f"{label}:path")
        found: set[tuple[int, str]] = set()
        if path == _APPLICATION_PATH:
            if regular and _APPLICATION_ID.fullmatch(data):
                packaged = data[:10].decode("ascii")
                expected_path = label
                continue
            if data or not regular:
                found.add((1, "credential"))
        for encoding in _encodings(data):
            with io.TextIOWrapper(io.BytesIO(data), encoding=encoding, errors="replace") as stream:
                for number, line in enumerate(stream, 1):
                    for rule in rules(line, terms, packaged):
                        found.add((number, rule))
        for number, rule in sorted(found):
            places[rule].append(f"{label}:{number}")
    return places, expected_path


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # argparse's default error echoes the arguments, which can include private filenames.
        self.exit(2, "Scan incomplete. Check the arguments with --help.\n")


def main(argv: Sequence[str] | None = None) -> int:
    parser = _Parser(prog="public_scan.py", description=__doc__, allow_abbrev=False)
    parser.add_argument("tree", nargs="?", default="HEAD", help="commit or tree (default HEAD)")
    parser.add_argument(
        "--terms-file", type=Path, help="one case-insensitive literal per UTF-8 line"
    )
    args = parser.parse_args(argv)
    try:
        places, expected_path = scan(args.tree, _terms(args.terms_file))
    except (ValueError, OSError, subprocess.SubprocessError):
        print("Scan incomplete. Check the terms file and local Git objects.", file=sys.stderr)
        return 2
    if expected_path:
        print("packaged AcoustID application key: 1 (expected)")
        print(" ", expected_path)
    else:
        print("packaged AcoustID application key: 0")
    for name, hits in places.items():
        print(name, len(hits))
        for place in hits:
            print(" ", place)
    return int(any(places.values()))


if __name__ == "__main__":
    sys.exit(main())
