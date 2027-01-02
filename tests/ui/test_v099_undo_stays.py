"""0.9.9: a change whose tool says "Can be undone" has its Undo in Activity, for as long as its
backups are kept, also after a restart. One table holds every such tool, and a tool that is not in
it fails here.

Each change is made by the tool's own service, against the in-process servers of its own tests. A
new window then has to offer the Undo, and the test presses what the window shows.

A new tool with that badge: add it to ``CHANGES`` with a function that makes one real change of each
kind. Synthetic data.
"""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from shutil import copyfile
from typing import Any

import pytest
from PySide6.QtWidgets import QPushButton
from tests.sound_workshop import open_workshop
from tests.ui.test_tool_effects import _SEPARATE, ADAPTER_TYPES
from tests.unit.application.batch_runs import batch_library
from tests.unit.application.lossless_conversion_support import write_wav
from tests.unit.application.test_album_cover_plan import saved_album
from tests.unit.automation import (
    audio_trim_support,
    test_album_cover_groups,
    test_audio_leveling_operations,
    test_m3u_playlists,
    test_plex_playlist_recipes,
    test_plex_playlist_repeats,
    test_repair_files,
    test_song_artist_other_writes,
    test_v0743_folder_art_operations,
    test_v0750_release_identity,
    test_v0753_credits_repair,
    test_v0757_comment_frames,
    test_v0762_plex_artist_repair,
    test_v0770_cover_only_writes,
    test_v0789_playlist_repair,
    test_v08xd_audio_repairs,
    test_v0836lm_multi_value_genre_repair,
    test_v0863_rolled_back_approvals,
    test_v099_activity_journals,
    test_v099h_jriver_cut_off,
)
from tests.unit.automation.test_v08xc_content_mismatch_rename import (
    _aac_under_mp3,
    _service,
    needs_ffmpeg,
)
from tests.unit.automation.test_v0913_split_album_operations import one_album

import beatneat.ui
from beatneat.application.activity_feed import clear_fact_cache, read_activity
from beatneat.application.scan_service import ScanService
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.automation.service import AutomationService
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.ui import activity_wiring
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_header import MEASUREMENT_TOUCHES, PAGE_TOUCHES, UNDO_KINDS
from beatneat.ui.tool_page_view import on_new_page

pytestmark = pytest.mark.allow_loopback
verified = test_v099h_jriver_cut_off.verified
recipes = test_plex_playlist_recipes.playlist_fixture
imports = test_m3u_playlists.case
repeats = test_plex_playlist_repeats.repeat_case
copies = test_v0789_playlist_repair.library
repair = test_v099_activity_journals.repair
covers = test_v0770_cover_only_writes.seeded
songs = test_v0836lm_multi_value_genre_repair.library


@dataclass(frozen=True)
class Change:
    """A tool's change before it is written, and what it changes."""

    service: Any  # what an Undo of this window calls
    state: Callable[[], object]
    write: Callable[[], object]


class Case:
    """What a maker needs of pytest."""

    def __init__(self, request: pytest.FixtureRequest) -> None:
        self.folder: Path = request.getfixturevalue("tmp_path")
        self.patch: pytest.MonkeyPatch = request.getfixturevalue("monkeypatch")
        self.fixture = request.getfixturevalue
        self._request = request

    def keep(self, service: AutomationService) -> AutomationService:
        self.at_end(service.close)
        return service

    def at_end(self, close: Callable[[], None]) -> None:
        self._request.addfinalizer(close)

    def fresh(self, module: Any, name: str) -> None:
        """Run the autouse fixture that the other test module has for all of its tests."""

        function = getattr(module, name)
        function = getattr(function, "__wrapped__", None) or function._get_wrapped_function()
        made = function(self.patch)
        if made is not None:
            next(made)


