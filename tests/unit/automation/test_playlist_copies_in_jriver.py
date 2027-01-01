"""0.9.12: copies of playlists in JRiver that BeatNeat renews by itself: how much it asks JRiver,
what an Undo does and says, and what the list of copies tells. Made-up songs and the fake server."""

from __future__ import annotations

import json
import threading
import time
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from tests.fake_mcws import FakeMCWS
from tests.unit.automation import test_playlist_jriver_copies as in_jriver
from tests.unit.automation.test_playlist_nightly_copies import _open_night

from beatneat.application import playlist_copy_memory as memory
from beatneat.application import playlist_nightly_copies as nightly
from beatneat.application.jriver_follow_up import GONE_ENTRY
from beatneat.application.playlist_contract import PlaylistControls
from beatneat.application.playlist_copies import PlaylistCopies
from beatneat.application.playlist_jriver_copies import (
    CHANGED_SINCE,
    NOTHING_DONE,
    WRITTEN_AGAIN,
)
from beatneat.automation.playlist_arrange_operations import playlist_arranger
from beatneat.automation.playlist_nightly_operations import RENEW, nightly_copies, tick
from beatneat.automation.service import AutomationService

pytestmark = [pytest.mark.allow_loopback, pytest.mark.usefixtures("jriver_verified_fake_build")]
service, fake, music, keys = in_jriver.service, in_jriver.fake, in_jriver.music, in_jriver.keys

COPIES, NAMES = "library.playlists.copies.", in_jriver.NAMES


def _many(fake: FakeMCWS, count: int, *, album: int = 1, start: int = 0) -> list[str]:
    """Songs that JRiver lists, ``album`` of them in each folder."""

    names = [f"By/A{n // album:05}/S{n:06}.mp3" for n in range(start, start + count)]
    fake.add_many("M:\\Music\\" + name.replace("/", "\\") for name in names)
    return names


def _source(music: Path, names: Any) -> None:
    (music / "Drive.m3u8").write_text("".join(f"{name}\n" for name in names), "utf-8")


def _ticked(service: AutomationService, fake: FakeMCWS, music: Path, name: str = "Drive") -> int:
    """A copy in JRiver that is renewed every night."""

    listed = fake.add_playlist(name)
    done = in_jriver._write(service, in_jriver._look(service, music, name=name))
    assert done["status"] == "applied"
    (copy,) = [row for row in _list(service)["copies"] if row["name"] == name]
    _set(service, copy["copy_id"])
    return listed


def _set(service: AutomationService, copy_id: str, on: bool = True) -> None:
    service.invoke(COPIES + "set", {"copy_id": copy_id, "every_night": on})


def _jriver(
    service: AutomationService,
    fake: FakeMCWS,
    music: Path,
    *,
    more: Sequence[dict[str, str]] = (),
    **other: Any,
) -> None:
    """The JRiver of Settings, as in the fixture but for ``other``."""

    mappings = [{"local_root": str(music), "server_root": r"M:\Music"}, *more]
    known = {"enabled": True, "url": fake.url, "mappings": mappings, **other}
    service.update_settings({"media_server_jriver": known})


def _list(service: AutomationService) -> dict[str, Any]:
    result: dict[str, Any] = service.invoke(COPIES + "list", {})
    return result


def _night(service: AutomationService) -> dict[str, Any]:
    (row,) = service.invoke(RENEW, {})["copies"]
    return dict(row["last"])


def _asked(fake: FakeMCWS) -> Counter[str]:
    """The questions JRiver got since the last time."""

    found = Counter(path.removeprefix("/MCWS/v1/") for path, _values in fake.requests)
    fake.requests.clear()
    return found


