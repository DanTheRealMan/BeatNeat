"""SQL portability to the oldest supported SQLite (0.7.94 part A).

Every CI run failed since 0.7.78: the Linux runners' Python links Ubuntu 22.04's SQLite 3.37.2,
and migration 0067's trigger used an expression as RAISE's message (SQLite 3.47+), so every
database set-up failed with ``near "||": syntax error`` while Windows' bundled SQLite accepted it.

These checks keep the schema and the application's SQL within
``db/engine.MINIMUM_SQLITE_VERSION`` without needing that library: a static scan of every SQL
text in the sources, tests and scripts (RAISE messages are literals; no syntax or built-in
function newer than the minimum unless ``SQLITE_FUNCTION_FALLBACKS`` provides it), the triggers of
a fully migrated database, the fallbacks themselves, and the CI job definitions against the
local matrix lanes.
"""

from __future__ import annotations

import ast
import functools
import re
import sqlite3
import warnings
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]

from beatneat.db import engine as engine_module
from beatneat.db import sqlite_library
from beatneat.db.engine import (
    MINIMUM_SQLITE_VERSION,
    SQLITE_FUNCTION_FALLBACKS,
    create_database,
    register_sqlite_validation_functions,
)

ROOT = Path(__file__).resolve().parents[3]
_SQLISH = re.compile(
    r"\b(SELECT|INSERT|UPDATE|DELETE|CREATE|WHERE|TRIGGER|INDEX|VALUES|RAISE|PRAGMA)\b"
)
_RAISE = re.compile(r"RAISE\s*\((?=\s*(ABORT|FAIL|ROLLBACK|IGNORE)\b)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class _Feature:
    name: str
    pattern: re.Pattern[str]
    version: tuple[int, int, int]


# Syntax and built-in functions newer than SQLite 3.37.2, with the release that added them
# (https://www.sqlite.org/changes.html). Math functions are optional at compile time.
_FEATURES = (
    _Feature("the -> / ->> JSON operators", re.compile(r"[\w)\]]\s*->>?\s*'"), (3, 38, 0)),
    _Feature("unixepoch()", re.compile(r"\bunixepoch\s*\(", re.I), (3, 38, 0)),
    _Feature("format()", re.compile(r"(?<![\w.%])format\s*\(", re.I), (3, 38, 0)),
    _Feature(
        "RIGHT / FULL JOIN", re.compile(r"\b(RIGHT|FULL)\s+(OUTER\s+)?JOIN\b", re.I), (3, 39, 0)
    ),
    _Feature(
        "IS [NOT] DISTINCT FROM", re.compile(r"\bIS\s+(NOT\s+)?DISTINCT\s+FROM\b", re.I), (3, 39, 0)
    ),
    _Feature("unhex()", re.compile(r"\bunhex\s*\(", re.I), (3, 41, 0)),
    _Feature("octet_length()", re.compile(r"\boctet_length\s*\(", re.I), (3, 43, 0)),
    _Feature("timediff()", re.compile(r"\btimediff\s*\(", re.I), (3, 43, 0)),
    _Feature("concat() / concat_ws()", re.compile(r"\bconcat(_ws)?\s*\(", re.I), (3, 44, 0)),
    _Feature("string_agg()", re.compile(r"\bstring_agg\s*\(", re.I), (3, 44, 0)),
    _Feature(
        "ORDER BY inside an aggregate",
        re.compile(
            r"\b(group_concat|json_group_array|json_group_object)\s*\([^()]*\bORDER\s+BY\b", re.I
        ),
        (3, 44, 0),
    ),
    _Feature("JSONB functions", re.compile(r"\bjsonb(_\w+)?\s*\(", re.I), (3, 45, 0)),
    _Feature("json_pretty()", re.compile(r"\bjson_pretty\s*\(", re.I), (3, 46, 0)),
    _Feature("if() / two-argument iif()", re.compile(r"(?<![\w.])if\s*\(", re.I), (3, 48, 0)),
    _Feature("unistr()", re.compile(r"\bunistr\s*\(", re.I), (3, 50, 0)),
    _Feature(
        "math functions (optional at compile time)",
        re.compile(
            r"(?<![\w.])(ln|log2|log10|pow|power|sqrt|ceil|ceiling|floor|exp|mod|pi|trunc|"
            r"sin|cos|tan|asin|acos|atan|atan2|degrees|radians)\s*\(",
            re.I,
        ),
        (3, 35, 0),
    ),
)
_COMPILE_OPTIONAL = {"math functions (optional at compile time)"}

# 0.8.64: what a file's string constants say, its source text says too (unless a word is spelled
# with escapes or split across adjacent literals, which no SQL here does), so each check parses
# only the files whose source could hold what it looks for. Parsing all 3,300 sources took 90 s
# alone under coverage, and up to 144 s in the six-worker unit lane, close to its 180 s timeout:
# past it, pytest-timeout ended the worker ("node down: Not properly terminated", twice). An
# escape just before a keyword (``\nSELECT``) still matches: the keywords are found anywhere.
_SQL_WORD_IN_SOURCE = re.compile(
    r"SELECT|INSERT|UPDATE|DELETE|CREATE|WHERE|TRIGGER|INDEX|VALUES|RAISE|PRAGMA"
)
_RAISE_IN_SOURCE = re.compile(r"RAISE(?:\s|\\[nrtfv])*\(", re.IGNORECASE)


@functools.cache
def _sql_texts(source_filter: re.Pattern[str], *folders: str) -> list[tuple[str, int, str]]:
    """Every string constant (f-strings with ``{}`` for their fields) of the Python files whose
    source text ``source_filter`` finds something in."""

    found: list[tuple[str, int, str]] = []
    for folder in folders:
        for path in sorted((ROOT / folder).rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            if not source_filter.search(source):
                continue
            name = path.relative_to(ROOT).as_posix()
            found.extend((name, line, text) for line, text in _source_strings(source))
    return found


def _source_strings(source: str) -> list[tuple[int, str]]:
    """One source's string constants with their lines (f-strings with ``{}`` for their fields,
    docstrings left out); none for a source that does not parse."""

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)  # "\M" in a test's path text
            tree = ast.parse(source)
    except SyntaxError:  # pragma: no cover - the compile gate refuses such files
        return []
    found: list[tuple[int, str]] = []
    fstring_parts: set[int] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
            and node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
        ):
            fstring_parts.add(id(node.body[0].value))  # a docstring is prose, not SQL
        if isinstance(node, ast.JoinedStr):
            fstring_parts.update(id(value) for value in node.values)
            text = "".join(
                value.value if isinstance(value, ast.Constant) else "{}" for value in node.values
            )
            found.append((node.lineno, text))
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in fstring_parts
        ):
            found.append((node.lineno, node.value))
    return found