def _files(folder: Path) -> Callable[[], dict[str, bytes]]:
    return lambda: {
        str(path.relative_to(folder)): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def _confirmed(service: Any, operation: str, arguments: dict[str, Any]) -> Any:
    ready = service.invoke(operation + ".preview", arguments)
    return service.invoke(
        operation + ".execute", {**arguments, "confirmation_id": ready["confirmation_id"]}
    )


# Files --------------------------------------------------------------------------------------------


def artist_names(case: Case) -> Change:
    seeded, service = case.fixture("songs")
    write, _undo = test_song_artist_other_writes._preview((service, seeded), "spelling", case.patch)
    return Change(service, _files(seeded.media_directory), write)


def genres(case: Case) -> Change:
    seeded, service = case.fixture("songs")
    for name in ("A1", "A2"):
        test_v0836lm_multi_value_genre_repair._copy(service, seeded, name, ["Hard Rock/Rock Music"])
    ready = service.preview_genre_repair(plan_id=service.plan_genre_repair()["plan_id"])
    return Change(
        service,
        _files(seeded.media_directory),
        lambda: service.execute_genre_repair(
            confirmation_id=ready["confirmation_id"], synchronize_plex=False
        ),
    )


def release_ids(case: Case) -> Change:
    case.fresh(test_v0750_release_identity, "_picard_seed")
    service, seeded, files = test_v0750_release_identity._written_library(
        case.folder, case.patch, "undo"
    )
    case.keep(service)
    return Change(
        service,
        _files(seeded.media_directory),
        lambda: _confirmed(service, "library.release_ids.repair", {"paths": [str(files["set"])]}),
    )


def song_credits(case: Case) -> Change:
    case.fresh(test_v0753_credits_repair, "_credited_seed")
    service, seeded, _copy = test_v0753_credits_repair._written(
        case.folder, case.patch, journal=True, copy=False
    )
    case.keep(service)
    path = test_v0753_credits_repair._current_target(service, seeded)
    return Change(
        service,
        _files(seeded.media_directory),
        lambda: _confirmed(service, "library.credits.repair", {"paths": [str(path)]}),
    )


def comment_frames(case: Case) -> Change:
    service, _seeded, path = test_v0757_comment_frames._written(case.folder, case.patch)
    case.keep(service)
    return Change(
        service,
        path.read_bytes,
        lambda: _confirmed(service, "library.comment_frames.repair", {"paths": [str(path)]}),
    )


def _other_write(case: Case, kind: str) -> Change:
    seeded, service = case.fixture("songs")
    write, _undo = test_song_artist_other_writes._preview((service, seeded), kind, case.patch)
    return Change(service, seeded.source_path.read_bytes, write)


def tempo_tags(case: Case) -> Change:
    return _other_write(case, "tempo")


def loudness_tags(case: Case) -> Change:
    return _other_write(case, "loudness")


def edited_tags(case: Case) -> Change:
    return _other_write(case, "editor")


def names_after_the_format(case: Case) -> Change:
    music = case.folder / "Music"
    paths = [
        str(_aac_under_mp3(music / "Neon Atlas" / name)) for name in ("01 Rain.mp3", "02 Road.mp3")
    ]
    service, _playlists, _synced = _service(case.folder, case.patch)
    case.keep(service)
    return Change(
        service,
        _files(music),
        lambda: _confirmed(service, "library.content_mismatch.rename", {"paths": paths}),
    )


def _measured(case: Case, tool: str) -> Change:
    """The tags of three songs, as Mood or BPM and key writes them."""

    opened = batch_library(tool, case.folder)
    library = opened.__enter__()
    case.at_end(lambda: opened.__exit__(None, None, None))
    return Change(library.service, _files(library.paths[0].parent), library.write)


def moods(case: Case) -> Change:
    return _measured(case, "mood")


def tempos(case: Case) -> Change:
    return _measured(case, "tempo_key")


def leveled(case: Case) -> Change:
    paths, song = test_audio_leveling_operations._leveling_track(case.folder)
    song.with_name("Second.flac").write_bytes(song.read_bytes())
    service = case.keep(AutomationService.open(paths))
    service.scan(roots=[song.parent])
    scope = {"paths": [str(song), str(song.with_name("Second.flac"))]}
    run = service.invoke("library.leveling.measure", {"request": {"scope": scope}})["run_id"]
    ready = service.invoke("library.leveling.preview", {"measurement_run_id": run})
    return Change(
        service,
        _files(song.parent),
        lambda: service.invoke(
            "library.leveling.execute", {"confirmation_id": ready["confirmation_id"]}
        ),
    )


def converted(case: Case) -> Change:
    seeded = seed_synthetic_uat(case.folder / "mp3-cleaner-uat-converted")
    songs = [seeded.media_directory / name for name in ("One.wav", "Two.wav")]
    for number, song in enumerate(songs):
        write_wav(song, sample_count=44_100 + number)
    service = case.keep(AutomationService.open(seeded.app_paths))
    request = {
        "scope": {"paths": [str(song) for song in songs]},
        "target": "flac",
        "location": "replace",
    }

    def write() -> None:
        ready = service.invoke("library.convert_formats.preview", {"request": request})
        service.invoke(
            "library.convert_formats.execute", {"confirmation_id": ready["confirmation_id"]}
        )

    return Change(service, _files(seeded.media_directory), write)


def sounded(case: Case) -> Change:
    """Two songs in place of their originals, by the Sound workshop."""

    opened = open_workshop(case.folder, case.patch)
    shop = opened.__enter__()
    case.at_end(lambda: opened.__exit__(None, None, None))
    for name in ("One.wav", "Two.wav"):
        shop.song(name)
    shop.scan()

    def write() -> None:
        louder = {"step": "loudness", "target_lufs": -18}
        shop.write(shop.check(louder, {"step": "limiter"}, place="replace")["run_id"])

    return Change(shop.service, _files(shop.folder), write)


def split(case: Case) -> Change:
    """An album in one file, and the big file goes to recovery, too."""

    opened = one_album(case.folder)
    album = opened.__enter__()
    case.at_end(lambda: opened.__exit__(None, None, None))
    return Change(album.service, _files(album.folder), lambda: album.split(move_original=True))


def trimmed(case: Case) -> Change:
    case.fresh(audio_trim_support, "fingerprints")
    music = case.folder / "Music"
    songs = [audio_trim_support.write_song(music, name) for name in ("One.mp3", "Two.mp3")]
    service = case.keep(audio_trim_support.open_library(case.folder))
    asked = [audio_trim_support.request(song) for song in songs]
    return Change(service, _files(music), lambda: audio_trim_support.execute(service, *asked))


def repaired(case: Case) -> Change:
    """One song that needs two repairs, and one of another format."""

    music = case.folder / "Music"
    songs = [
        test_repair_files._both(music / "Both.mp3"),
        test_repair_files.fx.stray_padding_flac(music / "Padding.flac"),
    ]
    service = case.keep(test_v08xd_audio_repairs._service(case.folder))
    paths = {"paths": [str(song) for song in songs]}
    return Change(service, _files(music), lambda: _confirmed(service, "audio.repair_files", paths))


def covers_of_songs(case: Case) -> Change:
    """Three songs with a cover each, which Activity shows as one row."""

    seeded = case.fixture("covers")
    paths = [
        seeded.values_track,
        *(
            test_v0770_cover_only_writes._add_track(
                seeded, f"{title}.mp3", album=title, album_artist="Neon Atlas", title=title
            )
            for title in ("Rain", "Road")
        ),
    ]
    image = case.folder / "reviewed.png"
    image.write_bytes(test_v0770_cover_only_writes._png("navy", size=400))
    service = case.keep(AutomationService.open(seeded.app_paths))

    def write() -> None:
        plans = [
            {
                "path": str(path),
                "confirmation_id": service.preview_cover_only(path, image_path=str(image))[
                    "confirmation_id"
                ],
            }
            for path in paths
        ]
        run = service.execute_cover_only_batch(plans, synchronize_plex=False)
        for _ in range(40):
            run = service.get_operation_run(run["run_id"], wait_seconds=0.5)
            if run["status"] == "completed":
                break
        assert run["status"] == "completed" and not run["result"].get("problems"), run

    return Change(service, _files(seeded.media_directory), write)


def one_cover(case: Case) -> Change:
    app, seed = case.fixture("songs")[::-1]
    write, _undo = test_song_artist_other_writes._preview((app, seed), "cover", case.patch)
    return Change(app, _files(seed.media_directory), write)


def folder_images(case: Case) -> Change:
    case.fresh(test_v0743_folder_art_operations, "_fresh_folder_cache")
    service, _library, folder = test_v0743_folder_art_operations._club(case.folder)
    case.keep(service)
    return Change(
        service,
        _files(folder),
        lambda: _confirmed(service, "library.folder_art.quarantine", {"folders": [str(folder)]}),
    )


def plex_sidecar(case: Case) -> Change:
    seed = seed_synthetic_uat(case.folder / "mp3-cleaner-uat-nfo")
    track = case.folder / "Library" / "Neon Atlas" / "Rain" / "01 Rain.mp3"
    track.parent.mkdir(parents=True)
    copyfile(seed.source_path, track)
    service = case.keep(AutomationService.open(seed.app_paths))
    ScanService(service.session_factory, inspector=inspect_media).scan(
        OperationScope(roots=(ScanRoot(case.folder / "Library", recursive=True),))
    )
    service.update_settings({"plex_music_nfo_enabled": True})
    ready = service.invoke("plex.nfo.preview", {"path": str(track), "kind": "album"})
    return Change(
        service,
        _files(track.parent),
        lambda: service.invoke("plex.nfo.execute", {"confirmation_id": ready["confirmation_id"]}),
    )


# Other programs -----------------------------------------------------------------------------------

ALBUM_COVERS = "media_servers.kodi.album_covers"


def _album_covers(case: Case, *, group: bool) -> Change:
    service, path, device, _data = saved_album(case.folder)
    case.keep(service)
    if group:
        tracks = test_album_cover_groups._more(service, path)
        arguments: dict[str, Any] = {"device": device, "paths": list(map(str, tracks))}
    else:
        arguments = {"device": device, "path": str(path)}
    family = ALBUM_COVERS + (".group" if group else "")
    ready = service.invoke(family + ".preview", arguments)
    return Change(
        service,
        _files(path.parent),
        lambda: service.invoke(family + ".execute", {"confirmation_id": ready["confirmation_id"]}),
    )


def kodi_cover(case: Case) -> Change:
    return _album_covers(case, group=False)


def kodi_covers(case: Case) -> Change:
    return _album_covers(case, group=True)


def kodi_playlist(case: Case) -> Change:
    """A playlist of Kodi that names a song's old place."""

    seed = seed_synthetic_uat(case.folder / "mp3-cleaner-uat-playlists")
    music, folder = seed.media_directory, case.folder / "Kodi playlists"
    folder.mkdir()
    service = case.keep(AutomationService.open(seed.app_paths))
    service.update_settings(
        {
            "backup_directory": str(seed.backup_directory),
            "media_server_kodi": [
                {
                    "enabled": True,
                    "name": "Den",
                    "mappings": [
                        {"local_root": str(music), "server_root": "smb://player.invalid/Music"}
                    ],
                    "playlist_folder": str(folder),
                }
            ],
        }
    )
    service.update_settings(
        {"path_update_mode": "standardized", "naming_template": "{artist}/{title}.mp3"}
    )
    service.scan(roots=[music])
    old = seed.source_path.relative_to(music).as_posix()
    _confirmed(service, "library.rename", {"paths": [str(seed.source_path)]})
    (folder / "Night.m3u8").write_text(
        f"#EXTM3U\nsmb://player.invalid/Music/{old}\n", encoding="utf-8"
    )
    return Change(
        service,
        _files(folder),
        lambda: _confirmed(service, "media_servers.kodi.playlists.repair", {"device": "Den"}),
    )


@dataclass(frozen=True)
class _Direct:
    """The part of the service that a tool's own tests reach without one."""

    session_factory: Any
    operations: dict[str, Callable[..., Any]]

    def invoke(self, operation: str, arguments: dict[str, Any], **_options: Any) -> Any:
        return self.operations[operation](**arguments)


def jriver_playlists(case: Case) -> Change:
    case.fixture("jriver_verified_fake_build")
    repair = case.fixture("repair")
    test_v099h_jriver_cut_off._two(repair)
    return Change(
        _Direct(
            repair.world.engine.journal._factory,
            {"media_servers.jriver.playlists.repair.undo": repair.engine.undo},
        ),
        lambda: {
            key: list(value) for key, value in test_v099h_jriver_cut_off._keys(repair).items()
        },
        lambda: test_v099h_jriver_cut_off._run(repair),
    )


def plex_artists(case: Case) -> Change:
    case.fresh(test_v0762_plex_artist_repair, "_fresh")
    service, plex, _library = test_v0762_plex_artist_repair._library(case.folder)
    case.keep(service)
    keys = ["185471", "310614"]
    ready = service.preview_plex_artist_repair(keys)
    return Change(
        service,
        lambda: {key: (plex.artists[key]["title"], plex.artists[key]["guid"]) for key in keys},
        lambda: service.execute_plex_artist_repair(keys, confirmation_id=ready["confirmation_id"]),
    )


def plex_recipe(case: Case) -> Change:
    service, plex, _settings, ids, _folder = case.fixture("recipes")
    ops = test_plex_playlist_recipes.PlexPlaylistRecipes(service)
    key = ops.save({"name": "Road Songs", "track_ids": list(ids)})["recipe_id"]
    ready = ops.preview(key)
    return Change(
        service, lambda: dict(plex.lists), lambda: ops.execute(key, ready["confirmation_id"])
    )


def m3u_import(case: Case) -> Change:
    case_ = case.fixture("imports")
    ready = case_.ops.preview(path=str(case_.source))
    return Change(
        _Direct(
            case_.service.session_factory,
            {"plex.playlists.m3u.undo": case_.ops.undo},
        ),
        lambda: list(case_.client.playlist_inventory()),
        lambda: case_.ops.execute(ready["confirmation_id"]),
    )


def removed_copies(case: Case) -> Change:
    library = case.fixture("copies")
    library.plex.add_playlist("900", "Road Songs", ["p", library.keys["mp3_copy"], "q"])
    test_v0789_playlist_repair._past_removal(library)
    return Change(
        library.service,
        lambda: [song for _entry, song in library.plex.playlists["900"]["entries"]],
        lambda: _confirmed(library.service, "plex.playlists.duplicate_removals.repair", {}),
    )


def playlist_repeats(case: Case) -> Change:
    tool, plex, _settings = case.fixture("repeats")
    test_plex_playlist_repeats._verify(tool, plex)
    confirmation = test_plex_playlist_repeats._prepare(tool)
    return Change(
        _Direct(tool.service.session_factory, {"plex.playlists.repeats.undo": tool.undo}),
        lambda: [song for _entry, song in plex.order()],
        lambda: tool.execute("10", confirmation),
    )


def lost_approvals(case: Case) -> Change:
    approvals = test_v0863_rolled_back_approvals
    service, selections = approvals._library(case.folder, "undo", 3)
    case.keep(service)
    approvals._failed_bulk_apply_as_in_0861(service, selections, case.patch, failing=2)
    return Change(
        service,
        lambda: approvals._states(service, selections),
        lambda: _confirmed(service, "review.rolled_back_approvals", {}),
    )


# Every tool whose badge says "Can be undone", and each kind of change that it makes.
CHANGES: dict[str, tuple[Callable[[Case], Change], ...]] = {
    "artist_names": (artist_names,),
    "release_ids": (release_ids,),
    "credits": (song_credits,),
    "comment_frames": (comment_frames,),
    "content_mismatch": (names_after_the_format,),
    "folder_art": (covers_of_songs, folder_images),
    "cover_only": (covers_of_songs, one_cover),
    "genres": (genres,),
    "plex_sidecars": (plex_sidecar,),
    "kodi_album_covers": (kodi_cover, kodi_covers),
    "kodi_playlists": (kodi_playlist,),
    "jriver_playlists": (jriver_playlists,),
    "plex_artists": (plex_artists,),
    # test_v0911_playlist_activity.py takes a shuffled playlist back in Activity.
    "playlists": (plex_recipe, m3u_import, removed_copies, playlist_repeats),
    "rolled_back_approvals": (lost_approvals,),
    # 0.9.10
    "repair_files": (repaired,),
    "audio_leveling": (leveled,),
    "tempo_key": (tempos,),
    "mood": (moods,),
    # 0.9.11
    "sound_workshop": (sounded,),
    "lossless": (converted,),
    "audio_trim": (trimmed,),
    # 0.9.13
    "split_album": (split,),
}
# Pages and windows without the badge. The first two are undone by the window's own Undo.
NO_BADGE: tuple[Callable[[Case], Change], ...] = (tempo_tags, loudness_tags, edited_tags)
# The pages that write their badge themselves, and the tools that open on them.
OWN_PAGES = {
    "genres_page": {"genres"},
    "plex_sidecars_page": {"plex_sidecars"},
    "plex_playlists_dialog": {"playlists"},
    "playlists_page": {"playlists"},
    "measuring_page": {"audio_leveling", "tempo_key", "mood", "sound_workshop", "lossless"},
    "audio_trim_page": {"audio_trim"},
    "split_album_page": {"split_album"},
    "look_alikes_page": {"look_alikes"},
    "decode_verify_dialog": {"decode_verify"},
}
# test_v0910w_look_alikes_undo.py makes and presses these in Activity. A file that Full decode
# check replaces from a backup is a repair of ``lossless_repairs``
# (test_v099k2_replacement_results.py).
ELSEWHERE = {"look_alikes", "decode_verify"}


def _badges(cls: Any) -> set[str]:
    class Service:
        session_factory = None  # Full file backups are on.

    tool = cls
    if isinstance(cls.__dict__.get("touches"), property):  # what a check reads from the settings
        tool = cls.__new__(cls)
        tool._keeps_backups = tool.keeps_backup = True
        tool._plex = False
    read = getattr(cls, "read_undo", None)
    return {*tool.touches, *((read(Service()),) if read else ())} & UNDO_KINDS


def _page_badges(source: str) -> set[str]:
    """Read the badges the page actually passes to its header, including shared lists."""
    badges: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.keyword) or node.arg != "touches":
            continue
        match node.value:
            case ast.Tuple(elts=items):
                badges.update(item.value for item in items if isinstance(item, ast.Constant))
            case ast.Subscript(value=ast.Name(id="PAGE_TOUCHES"), slice=ast.Constant(value=key)):
                badges.update(PAGE_TOUCHES[key])
            case ast.Name(id="MEASUREMENT_TOUCHES"):
                badges.update(MEASUREMENT_TOUCHES)
    return badges


