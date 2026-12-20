"""Read-only measurement: duplicate copies of one recording in a library (0.7.61).

Runs the ``library.duplicates.audit`` engine (``application/duplicate_copies``) over an inventory
database opened read-only (SQLite ``mode=ro`` and ``PRAGMA query_only``) and writes every group
to a JSON Lines report in ``--output-dir``; media files are only read (to compare audio, bounded by
``--max-hashed-gb``, and the bounded structural integrity check of a kept copy never audited).
Nothing is written to the database or next to a media file.

The measurement then reports, from that report:

* groups and copies by proof kind and by folder relation (same folder, across folders);
* with ``--collisions`` (a JSON object of path -> refusal reason, such as the artist-name
  unification's refused files), how many of its ``target_collision`` files are in a removable
  group with their same-folder partner;
* with ``--plex-albums`` (a ``plex.album_duplicates.audit`` JSON Lines report), how many groups lie
  in the folders of its album groups whose containers sit in different folders;
* how many groups would carry reviewed metadata, the disk space removal frees;
* a recommended pilot set (``--pilot-size`` removable groups mixing same-folder and cross-folder
  groups and every proof kind), written to ``--pilot`` as JSON (group ids and member paths: the
  ``paths`` and ``group_ids`` of ``library.duplicates.remove.preview``).

Usage: ``uv run python scripts/measure_duplicate_copies.py --database <inventory.sqlite3>
--output-dir <dir> [--collisions refused.json] [--plex-albums report.jsonl] [--pilot pilot.json]``.

0.7.63, ``--rerank-report <report.jsonl[.gz]>``: no audit; the removable groups of an earlier
report are ranked again from the report's facts of each copy (audio, integrity, tags, name) and
the inventory's current tags and folders (read-only), without and with the folder fit
(``duplicate_copies_prefer_fitting_folders``), and the groups whose kept copy changes are counted
and written to ``rerank-changed.jsonl``. ``--rerank-check-integrity N`` checks the new kept copy
of N changed groups (a stable sample) with the bounded structural integrity audit in memory, as
an audit would before keeping a copy never checked, and ranks those groups again.

0.8.15, ``--memory-timings`` (with ``--database``; ``--output-dir`` is not used): the
remembered comparison (``automation/duplicate_audit_memory``, ``file_check_memory``) timed on a
database opened only through ``scripts/measure_library.py``'s ``install_guard`` and
``read_only_factory`` (no file off drive C: but the database, no program, no network; TEMP
stand-ins from ``measure_albums.schema_shims`` for a copy older than migration 0084), as
``library.duplicates.audit`` runs it: each page of ``--pages`` (default 0,200) cold (the first
comparison of the process), compared again (warm), then as after a restart (the process's
memories forgotten: the library read, the pages, part D's integrity verdicts, fingerprint
results and journal state), and the database switch rule (another, synthetic database compared
in between: nothing outlives the switch, so the copy is compared cold again). Every run's
outcome is hashed (``measure_library.page_outcome``) and compared with the cold run's; numbers
and hashes only. The guard refuses media reads, so the timings are the database and CPU part.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import time
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import replace
from pathlib import Path, PureWindowsPath
from typing import Any, cast

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from beatneat.application.duplicate_albums import AlbumIndex
from beatneat.application.duplicate_copies import (
    STATUSES,
    AuditSettings,
    DuplicateCopiesAuditor,
    FileReader,
    FolderIndex,
    Summary,
    TagHistory,
    candidate_clusters,
    load_rows,
)
from beatneat.automation.duplicate_copy_operations import write_report
from beatneat.config import UserSettings
from beatneat.domain import duplicate_copies as rules

_SETTINGS_KEY = "user-settings-v1"
_GIB = 1024**3


def connect_read_only(database: Path) -> sqlite3.Connection:
    """The database opened read-only: ``mode=ro`` and ``PRAGMA query_only``."""

    connection = sqlite3.connect(
        f"{database.resolve().as_uri()}?mode=ro", uri=True, timeout=30, check_same_thread=False
    )
    connection.execute("PRAGMA query_only=ON")
    return connection


def read_only_session_factory(database: Path) -> sessionmaker[Session]:
    """Sessions on read-only connections, one new connection per checkout.

    The audit reads in parallel lanes; a pool that keeps one connection per thread closes the
    connections of threads beyond its size while they are in use (a crash, 0xC0000005), so no
    connection is shared or pooled.
    """

    engine = create_engine(
        "sqlite://",
        creator=lambda: connect_read_only(database),
        poolclass=NullPool,
    )
    return sessionmaker(engine, expire_on_commit=False)


def saved_settings(database: Path) -> UserSettings:
    connection = connect_read_only(database)
    try:
        row = connection.execute(
            "SELECT value FROM app_settings WHERE key = ?", (_SETTINGS_KEY,)
        ).fetchone()
    finally:
        connection.close()
    if row is None:
        return UserSettings()
    document = json.loads(row[0])
    known = {key: value for key, value in document.items() if key in UserSettings.model_fields}
    return UserSettings.model_validate(known)


def report_groups(path: Path) -> Iterator[dict[str, Any]]:
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            document = json.loads(line)
            if document.get("kind") == "group":
                yield document


def _folder(path: str) -> str:
    return str(PureWindowsPath(path).parent).casefold()


def collision_measure(
    groups: Sequence[dict[str, Any]], collisions: dict[str, str]
) -> dict[str, Any]:
    """How many target-collision files are proven copies of a same-folder partner."""

    files = sorted(path for path, reason in collisions.items() if reason == "target_collision")
    wanted = {path.casefold() for path in files}
    by_folder: Counter[str] = Counter(_folder(path) for path in files)
    in_group: dict[str, dict[str, Any]] = {}
    for group in groups:
        for member in group["members"]:
            key = str(member["path"]).casefold()
            if key in wanted:
                in_group[key] = group
    outcome: Counter[str] = Counter()
    proofs: Counter[str] = Counter()
    pair_groups: set[str] = set()
    for path in files:
        group = in_group.get(path.casefold())
        if group is None:
            outcome["not_in_a_group"] += 1
            continue
        partners = [
            member
            for member in group["members"]
            if str(member["path"]).casefold() != path.casefold()
            and _folder(str(member["path"])) == _folder(path)
        ]
        if group["status"] != "copies":
            outcome[f"group_{group['status']}"] += 1
            continue
        if not partners:
            outcome["copies_without_same_folder_partner"] += 1
            continue
        if group["removable"]:
            outcome["removable"] += 1
            proofs[str(group["proof_kind"])] += 1
            pair_groups.add(str(group["group_id"]))
        else:
            outcome["not_removable:" + ",".join(group["not_removable"])] += 1
    return {
        "target_collision_files": len(files),
        "folders": len(by_folder),
        "outcome": dict(sorted(outcome.items())),
        "removable_by_proof": dict(sorted(proofs.items())),
        "removable_groups": len(pair_groups),
    }


def plex_album_folders(path: Path) -> tuple[set[str], int]:
    """The folders of the album groups whose containers sit in different folders."""

    folders: set[str] = set()
    groups = 0
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            document = json.loads(line)
            if document.get("kind") != "group":
                continue
            containers = document.get("containers") or []
            container_folders = [
                {str(folder).casefold() for folder in container.get("folders") or []}
                for container in containers
            ]
            disjoint = len(container_folders) >= 2 and not set.intersection(*container_folders)
            if disjoint:
                groups += 1
                for folder_set in container_folders:
                    folders.update(folder_set)
    return folders, groups


def pilot_set(groups: Sequence[dict[str, Any]], size: int) -> list[dict[str, Any]]:
    """``size`` removable groups: every proof kind and folder relation, then the rest in a
    stable order (by group id), with carries and copy-marked names represented."""

    removable = [group for group in groups if group["removable"]]
    removable.sort(key=lambda group: hashlib.sha256(group["group_id"].encode()).hexdigest())
    chosen: list[dict[str, Any]] = []
    seen: set[str] = set()

    # 0.7.66: a losing whole album is removed whole, so a pilot takes every removable group of
    # an album decision together.
    clusters: dict[str, list[dict[str, Any]]] = {}
    for group in removable:
        if group.get("album_rule") == "album_vs_album" and group.get("album_cluster_id"):
            clusters.setdefault(str(group["album_cluster_id"]), []).append(group)

    def take(candidates: Sequence[dict[str, Any]], count: int) -> None:
        for group in candidates:
            if len(chosen) >= size or count <= 0:
                return
            if group["group_id"] in seen:
                continue
            together = clusters.get(str(group.get("album_cluster_id")), [group])
            for member in together if group in together else [group]:
                if member["group_id"] not in seen:
                    chosen.append(member)
                    seen.add(member["group_id"])
            count -= 1

    cells = [
        (kind, relation)
        for kind in rules.PROOF_KINDS
        for relation in ("same_folder", "cross_folder")
    ]
    per_cell = max(1, size // (len(cells) + 2))
    for kind, relation in cells:
        take(
            [
                group
                for group in removable
                if group["proof_kind"] == kind and group["folder_relation"] == relation
            ],
            per_cell,
        )
    take([group for group in removable if group.get("carry")], per_cell)
    take(
        [
            group
            for group in removable
            if any(not member["standard_name"] for member in group["members"])
        ],
        per_cell,
    )
    take(removable, size)
    return [
        {
            "group_id": group["group_id"],
            "proof_kind": group["proof_kind"],
            "folder_relation": group["folder_relation"],
            "album_rule": group.get("album_rule"),
            "album_cluster_id": group.get("album_cluster_id"),
            "kept_path": group["kept_path"],
            "remove_paths": group["remove_paths"],
            "paths": [member["path"] for member in group["members"]],
            "carry": None
            if not group.get("carry")
            else {"source_path": group["carry"]["source_path"], "kind": group["carry"]["kind"]},
            "bytes_freed": group["bytes_freed"],
            "kept_because": group["kept_because"],
        }
        for group in chosen
    ]


def _report_lines(path: Path) -> Iterator[dict[str, Any]]:
    import gzip

    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as stream:
        for line in stream:
            document = json.loads(line)
            if document.get("kind") == "group":
                yield document


def _facts(member: dict[str, Any], fit: rules.FolderFit | None) -> rules.CopyFacts:
    kbps = member.get("bitrate_kbps")
    return rules.CopyFacts(
        path=str(member["path"]),
        lossless=bool(member.get("lossless")),
        bitrate=None if not kbps else int(kbps) * 1000,
        integrity=str(member.get("integrity") or "not_checked"),
        tag_status=member.get("tag_status") or "none",
        sample_rate=member.get("sample_rate"),
        channels=member.get("channels"),
        size_bytes=int(member.get("size_bytes") or 0),
        rendered_name=member.get("rendered_name"),
        folder_fit=fit,
    )


def rerank(
    report: Path,
    factory: sessionmaker[Session],
    settings: AuditSettings,
    *,
    output_dir: Path,
    check_integrity: int = 0,
    pilot_group_ids: Sequence[str] = (),
) -> dict[str, Any]:
    """0.7.63: how many removable groups of an earlier report keep another copy with the
    folder fit (read-only: the database and, with ``check_integrity``, a sample of files)."""

    rows = {row.path.casefold(): row for row in load_rows(factory)}
    index = FolderIndex.from_rows(rows.values())
    reader = FileReader(factory)
    counts: Counter[str] = Counter()
    old_deciders: Counter[str] = Counter()
    fit_changes: Counter[str] = Counter()
    kept_fit: Counter[str] = Counter()
    deciders_after: Counter[str] = Counter()
    pilot: dict[str, Any] = {}
    changed: list[dict[str, Any]] = []
    for group in _report_lines(report):
        if group.get("status") != "copies" or not group.get("removable"):
            continue
        counts["removable_groups"] += 1
        members = group["members"]
        current = [rows.get(str(member["path"]).casefold()) for member in members]
        if any(row is None for row in current):
            counts["skipped_member_gone"] += 1
            continue
        before = rules.rank_copies(
            [_facts(member, None) for member in members],
            order=settings.quality_order,
            priority=settings.location_priority,
            prefer_fitting_folders=False,
        )
        counts["ranked"] += 1
        if before[0].facts.path == group["kept_path"]:
            counts["old_rank_matches_report"] += 1
        fits = [index.fit(row) for row in current if row is not None]
        after = rules.rank_copies(
            [_facts(member, fit) for member, fit in zip(members, fits, strict=True)],
            order=settings.quality_order,
            priority=settings.location_priority,
            prefer_fitting_folders=True,
        )
        winner = after[0]
        kept_fit[cast(rules.FolderFit, winner.facts.folder_fit).code] += 1
        deciders_after[str(winner.decided_by)] += 1
        entry = {
            "group_id": group["group_id"],
            "proof_kind": group["proof_kind"],
            "kept_before": before[0].facts.path,
            "kept_after": winner.facts.path,
            "decided_before": before[0].decided_by,
            "decided_after": winner.decided_by,
            "fit_before": next(
                fit.code
                for member, fit in zip(members, fits, strict=True)
                if member["path"] == before[0].facts.path
            ),
            "fit_after": cast(rules.FolderFit, winner.facts.folder_fit).code,
            "kept_because_after": rules.kept_because(after),
            "integrity_after": winner.facts.integrity,
        }
        if group["group_id"] in pilot_group_ids:
            pilot[group["group_id"]] = entry
        if winner.facts.path == before[0].facts.path:
            continue
        counts["kept_changed"] += 1
        old_deciders[str(before[0].decided_by)] += 1
        fit_changes[f"{entry['fit_before']} -> {entry['fit_after']}"] += 1
        changed.append(entry)
    sample = sorted(
        (entry for entry in changed if entry["integrity_after"] == "not_checked"),
        key=lambda entry: hashlib.sha256(str(entry["group_id"]).encode()).hexdigest(),
    )[: max(0, check_integrity)]
    verdicts: Counter[str] = Counter()
    for entry in sample:
        measured = reader.structural_integrity(str(entry["kept_after"]))
        verdict = (
            "unreadable" if measured is None else rules_integrity_class(measured[0], measured[1])
        )
        entry["integrity_checked"] = verdict
        verdicts[verdict] += 1
    output_dir.mkdir(parents=True, exist_ok=True)
    with (output_dir / "rerank-changed.jsonl").open("w", encoding="utf-8", newline="\n") as out:
        for entry in changed:
            out.write(json.dumps(entry, ensure_ascii=False) + "\n")
    ranked = counts["ranked"]
    kept_by_integrity_pass = sum(verdicts[verdict] for verdict in ("pass", "not_checked"))
    return {
        "report": str(report),
        "settings": settings.document(),
        **{
            name: counts[name]
            for name in (
                "removable_groups",
                "ranked",
                "skipped_member_gone",
                "old_rank_matches_report",
                "kept_changed",
            )
        },
        "kept_changed_share": round(counts["kept_changed"] / ranked, 4) if ranked else 0.0,
        "changed_by_old_decider": dict(sorted(old_deciders.items())),
        "changed_folder_fit": dict(fit_changes.most_common()),
        "kept_folder_fit_after": dict(kept_fit.most_common()),
        "decided_by_after": dict(deciders_after.most_common()),
        "integrity_sample": {
            "checked": len(sample),
            "verdicts": dict(sorted(verdicts.items())),
            "still_kept": kept_by_integrity_pass,
        },
        "pilot_groups": pilot,
        "examples": changed[:25],
        "changed_path": str(output_dir / "rerank-changed.jsonl"),
    }


def rules_integrity_class(state: str, findings: str) -> str:
    from beatneat.domain.source_damage import classify_source_integrity

    return classify_source_integrity(state, findings).classification


def measure(arguments: argparse.Namespace) -> dict[str, Any]:
    database = Path(arguments.database)
    output_dir = Path(arguments.output_dir)
    started = time.monotonic()
    factory = read_only_session_factory(database)
    user_settings = saved_settings(database)
    settings = AuditSettings.from_user_settings(user_settings)
    if arguments.rerank_report:
        pilot_ids: list[str] = []
        if arguments.rerank_pilot:
            pilot_ids = list(json.loads(Path(arguments.rerank_pilot).read_text(encoding="utf-8")))
        reranked = rerank(
            Path(arguments.rerank_report),
            factory,
            settings,
            output_dir=output_dir,
            check_integrity=arguments.rerank_check_integrity,
            pilot_group_ids=pilot_ids,
        )
        reranked["elapsed_seconds"] = round(time.monotonic() - started, 1)
        return reranked
    if arguments.max_hashed_gb is not None:
        settings = replace(settings, max_hashed_bytes=int(arguments.max_hashed_gb * _GIB))
    rows = load_rows(factory)
    clusters = candidate_clusters(rows, tolerance=settings.tolerance)
    if arguments.limit_clusters:
        clusters = clusters[: arguments.limit_clusters]
    sizes = Counter(min(len(cluster), 10) for cluster in clusters)
    load_seconds = time.monotonic() - started
    print(f"{len(rows):,} files, {len(clusters):,} clusters ({load_seconds:.1f} s)", flush=True)
    if arguments.dry_run:
        return {
            "inventory_files": len(rows),
            "clusters": len(clusters),
            "cluster_sizes": dict(sorted(sizes.items())),
            "files_in_clusters": sum(len(cluster) for cluster in clusters),
        }
    auditor = DuplicateCopiesAuditor(
        factory, settings, history=TagHistory(factory), folders=FolderIndex.from_rows(rows)
    )
    summary = Summary()

    def progress(done: int, total: int | None, _text: str) -> None:
        if done % 500 == 0 or done == total:
            print(
                f"  {done:,}/{total or 0:,} clusters · {auditor.budget.used / _GIB:.1f} GiB hashed"
                f" · {time.monotonic() - started:.0f} s",
                flush=True,
            )

    report = write_report(
        auditor,
        clusters,
        list(STATUSES),
        summary,
        directory=output_dir,
        progress=progress,
        name_prefix="duplicates-measurement",
        workers=arguments.workers,
        albums_index=(
            AlbumIndex.from_rows(rows, min_tracks=settings.whole_album_min_tracks)
            if settings.keep_whole_albums
            else None
        ),
    )
    groups = list(report_groups(Path(report["path"])))
    copies = [group for group in groups if group["status"] == "copies"]
    result: dict[str, Any] = {
        "inventory_files": len(rows),
        "clusters": len(clusters),
        "cluster_sizes": dict(sorted(sizes.items())),
        "settings": settings.document(),
        "summary": summary.document(),
        "copies_files": sum(group["member_count"] for group in copies),
        "hashing": auditor.budget.document(),
        "integrity_checks_in_memory": auditor.integrity_checks,
        "report": report,
    }
    if arguments.collisions:
        collisions = json.loads(Path(arguments.collisions).read_text(encoding="utf-8"))
        result["target_collisions"] = collision_measure(groups, collisions)
    if arguments.plex_albums:
        folders, album_groups = plex_album_folders(Path(arguments.plex_albums))
        in_albums = [
            group
            for group in copies
            if any(_folder(str(member["path"])) in folders for member in group["members"])
        ]
        result["plex_cross_folder_albums"] = {
            "album_groups_with_disjoint_folders": album_groups,
            "folders": len(folders),
            "copies_groups_in_those_folders": len(in_albums),
            "removable": sum(1 for group in in_albums if group["removable"]),
            "cross_folder_removable": sum(
                1
                for group in in_albums
                if group["removable"] and group["folder_relation"] == "cross_folder"
            ),
        }
    if arguments.pilot:
        pilot = pilot_set(copies, arguments.pilot_size)
        Path(arguments.pilot).write_text(
            json.dumps(
                {
                    "kind": "duplicates-pilot",
                    "report": report["path"],
                    "settings": settings.document(),
                    "group_count": len(pilot),
                    "files_removed": sum(len(group["remove_paths"]) for group in pilot),
                    "bytes_freed": sum(int(group["bytes_freed"]) for group in pilot),
                    "by_proof": dict(Counter(group["proof_kind"] for group in pilot)),
                    "by_folder_relation": dict(
                        Counter(group["folder_relation"] for group in pilot)
                    ),
                    "carries": sum(1 for group in pilot if group["carry"]),
                    "group_ids": [group["group_id"] for group in pilot],
                    "paths": [path for group in pilot for path in group["paths"]],
                    "groups": pilot,
                },
                indent=1,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        result["pilot"] = {"path": arguments.pilot, "groups": len(pilot)}
    result["elapsed_seconds"] = round(time.monotonic() - started, 1)
    return result


def _forget_process_memory() -> None:
    """What a restart forgets: every in-process memory of the comparison (part D's and P's)."""

    from beatneat.application import duplicate_copies as engine
    from beatneat.automation.duplicate_audit_memory import clear_audit_memory

    clear_audit_memory()
    engine.AUDIT_INTEGRITY_MEMORY.clear()
    engine.ACOUSTIC_MEMORY.clear()
    engine._SHARED_HISTORIES.clear()


def measure_memory(
    database: Path, *, pages: Sequence[int], limit: int = 200, guard: bool = True
) -> dict[str, Any]:
    """``--memory-timings`` (see the module): timings and outcome hashes only."""

    scripts = str(Path(__file__).resolve().parent)
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import measure_albums  # type: ignore[import-not-found]
    import measure_library  # type: ignore[import-not-found]

    from beatneat.automation.duplicate_copy_operations import DuplicateCopyOperations

    path = str(Path(database).absolute())
    # The tests call it without the guard (installing it binds the whole process).
    installed = measure_library.install_guard(path) if guard else None
    shims, made = measure_albums.schema_shims(path)
    factory = measure_library.read_only_factory(path, shims=shims)
    service = measure_library.ReadOnlyService(factory, measure_library.saved_settings(factory))
    operations = DuplicateCopyOperations(cast(Any, service))
    runs: list[dict[str, Any]] = []
    cold: dict[int, dict[str, Any]] = {}

    def run(label: str, offset: int) -> None:
        started = time.perf_counter()
        result = operations.audit(statuses=["copies"], limit=limit, offset=offset)
        seconds = time.perf_counter() - started
        outcome = measure_library.page_outcome(result)
        performance = result.get("performance") or {}
        entry = {
            "run": label,
            "offset": offset,
            "seconds": round(seconds, 3),
            "remembered": bool(performance.get("remembered")),
            "library_remembered": bool(performance.get("library_remembered")),
            **outcome,
        }
        reference = cold.setdefault(offset, outcome)
        entry["same_outcome_as_cold"] = all(
            reference[key] == outcome[key] for key in ("decisions_sha", "items_sha", "summary_sha")
        )
        runs.append(entry)
        print(json.dumps(entry), file=sys.stderr, flush=True)

    _forget_process_memory()
    for offset in pages:
        run("cold", offset)
        run("warm", offset)
        run("warm again", offset)
    _forget_process_memory()
    for offset in pages:
        run("after restart", offset)
    # The database switch rule: another database compared in between forgets this one.
    import tempfile

    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths

    with tempfile.TemporaryDirectory(prefix="mp3c-switch-") as folder:
        other = AutomationService.open(AppPaths.from_base(Path(folder) / "app"))
        try:
            other.audit_duplicate_copies(statuses=["copies"], limit=1)
        finally:
            other.close()
    run("after a switch to another database", pages[0])
    return {
        "pages": list(pages),
        "limit": limit,
        "stand_ins": made,
        "runs": runs,
        "files_refused_by_kind": {} if installed is None else dict(installed.refused),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--database", required=True)
    parser.add_argument("--output-dir")
    parser.add_argument(
        "--memory-timings",
        action="store_true",
        help="time the remembered comparison read-only (see the module); numbers only",
    )
    parser.add_argument("--pages", default="0,200", help="page offsets for --memory-timings")
    parser.add_argument("--collisions")
    parser.add_argument("--plex-albums")
    parser.add_argument("--pilot")
    parser.add_argument("--pilot-size", type=int, default=50)
    parser.add_argument("--max-hashed-gb", type=float)
    parser.add_argument("--limit-clusters", type=int)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--summary")
    parser.add_argument("--rerank-report", help="rank an earlier report's groups again")
    parser.add_argument("--rerank-check-integrity", type=int, default=0)
    parser.add_argument("--rerank-pilot", help="A JSON list of group ids to name in the result")
    arguments = parser.parse_args(argv)
    if arguments.memory_timings:
        memory = measure_memory(
            Path(arguments.database),
            pages=[int(value) for value in arguments.pages.split(",") if value.strip()] or [0],
        )
        text = json.dumps(memory, indent=1)
        if arguments.summary:
            Path(arguments.summary).write_text(text, encoding="utf-8")
        print(text)
        return 0
    if not arguments.output_dir:
        parser.error("--output-dir is required without --memory-timings")
    result = measure(arguments)
    text = json.dumps(result, indent=1, ensure_ascii=False)
    if arguments.summary:
        Path(arguments.summary).write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