def _raise_problems(text: str) -> list[str]:
    """RAISE calls whose message is not one SQL string literal (an expression needs 3.47+)."""

    problems: list[str] = []
    for match in _RAISE.finditer(text):
        rest = text[match.end() :].lstrip()
        if rest[:6].upper() == "IGNORE":
            continue
        kind = re.match(r"(ABORT|FAIL|ROLLBACK)\s*,\s*", rest, re.I)
        if kind is None:
            problems.append(rest[:60])
            continue
        body = rest[kind.end() :]
        if not body.startswith("'"):
            problems.append(rest[:80])
            continue
        index = 1
        while index < len(body):
            if body[index] == "'":
                if body[index + 1 : index + 2] == "'":
                    index += 2
                    continue
                break
            index += 1
        if not body[index + 1 :].lstrip().startswith(")"):
            problems.append(rest[: index + 40])
    return problems


def test_every_raise_message_in_the_sources_is_a_literal() -> None:
    problems = [
        f"{path}:{line}: RAISE({problem!r}"
        for path, line, text in _sql_texts(_RAISE_IN_SOURCE, "src/beatneat", "tests", "scripts")
        if "RAISE" in text.upper()
        for problem in _raise_problems(text)
        if not path.endswith("test_v0794_sqlite_portability.py")
        and not path.endswith("test_v0794_portable_guards_indexes.py")
    ]
    assert problems == []


def test_the_raise_check_finds_the_0778_expression_form() -> None:
    legacy = "THEN RAISE(ABORT, 'an operation run cannot become {} from ' || OLD.status)"
    assert _raise_problems(legacy)
    assert _raise_problems("RAISE(ABORT, printf('x %s', NEW.a))")
    assert not _raise_problems("SELECT RAISE(ABORT, 'a file''s newest run'); SELECT RAISE(IGNORE)")


@pytest.mark.parametrize(
    "source",
    [
        'SQL = "UPDATE t SET a = 1 WHERE b = 2"\n',
        'SQL = "x\\nSELECT a FROM t"\n',  # an escape just before the keyword
        "SQL = \"THEN RAISE(ABORT, 'no ' || OLD.status)\"\n",
        "SQL = \"THEN RAISE\\n(FAIL, 'x' || NEW.a)\"\n",  # an escaped line break before (
        "SQL = '''THEN raise (\n    rollback, printf('%s', NEW.a))'''\n",
        "SQL = f\"SELECT RAISE(ABORT, 'a ' || {column})\"\n",
    ],
)
def test_the_source_filters_keep_every_file_whose_strings_are_checked(source: str) -> None:
    """0.8.64: a check skips a file whose source its filter finds nothing in (see
    ``_SQL_WORD_IN_SOURCE``); each of these sources has a string that check looks at."""

    texts = [text for _line, text in _source_strings(source)]
    if any(_SQLISH.search(text) for text in texts):
        assert _SQL_WORD_IN_SOURCE.search(source)
    if any(_raise_problems(text) for text in texts):
        assert _RAISE_IN_SOURCE.search(source)
    assert any(_SQLISH.search(text) or _raise_problems(text) for text in texts)