def test_every_tool_that_can_be_undone_is_in_the_table() -> None:
    says_so = {
        key
        for key, cls in ADAPTER_TYPES.items()
        if on_new_page(cls) and _badges(cls) & {"undo", "can_undo", "some_undo"}
    }
    # "Undo on this page": Compare with a backup finds its latest restore again by itself.
    assert [
        key for key, cls in ADAPTER_TYPES.items() if on_new_page(cls) if "undo_here" in _badges(cls)
    ] == ["backup_compare"]
    pages = {}
    for path in Path(beatneat.ui.__file__).parent.glob("*_page.py"):
        pages[path.stem] = path.read_text(encoding="utf-8")
    for path in Path(beatneat.ui.__file__).parent.glob("*_dialog.py"):
        pages[path.stem] = path.read_text(encoding="utf-8")
    own = {
        name for name, source in pages.items() if _page_badges(source) & (UNDO_KINDS - {"no_undo"})
    }
    tools = set().union(*OWN_PAGES.values())
    assert own == OWN_PAGES.keys() and tools <= _SEPARATE
    assert says_so | tools == CHANGES.keys() | ELSEWHERE


# An Undo that a window or a page calls, and Activity offers in another way than by its operation.
OTHER_WAYS = {
    "review.undo": "the window's own route, for each Review write",
    "library.rename.undo": "its row says whole_rename",
    "library.duplicates.restore": "the window's own route, for each removal",
    "library.recovery.restore": "the window's own route, for each removal",
    "library.sound.undo": "Activity takes back each song by itself, as after a conversion",
    # These find what they can take back when they open, also after a restart.
    "library.recovery.restore.undo": "Compare with a backup finds its latest restore",
    "audio.repair_files.undo": "Activity takes back each repair of the song by its own operation",
    "library.lyrics.local.undo": "the lyrics window lists the exports of the song",
    "library.evidence_confidence.refit.undo": "Analytics offers it; it changes no file",
    "library.moved_folder.undo": "Music folder moved finds its latest move; it changes no file",
}


