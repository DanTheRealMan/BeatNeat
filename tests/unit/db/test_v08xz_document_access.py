"""Every SQL text that reads a compressed column reads its text (0.8.x, unreleased; part Z).

The large stored documents may be stored compressed (``db/compressed_text``): SQL that parses or
compares their content must read them through ``mp3_cleaner_document(...)`` (journals:
``COALESCE(payload_document, mp3_cleaner_document(payload_compressed))``; a file's fingerprint:
``inventory_fingerprint_sql``). This test reads every string constant of ``src/`` that looks like
SQL and names a compressed column; each must use the function (or a helper that renders it), or
be listed below with the reason it is right as it is. A new SQL text that reads a compressed
column raw fails here, with its file and line.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parents[3] / "src" / "beatneat"
_SQL = re.compile(r"\b(SELECT|WHERE|UPDATE|INSERT INTO|JOIN|json_extract|json_each|json_type)\b")
_DECODED = ("mp3_cleaner_document", "COALESCE(payload_document", "{_DOCUMENT}", "{_PAYLOAD}")
# (pattern, compressed column it names)
_COLUMNS = (
    (re.compile(r"(?<![\w$.:])payload(?![\w])|\b\w+\.payload\b"), "provider payload"),
    (re.compile(r"\bfingerprint_payload\b"), "fingerprints.fingerprint_payload"),
    (re.compile(r"(?<![\w$.])(?:\w+\.)?fingerprint(?![\w])"), "inventory_records.fingerprint"),
    (re.compile(r"(?<![$.])\b(?:\w+\.)?snapshot_document\b"), "snapshot_document"),
    (re.compile(r"(?<![$.\w])(?:\w+\.)?manifest_document\b"), "manifest_document"),
)
_JOURNALS = re.compile(r"\b(file_transaction_events|artwork_transaction_events)\b")
_JOURNAL_PAYLOAD = re.compile(r"(?<![\w$.])(?:\w+\.)?payload_document\b")

# (file relative to src/beatneat, a substring of the SQL) -> why it reads the stored value.
ALLOWED: dict[tuple[str, str], str] = {
    (
        "db/trigger_health.py",
        "AFTER UPDATE OF id, payload, identification_run_id, provider, result_kind, external_id",
    ): "the restored trigger names the watched columns without reading the stored payload",
    ("application/release_identity.py", "SELECT source.payload FROM provider_results AS source"): (
        "read only for a missing projection: recording_projection decodes it, and the digest is "
        "of the stored form"
    ),
    (
        "application/release_identity.py",
        "mp3_cleaner_review_payload_digest(p.payload) = :digest",
    ): "bind the refresh to the exact stored representation, without comparing decoded text",
    (
        "db/review_release_projection.py",
        "mp3_cleaner_review_release_projection(p.payload, active.release_id)",
    ): "decode the stored payload in the projection function and hash its stored bytes",
    (
        "application/release_identity.py",
        "SELECT json_extract(wanted.value,'$[0]'),",
    ): "both payloads come back through the column's type, which decodes them",
    ("application/database_retention.py", "octet_length(payload)"): (
        "the prune measures the bytes a row takes, which for a compressed row is its BLOB"
    ),
    ("application/database_retention.py", "octet_length(provider)"): (
        "the expired cache's stored bytes, as above"
    ),
    ("application/database_compression.py", ""): (
        "the conversion reads and writes the stored forms, and verifies every value it writes"
    ),
    (
        "application/release_folder_evidence.py",
        "provider_release_id, p.payload",
    ): "_recorded decodes each exact recording separately so a damaged BLOB costs only its song",
    ("application/cover_facts.py", "f.fingerprint"): "cover_facts.fingerprint, not compressed",
    ("application/audio_trim_copies.py", "SELECT cache_key, payload FROM provider_cache_entries"): (
        "_stored_text decodes it, so that a damaged answer costs its own song only"
    ),
    ("db/cover_facts_repository.py", "fingerprint"): "cover_facts.fingerprint, not compressed",
    ("db/compressed_text.py", ""): "the read helpers themselves",
    ("db/moved_folder_rows.py", "SET fingerprint=NULL,"): "clears the value, reads nothing",
    ("db/moved_folder_rows.py", "error_message=?,fingerprint=NULL,"): "clears it, as above",
    ("db/models.py", "length("): "a CHECK on the stored length (a BLOB's bytes)",
    ("db/plex_playlist_repeats.py", "'$.details.fingerprint')"): (
        "0.8.60: the Plex repeat journal's own verification fingerprint (a bind parameter), not "
        "inventory_records.fingerprint"
    ),
}


def _docstrings(tree: ast.AST) -> set[int]:
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                found.add(id(body[0].value))
    return found


def _strings(tree: ast.AST) -> Iterator[tuple[int, str]]:
    docstrings = _docstrings(tree)
    for node in ast.walk(tree):
        if id(node) in docstrings:
            continue
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.lineno, node.value
        elif isinstance(node, ast.JoinedStr):
            parts = []
            for value in node.values:
                if isinstance(value, ast.Constant):
                    parts.append(str(value.value))
                elif isinstance(value, ast.FormattedValue):
                    parts.append("{" + ast.unparse(value.value) + "}")
            yield node.lineno, "".join(parts)


def _allowed(relative: str, text: str) -> bool:
    return any(relative == file and snippet in text for (file, snippet) in ALLOWED)


def _violations() -> list[str]:
    found: list[str] = []
    for path in sorted(SOURCE.rglob("*.py")):
        relative = path.relative_to(SOURCE).as_posix()
        if relative.startswith("db/migrations/"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for line, text in _strings(tree):
            if not _SQL.search(text) or len(text) > 20_000:
                continue
            if any(marker in text for marker in _DECODED) or "inventory_fingerprint_sql" in text:
                continue
            if "journal_document_sql" in text or "sql_text(" in text:
                continue
            names = [name for pattern, name in _COLUMNS if pattern.search(text)]
            if _JOURNALS.search(text) and _JOURNAL_PAYLOAD.search(text):
                names.append("journal payload_document")
            if not names or _allowed(relative, text):
                continue
            # A docstring or message that only mentions a column is not SQL.
            if not re.search(r"\b(SELECT|UPDATE|INSERT INTO|DELETE FROM)\b", text) and not (
                "json_" in text and "(" in text
            ):
                continue
            found.append(f"{relative}:{line}: {', '.join(names)}: {' '.join(text.split())[:160]}")
    return found


# GitHub's hosted runner (2 physical cores, branch coverage) took 153 s, near the 180 s limit.
@pytest.mark.timeout(600)
def test_every_sql_text_reads_a_compressed_column_through_the_decode_function() -> None:
    violations = _violations()
    assert not violations, "SQL reads a compressed column raw:\n" + "\n".join(violations)


@pytest.mark.parametrize("key", sorted(ALLOWED))
def test_every_allowed_raw_read_still_exists(key: tuple[str, str]) -> None:
    relative, snippet = key
    text = (SOURCE / relative).read_text(encoding="utf-8")
    assert snippet in text, f"{relative} no longer holds {snippet!r}: drop it from ALLOWED"


def test_release_evidence_decodes_one_recording_at_a_time() -> None:
    import json

    from beatneat.application.release_folder_evidence import _recorded
    from beatneat.db.compressed_text import MARKER, THRESHOLD_BYTES, encode

    recording = "12345678-1234-4234-9234-1234567890ab"
    release = "12345678-1234-4234-9234-1234567890bc"
    document = json.dumps(
        {
            "recording_id": recording,
            "releases": [{"release_id": release, "disambiguation": "Deluxe"}],
            "padding": "a" * THRESHOLD_BYTES,
        }
    )
    stored = encode(document, enabled=True)
    assert isinstance(stored, bytes)
    assert _recorded(recording, release, MARKER + b"bad stream") is None
    assert _recorded(recording, release, b"unmarked") is None
    assert _recorded(recording, release, None) is None
    assert _recorded(release, recording, stored) is None
    labels = _recorded(recording, release, stored)
    assert labels and labels.edition == "Deluxe"
    assert labels == _recorded(recording, release, document)
