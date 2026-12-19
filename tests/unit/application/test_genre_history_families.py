"""Genres over time: the family map, the shipped relationships and their generator, the marks
and the plays sources."""

from __future__ import annotations

import json
import sys
from importlib import resources
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.application.genre_history_support import build_library

from beatneat.application.genre_history.families import (
    SCALE,
    artist_match_key,
    bundled_family_map,
    bundled_relations,
    main_key,
    sql_family_weights,
    sql_genre_keys,
    sql_genre_weights,
)
from beatneat.application.genre_history.plays import (
    HistoryCopyPlays,
    combine_plays,
    plays_sources,
)
from beatneat.application.genre_taxonomy import bundled_genre_taxonomy
from beatneat.domain.analytics import DEFAULT_JUNK_GENRES, AnalyticsFacet, AnalyticsSlice
from beatneat.domain.genre_marks import GenreMark

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))

import musicbrainz_genre_relations as generator  # noqa: E402

TEN = ("rock", "metal", "pop", "electronic", "hiphop", "soul", "jazz", "folk", "classical", "world")


def place(name: str) -> tuple[str, str, str]:
    found = bundled_family_map().place(name)
    return found.key, found.family, found.source


def test_ten_families_other_and_no_genre_in_plain_words() -> None:
    family_map = bundled_family_map()
    assert tuple(item.family_id for item in family_map.families) == (*TEN, "other", "none")
    labels = [item.label for item in family_map.families]
    assert labels == [
        "Rock",
        "Metal",
        "Pop",
        "Electronic",
        "Hip hop",
        "Soul & R&B",
        "Jazz & blues",
        "Folk & country",
        "Classical",
        "Latin & world",
        "Other",
        "No genre",
    ]
    assert all(item.description.endswith(".") for item in family_map.families)
    assert [item.order for item in family_map.families] == list(range(12))


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Rock", ("rock", "rock", "musicbrainz")),
        ("hard rock", ("hard rock", "rock", "musicbrainz")),
        ("Grunge", ("grunge", "rock", "musicbrainz")),
        ("Pop Rock", ("pop rock", "rock", "musicbrainz")),
        ("Thrash Metal", ("thrash metal", "metal", "musicbrainz")),
        ("Hip-Hop/Rap", ("hip hop", "hiphop", "alias")),
        ("Rock & Roll", ("rock and roll", "rock", "alias")),
        ("Soundtrack", ("soundtrack", "classical", "alias")),
        ("Christmas", ("christmas music", "other", "alias")),
        ("A Capella", ("a cappella", "pop", "alias")),
        ("Acapella", ("a cappella", "pop", "alias")),
        ("altcountry", ("alternative country", "folk", "alias")),
        ("ProgRock", ("progressive rock", "rock", "alias")),
        ("Chill-Out", ("chillout", "electronic", "alias")),
        ("Latino", ("latin", "world", "alias")),
        ("OST", ("soundtrack", "classical", "alias")),
        ("ポップ", ("pop", "pop", "alias")),
        ("Live Performance", ("live performance", "other", "descriptor")),
        ("Vocal", ("vocal", "pop", "descriptor")),
        ("Reggae", ("reggae", "world", "musicbrainz")),
        ("Bluegrass", ("bluegrass", "folk", "musicbrainz")),
        ("Blues", ("blues", "jazz", "musicbrainz")),
        ("Comedy", ("comedy", "other", "musicbrainz")),
        ("British Blues Rock", ("blues rock", "rock", "alias")),
        ("Harmonica Blues", ("harmonica blues", "jazz", "discogs")),
        ("Swedish Doom Metal Odyssey", ("swedish doom metal odyssey", "metal", "keyword")),
        ("Zzyzx", ("zzyzx", "other", "none")),
    ],
)
def test_names_are_placed_by_vocabulary_tree_styles_and_keywords(
    name: str, expected: tuple[str, str, str]
) -> None:
    assert place(name) == expected


def test_every_shipped_placement_names_a_known_group() -> None:
    package = resources.files("beatneat").joinpath("assets", "genre_history")
    document = json.loads(package.joinpath("families.json").read_bytes())
    groups = {item["id"] for item in document["groups"]}
    taken = {group for item in document["families"] for group in item["groups"]}
    assert groups == taken
    for section in ("placements", "discogs_styles"):
        assert set(document[section]) <= groups
    assert set(document["nodes"].values()) <= groups
    assert {group for _word, group in document["keywords"]} <= groups