def test_every_undo_that_a_page_calls_is_activitys_too() -> None:
    """A page without a badge (Audio leveling, a trim, a repair) loses its Undo just the same."""

    called = set()
    for path in Path(beatneat.ui.__file__).parent.glob("*.py"):
        if not path.name.startswith(("messages_", "review_messages", "documentation_")):
            called |= set(
                re.findall(
                    r'"([a-z_0-9.]+\.(?:undo|restore))(?:\.preview|\.execute)?"',
                    path.read_text(encoding="utf-8"),
                )
            )
    from beatneat.ui.inbox_page import InboxActivity

    offered = {
        *activity_wiring._TOOL_UNDOS,
        *activity_wiring._FILE_UNDO_SOURCES,
        *InboxActivity.UNDO_ROUTES.values(),
    }
    offered = {re.sub(r"\.(?:preview|execute)$", "", operation) for operation in offered}
    assert called - offered == OTHER_WAYS.keys()


class _Kept:
    """The window closes the service of each Undo. This one stays for the test."""

    def __init__(self, service: Any) -> None:
        self._service = service

    def __getattr__(self, name: str) -> Any:
        return getattr(self._service, name)

    def close(self) -> None:
        return


@pytest.fixture
def restart(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[Any], MainWindow]]:
    """BeatNeat closed and opened again, on Activity."""

    opened: list[MainWindow] = []
    # Activity asks, and so does the window's own Undo (``shell.undo_route``) behind some rows.
    for name, module in list(sys.modules.items()):
        if name.startswith("beatneat.ui.") and hasattr(module, "confirm_write"):
            monkeypatch.setattr(module, "confirm_write", lambda *_given, **_options: True)

    def again(service: Any) -> MainWindow:
        if opened:
            opened.pop().close()
        clear_fact_cache()
        window = MainWindow(service.session_factory, defer_startup_work=True)
        qtbot.addWidget(window)
        monkeypatch.setattr(window, "_create_ui_automation_service", lambda: _Kept(service))
        window.show()
        window.navigation.setCurrentRow(int(Workspace.ACTIVITY))
        opened.append(window)
        # Some rows have their Undo only once the window has read what it wrote before.
        read: list[str] = []
        window._undo_restore_runner.succeeded.connect(lambda phase, _result: read.append(phase))
        qtbot.waitUntil(lambda: bool(read), timeout=60_000)
        return window

    yield again
    for window in opened:
        window.close()


