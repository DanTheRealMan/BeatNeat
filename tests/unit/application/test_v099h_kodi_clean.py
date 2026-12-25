"""0.9.9 (review of the Media servers page): Kodi's Clean while a share is off, its numbers above
5,000 songs, one Kodi of several that is off, and a refused password."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.fake_kodi import FakeKodi
from tests.unit.application.test_kodi_library import SERVER_ROOT, Setup, _setup

pytestmark = pytest.mark.allow_loopback


@pytest.fixture
def fake() -> Iterator[FakeKodi]:
    server = FakeKodi().start()
    server.library.sources = [SERVER_ROOT + "/"]
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def setup(tmp_path: Path, fake: FakeKodi) -> Iterator[Setup]:
    built = _setup(tmp_path, [fake])
    try:
        yield built
    finally:
        built.engine.dispose()


def _songs(setup: Setup, fake: FakeKodi, folder: str, there: int, gone: int) -> None:
    """Songs that Kodi lists in ``folder``: these many on disk, then these many gone."""

    names = [f"{n:05}.mp3" for n in range(there + gone)]
    fake.library.add_many([setup.server_path(folder, name) for name in names])
    setup.files.update(setup.local_path(folder, name) for name in names[:there])
    for name in names[there:]:
        fake.library.disk.pop(setup.server_path(folder, name))


@pytest.mark.parametrize(
    "sources",
    [
        [SERVER_ROOT + "/"],
        [],
        ["smb://NAS.local/Music/"],
        ["smb://nas/"],
        ["\\\\nas\\Music\\"],
        ["smb://NAS.local/"],
    ],
    ids=["same", "none", "another-host-name", "one-level-up", "windows-share", "both"],
)
def test_an_empty_mount_point_never_offers_its_songs(
    setup: Setup, fake: FakeKodi, sources: list[str]
) -> None:
    """The folder is there and its disk is not: however Kodi spells its source, every song of the
    share looks gone, and a Clean would forget them all."""

    fake.library.sources = sources
    _songs(setup, fake, "A", 0, 10)
    refused = setup.library.preview_clean(every_song=True)
    assert refused["status"] == "refused", refused.get("count")
    assert "10 songs" in refused["message"] and "on disk here" in refused["message"]
    assert len(refused["reasons"]) == 1  # said once, whether the source or the folder told
    assert "confirmation_id" not in refused
    assert fake.cleans == 0


@pytest.mark.parametrize("sources", [["smb://nas/"], [SERVER_ROOT + "/"], []])
def test_the_second_of_two_shares_is_looked_at_on_its_own(
    setup: Setup, fake: FakeKodi, sources: list[str]
) -> None:
    """One share answers and the other is an empty mount point: the first one's songs say
    nothing about the second."""

    other = setup.local.parent / "Classical"
    setup.values["media_server_kodi"][0]["mappings"].append(
        {"local_root": str(other), "server_root": "smb://nas/Classical"}
    )
    setup.folders.add(str(other))
    fake.library.sources = sources
    _songs(setup, fake, "A", 5, 0)
    fake.library.add_many([f"smb://nas/Classical/{n}.flac" for n in range(8)])
    refused = setup.library.preview_clean(every_song=True)
    assert refused["status"] == "refused"
    assert [str(other) in reason for reason in refused["reasons"]] == [True]
    warnings = setup.library.check()["warnings"]
    assert any(str(other) in text and "Clean stays refused" in text for text in warnings)


def test_a_share_with_hardly_any_song_left_on_it_counts_as_off(
    setup: Setup, fake: FakeKodi
) -> None:
    """More than half of the songs and at least 20 are missing: a few leftover files under a
    mount point don't make a share."""

    _songs(setup, fake, "A", 3, 30)
    refused = setup.library.preview_clean()
    assert refused["status"] == "refused"
    assert "only 3 of its 33 songs are on disk here" in refused["message"]


@pytest.mark.parametrize(("there", "gone"), [(1, 10), (30, 30), (40, 25)])
def test_songs_a_person_removed_are_still_offered(
    setup: Setup, fake: FakeKodi, there: int, gone: int
) -> None:
    _songs(setup, fake, "A", there, gone)
    ready = setup.library.preview_clean(every_song=True)
    assert (ready["status"], ready["count"]) == ("ready", gone)


def test_a_share_that_went_off_after_the_check_stops_the_clean(
    setup: Setup, fake: FakeKodi
) -> None:
    fake.library.sources = []
    _songs(setup, fake, "A", 40, 2)
    ready = setup.library.preview_clean()
    setup.files.clear()
    refused = setup.library.clean(ready["confirmation_id"])
    assert refused["status"] == "refused" and "on disk here" in refused["message"]
    assert fake.cleans == 0


