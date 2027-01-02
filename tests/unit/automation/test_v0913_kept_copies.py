"""Keeps are applied before planning transfers and before issuing any confirmation."""

from __future__ import annotations

import json
from itertools import combinations, permutations
from random import Random

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from tests.unit.automation.test_v0761_duplicate_copies import (
    _audit,
    _copies,
    _mp3,
    _scan,
    library,  # noqa: F401
)
from tests.unit.automation.test_v0782_interfaces import HEADERS, TOKEN, _tool
from tests.unit.automation.test_v0910w_chosen_removal import SONGS, shelf  # noqa: F401

from beatneat.application import duplicate_copies as dc
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.duplicate_exclusion_repository import DuplicateExclusionStore, ExcludedCopy

pytestmark = pytest.mark.allow_loopback


def _files(music, n, song=1):
    return [
        _mp3(
            music / f"Folder {i:02}" / f"Song {song}.mp3",
            title=f"Song {song}",
            artist="Band",
            album="Set",
            marker=bytes([song]) * 4,
        )
        for i in range(n)
    ]


@pytest.mark.parametrize("n", [2, 3, 30])
def test_one_entry(library, n):  # noqa: F811
    service, music = library
    paths = _files(music, n)
    _scan(service, music)
    saved = service.remember_duplicate_exclusion(paths=paths)
    assert saved["created"]
    assert not service.remember_duplicate_exclusion(paths=paths[::-1])["created"]
    store = DuplicateExclusionStore(service.session_factory)
    assert len(store.snapshot()) == n * (n - 1) // 2
    report = service.duplicate_exclusions(limit=1)
    assert report["total"] == 1 and report["next_offset"] is None
    assert report["exclusions"] == [{k: v for k, v in saved.items() if k != "created"}]
    assert not _copies(_audit(service))
    assert service.forget_duplicate_exclusion(exclusion_id=saved["id"])["forgotten"]
    assert not store.snapshot()
    assert len(_copies(_audit(service))) == 1


@pytest.mark.parametrize("index", [0, 1, 2])
def test_apart_then_new_copy(library, index):  # noqa: F811
    service, music = library
    paths = _files(music, 3)
    _scan(service, music)
    held = paths[index]
    mark = service.remember_duplicate_exclusion(paths=paths, kept_paths=[held])
    assert mark["kept_paths"] == [str(held)]
    assert len(DuplicateExclusionStore(service.session_factory).snapshot()) == 2
    group = paths.copy()
    for add in (False, True):
        if add:
            group.extend(_files(music / "Extra", 1))
            _scan(service, music)
        (item,) = _copies(_audit(service))
        assert {m["path"] for m in item["members"]} == set(map(str, group)) - {str(held)}
        plan = service.preview_duplicate_copies_removal(paths=group, synchronize_plex=False)
        assert plan["files_removed"] == len(group) - 2
        assert str(held) not in plan["groups"][0]["remove_paths"]


def test_entry_atomic_independent_and_bounded(library):  # noqa: F811
    service, music = library
    paths = _files(music, 31)
    other = _files(music, 1, 2)[0]
    _scan(service, music)
    remember = service.remember_duplicate_exclusion
    for invalid in [paths, paths[:1], [*paths[:2], other], paths[:2] + paths[:1]]:
        with pytest.raises(ValueError):
            remember(paths=invalid)
    old = remember(paths=paths[:2])
    with service.session_factory.begin() as session:
        session.execute(
            text(
                "CREATE TRIGGER stop_write BEFORE INSERT ON duplicate_exclusions "
                "WHEN (SELECT count(*) FROM duplicate_exclusions)>1 "
                "BEGIN SELECT RAISE(ABORT,'stop'); END"
            )
        )
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError):
        remember(paths=paths[:3])
    assert len(DuplicateExclusionStore(service.session_factory).snapshot()) == 1
    with service.session_factory.begin() as session:
        session.execute(text("DROP TRIGGER stop_write"))
    new = remember(paths=paths[:3])
    with service.session_factory.begin() as session:
        session.execute(text("UPDATE duplicate_exclusions SET remembered_at='same'"))
    assert service.duplicate_exclusions(limit=1)["total"] == 2
    assert service.forget_duplicate_exclusion(exclusion_id=new["id"])["forgotten"]
    assert service.duplicate_exclusions()["exclusions"][0]["id"] == old["id"]


