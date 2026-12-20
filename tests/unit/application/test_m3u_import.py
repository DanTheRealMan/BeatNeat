"""The M3U reader resolves paths and never guesses from a title or follows URLs."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from beatneat.application.plex_integration import PlexItemPlays, PlexPathMapper
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.inventory_path_history import record_path_left
from beatneat.db.models import InventoryRecordModel


class Catalog:
    def __init__(self, *items: tuple[str, str]) -> None:
        self.items = items

    def iter_track_plays(self, key: str, *, page_size: int, **kwargs: object):
        assert key == "11"
        assert page_size < 1000
        for rating, path in self.items:
            yield (PlexItemPlays(rating, 0, None, (path,)),)


def test_playlist_records_keep_lines_and_encoding_without_uri_or_hls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import locale

    from beatneat.domain.playlist_files import local_playlist_entries

    monkeypatch.setattr(locale, "getencoding", lambda: "cp1252")
    playlist = tmp_path / "Morning.m3u"
    data = "#EXTM3U\r\n#EXTINF:99, Sky\r\nCafé.mp3\r\n\nfile:///outside.mp3\n".encode("cp1252")
    encoding, records = local_playlist_entries(playlist, data)
    assert encoding.lower() == "cp1252"
    assert [(r.line, r.text, r.path) for r in records] == [
        (3, "Café.mp3", tmp_path / "Café.mp3"),
        (5, "file:///outside.mp3", None),
    ]
    with pytest.raises(ValueError, match="UTF-8"):
        local_playlist_entries(playlist.with_suffix(".m3u8"), data)
    for malformed in [b"#EXT-X-STREAM-INF:HIGH\nfirst.mp3", b"song\x00.mp3"]:
        with pytest.raises(ValueError):
            local_playlist_entries(playlist, malformed)


@pytest.fixture
def music(tmp_path: Path):
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-m3u")
    root = seed.media_directory
    first = seed.source_path
    second = root / "Other.mp3"
    second.write_bytes(first.read_bytes())
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.scan(selected_files=[first, second])
        mapper = PlexPathMapper(str(root), "/music")
        catalog = Catalog(("41", mapper.to_plex(first)), ("42", mapper.to_plex(second)))
        yield SimpleNamespace(
            root=root, first=first, second=second, service=service, mapper=mapper, client=catalog
        )


def match(music, lines: list[str]):
    from beatneat.application.m3u_import import match_playlist

    source = music.root / "Mix.m3u8"
    source.write_text("#EXTM3U\n" + "\n".join(lines), encoding="utf-8-sig")
    before = source.read_bytes()
    report = match_playlist(music.service.session_factory, music.client, music.mapper, "11", source)
    assert source.read_bytes() == before
    return report


def moved(music, path: Path, now: Path) -> None:
    with music.service.session_factory.begin() as session:
        record = session.scalar(
            select(InventoryRecordModel.id).where(InventoryRecordModel.path == str(now))
        )
        assert record
        record_path_left(
            session, inventory_record_id=record, path=str(path), reason="filename_rename"
        )


@pytest.mark.parametrize("backwards", [True, False])
def test_exact_case_and_qnap_aliases_win_independently_of_file_order(music, backwards):
    music.mapper = PlexPathMapper(str(music.root), "/share/Music")
    music.client = Catalog(
        ("51", "/share/CACHEDEV1_DATA/Music/Other.mp3"),
        ("52", "/share/Music/OTHER.mp3"),
    )
    names = ["Other.mp3", "OTHER.mp3", "other.mp3"]
    if backwards:
        names.reverse()
    result = match(music, names)
    by_name = {r["path"]: (r["rating_key"], r["outcome"]) for r in result.entries}
    assert by_name == {
        "Other.mp3": ("51", "matched"),
        "OTHER.mp3": ("52", "matched"),
        "other.mp3": (None, "ambiguous"),
    }
    assert (
        next(r["reason"] for r in result.entries if r["path"] == "other.mp3")
        == "More than one song fits."
    )


def test_one_equivalent_plex_path_and_unicode_names_are_readable(music):
    import unicodedata

    title = "Café\u3000Soft\u00adhyphen\u00a0join\u200der.mp3"
    (music.root / title).write_bytes(b"song")
    plex_name = unicodedata.normalize("NFD", title)
    music.client = Catalog(("31", "/music/oTHER.mp3"), ("32", "/music/" + plex_name))
    report = match(music, ["Other.mp3", title, plex_name, " unsupported.txt", "\tinvalid.mp3"])
    assert report.order == ("31", "32")
    assert [r["outcome"] for r in report.entries] == [
        "matched",
        "matched",
        "repeat",
        "unsupported",
        "unsupported",
    ]
    assert report.entries[-1]["path"] == "\tinvalid.mp3"
    assert report.entries[-2]["path"] == " unsupported.txt"


@pytest.mark.parametrize("in_library", [False, True])
def test_two_spellings_of_an_accent_are_separate_songs(music, in_library):
    original, other = "Café.mp3", "Cafe\u0301.mp3"
    left, right = music.root / original, music.root / other
    left.write_bytes(music.first.read_bytes())
    right.write_bytes(music.second.read_bytes())
    if in_library:
        music.service.scan(selected_files=[left, right])
        right.unlink()  # A saved claim still prevents a weak match.
    music.client = Catalog(("42", "/music/" + other))
    report = match(music, [original])
    assert not report.order
    assert report.entries[0]["outcome"] in {"unscanned", "ambiguous"}


@pytest.mark.parametrize(("line", "indexed"), [("Straße", "Strasse"), ("ﬁrst", "first")])
@pytest.mark.parametrize("both", [False, True])
def test_letter_expansions_never_count_as_capitalization(music, line, indexed, both):
    (music.root / f"{indexed}.mp3").write_bytes(b"another song")
    if both:
        (music.root / f"{line}.mp3").write_bytes(b"the requested song")
    music.client = Catalog(("42", f"/music/{indexed}.mp3"))
    report = match(music, [f"{line}.mp3"])
    assert not report.order
    assert report.entries[0]["outcome"] in {"missing", "unscanned", "ambiguous"}


def test_a_missing_library_song_does_not_take_its_neighbours_spelling(music):
    original, other = "Café.mp3", "Cafe\u0301.mp3"
    first = music.root / original
    first.write_bytes(music.first.read_bytes())
    music.service.scan(selected_files=[first])
    first.unlink()
    (music.root / other).write_bytes(music.second.read_bytes())
    music.client = Catalog(("42", "/music/" + other))
    report = match(music, [original])
    assert not report.order
    assert report.entries[0]["outcome"] in {"unscanned", "ambiguous"}


def test_second_file_appearing_after_the_plex_read_blocks_confirmation(music):
    from beatneat.application.m3u_import import playlist_unchanged

    original, other = "Café.mp3", "Cafe\u0301.mp3"
    (music.root / original).write_bytes(b"first song")
    music.client = Catalog(("42", "/music/" + other))
    report = match(music, [original])
    assert report.order == ("42",)
    (music.root / other).write_bytes(b"another song")
    assert not playlist_unchanged(
        music.service.session_factory, music.mapper, music.root / "Mix.m3u8", report, lambda _: None
    )


def test_unusable_links_show_only_non_secret_parts_and_never_resolve(tmp_path):
    from beatneat.domain.playlist_files import local_playlist_entries

    data = b"#EXTM3U\nhttps://user:fictional@media.example.test/foo?a=private#other\n"
    _, records = local_playlist_entries(tmp_path / "x.m3u", data)
    assert records[0].path is None
    assert records[0].text == "https://media.example.test/foo"


@pytest.mark.parametrize("failures", [1, 2, 3])
def test_a_growing_library_restarts_from_scratch_at_most_twice(music, failures):
    from beatneat.application.plex_integration import PlexListingChangedError

    calls = []

    def changing(*_args, **_kwargs):
        calls.append(1)
        if len(calls) <= failures:
            yield (PlexItemPlays("19", 0, None, ("/music/Other.mp3",)),)
            raise PlexListingChangedError("More songs arrived.")
        yield (PlexItemPlays("41", 0, None, ("/music/Other.mp3",)),)

    music.client.iter_track_plays = changing
    if failures == 3:
        with pytest.raises(PlexListingChangedError, match="Plex kept changing"):
            match(music, ["Other.mp3"])
    else:
        assert match(music, ["Other.mp3"]).order == ("41",)
    assert len(calls) == min(failures + 1, 3)


def test_exact_relative_and_historical_paths_keep_first_occurrence_and_positions(music) -> None:
    old = music.root / "Before.mp3"
    moved(music, old, music.first)
    report = match(
        music,
        [
            "Other.mp3",
            "# comment",
            old.name,
            str(music.first),
            "Other.mp3",
            str(music.root.parent / "Outside.mp3"),
            "Missing.mp3",
            "file:///test.mp3",
            "local.txt",
            "../Outside.mp3",
        ],
    )
    rows = report.entries
    assert [(r["line"], r["position"], r["method"]) for r in rows[:3]] == [
        (2, 1, "relative"),
        (4, 2, "history"),
        (5, None, "exact"),
    ]
    assert report.order == ("42", "41")
    assert [row["outcome"] for row in rows] == [
        "matched",
        "matched",
        "repeat",
        "repeat",
        "outside",
        "missing",
        "unsupported",
        "unsupported",
        "outside",
    ]
    assert rows[6]["path"] == "file:///test.mp3"
    assert all(r["reason"] for r in rows[2:])
    assert rows[1]["current_path"] == str(music.first)


def test_exact_nfc_then_unique_accent_match_handles_decomposed_folders(music):
    import unicodedata

    folder = music.root / "Café"
    folder.mkdir()
    (folder / "Étude.mp3").write_bytes(b"demo")
    path = "Café/Étude.mp3"
    alternate = unicodedata.normalize("NFD", path)
    music.client = Catalog(("72", "/music/" + path))
    assert match(music, [alternate, path]).order == ("72",)
    music.client = Catalog(("72", "/music/" + path), ("73", "/music/" + alternate))
    assert match(music, [alternate, path]).order == ("73", "72")


def test_multiple_departures_reused_names_and_stale_inventory_are_not_matches(music) -> None:
    earlier = music.root / "Earlier.mp3"
    moved(music, earlier, music.first)
    moved(music, earlier, music.second)
    moved(music, music.second, music.first)
    old = music.root / "Old.mp3"
    moved(music, old, music.first)
    assert [r["outcome"] for r in match(music, [earlier.name, str(music.second)]).entries] == [
        "ambiguous",
        "ambiguous",
    ]
    old.write_bytes(b"somebody else")
    assert match(music, [old.name]).entries[0]["outcome"] == "ambiguous"
    old.unlink()
    music.first.write_bytes(b"stale inventory")
    assert not match(music, [old.name]).order


def test_plex_needs_one_exact_path_and_waits_for_unscanned_music(music) -> None:
    path = music.mapper.to_plex(music.first)
    music.client = Catalog(("41", path), ("43", path), ("42", "/else/Other.mp3"))
    report = match(music, [str(music.first), "Other.mp3"])
    assert not report.order
    assert [r["outcome"] for r in report.entries] == ["ambiguous", "unscanned"]
    assert "Plex" in report.entries[1]["reason"]


def test_unsafe_sources_and_empty_playlists_are_refused(music) -> None:
    from beatneat.application.m3u_import import match_playlist

    source = music.root / "Mix.m3u8"
    source.write_text("# only comments\n", encoding="utf8")
    for selected in [music.first, Path("relative.m3u"), source]:
        with pytest.raises(ValueError):
            match_playlist(
                music.service.session_factory, music.client, music.mapper, "11", selected
            )


def test_unavailable_old_row_does_not_hide_a_single_recorded_move(music) -> None:
    moved(music, music.second, music.first)
    with music.service.session_factory.begin() as session:
        earlier = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(music.second))
        )
        earlier.status = "unavailable"
    music.second.unlink()
    assert match(music, ["Other.mp3"]).order == ("41",)
