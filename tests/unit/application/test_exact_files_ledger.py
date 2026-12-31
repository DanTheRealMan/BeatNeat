"""Review every direct file change in the write families before it can ship."""

import ast
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3] / "src" / "beatneat"
FAMILIES = (
    "application/metadata_mutation",
    "application/file_recovery",
    "application/bulk_undo_recovery",
    "application/bulk_file_recovery",
    "application/artwork_mutation",
    "application/artwork_recovery",
    "application/filename_rename",
    "application/filename_recovery",
    "application/lyric_exports",
    "application/lyric_export_rename",
    "application/folder_art",
    "application/duplicate_recycle",
    "application/backup_copies",
    "application/companion_removal",
    "application/companion_creation",
    "application/format_conversion_transactions",
    "application/lossless_conversion",
    "application/playlist_file_transactions",
    "application/plex_nfo_transactions",
    "automation/generated_cover_operations",
)

# (module, function, expression), with a count so copying an exception fails too.
# Only private copies and the shell's name-only Restore contract are exempt.
EXCEPTIONS = {
    ("metadata_mutation", "_discard_own_copy", "path.unlink()"): (
        1,
        "Private POSIX copy checked against the exclusive create and optional digest.",
    ),
    ("metadata_mutation", "_publish_copy", "os.rename(temporary, destination)"): (
        1,
        "Windows exclusive move of a temporary copy checked against the creating handle.",
    ),
    ("format_conversion_transactions", "_clean_partial_stage", "stage.unlink(missing_ok=True)"): (
        1,
        "Private conversion stage inside the checked operation folder.",
    ),
    ("lossless_conversion", "_remove_staging", "staging.unlink()"): (
        1,
        "Private encoder output before publication.",
    ),
    ("lossless_conversion", "conversions_to_settle", "occurred.replace(tzinfo=UTC)"): (
        1,
        "A time of day, not a file.",
    ),
    **{
        (module, "send2trash", "recycle(path)"): (
            1,
            "Shell Restore needs the original name. exact_files.recycle checks the open file "
            "on both sides of the shell call.",
        )
        for module in ("duplicate_recycle", "folder_art", "companion_removal")
    },
}

_OPERATIONS = {"unlink", "remove", "replace", "rename", "renames", "move", "send2trash", "_recycle"}


def _calls(tree):
    # Resolve direct imports too. dataclasses.replace and list.remove are not file changes.
    aliases = {
        name.asname or name.name: name.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module in {"os", "shutil", "send2trash"}
        for name in node.names
        if name.name in _OPERATIONS
    }
    modules = {
        name.asname or name.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for name in node.names
        if name.name == "os"
    } | {"os"}
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr in _OPERATIONS:
            if (
                func.attr in {"move", "replace"}
                and isinstance(func.value, ast.Name)
                and func.value.id == "exact_files"
            ):
                continue
            if func.attr == "remove" and not (
                isinstance(func.value, ast.Name) and func.value.id in modules
            ):
                continue
        elif not (isinstance(func, ast.Name) and (func.id in aliases or func.id == "send2trash")):
            continue
        parent = node
        while parent in parents and not isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
            parent = parents[parent]
        yield getattr(parent, "name", "<module>"), ast.unparse(node)


def test_changes_use_exact_files_or_a_reviewed_exception():
    found = Counter()
    for family in FAMILIES:
        path = ROOT / (family + ".py")
        tree = ast.parse(path.read_text(encoding="utf-8"))
        found.update((path.stem, owner, expression) for owner, expression in _calls(tree))
    allowed = Counter({key: count for key, (count, reason) in EXCEPTIONS.items() if reason.strip()})
    assert not (found - allowed), f"Unreviewed file changes: {found - allowed}"
    assert not (allowed - found), f"Obsolete exceptions: {allowed - found}"


@pytest.mark.parametrize(
    "call",
    [
        "song.unlink()",
        "song.rename(other)",
        "os.replace(stage,song)",
        "Path.unlink(song)",
        "erase(song)",
        "files.remove(song)",
        "files.rename(song, target)",
        "shutil.move(song, target)",
        "song.replace(target)",
        "send2trash(song)",
    ],
)
def test_ledger_detects_a_new_change(call):
    assert list(
        _calls(
            ast.parse(
                f"import os as files\nfrom os import unlink as erase\ndef write():\n    {call}"
            )
        )
    )