def _by_file(row: Any) -> bool:
    return bool(row.entry.journal == "format_conversion")


def _shown(window: MainWindow, older: set[str]) -> dict[str, QPushButton]:
    shown = {}
    for row in window.activity_workspace._rows.values():
        if row.entry.key in older:
            continue
        if _by_file(row):  # each file has its own, in the details
            row.set_expanded(True)
        found = [
            *row.findChildren(QPushButton, "activityUndoButton"),
            *(line.findChild(QPushButton, "activityUndoItemButton") for line in row._undo_lines),
        ]
        if buttons := [button for button in found if button is not None and button.isEnabled()]:
            shown[f"{row.entry.title}, {len(buttons)} to undo, {row.entry.key}"] = buttons[0]
    return shown


def _offered(qtbot: Any, window: MainWindow, older: set[str]) -> dict[str, QPushButton]:
    """The Undo of each change that is not ``older``, as the window shows it."""

    page, activity = window.activity_workspace, window.activity_controller
    qtbot.waitUntil(
        lambda: (
            page.loaded
            and not page.rendering()
            and not activity.reading
            and not activity.busy
            and not window._undo_restore_runner.busy
        ),
        timeout=60_000,
    )
    _shown(window, older)
    rows = [row for row in page._rows.values() if _by_file(row)]
    qtbot.waitUntil(lambda: all(row._detail is not None for row in rows), timeout=60_000)
    return _shown(window, older)


@needs_ffmpeg
@pytest.mark.parametrize(
    "make",
    {make: None for makes in (*CHANGES.values(), NO_BADGE) for make in makes},
    ids=lambda make: make.__name__,
)
def test_activity_takes_the_change_back_after_a_restart(
    make: Callable[[Case], Change],
    request: pytest.FixtureRequest,
    qtbot: Any,
    restart: Callable[[Any], MainWindow],
) -> None:
    change = make(Case(request))
    factory = change.service.session_factory
    older = {row.key for row in read_activity(factory).entries}
    before = change.state()
    change.write()
    assert change.state() != before
    window = restart(change.service)
    pressed = 0
    while offered := _offered(qtbot, window, older):
        pressed += 1
        assert pressed < 5, list(offered)
        key, button = next(iter(offered.items()))
        button.click()
        # The window's own Undo is work of its own, not Activity's.
        qtbot.waitUntil(lambda key=key: key not in _shown(window, older), timeout=60_000)
    assert pressed, [row for row in read_activity(factory).entries if row.key not in older]
    assert change.state() == before, window.activity_workspace.status_label.text()
    # It is back, so nothing offers the Undo again.
    assert not _offered(qtbot, restart(change.service), older)
