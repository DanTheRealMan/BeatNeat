"""0.9.9: Kodi's cached pictures on every device, while one of them is in another state.

What one device can't show never hides the others, and is never taken for "Kodi keeps no picture":
each device that wasn't looked at is named with its reason.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from tests.fake_kodi import FakeKodi
from tests.unit.application.test_kodi_library import Setup, _setup

from beatneat.application import kodi_library

pytestmark = pytest.mark.allow_loopback


@pytest.fixture
def two(tmp_path: Path) -> Iterator[tuple[Setup, list[FakeKodi]]]:
    """Two devices that keep the picture of one folder; the first is "Living room"."""

    fakes = [FakeKodi().start(), FakeKodi().start()]
    setup = _setup(tmp_path, fakes)
    folder = setup.local / "A"
    folder.mkdir(parents=True)
    (folder / "folder.jpg").write_bytes(b"picture")
    try:
        yield setup, fakes
    finally:
        for fake in fakes:
            fake.close()
        setup.engine.dispose()


def _off(setup: Setup, fake: FakeKodi, at: int) -> None:
    fake.close()


def _password(setup: Setup, fake: FakeKodi, at: int) -> None:
    fake.users = {"kodi": "another"}


def _newer(setup: Setup, fake: FakeKodi, at: int) -> None:
    fake.interface, fake.version = (14, 0, 0), (23, 0)


def _no_address(setup: Setup, fake: FakeKodi, at: int) -> None:
    setup.values["media_server_kodi"][at]["url"] = ""


def _no_mapping(setup: Setup, fake: FakeKodi, at: int) -> None:
    setup.values["media_server_kodi"][at]["mappings"] = []


def _other_share(setup: Setup, fake: FakeKodi, at: int) -> None:
    setup.values["media_server_kodi"][at]["mappings"] = [
        {"local_root": str(setup.local.parent / "Other"), "server_root": "smb://nas/Other"}
    ]


STATES: list[tuple[str, Callable[[Setup, FakeKodi, int], None]]] = [
    ("not_answering", _off),
    ("credential_rejected", _password),
    ("version_not_tested", _newer),
    ("not_configured", _no_address),
    ("not_configured", _no_mapping),
    ("not_mapped", _other_share),
]
IDS = ["off", "password", "newer", "no-address", "no-mapping", "other-share"]


@pytest.mark.parametrize("at", [0, 1], ids=["first", "last"])
@pytest.mark.parametrize("kept", [True, False], ids=["picture", "none"])
@pytest.mark.parametrize(("reason", "put"), STATES, ids=IDS)
def test_the_device_in_another_state_is_named_and_the_other_one_is_read(
    two: tuple[Setup, list[FakeKodi]],
    reason: str,
    put: Callable[[Setup, FakeKodi, int], None],
    kept: bool,
    at: int,
) -> None:
    setup, fakes = two
    if kept:
        for fake in fakes:
            fake.cache(setup.server_path("A", "folder.jpg"))
    names = ["Living room", "Bedroom"]
    put(setup, fakes[at], at)
    found = setup.library.preview_covers(str(setup.local / "A"))
    assert found["status"] == ("ready" if kept else "nothing_cached")
    assert [line["device"] for line in found["lines"]] == ([names[1 - at]] if kept else [])
    (left,) = found["not_checked"]
    assert (left["device"], left["reason"]) == (names[at], reason)
    assert left["message"] and names[at] in found["message"]
    if not kept:
        assert "where BeatNeat looked" in found["headline"], "one of two devices is no all-clear"
        return
    done = setup.library.refresh_covers(found["confirmation_id"])
    assert (done["status"], done["removed"]) == ("completed", 1)


@pytest.mark.parametrize(("reason", "put"), STATES, ids=IDS)
def test_nothing_was_checked_when_no_device_could_be_read(
    two: tuple[Setup, list[FakeKodi]],
    reason: str,
    put: Callable[[Setup, FakeKodi, int], None],
) -> None:
    setup, fakes = two
    for at, fake in enumerate(fakes):
        put(setup, fake, at)
    found = setup.library.preview_covers(str(setup.local / "A"))
    assert found["status"] == (
        "not_answering" if reason in {"not_answering", "credential_rejected"} else "not_checked"
    )
    assert "Living room" in found["message"] and "Bedroom" in found["message"]
    assert [item["reason"] for item in found["not_checked"]] == [reason, reason]
    assert "confirmation_id" not in found


def test_a_folder_with_more_files_than_are_looked_at_says_so(
    two: tuple[Setup, list[FakeKodi]], monkeypatch: pytest.MonkeyPatch
) -> None:
    setup, _fakes = two
    monkeypatch.setattr(kodi_library, "_COVER_FILES_LIMIT", 2)
    setup.inventory(*(("A", f"{n}.mp3") for n in range(3)))
    found = setup.library.preview_covers(str(setup.local / "A"), "Bedroom")
    (left,) = found["not_checked"]
    assert (left["reason"], left["limit"], left["count"]) == ("too_many_files", 2, 3)
    assert found["status"] == "nothing_cached" and "where BeatNeat looked" in found["headline"]


def test_a_folder_that_cannot_be_read_here_says_so(two: tuple[Setup, list[FakeKodi]]) -> None:
    """The share is off here: its songs are known, the pictures in the folder aren't."""

    setup, _fakes = two
    setup.inventory(("B", "1.mp3"))
    found = setup.library.preview_covers(str(setup.local / "B"))
    assert [(item["device"], item["reason"]) for item in found["not_checked"]] == [
        ("", "folder_unread")
    ]
    assert found["status"] == "nothing_cached" and "where BeatNeat looked" in found["headline"]


def test_a_device_that_goes_off_during_the_refresh_does_not_stop_the_others(
    two: tuple[Setup, list[FakeKodi]],
) -> None:
    setup, fakes = two
    for fake in fakes:
        fake.cache(setup.server_path("A", "folder.jpg"))
    found = setup.library.preview_covers(str(setup.local / "A"))
    assert found["count"] == 2 and found["not_checked"] == []
    fakes[0].close()
    done = setup.library.refresh_covers(found["confirmation_id"])
    assert (done["status"], done["done_count"], done["removed"]) == ("stopped", 1, 1)
    assert "Living room" in done["message"] and "Bedroom" not in done["message"]