def test_generated_proof_orders(library):  # noqa: F811
    service, music = library
    paths = _files(music, 5)
    _scan(service, music)
    service.remember_duplicate_exclusion(paths=paths[:3], kept_paths=paths[1:2])
    auditor = dc.DuplicateCopiesAuditor(
        service.session_factory,
        dc.AuditSettings(),
        exclusions=DuplicateExclusionStore(service.session_factory).snapshot(),
    )
    rows = sorted(dc.load_rows(service.session_factory, paths=paths), key=lambda r: r.path)
    random = Random(3)
    for _ in range(8):
        proofs = [(i, j) for i, j in combinations(range(5), 2) if random.randrange(2)]
        proofs.extend([(0, 1), (1, 2)])
        expected = set()
        for i, j in sorted(proofs):
            if 1 in (i, j) or any(i in g or j in g for g in expected):
                continue
            group = {i, j}
            for k in range(5):
                if (
                    k != 1
                    and not any(k in g for g in expected)
                    and all(tuple(sorted((k, v))) in proofs for v in group)
                ):
                    group.add(k)
            expected.add(frozenset(group))
        for order in list(permutations(range(5)))[::11]:
            random.shuffle(proofs)
            members = [dc.Member(rows[i]) for i in order]
            excluded = auditor._excluded_pairs(members)
            edges = [
                dc._Edge(order.index(i), order.index(j), "identical_audio")
                for i, j in proofs
                if tuple(sorted((order.index(i), order.index(j)))) not in excluded
            ]
            groups, _ = auditor._components(members, edges, excluded)
            assert {frozenset(order[i] for i in indexes) for indexes, _ in groups} == expected


def test_kept_path_preview_execution_and_undo(library):  # noqa: F811
    service, music = library
    paths = _files(music, 4)
    _scan(service, music)
    before = {p: p.read_bytes() for p in paths}
    options = dict(paths=paths, synchronize_plex=False)
    preview = service.preview_duplicate_copies_removal
    preview(**options)  # Warm the header cache so both documents have the same read counts.
    old = preview(**options)
    assert preview(**options, kept_paths=[]) == old
    with pytest.raises(ValueError):
        service.execute_duplicate_copies_removal(
            **options, kept_paths=[paths[0]], confirmation_id=old["confirmation_id"]
        )
    for p in paths:
        plan = preview(**options, kept_paths=[p])
        assert plan["confirmation_id"] != old["confirmation_id"]
        assert str(p) not in plan["groups"][0]["remove_paths"]
    assert preview(**options, kept_paths=paths)["left_out_groups"]
    assert not preview(**options, kept_paths=paths)["confirmation_id"]
    keep = paths[1:3]
    plan = preview(**options, kept_paths=keep)
    assert plan["changed_groups"] and plan["files_removed"] == 1
    removed = plan["groups"][0]["remove_paths"]
    execute = service.execute_duplicate_copies_removal
    for wrong in [[], paths[1:2], paths[2:]]:
        with pytest.raises(ValueError):
            execute(**options, kept_paths=wrong, confirmation_id=plan["confirmation_id"])
    assert all(p.exists() for p in paths)
    done = execute(**options, kept_paths=keep[::-1], confirmation_id=plan["confirmation_id"])
    assert [str(p) for p in paths if not p.exists()] == removed
    service.restore_duplicate_copies(done["run_id"])
    assert {p: p.read_bytes() for p in paths} == before


def _remove(service, paths, **options):
    options |= dict(paths=paths, synchronize_plex=False)
    plan = service.preview_duplicate_copies_removal(**options)
    return service.execute_duplicate_copies_removal(
        confirmation_id=plan["confirmation_id"], **options
    )


def test_a_kept_copy_stays_apart_from_one_that_undo_brings_back(library):  # noqa: F811
    """The choice was saved for the copies that stayed. Undo brought the third one back, and as
    soon as that one was the only other copy, the kept one was listed for removal again."""
    service, music = library
    first, second, held = paths = _files(music, 3)
    _scan(service, music)
    going = service.duplicate_exclusion_evidence(paths=[second])
    done = _remove(service, paths, kept_paths=[held])
    assert [p.exists() for p in paths] == [True, False, True]
    saved = service.remember_duplicate_exclusion(paths=[first, held], kept_paths=[held], gone=going)
    assert saved["created"] and saved["kept_paths"] == [str(held)]
    service.restore_duplicate_copies(done["run_id"])
    (item,) = _copies(_audit(service))
    assert {m["path"] for m in item["members"]} == {str(first), str(second)}
    _remove(service, [first, second], keep={item["group_id"]: second})
    assert [p.exists() for p in paths] == [False, True, True]
    assert not _copies(_audit(service))
    plan = service.preview_duplicate_copies_removal(paths=[second, held], synchronize_plex=False)
    assert not plan["confirmation_id"]


