"""A large Library is counted by its names, and the list of a check is sorted out only once."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event, func, insert, select
from tests.sound_workshop import Workshop, open_workshop

from beatneat.automation import sound_operations
from beatneat.automation.sound_operations import SoundRequest, SoundWorkshop
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel

LOUD = {"step": "loudness", "target_lufs": -18}
FLAC = {"step": "save"}
LIBRARY = {"library": True}
# Songs, a hidden one, one that waits for a scan, and what is no song at all.
NAMES = (
    *("one.mp3", "two.MP3", "three.flac", "four.FLAC", "five.m4a", "six..ogg", "a.b.wma"),
    *(".seven.mp3", "eight.txt", "nine", "ten."),
)


@pytest.fixture
def workshop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Workshop]:
    with open_workshop(tmp_path, monkeypatch) as found:
        found.album(-30, -31)
        _add(found, [found.folder / "Names" / name for name in NAMES])
        _add(found, [found.folder / "gone.mp3"], status="unavailable")
        _add(found, [Path(f"{found.folder} elsewhere") / "out.mp3", found.folder.parent / "x.mp3"])
        yield found


def _add(workshop: Workshop, paths: list[Path], **changes: Any) -> None:
    """Records like that of a scanned song, without a file."""

    table = InventoryRecordModel.__table__
    with workshop.service.session_factory.begin() as session:
        row = session.execute(select(table).where(table.c.filename == "01.wav")).mappings().one()
        known = {name: value for name, value in row.items() if name != "id"}
        session.execute(
            insert(table),
            [
                known
                | {"path": str(path), "normalized_path": normalize_path(path)}
                | {"filename": path.name, "album": f"Album of {path.name}", **changes}
                for path in paths
            ],
        )


def _find(workshop: Workshop, scope: dict[str, Any], *steps: dict[str, Any]) -> tuple[Any, Any]:
    """What the workshop finds in this scope, and what every tool that converts finds in it."""

    of = SoundWorkshop(workshop.service)
    wanted = workshop.request(*(steps or (LOUD, FLAC)), scope=scope, place="beside")
    request = SoundRequest.model_validate(wanted["request"])
    settings = workshop.service._settings()
    # The roots of this test are its own: the folder of the songs, and one next to it.
    choice = of._ready(request, settings).choice
    return (
        of._candidates(request, settings, choice),
        list(of.conversions._candidates(of._as_conversion(request), settings)),
    )


@pytest.mark.parametrize("suffixes", [(), ("mp3",), (".FLAC", "m4a")])
def test_the_whole_library_has_the_same_songs_as_before(
    workshop: Workshop, suffixes: tuple[str, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    scope = LIBRARY | {"suffixes": suffixes}
    found, every = _find(workshop, scope)
    names = {one.path.name for one in found.listed}
    assert found.listed == every and found.total == found.count == len(every)
    assert not names & {".seven.mp3", "eight.txt", "nine", "ten.", "gone.mp3"}
    assert {"one.mp3", "two.MP3"} <= names or suffixes == (".FLAC", "m4a")
    # The kinds that nobody chose are counted too: the page offers them.
    kinds = Counter(one.path.suffix.casefold() for one in _find(workshop, LIBRARY)[1])
    assert found.kinds == kinds and {".mp3", ".flac", ".m4a", ".ogg", ".wav"} <= set(kinds)
    # Of too many the first is enough: it says where the new files go.
    monkeypatch.setattr(sound_operations, "MAX_SOUND_SONGS", 1)
    found, _every = _find(workshop, scope)
    assert (found.listed, found.count, found.total) == (every[:1], len(every), len(every))
    assert found.kinds == kinds


def test_songs_that_have_the_format_already_are_only_counted_when_they_are_many(
    workshop: Workshop, monkeypatch: pytest.MonkeyPatch
) -> None:
    found, every = _find(workshop, LIBRARY, FLAC)
    has_it = [one for one in every if one.path.suffix.casefold() == ".flac"]
    others = [one for one in every if one not in has_it]
    assert {one.path.name for one in has_it} >= {"three.flac", "four.FLAC"}
    assert found.listed == [*others, *has_it] and found.same_format == len(has_it)
    monkeypatch.setattr(sound_operations, "MAX_SOUND_SONGS", len(others))
    found, _every = _find(workshop, LIBRARY, FLAC)
    assert found.listed == others and found.count == len(others)
    assert (found.total, found.only_counted) == (len(every), len(has_it))


def test_a_plan_of_a_large_library_builds_no_list_of_it(
    workshop: Workshop, monkeypatch: pytest.MonkeyPatch
) -> None:
    built = []
    real = sound_operations.ConversionCandidate
    monkeypatch.setattr(
        sound_operations, "ConversionCandidate", lambda *of: built.append(of) or real(*of)
    )
    monkeypatch.setattr(sound_operations, "MAX_SOUND_SONGS", 3)
    whole = workshop.plan(LOUD, FLAC, scope=LIBRARY)
    with workshop.service.session_factory() as session:
        known = session.scalar(select(func.count()).select_from(InventoryRecordModel))
    assert 9 < whole["total"] == whole["potential_count"] < known
    assert whole["blocked"] == sound_operations.TOO_MANY
    assert len(built) == 1


def test_the_names_of_chosen_songs_are_read_together(workshop: Workshop) -> None:
    paths = [workshop.folder / "Names" / f"{number}.mp3" for number in range(900)]
    _add(workshop, paths[:850])
    statements: list[str] = []
    engine = workshop.service.session_factory.kw["bind"]

    def count(_connection: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        if "inventory_records" in statement:
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", count)
    try:
        found, _every = _find(workshop, {"paths": [str(path) for path in paths]})
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert [one.path for one in found.listed] == paths
    assert found.listed[0].album == "Album of 0.mp3" and found.listed[849].artist == "Band"
    assert found.listed[850].album is None
    assert len(statements) <= 6  # twice three: this test asks for the plain list too


def test_a_list_is_sorted_out_once_until_a_write_changes_it(
    workshop: Workshop, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(SoundWorkshop, "_whole_album", lambda _self, _settings: lambda *_: None)
    run = workshop.check(LOUD, {"step": "limiter"}, place="replace")
    run_id = run["run_id"]
    sorted_out = []
    real = sound_operations._Groups.of
    monkeypatch.setattr(
        sound_operations._Groups, "of", lambda songs: sorted_out.append(1) or real(songs)
    )
    for status in (None, "ready", "held", None):
        listed = workshop.rows(run_id, status=status, limit=1)
        assert listed["counts"]["ready"] == 2
        assert listed["total"] == {None: 2, "ready": 2, "held": 0}[status]
    assert sorted_out == []  # the end of the check counted them, and nothing came since
    first = workshop.rows(run_id)["items"][0]
    done = workshop.write(run_id, {first["path"]: first["change"]})
    assert done["result"]["counts"]["written"] == 1
    listed = workshop.rows(run_id)
    assert listed["counts"] == {"ready": 1, "copy": 0, "unneeded": 1, "held": 0, "refused": 0}
    assert listed["items"][0]["reason"] == "It is written."
    again = len(sorted_out)
    assert again and workshop.rows(run_id, status="unneeded")["total"] == 1
    assert len(sorted_out) == again
