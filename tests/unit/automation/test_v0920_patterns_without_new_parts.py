"""A pattern without the parts of 0.9.2 names every song as 0.9.1 does, path by path.

``look_alike_folders_0_9_1.json`` holds what 0.9.1 itself did with these random libraries: this
very file ran in its source tree with ``record`` in place of the comparison. The songs lie in
folders that look like an album's, such as "Coastlines (1969)", "Rock/The Alders/Coastlines" or
"The Alders - Coastlines", and beside albums with nearly the same title. Apply, Bulk Apply, Full
Auto and Rename move them. Every title, artist and folder here is invented."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

import pytest
from tests.naming_fixtures import NamedLibrary, named_library
from tests.unit.automation.test_v0920_album_folders_everywhere import _full_auto

from beatneat.application.filename_rename import FilenameRenameError

GOLDEN = Path(__file__).parents[2] / "fixtures" / "naming" / "look_alike_folders_0_9_1.json"
PATTERNS = (
    "{album_artist}/{album}/{disc_track} - {title}.mp3",
    "{artist}/{album}/{title}.mp3",
    "{album_artist} - {album}/{disc_track} - {title}.mp3",
    "{album}/{artist} - {title}.mp3",
    "{title} - {artist}.mp3",
)
FOLDERS = (
    "{a} - {t} (1969)", "{a} - {t}", "Incoming/{a} - {t}", "{a}/{a} - {t} (1969)", "{t}",
    "1969 - {a} - {t}", "Folk/{a}/{t}", "Metal/{a}/{t}", "{a}/{t} (Live)", "{a}/{t} Live",
    "{a}/{t} (1969) [FLAC]", "{a}/{t} - Copy", "{a}/{t} (1)", "{a}/{t} (1975)", "{a}/{t} (1969)",
    "{a}/{t} (Remastered 2009)", "{a}/{t} (Rock)", "{a}/{t} (Soundtrack)", "{a}/{t} Christmas",
    "{a}/[1969] {t}", "{a}/1969 - {t}", "{a}/- {t} -", "{a}/{t}/{t}", "{a}/1969/{t}", "A/{a}/{t}",
    "Various Artists/{t}", "{a}/{t} (1969)/CD1", "{a}/{t}/CD1", "{a}/{t}", "0-9/{a}/{t}",
)  # fmt: skip
PAIRS = (
    ("Coastlines Christmas", "Coastlines"), ("Greatest Hits 1990", "Greatest Hits"),
    ("Harbour (1975)", "Harbour"), ("Piers Live", "Piers"), ("Ferry Soundtrack", "Ferry"),
    ("The Alders - Tides", "Tides"), ("1975 - Quay", "Quay"), ("Jetty (Instrumental)", "Jetty"),
    ("Anchor Blues", "Anchor"), ("Lighthouse Keepers Songs Two", "Lighthouse Keepers Songs"),
)  # fmt: skip
ARTISTS = ("The Alders", "Alma", "Bert")


def moved_by(
    library: NamedLibrary, seed: int, monkeypatch: pytest.MonkeyPatch
) -> list[dict[str, Any]]:
    """What every step of one random library does: the songs that move, and Rename's previews."""

    chance = random.Random(seed)
    library.service.update_settings({"naming_template": PATTERNS[seed % len(PATTERNS)]})
    titles = [*PAIRS[seed % len(PAIRS)], chance.choice(chance.choice(PAIRS))]
    places: dict[str, Path] = {}
    for number in range(1, 9):
        artist, title = chance.choice(ARTISTS[: seed % 3 + 1]), chance.choice(titles)
        folder = chance.choice(FOLDERS).format(a=artist, t=title)
        name = f"Song {number}"
        places[name] = library.song(
            f"{folder}/{number}.mp3",
            title=name,
            track=number,
            artist=artist,
            album_artist=chance.choice((None, artist, artist)),
            album=title,
            year=chance.choice((None, "1969", "1975", "1990")),
            genre=chance.choice((None, "Folk", "Rock")),
        )
    steps: list[dict[str, Any]] = [{name: library.below(path) for name, path in places.items()}]

    def approved(some: list[str]) -> dict[Path, str]:
        return {
            places[name]: library.approve(
                places[name],
                date=chance.choice((None, "1969", "1975")),
                genre=chance.choice((None, "Folk")),
                # Research corrects the album of a song now and then.
                **({"album": chance.choice(titles)} if chance.random() < 0.3 else {}),
            )
            for name in some
        }

    def look(**more: Any) -> None:
        after = {
            str(library.service.get_inventory(path)["title"]): path
            for path in library.root.rglob("*.mp3")
        }
        moved = {name: path for name, path in sorted(after.items()) if path != places[name]}
        places.update(moved)
        steps.append({**{name: library.below(path) for name, path in moved.items()}, **more})

    names = list(places)
    for name in chance.sample(names, 2):
        for path, candidate in approved([name]).items():
            library.apply(path, candidate)
        look()
    bulk = [
        {"path": str(path), "candidate_id": candidate}
        for path, candidate in approved(chance.sample(names, 3)).items()
    ]
    preview = library.service.preview_bulk_review_apply(bulk)
    library.service.execute_bulk_review_apply(
        bulk,
        confirmation_id=str(preview["confirmation_id"]),
        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
    )
    look()
    with monkeypatch.context() as patched:
        _full_auto(library, approved(chance.sample(names, 3)), patched)
    look()
    for count in (3, len(names), len(names)):
        try:
            renamed = library.rename([places[name] for name in chance.sample(names, count)])
        except FilenameRenameError as error:  # what 0.9.1 refuses is refused
            look(refused=str(error))
        else:
            look(kept=[kept["message"] for kept in renamed.get("kept_album_folders", [])])
    return steps


SEEDS = range(20)
# 0.9.1 refused a whole Rename when songs of another album came into a folder that its songs and
# its cover leave. It goes now, so the steps after it start from other folders.
GOES_NOW = "The folder gained audio before its images moved."


@pytest.mark.parametrize("seed", SEEDS)
def test_every_path_is_the_one_of_0_9_1(
    seed: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import album_name_parts

    def never(*_args: object) -> None:
        raise AssertionError("This pattern asks what album the song is in.")

    monkeypatch.setattr(album_name_parts, "_AlbumNamer", never)
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    with named_library(tmp_path) as library:
        steps = moved_by(library, seed, monkeypatch)
    same = next(
        (at for at, step in enumerate(golden[seed]) if GOES_NOW in step.get("refused", "")),
        len(golden[seed]),
    )
    assert steps[:same] == golden[seed][:same]
    assert all("refused" not in step for step in steps[same:])


def test_the_libraries_reach_every_look_alike_and_pattern() -> None:
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert len(golden) == len(SEEDS)
    text = json.dumps(golden)
    for part in ("Christmas", "(Live)", "Greatest Hits 1990", "Harbour (1975)", "1969 - ", "/CD1"):
        assert part in text