def test_the_choice_of_a_large_group_can_name_every_copy_that_went(library):  # noqa: F811
    service, music = library
    paths = _files(music, 33)
    _scan(service, music)
    going = service.duplicate_exclusion_evidence(paths=paths[1:-1])
    _remove(service, paths, kept_paths=paths[-1:])
    saved = service.remember_duplicate_exclusion(
        paths=[paths[0], paths[-1]], kept_paths=paths[-1:], gone=going
    )
    assert len(saved["paths"]) == 33
    assert len(DuplicateExclusionStore(service.session_factory).snapshot()) == 32


def test_a_page_of_saved_choices_reads_the_table_once(library):  # noqa: F811
    """With 10,000 pairs a page took 0.24 s and not 0.01 s, and a search reads many pages."""
    service, _music = library
    store = DuplicateExclusionStore(service.session_factory)
    copies = [ExcludedCopy(f"C:/Music/{i}.mp3", 1, "a" * 64, i + 1) for i in range(60)]
    for i in range(0, 40, 2):
        store.remember(copies[i], copies[i + 1])
    for i in range(0, 60, 3):
        store.remember_group(copies[i : i + 3], {i + 1})
    asked = []
    engine = service.session_factory.kw["bind"]
    event.listen(engine, "before_cursor_execute", lambda *a: asked.append((a[2], a[3])))
    first, total = store.listing(limit=25, offset=0)
    second, _ = store.listing(limit=25, offset=25)
    assert total == 40 and len({entry.document()["id"] for entry in first + second}) == 40
    assert {len(entry.document()["paths"]) for entry in first + second} == {2, 3}
    for statement, values in [it for it in asked if "WITH page" in it[0]]:
        with engine.connect() as database:
            plan = database.exec_driver_sql("EXPLAIN QUERY PLAN " + statement, values)
            steps = [str(row[3]) for row in plan]
        assert sum(step.startswith("SCAN") and "page" not in step for step in steps) == 1, steps


def test_a_saved_pair_leaves_the_other_groups_as_they_were(library):  # noqa: F811
    """Three rips where the first and the last match only through the second. A saved pair of two
    other files in the same comparison left the third rip out."""
    service, music = library
    paths = _files(music, 6)
    _scan(service, music)
    rows = sorted(dc.load_rows(service.session_factory, paths=paths), key=lambda r: r.path)
    members = [dc.Member(row) for row in rows]
    chain = [dc._Edge(0, 1, "matching_fingerprint", 0.01), dc._Edge(1, 2, "matching_fingerprint")]
    kept = [dc._Edge(3, 5, "identical_audio"), dc._Edge(4, 5, "identical_audio")]
    for saved in (False, True):
        if saved:
            service.remember_duplicate_exclusion(paths=paths[3:5])
        auditor = dc.DuplicateCopiesAuditor(
            service.session_factory,
            dc.AuditSettings(),
            exclusions=DuplicateExclusionStore(service.session_factory).snapshot(),
        )
        groups, _ = auditor._components(members, chain + kept, auditor._excluded_pairs(members))
        assert ([0, 1, 2], "matching_fingerprint") in groups
        assert len(groups) == (1 if saved else 2)


