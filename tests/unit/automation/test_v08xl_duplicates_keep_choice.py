"""0.8.10: a duplicate removal can keep the copy the user chose (``keep``).

``library.duplicates.remove.preview`` and ``.execute`` take ``keep``: a group id of the plan
mapped to the copy the user keeps instead of the ranked one. Every other named copy of the group is
removed in its favour, and the reviewed-tags carry, the user-data carry (Plex rating, plays,
collections, labels, file rating frames) and the playlist successors are planned for the chosen
copy, bound into the confirmation and journaled with ``duplicate_kept_by`` "you". Without
``keep`` everything is as before (``kept_by`` "ranking"). With one copy per format class (the
per-format-class rule) the choice replaces only the kept copy of its own class: the other
class's kept copy stays kept, and a choice in a class that kept nothing is kept in addition.
Synthetic MPEG and FLAC files, a temporary database and the in-process fake Plex of the 0.7.98
tests; no Plex is contacted.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0761_duplicate_copies import _fingerprint, _flac, _mp3
from tests.unit.automation.test_v0798a_duplicate_user_data import _events, _Library, make_library

from beatneat.application.duplicate_copies import (
    KEEP_CHOICE_ALBUM_CODE,
    AuditSettings,
    DuplicateCopiesAuditor,
    TagHistory,
    candidate_clusters,
    load_rows,
    run_audit,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Library]:
    yield from make_library(tmp_path, monkeypatch)


def _group_id(plan: dict[str, Any]) -> str:
    (group,) = plan["groups"]
    return str(group["group_id"])


def test_the_default_is_unchanged_and_names_the_ranking(library: _Library) -> None:
    audit = library.service.audit_duplicate_copies(statuses=["copies"])
    (item,) = audit["items"]
    assert item["kept_by"] == "ranking" and item["kept_path"] == str(library.kept)

    plan = library.preview()
    (group,) = plan["groups"]
    assert group["kept_by"] == "ranking" and group["kept_path"] == str(library.kept)

    result = library.remove()

    assert result["status"] == "completed", result
    (outcome,) = result["groups"]
    assert outcome["kept_by"] == "ranking"
    details = next(
        item for item in _events(library.service) if item["path"] == str(library.removed)
    )
    assert details["duplicate_kept_by"] == "ranking"
    assert details["duplicate_kept_path"] == str(library.kept)


def test_a_chosen_copy_is_kept_and_receives_the_removed_copys_user_data(
    library: _Library,
) -> None:
    # The ranked copy (Main Library, Plex item 101) has user data of its own now.
    library.plex.set_user("101", userRating=6.0, viewCount=3, collection=["Mornings"])
    ranked = library.preview()
    group_id = _group_id(ranked)
    keep = {group_id: library.removed}

    plan = library.service.preview_duplicate_copies_removal(
        paths=library.paths, synchronize_plex=False, keep=keep
    )

    (group,) = plan["groups"]
    assert group["kept_by"] == "you"
    assert group["kept_path"] == str(library.removed)
    assert group["remove_paths"] == [str(library.kept)]
    assert group["kept_because"] == "You chose this copy."
    assert plan["confirmation_id"] and plan["confirmation_id"] != ranked["confirmation_id"]
    (carry,) = plan["user_data_carries"]
    assert carry["target_path"] == str(library.removed)
    assert carry["removed_paths"] == [str(library.kept)]
    assert carry["plex"]["plays_to_add"] == 3
    assert carry["plex"]["tags_to_add"]["collection"] == ["Mornings"]
    assert library.plex.writes() == []  # the preview changes nothing

    # The ranked plan's confirmation does not authorize the chosen copy, nor the other way.
    with pytest.raises(ValueError, match="changed since the preview"):
        library.service.execute_duplicate_copies_removal(
            paths=library.paths,
            confirmation_id=str(ranked["confirmation_id"]),
            synchronize_plex=False,
            keep=keep,
        )
    with pytest.raises(ValueError, match="changed since the preview"):
        library.service.execute_duplicate_copies_removal(
            paths=library.paths,
            confirmation_id=str(plan["confirmation_id"]),
            synchronize_plex=False,
        )

    result = library.service.execute_duplicate_copies_removal(
        paths=library.paths,
        confirmation_id=str(plan["confirmation_id"]),
        synchronize_plex=False,
        keep=keep,
    )

    assert result["status"] == "completed", result
    (outcome,) = result["groups"]
    assert outcome["kept_by"] == "you" and outcome["kept_path"] == str(library.removed)
    assert library.removed.is_file() and not library.kept.exists()
    chosen = library.plex.user["104"]
    assert chosen["viewCount"] == 10  # its own 7 plays and the removed copy's 3
    assert "Mornings" in chosen["tags"]["collection"]
    details = next(item for item in _events(library.service) if item["path"] == str(library.kept))
    assert details["duplicate_kept_by"] == "you"
    assert details["duplicate_kept_path"] == str(library.removed)
    assert details["duplicate_playlist_target"] == str(library.removed)

    restored = library.service.restore_duplicate_copies(str(result["run_id"]))

    assert restored["restored_count"] == 1 and library.kept.is_file()
    assert library.plex.user["104"]["viewCount"] == 7


def test_a_choice_outside_its_group_or_of_an_unknown_group_refuses_the_preview(
    library: _Library, tmp_path: Path
) -> None:
    group_id = _group_id(library.preview())
    service = library.service

    with pytest.raises(ValueError, match="not one of the named paths"):
        service.preview_duplicate_copies_removal(
            paths=library.paths, keep={group_id: tmp_path / "elsewhere.mp3"}
        )
    with pytest.raises(ValueError, match="do not form"):
        service.preview_duplicate_copies_removal(
            paths=library.paths, keep={"dup-00000000000000000000": library.removed}
        )
    with pytest.raises(ValueError, match="group ids"):
        service.preview_duplicate_copies_removal(
            paths=library.paths, keep={"not-a-group": library.removed}
        )


def test_a_file_of_another_group_is_outside_the_chosen_group(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = _make(tmp_path / "Music")
    try:
        service.update_settings({"backup_directory": str(tmp_path / "backups")})
        service.add_root(music)
        first = _mp3(music / "A" / "Love Shack.mp3", title="Love Shack", marker=b"LOVE")
        shutil.copy2(first, music / "A" / "Love Shack-Copy(1).mp3")
        second = _mp3(music / "B" / "Roam.mp3", title="Roam", marker=b"ROAM")
        shutil.copy2(second, music / "B" / "Roam-Copy(1).mp3")
        service.scan(roots=[music])
        paths = [
            first,
            music / "A" / "Love Shack-Copy(1).mp3",
            second,
            music / "B" / "Roam-Copy(1).mp3",
        ]
        plan = service.preview_duplicate_copies_removal(paths=paths, synchronize_plex=False)
        love = next(group for group in plan["groups"] if "Love Shack" in group["kept_path"])

        with pytest.raises(ValueError, match="outside the group"):
            service.preview_duplicate_copies_removal(
                paths=paths, synchronize_plex=False, keep={str(love["group_id"]): second}
            )
    finally:
        service.close()


def _make(folder: Path) -> Path:
    folder.mkdir(parents=True)
    return folder


def test_a_group_the_whole_album_rule_decided_refuses_a_chosen_copy(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = _make(tmp_path / "Music")
    try:
        service.add_root(music)
        kept = _mp3(music / "Main Library" / "Love Shack.mp3", title="Love Shack")
        copy = music / "Main Library" / "Love Shack-Copy(1).mp3"
        shutil.copy2(kept, copy)
        service.scan(roots=[music])
        factory = service.session_factory
        settings = AuditSettings.from_user_settings(service._settings())
        auditor = DuplicateCopiesAuditor(factory, settings, history=TagHistory(factory))
        clusters = candidate_clusters(load_rows(factory), tolerance=settings.tolerance)
        (item,) = run_audit(auditor, clusters).items

        def kept() -> list[tuple[str, bool]]:
            return [
                (member.row.path, bool(member.ranked and member.ranked.kept))
                for member in item.members
            ]

        before = kept()
        item.album_rule = "whole_album"

        assert auditor.keep_chosen(item, str(copy)) == KEEP_CHOICE_ALBUM_CODE
        assert kept() == before
        assert item.kept_by == "ranking"
        with pytest.raises(ValueError, match="not a file of its group"):
            auditor.keep_chosen(item, str(music / "other.mp3"))
    finally:
        service.close()


@pytest.mark.allow_loopback
def test_every_interface_takes_the_choice(library: _Library) -> None:
    import anyio
    from fastapi.testclient import TestClient

    from beatneat.automation.api import create_api_app
    from beatneat.automation.mcp_server import create_mcp_server

    service = library.service
    group_id = _group_id(library.preview())
    paths = [str(path) for path in library.paths]
    keep = {group_id: str(library.removed)}

    direct = service.preview_duplicate_copies_removal(
        paths=library.paths, keep={group_id: library.removed}
    )
    generic = service.invoke("library.duplicates.remove.preview", {"paths": paths, "keep": keep})
    with TestClient(create_api_app(service, api_token="test-token")) as client:
        headers = {"Authorization": "Bearer test-token"}
        http = client.post(
            "/v1/library/duplicates/remove/preview",
            json={"paths": paths, "keep": keep},
            headers=headers,
        ).json()
        refused = client.post(
            "/v1/library/duplicates/remove/preview",
            json={"paths": paths, "keep": {"dup-00000000000000000000": paths[1]}},
            headers=headers,
        )
    server = create_mcp_server(service)

    async def call() -> Any:
        return await server.call_tool(
            "library_duplicates_remove_preview", {"paths": paths, "keep": keep}
        )

    mcp = anyio.run(call)

    assert direct["groups"][0]["kept_by"] == "you"
    assert generic["confirmation_id"] == direct["confirmation_id"]
    assert http["confirmation_id"] == direct["confirmation_id"]
    assert refused.status_code == 400
    assert str(direct["confirmation_id"]) in json.dumps(mcp.structured_content or {}, default=str)
    with pytest.raises(ValueError, match='"keep" must be an object'):
        service.invoke("library.duplicates.remove.preview", {"paths": paths, "keep": ["x"]})
    catalog = {item["name"]: item for item in service.capabilities()["operations"]}
    assert "`keep`" in catalog["library.duplicates.remove.preview"]["summary"]
    assert "duplicate_kept_by" in catalog["library.duplicates.remove.execute"]["summary"]


# -- one copy per format class --------------------------------------------------------------------


class _Classes:
    """Two lossless and two lossy copies of one song. The ranking keeps FLAC ``a`` (the
    preferred folder) and MP3 ``b`` (320 kbps, the best lossy copy); ``c`` (FLAC, the iPod
    backup) and ``d`` (MP3, 128 kbps) are removable."""

    def __init__(self, service: AutomationService, music: Path) -> None:
        self.service = service
        self.a = _flac(music / "Main Library" / "B-52s" / "Love Shack.flac")
        self.c = _flac(music / "Device Copies" / "iPod-1" / "Love Shack.flac", genre="Pop")
        self.b = _mp3(
            music / "Main Library" / "B-52s" / "Love Shack.mp3", title="Love Shack", kbps=320
        )
        self.d = _mp3(music / "Loose" / "Love Shack.mp3", title="Love Shack", kbps=128)
        self.paths = [self.a, self.b, self.c, self.d]
        service.scan(roots=[music])
        _fingerprint(service, self.paths, "c" * 64)

    def preview(self, **options: Any) -> dict[str, Any]:
        return self.service.preview_duplicate_copies_removal(
            paths=self.paths, synchronize_plex=False, **options
        )


@pytest.fixture
def classes(tmp_path: Path) -> Iterator[_Classes]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = _make(tmp_path / "Music")
    try:
        service.update_settings(
            {
                "backup_directory": str(tmp_path / "backups"),
                "duplicate_copies_location_priority": [
                    str(music / "Main Library"),
                    "*",
                    str(music / "Device Copies"),
                ],
            }
        )
        service.add_root(music)
        yield _Classes(service, music)
    finally:
        service.close()


def _kept(group: dict[str, Any]) -> set[str]:
    return {str(member["path"]) for member in group["members"] if member["kept"]}


def _removed(group: dict[str, Any]) -> set[str]:
    return {str(path) for path in group["remove_paths"]}


def test_the_ranking_keeps_one_copy_of_each_format_class(classes: _Classes) -> None:
    (group,) = classes.preview()["groups"]

    assert group["kept_by"] == "ranking"
    assert _kept(group) == {str(classes.a), str(classes.b)}
    assert _removed(group) == {str(classes.c), str(classes.d)}


def test_a_chosen_copy_replaces_only_the_kept_copy_of_its_own_class(classes: _Classes) -> None:
    group_id = _group_id(classes.preview())

    plan = classes.preview(keep={group_id: classes.c})

    (group,) = plan["groups"]
    # FLAC c replaces FLAC a; MP3 b stays kept as the best MP3 copy and d still goes for it.
    assert group["kept_by"] == "you" and group["kept_path"] == str(classes.c)
    assert _kept(group) == {str(classes.c), str(classes.b)}
    assert _removed(group) == {str(classes.a), str(classes.d)}
    assert group["kept_because"] == (
        "You chose this copy; Love Shack.mp3 is kept as the best MP3 copy."
    )

    result = classes.service.execute_duplicate_copies_removal(
        paths=classes.paths,
        confirmation_id=str(plan["confirmation_id"]),
        synchronize_plex=False,
        keep={group_id: classes.c},
    )

    assert result["status"] == "completed", result
    assert classes.c.is_file() and classes.b.is_file()
    assert not classes.a.exists() and not classes.d.exists()
    events = {item["path"]: item for item in _events(classes.service)}
    # Each removed copy went to the kept copy of its own class.
    assert events[str(classes.a)]["duplicate_kept_path"] == str(classes.c)
    assert events[str(classes.d)]["duplicate_kept_path"] == str(classes.b)
    assert {events[str(path)]["duplicate_kept_by"] for path in (classes.a, classes.d)} == {"you"}


def test_a_chosen_copy_of_the_other_class_keeps_the_best_lossless_copy(
    classes: _Classes,
) -> None:
    group_id = _group_id(classes.preview())

    (group,) = classes.preview(keep={group_id: classes.d})["groups"]

    assert group["kept_path"] == str(classes.d)
    assert _kept(group) == {str(classes.d), str(classes.a)}
    assert _removed(group) == {str(classes.b), str(classes.c)}
    assert group["kept_because"] == (
        "You chose this copy; Love Shack.flac is kept as the best FLAC copy."
    )


def test_choosing_a_ranked_keeper_changes_no_copy(classes: _Classes) -> None:
    group_id = _group_id(classes.preview())

    (group,) = classes.preview(keep={group_id: classes.b})["groups"]

    assert group["kept_by"] == "you" and group["kept_path"] == str(classes.b)
    assert _kept(group) == {str(classes.a), str(classes.b)}
    assert _removed(group) == {str(classes.c), str(classes.d)}


def test_unticking_a_copy_still_keeps_it_beside_the_choice(classes: _Classes) -> None:
    group_id = _group_id(classes.preview())
    # Duplicates leaves an unticked copy out of the named files; the plan's group is then a
    # subset with its own id (the preview of that subset lists it).
    named = [classes.a, classes.b, classes.c]
    subset = classes.service.preview_duplicate_copies_removal(paths=named, synchronize_plex=False)
    subset_id = _group_id(subset)
    assert subset_id != group_id

    (group,) = classes.service.preview_duplicate_copies_removal(
        paths=named, synchronize_plex=False, keep={subset_id: classes.c}
    )["groups"]

    assert _kept(group) == {str(classes.c), str(classes.b)}
    assert _removed(group) == {str(classes.a)}
    assert classes.d.is_file()


def test_with_one_copy_kept_the_choice_is_the_one_copy(classes: _Classes) -> None:
    classes.service.update_settings({"duplicate_copies_keep_per_format_class": "single_best"})
    ranked = classes.preview()
    (group,) = ranked["groups"]
    assert _kept(group) == {str(classes.a)}

    (group,) = classes.preview(keep={_group_id(ranked): classes.d})["groups"]

    assert _kept(group) == {str(classes.d)}
    assert _removed(group) == {str(classes.a), str(classes.b), str(classes.c)}
    assert group["kept_because"] == "You chose this copy."


def test_a_choice_in_a_class_that_kept_nothing_is_kept_in_addition(classes: _Classes) -> None:
    factory = classes.service.session_factory
    settings = AuditSettings.from_user_settings(classes.service._settings())
    assert settings.keep_per_format_class
    auditor = DuplicateCopiesAuditor(factory, settings, history=TagHistory(factory))
    clusters = candidate_clusters(load_rows(factory), tolerance=settings.tolerance)
    (item,) = [item for item in run_audit(auditor, clusters).items if item.status == "copies"]
    by_path = {Path(member.row.path): member for member in item.members}
    # As when every lossy copy is DRM-protected: the ranking kept no lossy copy, so MP3 b and d
    # go to FLAC a.
    for path in (classes.b, classes.d):
        member = by_path[path]
        assert member.ranked is not None
        member.ranked = replace(member.ranked, kept=False, successor=str(classes.a))

    assert auditor.keep_chosen(item, str(classes.d)) is None

    def state(path: Path) -> tuple[bool, str | None]:
        ranked = by_path[path].ranked
        assert ranked is not None
        return ranked.kept, ranked.successor

    assert state(classes.d) == (True, None)
    assert state(classes.a) == (True, None)  # the ranked FLAC copy stays kept
    assert state(classes.b) == (False, str(classes.d))
    assert state(classes.c) == (False, str(classes.a))
    assert item.kept_by == "you" and item.kept is by_path[classes.d]
    assert item.kept_because == (
        "You chose this copy; Love Shack.flac is kept as the best FLAC copy."
    )