def test_a_clean_of_more_than_5000_songs_counts_them_all(setup: Setup, fake: FakeKodi) -> None:
    _songs(setup, fake, "A", 5_200, 5_100)
    ready = setup.library.preview_clean(every_song=True)
    assert (ready["count"], len(ready["lines"])) == (5_100, 5_100)
    done = setup.library.clean(ready["confirmation_id"])
    assert (done["status"], done["removed"], done["kept"], done["beyond_preview"]) == (
        "completed",
        5_100,
        0,
        0,
    )
    assert done["message"].startswith("Kodi's Clean removed 5,100 songs.")
    assert len(fake.library.songs) == 5_200


def test_a_large_clean_that_was_paused_still_counts_them_all(setup: Setup, fake: FakeKodi) -> None:
    """Paused after Kodi cleaned: Continue knows every song that was sent, from the journal."""

    _songs(setup, fake, "A", 5_200, 5_100)
    ready = setup.library.preview_clean()
    stopped = setup.library.clean(
        ready["confirmation_id"], is_cancelled=lambda: fake.cleans > 0 and not fake.scanning
    )
    assert stopped["status"] == "stopped" and fake.cleans == 1
    done = setup.library.clean(ready["confirmation_id"])
    assert (done["status"], done["removed"], done["beyond_preview"]) == ("completed", 5_100, 0)
    assert fake.cleans == 1  # never sent twice


def test_songs_that_stayed_are_counted_in_a_large_clean(
    setup: Setup, fake: FakeKodi, monkeypatch: pytest.MonkeyPatch
) -> None:
    _songs(setup, fake, "A", 700, 600)
    ready = setup.library.preview_clean()
    back = [setup.server_path("A", f"{n:05}.mp3") for n in range(700, 710)]
    clean = fake.library.clean

    def some_came_back() -> list[int]:
        fake.library.disk.update({name: {} for name in back})
        return clean()

    monkeypatch.setattr(fake.library, "clean", some_came_back)
    done = setup.library.clean(ready["confirmation_id"])
    assert (done["status"], done["removed"], done["kept"], done["beyond_preview"]) == (
        "partial",
        590,
        10,
        0,
    )


def _two(tmp_path: Path) -> tuple[Setup, list[FakeKodi]]:
    fakes = [FakeKodi().start(), FakeKodi().start()]
    setup = _setup(tmp_path, fakes)
    folder = setup.local / "A"
    folder.mkdir(parents=True)
    (folder / "folder.jpg").write_bytes(b"picture")
    for fake in fakes:
        fake.cache(setup.server_path("A", "folder.jpg"))
    return setup, fakes


def test_one_kodi_that_is_off_leaves_the_others_pictures(tmp_path: Path) -> None:
    setup, fakes = _two(tmp_path)
    try:
        fakes[0].close()  # the first one: what comes after it is still read
        found = setup.library.preview_covers(str(setup.local / "A"))
        assert found["status"] == "ready"
        assert [line["device"] for line in found["lines"]] == ["Bedroom"]
        (off,) = found["not_checked"]
        assert off["device"] == "Living room" and off["message"]
        assert "Living room" in found["message"]
        # What was found can be dropped while the other one is still off.
        done = setup.library.refresh_covers(found["confirmation_id"])
        assert (done["status"], done["removed"]) == ("completed", 1)
        fakes[1].close()
        nobody = setup.library.preview_covers(str(setup.local / "A"))
        assert nobody["status"] == "not_answering"
        assert "Living room" in nobody["message"] and "Bedroom" in nobody["message"]
    finally:
        for fake in fakes:
            fake.close()
        setup.engine.dispose()


def test_a_refused_password_is_named_as_the_reason(setup: Setup, fake: FakeKodi) -> None:
    _songs(setup, fake, "A", 1, 1)
    setup.local.mkdir()
    (setup.local / "folder.jpg").write_bytes(b"picture")
    fake.users = {"kodi": "another"}
    results: list[dict[str, Any]] = [
        setup.library.preview_clean(),
        setup.library.preview_covers(str(setup.local), "Kodi"),
    ]
    for result in results:
        assert result["status"] == "not_answering"
        assert result["reason"] == "credential_rejected"
        assert "refused the web-server user or password" in result["message"]
    fake.close()
    assert "reason" not in setup.library.preview_clean()