def test_bulk_skips_changed_groups(library):  # noqa: F811
    service, music = library
    first, second = _files(music, 3), _files(music, 3, 2)
    _scan(service, music)
    preview = service.preview_duplicate_copies_batches
    plan = preview(first + second, synchronize_plex=False, kept_paths=first[1:])
    assert plan["left_out_groups"][0]["reason"]
    assert plan["files_removed"] == 2
    execute = service.execute_duplicate_copies_batches
    args = dict(confirmation_id=plan["confirmation_id"], synchronize_plex=False)
    batches = plan["batches"]
    with pytest.raises(ValueError):
        execute(
            [dict(batches[0], paths=[*batches[0]["paths"], str(music / "extra.mp3")])],
            kept_paths=first[1:],
            **args,
        )
    for wrong in [[], first[:1], first[1:2]]:
        with pytest.raises(ValueError):
            execute(plan["batches"], kept_paths=wrong, **args)
    assert all(p.exists() for p in first + second)
    run = execute(plan["batches"], kept_paths=first[1:], **args)
    assert run["files_removed"] == 2
    assert all(p.exists() for p in first)
    assert sum(p.exists() for p in second) == 1
    assert {str(p) for p in second if not p.exists()} == set(plan["remove_paths"])
    runs = [run["batch_run_id"]]
    restore = service.preview_recovery_restore(run_ids=runs)
    service.execute_recovery_restore(run_ids=runs, confirmation_id=restore["confirmation_id"])
    assert all(p.exists() for p in first + second)


def test_interfaces(library, monkeypatch, capsys):  # noqa: F811
    service, music = library
    files = _files(music, 3)
    _scan(service, music)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: service.paths))
    server = create_mcp_server(service)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        for name in ["remove.preview", "remove.batches.preview", "exclusions.remember"]:
            op = "library.duplicates." + name
            args = {"paths": list(map(str, files)), "kept_paths": [str(files[1])]}
            if name != "exclusions.remember":
                args["synchronize_plex"] = False
            service.invoke(op, args)
            expected = service.invoke(op, args)
            http = client.post("/v1/" + op.replace(".", "/"), json=args, headers=HEADERS)
            assert http.status_code == 200
            result = _tool(server, op.replace(".", "_"), args)
            capsys.readouterr()
            assert main(["automation", "call", op, "--input", json.dumps(args)]) == 0
            cli = json.loads(capsys.readouterr().out)
            for key in (
                ["id", "paths", "kept_paths"]
                if "remember" in op
                else ["confirmation_id", "left_out_groups", "changed_groups"]
            ):
                assert http.json()[key] == expected[key] == result[key] == cli[key]
            wrong = {**args, "kept_paths": [str(music / "Other.mp3")]}
            with pytest.raises(ValueError):
                service.invoke(op, wrong)
            assert (
                client.post("/v1/" + op.replace(".", "/"), json=wrong, headers=HEADERS).status_code
                == 400
            )


def test_whole_album(library):  # noqa: F811
    service, music = library
    from tests.unit.automation.test_v0766_duplicate_whole_albums import _album

    first = _album(music / "Main Library")
    second = _album(music / "Other")
    _scan(service, music)
    paths = first + second
    for preview in [
        service.preview_duplicate_copies_removal,
        service.preview_duplicate_copies_batches,
    ]:
        plan = preview(paths=paths, kept_paths=[second[1]], synchronize_plex=False)
        assert not plan["confirmation_id"] and len(plan["left_out_groups"]) == len(first)
    service.remember_duplicate_exclusion(paths=[first[0], second[0]], kept_paths=[second[0]])
    plan = service.preview_duplicate_copies_removal(paths=paths, synchronize_plex=False)
    assert not plan["confirmation_id"]


def test_identical_fingerprint_cannot_rejoin_a_saved_pair(shelf):  # noqa: F811
    paths = shelf.of[SONGS[1]]
    choice = shelf.chosen(SONGS[1])
    before = shelf.preview(choice)
    assert before["confirmation_id"]
    shelf.service.remember_duplicate_exclusion(paths=paths[:2])
    after = shelf.preview(choice)
    assert after["chosen_refused"] and not after["confirmation_id"]
    with pytest.raises(ValueError):
        shelf.service.execute_duplicate_copies_removal(
            paths=(),
            chosen=[choice],
            confirmation_id=before["confirmation_id"],
            synchronize_plex=False,
        )
    assert all(p.exists() for p in paths)


def test_keeps_are_bounded_per_group(library):  # noqa: F811
    service, music = library
    first, second = _files(music, 31), _files(music, 3, 2)
    _scan(service, music)
    paths = first + second
    for preview in [
        service.preview_duplicate_copies_removal,
        service.preview_duplicate_copies_batches,
    ]:
        for invalid in [first, [first[0], first[0]], [music / "outside.mp3"]]:
            with pytest.raises(ValueError):
                preview(paths=paths, kept_paths=invalid, synchronize_plex=False)
        plan = preview(paths=paths, kept_paths=[*first[:30], second[1]], synchronize_plex=False)
        assert plan["left_out_groups"] or plan["changed_groups"]