# A name may be compared only with the number from the open of a file (``exact_files.Opened``).
# On a WSL drive a later ``fstat`` already reports the number of the file's successor.
_COMPARISONS = {"same_id", "samestat", "matches_name", "looks_same"}
_LAST_LOOKS = (
    *FAMILIES,
    "application/backup_policy",
    "application/cover_originals",
    "application/exact_files",
    "application/filesystem_safety",
    "application/frame_trim_receipts",
    "application/incomplete_move_backup",
    "application/interrupted_restores",
    "application/interrupted_stage",
    "application/recovery_retirement",
    "application/restored_file",
    "application/truncated_frame_repair",
    "automation/album_review_operations",
    "automation/recovery_transaction",
)
_FRESH_NUMBERS = {
    ("exact_files", "move_by_number"): (
        2,
        "It moves to a free name and deletes nothing. The first number is the one from the open.",
    ),
    ("artwork_mutation", "_copy_from_open_handle"): (3, "Our own new copy, checked while written."),
    ("metadata_mutation", "_copy_from_stable_handle"): (1, "Our own new copy, as it was written."),
    ("truncated_frame_repair", "trim_truncated_final_frame_in_staged_copy"): (
        2,
        "Our own staged copy, before it gets a name that a person knows.",
    ),
    ("incomplete_move_backup", "forget"): (1, "A recorded number. The removal then looks again."),
    ("incomplete_move_backup", "_regular"): (1, "Read only, right after the open."),
    ("incomplete_move_backup", "_fingerprint"): (1, "Read only, right after the open."),
    ("interrupted_stage", "set_aside_interrupted_stage"): (
        1,
        "A recorded number. The removal then looks again.",
    ),
    ("recovery_retirement", "_bound"): (1, "A folder. A drive keeps its number."),
    ("recovery_retirement", "_private_folder"): (1, "A folder. A drive keeps its number."),
}


def _fresh_numbers(tree: ast.AST) -> Counter[str]:
    """Functions that compare a name with what an open file reports by then."""
    found: Counter[str] = Counter()
    for function in ast.walk(tree):
        if not isinstance(function, ast.FunctionDef):
            continue
        known: dict[str, str] = {}

        def source(value: ast.expr, known: dict[str, str] = known) -> str | None:
            if isinstance(value, ast.Name):
                return known.get(value.id)
            called = _called(value)
            return {"fstat": "file", "lstat": "name", "stat": "name"}.get(called)

        for node in ast.walk(function):
            for target in node.targets if isinstance(node, ast.Assign) else ():
                pairs = (
                    zip(target.elts, node.value.elts, strict=False)
                    if isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple)
                    else ((target, node.value),)
                )
                for name, value in pairs:
                    if isinstance(name, ast.Name) and (origin := source(value)):
                        known[name.id] = origin
        for node in ast.walk(function):
            if _called(node) in _COMPARISONS:
                origins = {source(value) for value in node.args}
                if "file" in origins and ("name" in origins or _called(node) == "matches_name"):
                    found[function.name] += 1
    return found


def _called(node: ast.AST) -> str:
    if not isinstance(node, ast.Call):
        return ""
    return getattr(node.func, "attr", getattr(node.func, "id", ""))


def test_no_name_is_compared_with_a_fresh_number_of_an_open_file():
    found = {
        (Path(module).name, function): count
        for module in _LAST_LOOKS
        for function, count in _fresh_numbers(
            ast.parse((ROOT / f"{module}.py").read_text(encoding="utf-8"))
        ).items()
    }
    assert found == {key: count for key, (count, _reason) in _FRESH_NUMBERS.items()}


@pytest.mark.parametrize(
    "line",
    [
        "same_id(os.fstat(fd), path.lstat())",
        "matches_name(path, os.fstat(fd), data)",
        "now, named = os.fstat(fd), path.lstat()\n    os.path.samestat(named, now)",
    ],
)
def test_the_guard_sees_the_wrong_comparison(line):
    assert _fresh_numbers(ast.parse(f"def look(path, fd, data):\n    {line}\n")) == {"look": 1}