def test_no_sql_uses_syntax_or_functions_newer_than_the_minimum_sqlite() -> None:
    problems: list[str] = []
    for path, line, text in _sql_texts(_SQL_WORD_IN_SOURCE, "src/beatneat", "tests", "scripts"):
        if path.endswith("test_v0794_sqlite_portability.py") or not _SQLISH.search(text):
            continue
        for feature in _FEATURES:
            if feature.version <= MINIMUM_SQLITE_VERSION and feature.name not in _COMPILE_OPTIONAL:
                continue
            if feature.name.split("(")[0] in SQLITE_FUNCTION_FALLBACKS:
                continue
            match = feature.pattern.search(text)
            if match is not None:
                start = max(0, match.start() - 40)
                problems.append(
                    f"{path}:{line}: {feature.name}: {text[start : match.end() + 20]!r}"
                )
    assert problems == []


def test_every_trigger_of_a_migrated_database_raises_literal_messages(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "head.sqlite3")
    try:
        with engine.connect() as connection:
            triggers = connection.exec_driver_sql(
                "SELECT name, sql FROM sqlite_master WHERE type = 'trigger'"
            ).all()
    finally:
        engine.dispose()
    assert len(triggers) > 50
    problems = {
        str(name): _raise_problems(str(sql)) for name, sql in triggers if _raise_problems(str(sql))
    }
    assert problems == {}


def test_the_running_sqlite_is_supported() -> None:
    # 0.7.95: Python's own SQLite is the fallback (db/sqlite_library), so it must
    # meet the floor too, beside the library this process runs on.
    assert sqlite3.sqlite_version_info >= MINIMUM_SQLITE_VERSION
    assert sqlite_library.sqlite_version_info() >= MINIMUM_SQLITE_VERSION


@pytest.mark.parametrize(
    "value", [None, "", "abc", "Sérgio Mendes", "\N{GRINNING FACE}x", b"\x00\x01\x02", 12345, 1.5]
)
def test_the_octet_length_fallback_counts_like_sqlite(value: object) -> None:
    expected = {
        None: None,
        "": 0,
        "abc": 3,
        "Sérgio Mendes": 14,
        "\N{GRINNING FACE}x": 5,
        b"\x00\x01\x02": 3,
        12345: 5,
        1.5: 3,
    }[value]  # type: ignore[index]
    assert engine_module._octet_length(value) == expected
    if sqlite3.sqlite_version_info >= SQLITE_FUNCTION_FALLBACKS["octet_length"]:
        with sqlite3.connect(":memory:") as connection:
            builtin = connection.execute("SELECT octet_length(?)", (value,)).fetchone()[0]
        assert builtin == expected


def test_an_older_sqlite_gets_the_fallback_functions(monkeypatch: pytest.MonkeyPatch) -> None:
    installed: list[str] = []

    class _Connection:
        def create_function(self, name: str, arity: int, function: object, **_: object) -> None:
            installed.append(name)

    # 0.7.95: the version of the library the process runs on (db/sqlite_library).
    monkeypatch.setattr(sqlite_library, "sqlite_version_info", lambda: MINIMUM_SQLITE_VERSION)
    register_sqlite_validation_functions(_Connection())
    assert "octet_length" in installed
    installed.clear()
    monkeypatch.setattr(sqlite_library, "sqlite_version_info", lambda: (3, 49, 1))
    register_sqlite_validation_functions(_Connection())
    assert "octet_length" not in installed
    with sqlite3.connect(":memory:") as connection:
        monkeypatch.setattr(sqlite_library, "sqlite_version_info", lambda: MINIMUM_SQLITE_VERSION)
        register_sqlite_validation_functions(connection)
        assert connection.execute("SELECT octet_length('Sérgio')").fetchone()[0] == 7


def test_the_ci_job_definitions_match_the_local_matrix_lanes() -> None:
    from scripts.run_test_matrix import TEST_SHARDS

    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    groups = [workflow["jobs"][name] for name in ("test-shards", "test-unit", "test-stateful")]
    ci = [
        (
            entry["shard"],
            entry["lane"],
            entry["workers"],
            entry["shard_index"],
            entry["shard_count"],
        )
        for group in groups
        for entry in group["strategy"]["matrix"]["include"]
    ]
    local = [
        (shard.name, shard.lane, shard.workers, shard.shard_index, shard.shard_count)
        for shard in TEST_SHARDS
    ]
    assert sorted(ci) == sorted(local)
    assert len(ci) == len({entry[0] for entry in ci}) == 11
    for group in groups:
        assert any("sqlite3.sqlite_version" in str(step.get("run", "")) for step in group["steps"])
        (fallback,) = [
            step
            for step in group["steps"]
            if step.get("env", {}).get("BEATNEAT_SQLITE_LIBRARY") == "python"
        ]
        assert fallback["if"] == "matrix.shard == 'unit'"
        assert "tests/unit/db/test_v0794_sqlite_portability.py" in fallback["run"]
        assert group["env"]["BEATNEAT_SQLITE_LIBRARY"] == "bundled"