# ---- how much JRiver is asked --------------------------------------------------------------------
def test_a_night_asks_only_for_what_changed(
    service: AutomationService,
    fake: FakeMCWS,
    music: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    names = _many(fake, 60)
    _source(music, names)
    listed = _ticked(service, fake, music)
    whole = list(fake.playlists[listed].keys)
    _asked(fake)
    assert _night(service)["status"] == "current"
    assert _asked(fake)["Files/Search"] <= 1  # the library's proof, and no song
    # A song in the middle goes, and one comes in at its place.
    (new,) = _many(fake, 1, start=60)
    _source(music, [*names[:30], new, *names[31:]])
    assert _night(service)["status"] == "renewed"
    assert _asked(fake)["Files/Search"] <= 6
    assert fake.playlists[listed].keys == [*whole[:30], 61, *whole[31:]]

    # Once a week it asks for all of them again.
    later = datetime.now(UTC) + memory.FULL_LOOK + timedelta(hours=1)

    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> Any:
            return later

    monkeypatch.setattr("beatneat.application.playlist_jriver_copies.datetime", Clock)
    assert _night(service)["status"] == "current"
    assert _asked(fake)["Files/Search"] >= 60
    assert _night(service)["status"] == "current"
    assert _asked(fake)["Files/Search"] <= 1


def test_a_night_asks_again_when_the_folders_of_settings_change(
    service: AutomationService, fake: FakeMCWS, music: Path
) -> None:
    names = _many(fake, 20)
    _source(music, names)
    _ticked(service, fake, music)
    _jriver(
        service, fake, music, more=[{"local_root": str(music / "Else"), "server_root": r"N:\Else"}]
    )
    _asked(fake)
    assert _night(service)["status"] == "current"
    assert _asked(fake)["Files/Search"] >= 20


def test_a_song_that_waits_is_the_only_one_asked_for_again(
    service: AutomationService, fake: FakeMCWS, music: Path
) -> None:
    names = _many(fake, 40)
    _source(music, names)
    listed = _ticked(service, fake, music)
    whole = list(fake.playlists[listed].keys)
    _source(music, ["Else/Renamed.mp3", *names[1:]])
    assert _night(service)["code"] == "songs_not_listed"
    _asked(fake)
    kept = _night(service)
    assert (kept["status"], kept["songs"]) == ("kept", ["Renamed"])
    assert _asked(fake)["Files/Search"] <= 3 and fake.playlists[listed].keys == whole
    fake.rename(whole[0], "M:\\Music\\Else\\Renamed.mp3")
    assert _night(service)["status"] == "current" and fake.playlists[listed].keys == whole


@pytest.mark.parametrize("album", [1, 10])
def test_undo_asks_once_for_each_song_or_folder(
    service: AutomationService, fake: FakeMCWS, music: Path, album: int
) -> None:
    old = _many(fake, 100, album=album)
    _source(music, old)
    listed = _ticked(service, fake, music)
    whole = list(fake.playlists[listed].keys)
    _source(music, _many(fake, 100, album=album, start=100))
    change = _night(service)["change_id"]
    _asked(fake)
    assert in_jriver._undo(service, change)["status"] == "undone"
    assert fake.playlists[listed].keys == whole
    asked = _asked(fake)
    assert asked["Files/Search"] <= 100 // album + 3 and asked["File/GetInfo"] == 0


def test_undo_says_how_far_it_is_and_can_be_stopped(
    service: AutomationService, fake: FakeMCWS, music: Path
) -> None:
    _source(music, _many(fake, 30))
    listed = _ticked(service, fake, music)
    _source(music, _many(fake, 30, start=30))
    change = _night(service)["change_id"]
    now, seen = list(fake.playlists[listed].keys), []
    arranger = playlist_arranger(service, "library.playlists.arrange.undo")
    stop = PlaylistControls(
        position=lambda done, total, words: seen.append((done, total, words)),
        is_cancelled=lambda: len(seen) >= 10,
    )
    ended = arranger.settle(change, "undo", stop)
    assert (ended["status"], ended["message"]) == ("stopped", NOTHING_DONE)
    assert fake.playlists[listed].keys == now
    assert seen[-1][:2] == (9, 30) and "old songs" in seen[-1][2]
    assert in_jriver._undo(service, change)["status"] == "undone"


# ---- what an Undo refuses, and why ---------------------------------------------------------------
def test_undo_of_an_older_night_says_that_beatneat_wrote_it_again(
    service: AutomationService, fake: FakeMCWS, music: Path, keys: dict[str, int]
) -> None:
    listed = _ticked(service, fake, music)
    changes = []
    for names in (NAMES[:2], NAMES[1:3], NAMES[:2]):  # the third is the first list again
        in_jriver._playlist(music, names)
        changes.append(_night(service)["change_id"])
    now = list(fake.playlists[listed].keys)
    for old in changes[:2]:
        late = in_jriver._undo(service, old)
        assert (late["status"], late["message"]) == ("refused", WRITTEN_AGAIN)
        assert fake.playlists[listed].keys == now
    # The newest first gives back each list.
    for change, names in zip(reversed(changes), (NAMES[1:3], NAMES[:2], NAMES), strict=True):
        assert in_jriver._undo(service, change)["status"] == "undone"
        assert fake.playlists[listed].keys == [keys[name] for name in names]


def test_undo_refuses_a_changed_list_and_a_song_that_left_the_library(
    service: AutomationService, fake: FakeMCWS, music: Path, keys: dict[str, int]
) -> None:
    listed = _ticked(service, fake, music)
    in_jriver._playlist(music, NAMES[1:3])
    change = _night(service)["change_id"]
    now = list(fake.playlists[listed].keys)
    fake.playlists[listed].keys = now[::-1]
    late = in_jriver._undo(service, change)
    assert (late["status"], late["message"]) == ("refused", CHANGED_SINCE)
    fake.playlists[listed].keys = list(now)
    fake.remove(keys[NAMES[0]])
    late = in_jriver._undo(service, change)
    assert (late["status"], late["message"]) == ("refused", GONE_ENTRY)
    assert fake.playlists[listed].keys == now


def test_undo_finds_a_song_that_has_another_file_name_now(
    service: AutomationService, fake: FakeMCWS, music: Path, keys: dict[str, int]
) -> None:
    listed = _ticked(service, fake, music)
    in_jriver._playlist(music, NAMES[1:3])
    change = _night(service)["change_id"]
    fake.rename(keys[NAMES[0]], "M:\\Music\\Jazz\\Renamed.flac")
    assert in_jriver._undo(service, change)["status"] == "undone"
    assert fake.playlists[listed].keys == [keys[name] for name in NAMES]


# ---- the choice ----------------------------------------------------------------------------------
def test_a_choice_taken_back_during_the_search_stops_that_copy_only(
    service: AutomationService, fake: FakeMCWS, music: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(nightly, "_LOOK_AGAIN", 0.0)
    _source(music, _many(fake, 20))
    first, second = (_ticked(service, fake, music, name) for name in ("Alley", "Road"))
    before = list(fake.playlists[first].keys)
    (alley, _road) = _list(service)["copies"]
    _source(music, _many(fake, 20, start=20))
    seen: list[str] = []

    def position(_done: int, _total: int, words: str) -> None:
        seen.append(words)
        if len(seen) == 8:
            _set(service, alley["copy_id"], False)

    result = nightly_copies(service, RENEW).renew(None, PlaylistControls(position=position))
    assert [row["name"] for row in result["copies"]] == ["Road"] and not result["stopped"]
    assert fake.playlists[first].keys == before and fake.playlists[second].keys != before
    assert sum("Alley" in words for words in seen) < 12


def test_a_choice_taken_back_just_before_the_write_counts(
    service: AutomationService, fake: FakeMCWS, music: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _source(music, _many(fake, 3))
    listed = _ticked(service, fake, music)
    before = list(fake.playlists[listed].keys)
    (copy,) = _list(service)["copies"]
    _source(music, _many(fake, 3, start=3))
    plain = PlaylistCopies.preview

    def then_off(*values: Any, **more: Any) -> dict[str, Any]:
        row = plain(*values, **more)
        _set(service, copy["copy_id"], False)
        return row

    monkeypatch.setattr(PlaylistCopies, "preview", then_off)
    result = service.invoke(RENEW, {})
    assert result["copies"] == [] and result["stopped"] is False
    assert fake.playlists[listed].keys == before


def test_the_choice_ends_with_the_only_copy(
    service: AutomationService, fake: FakeMCWS, music: Path, keys: dict[str, int]
) -> None:
    _ticked(service, fake, music)
    (copy,) = _list(service)["copies"]
    assert in_jriver._undo(service, copy["change_id"])["status"] == "undone"
    found = _list(service)
    assert found["copies"] == [] and found["next_at"] is None
    now = _open_night(service)
    assert tick(service, now=now)["status"] == "off"
    # Copied again, it is a new copy, and nothing is ticked at first.
    done = in_jriver._write(service, in_jriver._look(service, music))
    assert done["status"] == "applied"
    (again,) = _list(service)["copies"]
    assert again["copy_id"] == copy["copy_id"] and again["every_night"] is False


def test_the_choice_ends_with_the_only_copy_even_when_it_is_made_again_at_once(
    service: AutomationService, fake: FakeMCWS, music: Path, keys: dict[str, int]
) -> None:
    _ticked(service, fake, music)
    (copy,) = _list(service)["copies"]
    in_jriver._undo(service, copy["change_id"])
    in_jriver._write(service, in_jriver._look(service, music))
    assert _list(service)["copies"][0]["every_night"] is False


@pytest.mark.parametrize("change", ["off", "address"])
def test_a_ticked_copy_stays_on_the_page_when_settings_have_another_jriver(
    service: AutomationService, fake: FakeMCWS, music: Path, keys: dict[str, int], change: str
) -> None:
    listed = _ticked(service, fake, music)
    (copy,) = _list(service)["copies"]
    before = list(fake.playlists[listed].keys)
    in_jriver._playlist(music, NAMES[:2])
    if change == "off":
        _jriver(service, fake, music, enabled=False)
    else:
        _jriver(service, fake, music, url=fake.url.replace("127.0.0.1", "localhost"))
    found = _list(service)
    (row,) = found["copies"]
    assert (row["copy_id"], row["every_night"]) == (copy["copy_id"], True)
    code = "copy_off" if change == "off" else "copy_elsewhere"
    assert row["blocked"]["code"] == code and "JRiver" in row["blocked"]["reason"]
    assert found["next_at"] is None  # no night can do anything about it
    assert tick(service, now=_open_night(service))["status"] == "off"
    kept = _night(service)
    assert (kept["status"], kept["code"]) == ("kept", code)
    assert fake.playlists[listed].keys == before
    # The old Settings again, and it goes on.
    _jriver(service, fake, music)
    (row,) = _list(service)["copies"]
    assert row["blocked"] is None and row["every_night"] is True
    assert _night(service)["status"] == "renewed"
    # It can be taken back on such a day too.
    _jriver(service, fake, music, enabled=False)
    _set(service, copy["copy_id"], False)
    assert _list(service)["copies"] == []


def test_two_renewals_at_once_do_the_work_once(
    service: AutomationService, fake: FakeMCWS, music: Path, keys: dict[str, int]
) -> None:
    listed = _ticked(service, fake, music)
    in_jriver._playlist(music, NAMES[:2])
    fake.delay_seconds = 0.02
    ended: list[dict[str, Any]] = []
    threads = [
        threading.Thread(target=lambda: ended.append(_night(service))) for _number in range(3)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(last["status"] for last in ended) == ["current", "current", "renewed"]
    assert fake.playlists[listed].keys == [keys[name] for name in NAMES[:2]]


def test_a_renewal_that_waits_for_another_can_be_stopped(
    service: AutomationService, fake: FakeMCWS, music: Path, keys: dict[str, int]
) -> None:
    _ticked(service, fake, music)
    said: list[str] = []
    controls = PlaylistControls(progress=said.append, is_cancelled=lambda: bool(said))
    with nightly._RENEWING:
        ended = nightly_copies(service, RENEW).renew(None, controls)
    assert ended["stopped"] is True and ended["copies"] == [] and "already" in said[0]


# ---- a copy that was cut off ---------------------------------------------------------------------
@pytest.mark.parametrize("choice", ["continue", "put_back"])
def test_a_copy_cut_off_while_it_was_filled_says_so_in_the_list(
    service: AutomationService,
    fake: FakeMCWS,
    music: Path,
    keys: dict[str, int],
    monkeypatch: pytest.MonkeyPatch,
    choice: str,
) -> None:
    listed = _ticked(service, fake, music)
    assert _list(service)["copies"][0]["open"] is None
    in_jriver._playlist(music, NAMES[:2])
    fake.drop_after_changes = fake.changes + 1

    def killed(*_values: Any, **_more: Any) -> None:
        raise SystemExit

    with monkeypatch.context() as patched:
        patched.setattr(nightly.NightlyCopies, "_keep", killed)
        with pytest.raises(SystemExit):
            service.invoke(RENEW, {})
    fake.wait_closed()
    fake.drop_after_changes = None
    fake.reopen()
    (row,) = _list(service)["copies"]
    assert row["last"] is None and row["open"]["state"] == "open"
    assert row["open"]["choices"] == ["continue", "put_back"]
    assert "stopped while it was filling" in row["open"]["message"]
    asked = {"change_id": row["open"]["change_id"], "choice": choice}
    ended = service.invoke("library.playlists.arrange.resolve", asked)
    assert ended["status"] == ("applied" if choice == "continue" else "undone")
    wanted = NAMES[:2] if choice == "continue" else NAMES
    assert fake.playlists[listed].keys == [keys[name] for name in wanted]
    (row,) = _list(service)["copies"]
    assert row["open"] is None and row["every_night"] is True


# ---- the list ------------------------------------------------------------------------------------
def _nights(service: AutomationService, playlists: int, nights: int) -> None:
    """The journal after ``nights`` renewals of ``playlists`` copies, from the only one there."""

    with service.session_factory.begin() as session:
        found = session.execute(
            text("SELECT * FROM media_server_follow_up_events ORDER BY sequence")
        ).mappings()
        rows = [{name: row[name] for name in row if name != "sequence"} for row in found]
        first = rows[0]["follow_up_id"]
        names = list(rows[0])
        put = text(
            f"INSERT INTO media_server_follow_up_events ({', '.join(names)}) "
            f"VALUES ({', '.join(':' + name for name in names)})"
        )
        more = []
        for _night_number in range(nights):
            for number in range(playlists):
                new = uuid4().hex
                for row in rows:
                    values = {n: new if v == first else v for n, v in row.items()}
                    if "event_id" in values:
                        values["event_id"] = uuid4().hex
                    document = json.loads(row["payload_document"])
                    details = document.get("details", document)
                    if "playlist_id" in details:
                        details["playlist_id"] = 5000 + number
                        details["playlist"] = f"file:C:\\Made\\List {number}.m3u8"
                    values["payload_document"] = json.dumps(document)
                    more.append(values)
        session.execute(put, more)


def test_the_list_is_quick_after_a_month_of_nights(
    service: AutomationService, fake: FakeMCWS, music: Path
) -> None:
    _source(music, _many(fake, 500, album=10))
    fake.add_playlist("Drive")
    in_jriver._write(service, in_jriver._look(service, music))
    _nights(service, 199, 30)
    took = []
    for _try in range(3):
        began = time.perf_counter()
        found = _list(service)
        took.append(time.perf_counter() - began)
    assert len(found["copies"]) == 200
    assert min(took) < 0.25, took