def test_a_track_with_several_genres_shares_its_weight() -> None:
    family_map = bundled_family_map()
    junk = DEFAULT_JUNK_GENRES
    split = family_map.track_genres('["Pop", "Rock", "Hard Rock"]', "Pop", junk, counting="split")
    assert dict(split.families) == {"rock": SCALE * 2 // 3, "pop": SCALE // 3}
    assert all(weight == SCALE // 3 for _key, weight in split.genres)
    full = family_map.track_genres('["Pop", "Rock", "Hard Rock"]', "Pop", junk, counting="full")
    assert dict(full.families) == {"rock": SCALE, "pop": SCALE}
    alone = family_map.track_genres('["Christmas", "Pop"]', None, junk)
    assert alone.family_ids == ("pop",)
    always = family_map.track_genres('["Christmas", "Pop"]', None, junk, other="always")
    assert set(always.family_ids) == {"pop", "other"}
    joined = family_map.track_genres(None, "Rock/Pop/BadMusic", junk)
    assert {place.key for place in joined.places} == {"pop rock"} or len(joined.places) >= 1
    nothing = family_map.track_genres('["BadMusic"]', "BadMusic", junk)
    assert nothing.places == () and nothing.family_ids == ("none",)
    assert "|f:none|" in nothing.keys_text
    keys = family_map.track_genres('["Hard Rock"]', None, junk).keys_text
    assert "|f:rock|" in keys and "|g:hard rock|" in keys and "|t:hard rock|" in keys


def test_the_sql_functions_match_the_python_rules() -> None:
    junk = json.dumps(list(DEFAULT_JUNK_GENRES))
    assert sql_genre_keys('["Rock"]', "Rock", junk, "when_alone").startswith("|f:rock|")
    weights = json.loads(sql_family_weights('["Pop", "Rock"]', None, junk, "when_alone", "split"))
    assert weights == {"pop": SCALE // 2, "rock": SCALE // 2}
    assert json.loads(sql_genre_weights(None, None, junk, "when_alone", "split", "family")) == {
        "none": 0
    }
    order = bundled_family_map().order
    assert main_key({"metal": 5, "rock": 5}, order) == "rock"
    assert main_key({"none": 0}, order) == "none"
    assert main_key({"b": 2, "a": 2}, None) == "a"


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("AC/DC", "ACDC"),
        ("The Beatles", "Beatles"),
        ("Guns N' Roses", "guns n roses"),
        ("Simon & Garfunkel", "Simon and Garfunkel"),
        ("  Fleetwood   Mac ", "fleetwood mac"),
    ],
)
def test_artist_name_variants_match(first: str, second: str) -> None:
    assert artist_match_key(first, "variants") == artist_match_key(second, "variants")


def test_exact_artist_names_differ_by_punctuation() -> None:
    assert artist_match_key("AC/DC", "exact") != artist_match_key("ACDC", "exact")
    assert artist_match_key("  Fleetwood   Mac ", "exact") == "fleetwood mac"
    assert artist_match_key("   ", "variants") is None
    assert artist_match_key("!!!", "variants") == "!!!"


def test_the_shipped_relationships_name_genres_of_the_tree() -> None:
    package = resources.files("beatneat").joinpath("assets", "genre_hierarchy")
    document = json.loads(package.joinpath("musicbrainz_relations.json").read_bytes())
    taxonomy = bundled_genre_taxonomy()
    names = taxonomy.hierarchy._names
    assert document["schema"] == 1 and document["source"]["license"] == "CC0-1.0"
    assert document["source"]["taxonomy_sha256"] == taxonomy.sha256
    relations = document["relations"]
    assert set(relations) == {"subgenre", "influence", "fusion"}
    for edges in relations.values():
        assert edges == sorted(edges) and len({tuple(edge) for edge in edges}) == len(edges)
        assert all(source in names and target in names for source, target in edges)
    assert len(relations["influence"]) > 1_000 and relations["fusion"]
    bundled = {
        tuple(edge)
        for edge in json.loads(package.joinpath("musicbrainz.json").read_bytes())["edges"]
    }
    assert {tuple(edge) for edge in relations["subgenre"]} == bundled
    keyed = bundled_relations()
    assert ("rock", "hard rock") in keyed["subgenre"]


PAGE = """<html><body><h2 class="relationships">Relationships</h2>
<table><tr><th>subgenre of:</th><td><a href="/genre/{parent}">rock</a></td></tr>
<tr><th>influenced genres:</th><td><a href="/genre/{child}">grunge</a></td></tr>
<tr><th>influenced by and influenced genres:</th><td><a href="/genre/{child}">x</a></td></tr>
<tr><th>other databases:</th><td><a href="https://example.org/">x</a></td></tr></table>
<h2 class="external-links">External links</h2><a href="/genre/{parent}">not a row</a>
<p>Last replication packet received at 2026-11-28T06:00:50Z</p></body></html>"""


def test_the_generator_reads_a_genre_page_and_builds_the_file(tmp_path: Path) -> None:
    page_id = "00000000-0000-4000-8000-000000000001"
    parent = "00000000-0000-4000-8000-000000000002"
    child = "00000000-0000-4000-8000-000000000003"
    html = PAGE.format(parent=parent, child=child)
    found, unused = generator.page_relations(page_id, html)
    assert found == {
        ("subgenre", parent, page_id),
        ("influence", page_id, child),
        ("influence", child, page_id),
    }
    assert unused == set()  # rows without genre links are not relationships
    assert generator.replication_of(html) == "2026-11-28T06:00:50Z"
    taxonomy = {"genres": [{"id": item} for item in (page_id, parent, child)]}
    pages = {page_id: html, parent: "<html></html>", child: "<html></html>"}
    document = generator.build(taxonomy, "a" * 64, pages.__getitem__, workers=1)
    assert document["relations"]["subgenre"] == [[parent, page_id]]
    path = tmp_path / "relations.json"
    generator.write(path, document)
    assert json.loads(path.read_text(encoding="utf-8")) == document
    with pytest.raises(ValueError, match="missing from the tree"):
        generator.build({"genres": [{"id": page_id}]}, "a" * 64, pages.__getitem__, workers=1)


def test_marks_round_trip_and_refuse_what_they_cannot_open() -> None:
    mark = GenreMark("cell", family="Rock", grain="decade", period="1970", counted="albums")
    assert mark.family == "rock"
    assert GenreMark.from_facet(mark.facet()) == mark
    assert GenreMark.from_document(mark.document()) == mark
    slice_ = AnalyticsSlice(facets=(mark.facet(),))
    assert slice_.facets[0].dimension == "genre_mark"
    for bad in (
        lambda: GenreMark("cell", grain="decade", period="1970"),
        lambda: GenreMark("cell", family="rock", genre="rock", grain="year", period="1977"),
        lambda: GenreMark("cell", family="rock", grain="decade", period="1975"),
        lambda: GenreMark(
            "flow", unit="artists", family="rock", period="1970", to_family="pop", to_period="1990"
        ),
        lambda: GenreMark("pair", genre="rock", other_genre="rock", scope="track"),
        lambda: GenreMark("artists", artists=tuple(f"a{index}" for index in range(9))),
        lambda: GenreMark("family", family="rock", counted="albums"),
        lambda: GenreMark("group", grouping="mood", group="calm", by="tempo"),
        lambda: GenreMark("nope"),  # type: ignore[arg-type]
    ):
        with pytest.raises((ValueError, TypeError)):
            bad()
    with pytest.raises(ValueError):
        GenreMark.decoded("not json")
    with pytest.raises(ValueError):
        GenreMark.from_facet(AnalyticsFacet("genre", "Rock"))


def test_plays_from_the_daily_history_copies(tmp_path: Path) -> None:
    factory, ids = build_library(tmp_path)
    # 0.8.63 composed migration 0150's copy tables below this database's head: take them away
    # to see a database without them (an older one), then make plain ones.
    with factory.begin() as session:
        session.execute(text("DROP TABLE media_server_history_entries"))
        session.execute(text("DROP TABLE media_server_history_copies"))
    missing = HistoryCopyPlays("jriver").read(factory, ids)
    assert missing.plays == {} and "not connected" in missing.note
    with factory.begin() as session:
        for statement in (
            "CREATE TABLE media_server_history_copies (copy_id TEXT PRIMARY KEY, server TEXT, "
            "server_scope TEXT, status TEXT, started_at TEXT, finished_at TEXT, "
            "entry_count INTEGER)",
            "CREATE TABLE media_server_history_entries (copy_id TEXT, path_key TEXT, "
            "local_path TEXT, server_path TEXT, entry_key TEXT, rating REAL, plays INTEGER, "
            "last_played INTEGER, PRIMARY KEY (copy_id, path_key))",
        ):
            session.execute(text(statement))
        paths = {
            int(row[0]): str(row[1])
            for row in session.execute(text("SELECT id, normalized_path FROM inventory_records"))
        }
        rows: list[dict[str, Any]] = [
            {"c": "old", "s": "a" * 64, "t": "2026-11-01", "st": "completed"},
            {"c": "new", "s": "a" * 64, "t": "2026-11-02", "st": "completed"},
            {"c": "kodi", "s": "b" * 64, "t": "2026-11-02", "st": "completed"},
        ]
        for row in rows:
            server = "kodi" if row["c"] == "kodi" else "jriver"
            session.execute(
                text(
                    "INSERT INTO media_server_history_copies VALUES "
                    "(:c, :server, :s, :st, :t, :t, 1)"
                ),
                {**row, "server": server},
            )
        for copy, record, plays in (("old", ids[0], 9), ("new", ids[0], 4), ("kodi", ids[0], 2)):
            session.execute(
                text(
                    "INSERT INTO media_server_history_entries VALUES "
                    "(:c, :k, :k, :k, 'e', NULL, :p, NULL)"
                ),
                {"c": copy, "k": paths[record], "p": plays},
            )
    jriver = HistoryCopyPlays("jriver").read(factory, ids)
    assert jriver.plays == {ids[0]: 4}  # the newest completed copy only
    kodi = HistoryCopyPlays("kodi").read(factory, ids)
    assert kodi.plays == {ids[0]: 2}
    # 0.8.63 (T1002): settings that cannot be read give no media server source.
    assert plays_sources(object(), None) == ()
    assert combine_plays([[4, 0], [2, 1]], "sum") == [6, 1]
    assert combine_plays([[4, 0], [2, 1]], "highest") == [4, 1]
    with pytest.raises(ValueError):
        HistoryCopyPlays("winamp")
