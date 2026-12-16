"""0.8.1 (unreleased): joint-looking credits that name one act.

Example: ``library.joint_credit_ids.audit`` over the whole library found 87
``id_names_one_member`` files, many of them false of two kinds: a possessive or generic tail split
as an act ("Percy Faith and His Orchestra", "Willie Nelson & Family", "Mickey Mouse & Friends",
"Mickey Mouse And The Gang"), and a group MusicBrainz holds as ONE artist split into members
("Jimmy Gilmer & The Fireballs", "Sugarloaf / Jerry Corbetta", "Bob Seger & the Silver Bullet
Band"). Now a non-act tail is no act (``joint_credit_non_act_tails``), and a MusicBrainz artist
whose name or alias is the whole credit is searched for first
(``joint_credit_single_artist_check``): the stored id's artist makes the file one act, another
artist's is named as the likely right id.
Genuine joint credits stay findings. Synthetic files, a fake Plex and fake MusicBrainz only.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import pytest
from mutagen.id3 import ID3, TXXX
from tests.unit.automation.test_v0782_plex_check import _item, _mp3, _World
from tests.unit.automation.test_v0782_plex_check import world as _world_fixture

from beatneat.automation.joint_credit_ids import JointCreditIdsOperations
from beatneat.domain.joint_credit_ids import (
    NamedArtist,
    act_leader,
    credit_acts,
    diagnose,
    is_non_act_tail,
    joint_acts,
    names_act,
    non_act_tail_parts,
    same_credit,
    whole_credit_artist,
)
from beatneat.providers.http import HttpRequest, ProviderHttpError
from beatneat.providers.musicbrainz_artist_profile import (
    ArtistCandidate,
    ArtistProfile,
    CreditedArtist,
    MusicBrainzArtistProfileGateway,
    artist_search_query,
)

world = _world_fixture


def _id(number: int) -> str:
    return f"{number:08x}-0000-4000-8000-{number:012x}"


# Ids of the real-world shape (the stored ids name a member, or the group itself).
FIREBALLS = _id(0x742AC24E)
GILMER = _id(0x742AC24F)
SUGARLOAF = _id(0x1ABF53AF)
RANGE = _id(0xE60DBBA7)
NYCH = _id(0x75167B8C)
NEIL = _id(0x75167B8B)
SEGER = _id(0x4382B934)
SEGER_BAND = _id(0x4382B935)
MCCARTNEY = _id(0xBA550D0E)
WONDER = _id(0xBA550D0F)
VELVET = _id(0x94B0FB9D)
NICO = _id(0x94B0FB9E)
DOLLY = _id(0x1D543E07)
SUPREMES = _id(0xC1AA2EC9)
TEMPTATIONS = _id(0xD8DF96AE)
DIANA_SUPREMES = _id(0xC1AA2ECA)
MARIAH = _id(0x494E8D09)
SINATRA = _id(0x197450CD)
COCKER = _id(0x32F2D6BD)
LAWSON = _id(0x1F6FAD69)
RELEASE = _id(0xAAAA0001)

# (a): tails seen split as acts, and further examples.
TAILS: Final = (
    ("Percy Faith and His Orchestra", "His Orchestra"),
    ("Bert Kaempfert & His Orchestra", "His Orchestra"),
    ("David Rose & His Orchestra", "His Orchestra"),
    ("Duane Eddy & His \u201cTwangy\u201d Guitar", "His \u201cTwangy\u201d Guitar"),
    ("Pee Wee King & His Golden West Cowboys", "His Golden West Cowboys"),
    ("Willie Nelson & Family", "Family"),
    ("Ricky Lawson & Friends", "Friends"),
    ("Mickey Mouse & Friends", "Friends"),
    ("Mickey Mouse And The Gang", "The Gang"),
    ("Ina Ray Hutton & Her Orchestra", "Her Orchestra"),
    ("Los Lobos & Their Friends", "Their Friends"),
    ("Percy Faith and Orchestra", "Orchestra"),
)


class _MusicBrainz:
    """Profiles of the stored ids, release credits, and an artist search by name."""

    def __init__(self) -> None:
        self.profiles: dict[str, str | None] = {}
        self.credits: dict[str, tuple[CreditedArtist, ...]] = {}
        self.searches: dict[str, tuple[ArtistCandidate, ...]] = {}
        self.asked: list[str] = []
        self.down = False

    def profile(self, artist_id: str, *, fetch: bool = True) -> ArtistProfile | None:
        self.asked.append(f"profile:{artist_id}:{fetch}")
        return ArtistProfile(artist_id=artist_id, name=self.profiles.get(artist_id))

    def artist_credit(
        self, entity: str, entity_id: str, *, fetch: bool = True
    ) -> tuple[CreditedArtist, ...] | None:
        self.asked.append(f"credit:{entity}:{entity_id}:{fetch}")
        return self.credits.get(entity_id)

    def search_artists(
        self, name: str, *, fetch: bool = True
    ) -> tuple[ArtistCandidate, ...] | None:
        self.asked.append(f"search:{name}:{fetch}")
        if self.down:
            raise ProviderHttpError(
                "Provider transport failed.", status=None, retryable=True, failure_kind="network"
            )
        if not fetch:
            return None  # nothing cached
        return self.searches.get(name, ())

    def searched(self) -> list[str]:
        return [entry for entry in self.asked if entry.startswith("search:")]


def _artist(identity: str, name: str, *aliases: str, score: int = 100) -> ArtistCandidate:
    return ArtistCandidate(artist_id=identity, name=name, aliases=tuple(aliases), score=score)


@pytest.fixture
def musicbrainz(world: _World) -> Iterator[_MusicBrainz]:
    fake = _MusicBrainz()
    world.service._musicbrainz_artist_profiles = lambda: fake  # type: ignore[method-assign]
    world.service.update_settings(
        {
            "backup_directory": str(world.music.parent / "backups"),
            "backup_strategy": "full_file",
        }
    )
    yield fake


class _Files:
    """Synthetic files by album artist, each with its stored MusicBrainz artist ids."""

    def __init__(self, world: _World) -> None:
        self.world = world
        self.paths: dict[str, Path] = {}

    def add(self, album_artist: str, ids: Sequence[str], *, release: str | None = None) -> Path:
        index = len(self.paths) + 1
        path = _mp3(
            self.world.music
            / f"Artist {index:02d}"
            / f"Album {index:02d}"
            / f"Song {index:02d}.mp3",
            title=f"Song {index:02d}",
            artist=album_artist,
            album=f"Album {index:02d}",
            album_artist=album_artist,
            date="1970",
            marker=index.to_bytes(4, "big"),
        )
        tags = ID3(path)
        tags.add(TXXX(encoding=3, desc="MusicBrainz Album Artist Id", text=list(ids)))
        tags.add(TXXX(encoding=3, desc="MusicBrainz Artist Id", text=list(ids)))
        if release is not None:
            tags.add(TXXX(encoding=3, desc="MusicBrainz Album Id", text=[release]))
        tags.save(path, v2_version=3)
        self.paths[album_artist] = path
        return path

    def audit(self, result: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
        if result is None:
            result = self.world.service.invoke("library.joint_credit_ids.audit", {})
        by_path = {item["path"]: item for item in result["items"]}
        return {name: by_path[str(path)] for name, path in self.paths.items()}


# -- (a) non-act tails ---------------------------------------------------------------------------


def test_the_domain_keeps_a_non_act_tail_with_its_act() -> None:
    for name, tail in TAILS:
        assert joint_acts(name) == (), name
        assert credit_acts(name) == (name,), name
        assert non_act_tail_parts(name) == (tail,), name
        # split: 0.8.0's acts.
        assert len(joint_acts(name, non_act_tails=False)) == 2, name
    assert is_non_act_tail("His Orchestra") and is_non_act_tail("the Orchestra")
    assert is_non_act_tail("Co.") and is_non_act_tail("Special Guests")
    # "Band" is no tail: The Band is an act, the Silver Bullet Band a group's name.
    assert not is_non_act_tail("The Band") and not is_non_act_tail("the Silver Bullet Band")
    assert not is_non_act_tail("The Family") and not is_non_act_tail("the Family Stone")
    assert not is_non_act_tail("Phil Medley\u2019s Orchestra")  # a named orchestra is an act
    assert joint_acts("Bob Dylan & The Band") == ("Bob Dylan", "The Band")
    assert joint_acts("Sly & the Family Stone") == ("Sly", "the Family Stone")
    assert joint_acts("Bob Seger & the Silver Bullet Band") == (
        "Bob Seger",
        "the Silver Bullet Band",
    )
    assert joint_acts("Diana Ross & The Supremes And The Temptations") == (
        "Diana Ross",
        "The Supremes",
        "The Temptations",
    )
    assert joint_acts("Ray Conniff & His Orchestra & Chorus") == ()
    assert joint_acts("John Mayall & The Bluesbreakers feat. Eric Clapton") == (
        "John Mayall",
        "The Bluesbreakers",
    )
    # A tail stays with the act before it; that act's leader names it.
    merged = joint_acts("Bob Wills & His Texas Playboys & The McKinney Sisters")
    assert merged == ("Bob Wills & His Texas Playboys", "The McKinney Sisters")
    assert act_leader(merged[0]) == "Bob Wills" and act_leader("The McKinney Sisters") is None
    assert names_act("Bob Wills", merged[0]) and names_act(
        "Bob Wills and His Texas Playboys", merged[0]
    )
    wills = _id(0x2DAE7FE4)
    found = diagnose(
        "Bob Wills & His Texas Playboys & The McKinney Sisters",
        [wills],
        id_names={wills: "Bob Wills and His Texas Playboys"},
    )
    assert found is not None and found.missing_acts == ("The McKinney Sisters",)
    # 0.8.0 (split): the id names no act of the three, another check's.
    assert (
        diagnose(
            "Bob Wills & His Texas Playboys & The McKinney Sisters",
            [wills],
            id_names={wills: "Bob Wills and His Texas Playboys"},
            non_act_tails=False,
        )
        is None
    )
    assert diagnose("Percy Faith and His Orchestra", [_id(1)]) is None
    assert diagnose("Percy Faith and His Orchestra", [_id(1)], non_act_tails=False) is not None


def test_the_audit_calls_a_non_act_tail_one_act_and_split_restores_0_8_0(
    world: _World, musicbrainz: _MusicBrainz
) -> None:
    files = _Files(world)
    for index, (name, _tail) in enumerate(TAILS, start=1):
        leader = joint_acts(name, non_act_tails=False)[0]
        musicbrainz.profiles[_id(index)] = leader
        files.add(name, [_id(index)])
    world.scan()

    audit = world.service.invoke("library.joint_credit_ids.audit", {})
    items = files.audit(audit)

    for name, tail in TAILS:
        item = items[name]
        assert item["status"] == "single_act", name
        assert item["single_act_reason"] == "non_act_tail", name
        assert item["non_act_tails"] == [tail] and item["acts"] == [name], name
        assert "does not name a separate act" in item["message"]
    assert audit["joint_credit_files"] == len(TAILS)  # still counted as joint-looking credits
    assert audit["counts"]["id_names_one_member"] == 0
    assert audit["single_act_reasons"]["non_act_tail"] == len(TAILS)
    assert audit["settings"]["joint_credit_non_act_tails"] == "not_acts"
    assert audit["next_step"] is None
    # A name rule: nothing was asked of MusicBrainz.
    assert musicbrainz.asked == []

    world.service.update_settings({"joint_credit_non_act_tails": "split"})
    split = files.audit()
    for name, tail in TAILS:
        assert split[name]["status"] == "id_names_one_member", name
        assert split[name]["missing_acts"] == [tail], name
        assert "single_act_reason" not in split[name]


# -- (b) one MusicBrainz artist carries the whole credit ------------------------------------------

GENUINE: Final = (
    ("Paul McCartney & Stevie Wonder", [MCCARTNEY]),
    ("The Velvet Underground & Nico", [VELVET]),
    ("Kenny Rogers & Dolly Parton", [DOLLY]),
    ("Diana Ross & The Supremes And The Temptations", [SUPREMES, TEMPTATIONS]),
    ("Mariah Carey & Boyz II Men", [MARIAH]),
    ("Frank Sinatra & Count Basie", [SINATRA]),
    ("Joe Cocker & Jennifer Warnes", [COCKER]),
)


def _groups(world: _World, musicbrainz: _MusicBrainz) -> _Files:
    files = _Files(world)
    musicbrainz.profiles.update(
        {
            FIREBALLS: "The Fireballs",
            SUGARLOAF: "Sugarloaf",
            RANGE: None,  # MusicBrainz could not say (0.8.0: unverified)
            NYCH: "Neil Young & Crazy Horse",
            SEGER: "Bob Seger",
            MCCARTNEY: "Paul McCartney",
            VELVET: "The Velvet Underground",
            DOLLY: "Dolly Parton",
            SUPREMES: "The Supremes",
            TEMPTATIONS: "The Temptations",
            MARIAH: "Mariah Carey",
            SINATRA: "Frank Sinatra",
            COCKER: "Joe Cocker",
        }
    )
    musicbrainz.searches.update(
        {
            # The stored id's artist carries the whole credit as an alias (in MusicBrainz:
            # 742ac24e... is The Fireballs) - with a release id on the file.
            "Jimmy Gilmer & The Fireballs": (
                _artist(FIREBALLS, "The Fireballs", "Jimmy Gilmer & The Fireballs", score=98),
                _artist(GILMER, "Jimmy Gilmer", score=90),
            ),
            # ... and without one (no credited-name check is possible).
            "Sugarloaf / Jerry Corbetta": (
                _artist(SUGARLOAF, "Sugarloaf", "Sugarloaf/Jerry Corbetta"),
            ),
            # By the artist's name ("&" and "and" alike).
            "Bruce Hornsby & the Range": (_artist(RANGE, "Bruce Hornsby and the Range"),),
            # "with" and "&" alike (0.8.0: other_act, the id's name is no act of the credit).
            "Neil Young With Crazy Horse": (_artist(NYCH, "Neil Young & Crazy Horse"),),
            # One artist carries the whole credit, but the file's id is a member's.
            "Bob Seger & the Silver Bullet Band": (
                _artist(SEGER_BAND, "Bob Seger & The Silver Bullet Band"),
                _artist(SEGER, "Bob Seger", score=95),
            ),
            # Genuine joint credits: the search finds the members, no whole-credit artist.
            "Paul McCartney & Stevie Wonder": (
                _artist(MCCARTNEY, "Paul McCartney"),
                _artist(WONDER, "Stevie Wonder"),
            ),
            "The Velvet Underground & Nico": (
                _artist(VELVET, "The Velvet Underground"),
                _artist(NICO, "Nico"),
            ),
            "Diana Ross & The Supremes And The Temptations": (
                _artist(DIANA_SUPREMES, "Diana Ross & The Supremes"),
                _artist(TEMPTATIONS, "The Temptations"),
            ),
        }
    )
    files.add("Jimmy Gilmer & The Fireballs", [FIREBALLS], release=RELEASE)
    files.add("Sugarloaf / Jerry Corbetta", [SUGARLOAF])
    files.add("Bruce Hornsby & the Range", [RANGE])
    files.add("Neil Young With Crazy Horse", [NYCH])
    files.add("Bob Seger & the Silver Bullet Band", [SEGER], release=RELEASE)
    for name, ids in GENUINE:
        files.add(name, ids)
    world.scan()
    return files


def test_one_musicbrainz_artist_carrying_the_whole_credit_makes_the_file_one_act(
    world: _World, musicbrainz: _MusicBrainz
) -> None:
    files = _groups(world, musicbrainz)

    audit = world.service.invoke("library.joint_credit_ids.audit", {})
    items = files.audit(audit)

    gilmer = items["Jimmy Gilmer & The Fireballs"]
    assert gilmer["status"] == "single_act"
    assert gilmer["single_act_reason"] == "musicbrainz_artist_alias"
    assert gilmer["single_act_artist"]["artist_id"] == FIREBALLS
    assert gilmer["single_act_artist"]["artist_name"] == "The Fireballs"
    assert gilmer["single_act_artist"]["matched_name"] == "Jimmy Gilmer & The Fireballs"
    assert gilmer["single_artist_check"] == "single_artist"
    # Without a release or recording id (the credited-name check needs one; this does not).
    sugarloaf = items["Sugarloaf / Jerry Corbetta"]
    assert sugarloaf["status"] == "single_act"
    assert sugarloaf["single_act_reason"] == "musicbrainz_artist_alias"
    assert sugarloaf["single_act_artist"]["artist_id"] == SUGARLOAF
    hornsby = items["Bruce Hornsby & the Range"]
    assert hornsby["status"] == "single_act"
    assert hornsby["single_act_reason"] == "musicbrainz_artist_name"
    assert hornsby["single_act_artist"]["artist_name"] == "Bruce Hornsby and the Range"
    crazy = items["Neil Young With Crazy Horse"]
    assert crazy["status"] == "single_act" and crazy["single_act_artist"]["artist_id"] == NYCH
    # Another artist carries the whole credit: still a finding, naming the likely right id.
    seger = items["Bob Seger & the Silver Bullet Band"]
    assert seger["status"] == "id_names_one_member"
    assert seger["single_artist_check"] == "other_artist"
    assert seger["whole_credit_artist"]["artist_id"] == SEGER_BAND
    assert seger["whole_credit_artist"]["matched_by"] == "name"
    assert "likely the right one" in seger["whole_credit_artist"]["message"]
    # Genuine joint credits stay joint.
    for name, _ids in GENUINE:
        assert items[name]["status"] == "id_names_one_member", name
        assert "whole_credit_artist" not in items[name], name
        assert items[name]["single_artist_check"] == "no_single_artist", name
    assert items["Diana Ross & The Supremes And The Temptations"]["missing_acts"] == ["Diana Ross"]
    assert items["The Velvet Underground & Nico"]["missing_acts"] == ["Nico"]
    assert audit["single_act_reasons"] == {
        "non_act_tail": 0,
        "musicbrainz_artist_name": 2,
        "musicbrainz_artist_alias": 2,
    }
    assert audit["classification"]["whole_credit_artist"] == 1
    assert "1 of them carried whole by one MusicBrainz artist" in audit["classification"]["line"]
    assert audit["counts"]["id_names_one_member"] == 1 + len(GENUINE)
    rewritable = audit["next_step"]["arguments"]["paths"]
    assert str(files.paths["Jimmy Gilmer & The Fireballs"]) not in rewritable
    assert str(files.paths["Bob Seger & the Silver Bullet Band"]) in rewritable
    assert audit["settings"]["joint_credit_single_artist_check"] == "artist_search"
    # One search per credit, online (cached_then_lookup).
    assert len(musicbrainz.searched()) == 5 + len(GENUINE)
    assert all(entry.endswith(":True") for entry in musicbrainz.searched())


def test_off_restores_0_8_0_and_asks_no_search(world: _World, musicbrainz: _MusicBrainz) -> None:
    files = _groups(world, musicbrainz)
    world.service.update_settings({"joint_credit_single_artist_check": "off"})

    items = files.audit()

    assert items["Jimmy Gilmer & The Fireballs"]["status"] == "id_names_one_member"
    assert items["Sugarloaf / Jerry Corbetta"]["status"] == "id_names_one_member"
    assert items["Bruce Hornsby & the Range"]["status"] == "unverified"
    assert items["Neil Young With Crazy Horse"]["status"] == "other_act"
    assert "whole_credit_artist" not in items["Bob Seger & the Silver Bullet Band"]
    assert all(item.get("single_artist_check") in {None, "off"} for item in items.values())
    assert musicbrainz.searched() == []


def test_cached_only_asks_nothing_online(world: _World, musicbrainz: _MusicBrainz) -> None:
    files = _groups(world, musicbrainz)
    world.service.update_settings({"joint_credit_ids_lookups": "cached_only"})

    items = files.audit()

    searched = musicbrainz.searched()
    assert searched and all(entry.endswith(":False") for entry in searched)
    assert all(entry.endswith(":False") for entry in musicbrainz.asked)
    gilmer = items["Jimmy Gilmer & The Fireballs"]
    assert gilmer["status"] == "id_names_one_member"
    assert gilmer["single_artist_check"] == "not_cached"


def test_the_preview_follows_the_same_rules(world: _World, musicbrainz: _MusicBrainz) -> None:
    files = _groups(world, musicbrainz)
    musicbrainz.profiles[LAWSON] = "Ricky Lawson"
    tail = files.add("Ricky Lawson & Friends", [LAWSON])
    world.scan()
    paths = [
        tail,
        files.paths["Jimmy Gilmer & The Fireballs"],
        files.paths["Bob Seger & the Silver Bullet Band"],
    ]

    preview = world.service.invoke(
        "library.joint_credit_ids.preview", {"paths": [str(path) for path in paths]}
    )

    skipped = {entry["path"]: entry for entry in preview["skipped"]}
    refused = {entry["path"]: entry for entry in preview["refused"]}
    assert skipped[str(tail)]["reason"] == "not_joint_credit"
    assert skipped[str(tail)]["single_act_reason"] == "non_act_tail"
    assert skipped[str(tail)]["non_act_tails"] == ["Friends"]
    gilmer = refused[str(paths[1])]
    assert gilmer["reason"] == "single_act"
    assert gilmer["single_act_reason"] == "musicbrainz_artist_alias"
    assert gilmer["single_act_artist"]["artist_id"] == FIREBALLS
    seger = refused[str(paths[2])]
    assert seger["reason"] == "member_ids_unresolved"
    assert seger["whole_credit_artist"]["artist_id"] == SEGER_BAND
    assert preview["confirmation_id"] is None
    assert preview["settings"]["joint_credit_non_act_tails"] == "not_acts"


def test_the_search_is_kept_per_call_and_bounded(world: _World, musicbrainz: _MusicBrainz) -> None:
    musicbrainz.searches["Neil Young & Crazy Horse"] = (_artist(NYCH, "Neil Young & Crazy Horse"),)
    credits = JointCreditIdsOperations(world.service, max_lookups=1)

    first = credits.whole_credit_artist_of(
        "Neil Young & Crazy Horse", [NEIL], fetch=True, gateway=musicbrainz
    )
    again = credits.whole_credit_artist_of(
        "Neil Young & Crazy Horse feat. Stephen Stills", [NYCH], fetch=True, gateway=musicbrainz
    )
    past = credits.whole_credit_artist_of(
        "Gloria Estefan and Miami Sound Machine", [_id(7)], fetch=True, gateway=musicbrainz
    )

    assert first[1] == "other_artist" and first[0] is not None and first[0].artist_id == NYCH
    # The featured guest is no member: the same search, answered from the call's memo.
    assert again[1] == "single_artist"
    assert past == (None, "not_cached")  # past the bound: cached answers only
    assert musicbrainz.searched() == [
        "search:Neil Young & Crazy Horse:True",
        "search:Gloria Estefan and Miami Sound Machine:False",
    ]
    assert credits.online_lookups == 1 and credits.lookups_skipped == 1
    assert credits.artist_searches == 1

    musicbrainz.down = True
    down = JointCreditIdsOperations(world.service)
    assert down.whole_credit_artist_of(
        "Lisa Loeb & Nine Stories", [_id(8)], fetch=True, gateway=musicbrainz
    ) == (None, "unavailable")
    assert down.problems and "ProviderHttpError" in down.problems[0]
    # A gateway without the search (an older stand-in) is no failure.
    plain = JointCreditIdsOperations(world.service)
    assert plain.whole_credit_artist_of("A & B", [_id(9)], fetch=True, gateway=object()) == (
        None,
        "unavailable",
    )
    assert plain.problems == []


def test_the_whole_credit_rule() -> None:
    candidates = [
        NamedArtist(VELVET, "The Velvet Underground", score=100),
        NamedArtist(NICO, "Nico", score=88),
    ]
    assert (
        whole_credit_artist("The Velvet Underground & Nico", candidates, stored_ids=[VELVET])
        is None
    )
    alias = whole_credit_artist(
        "Wayne Fontana & The Mindbenders",
        [
            NamedArtist(_id(20), "Wayne Fontana", score=100),
            NamedArtist(_id(21), "The Mindbenders", ("Wayne Fontana and the Mindbenders",), 95),
        ],
        stored_ids=[_id(21)],
    )
    assert alias is not None and alias.matched_by == "alias" and alias.artist_id == _id(21)
    assert alias.reason == "musicbrainz_artist_alias" and alias.names_stored([_id(21)])
    # A stored id's artist comes first, then a name before an alias.
    both = [
        NamedArtist(_id(30), "Prince", ("Prince and The Revolution",), 100),
        NamedArtist(_id(31), "Prince and The Revolution", score=99),
    ]
    named = whole_credit_artist("Prince & The Revolution", both)
    assert named is not None and named.artist_id == _id(31) and named.others == (_id(30),)
    stored = whole_credit_artist("Prince & The Revolution", both, stored_ids=[_id(30)])
    assert stored is not None and stored.artist_id == _id(30) and stored.matched_by == "alias"
    assert same_credit("Neil Young With Crazy Horse", "Neil Young & Crazy Horse")
    assert same_credit("Sugarloaf / Jerry Corbetta", "Sugarloaf/Jerry Corbetta")
    assert not same_credit("The Velvet Underground", "The Velvet Underground & Nico")
    document = named.credited_name_document(plex_artist="Prince")
    assert document["code"] == "credited_name" and document["source"] == "musicbrainz_artist_name"


# -- plex.check -------------------------------------------------------------------------------


def _in_plex(world: _World, files: Sequence[tuple[Path, str, str]]) -> None:
    """Plex files each album under the given artist (the member its id names)."""

    for position, (path, artist, album_artist) in enumerate(files):
        world.plex.artist(str(10 + position), artist)
        album = path.parent.name
        world.plex.album(str(100 + position), album, str(10 + position), year=1970)
        world.plex.track(
            str(1000 + position),
            [world.plex_path(path)],
            title=path.stem,
            album_key=str(100 + position),
            artist=album_artist,
            date="1970-01-01",
        )


def test_plex_check_follows_the_same_rules(world: _World, musicbrainz: _MusicBrainz) -> None:
    musicbrainz.profiles.update(
        {LAWSON: "Ricky Lawson", SUGARLOAF: "Sugarloaf", NEIL: "Neil Young"}
    )
    musicbrainz.searches.update(
        {
            "Sugarloaf / Jerry Corbetta": (
                _artist(SUGARLOAF, "Sugarloaf", "Sugarloaf/Jerry Corbetta"),
            ),
            "Neil Young & Crazy Horse": (_artist(NYCH, "Neil Young & Crazy Horse"),),
            "Paul McCartney & Stevie Wonder": (_artist(MCCARTNEY, "Paul McCartney"),),
        }
    )
    files = _Files(world)
    tail = files.add("Ricky Lawson & Friends", [LAWSON])
    alias = files.add("Sugarloaf / Jerry Corbetta", [SUGARLOAF])
    member = files.add("Neil Young & Crazy Horse", [NEIL], release=RELEASE)
    duet = files.add("Paul McCartney & Stevie Wonder", [MCCARTNEY])
    # A tail kept with its act; the act's leader is Plex's artist and one member.
    wills = files.add("Bob Wills & His Texas Playboys & The McKinney Sisters", [_id(0x2DAE7FE4)])
    world.scan()
    _in_plex(
        world,
        [
            (tail, "Ricky Lawson", "Ricky Lawson & Friends"),
            (alias, "Sugarloaf", "Sugarloaf / Jerry Corbetta"),
            (member, "Neil Young", "Neil Young & Crazy Horse"),
            (duet, "Paul McCartney", "Paul McCartney & Stevie Wonder"),
            (wills, "Bob Wills", "Bob Wills & His Texas Playboys & The McKinney Sisters"),
        ],
    )

    result = world.check([tail, alias, member, duet, wills])

    billed = _item(result, tail)
    assert billed["status"] == "synchronized"
    assert "id_diagnosis" not in billed
    (billing,) = [entry for entry in billed["release_billing"] if entry["field"] == "album_artist"]
    assert billing["reason"] == "non_act_tail" and billing["non_act_tails"] == ["Friends"]
    one = _item(result, alias)
    assert one["status"] == "synchronized"
    assert one["credited_name"]["source"] == "musicbrainz_artist_alias"
    assert one["credited_name"]["artist_id"] == SUGARLOAF
    assert "id_diagnosis" not in one
    found = _item(result, member)
    assert found["status"] == "different"
    assert found["id_diagnosis"]["code"] == "id_names_one_member"
    assert found["id_diagnosis"]["single_artist_check"] == "other_artist"
    assert found["id_diagnosis"]["whole_credit_artist"]["artist_id"] == NYCH
    joint = _item(result, duet)
    assert joint["id_diagnosis"]["code"] == "id_names_one_member"
    assert joint["id_diagnosis"]["single_artist_check"] == "no_single_artist"
    merged = _item(result, wills)["id_diagnosis"]
    assert merged["acts"] == ["Bob Wills & His Texas Playboys", "The McKinney Sisters"]
    assert merged["member"] == "Bob Wills & His Texas Playboys"
    assert merged["missing_acts"] == ["The McKinney Sisters"]
    assert result["resync_paths"] == []
    assert result["credited_name_count"] == 1 and result["id_diagnosis_count"] == 3
    assert result["credit_lookups"]["artist_searches"] == 4

    # split + off: 0.8.0's diagnoses.
    world.service.update_settings(
        {"joint_credit_non_act_tails": "split", "joint_credit_single_artist_check": "off"}
    )
    before = len(musicbrainz.searched())
    again = world.check([tail, alias])

    assert _item(again, tail)["id_diagnosis"]["code"] == "id_names_one_member"
    assert _item(again, alias)["id_diagnosis"]["code"] == "id_names_one_member"
    assert _item(again, alias)["id_diagnosis"]["single_artist_check"] == "off"
    assert len(musicbrainz.searched()) == before


def test_plex_check_cached_only_asks_nothing_online(
    world: _World, musicbrainz: _MusicBrainz
) -> None:
    musicbrainz.searches["Sugarloaf / Jerry Corbetta"] = (
        _artist(SUGARLOAF, "Sugarloaf", "Sugarloaf/Jerry Corbetta"),
    )
    files = _Files(world)
    alias = files.add("Sugarloaf / Jerry Corbetta", [SUGARLOAF])
    world.scan()
    _in_plex(world, [(alias, "Sugarloaf", "Sugarloaf / Jerry Corbetta")])
    world.service.update_settings({"joint_credit_ids_lookups": "cached_only"})

    result = world.check([alias])

    assert musicbrainz.searched() == ["search:Sugarloaf / Jerry Corbetta:False"]
    item = _item(result, alias)
    assert item["id_diagnosis"]["single_artist_check"] == "not_cached"
    assert result["credit_lookups"]["online"] == 0


# -- the gateway's cached artist search -----------------------------------------------------------


class _Cache:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}

    def get(self, *, provider: str, key: str, now: datetime) -> Any:
        del provider, now
        row = self.rows.get(key)
        return None if row is None else type("Row", (), {"payload": row})()

    def upsert(self, *, provider: str, key: str, payload: dict[str, Any], **_times: Any) -> None:
        del provider
        self.rows[key] = json.loads(json.dumps(payload))


class _Http:
    requests_per_second = 1.0

    def __init__(self, artists: list[dict[str, Any]]) -> None:
        self.artists = artists
        self.urls: list[str] = []

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        self.urls.append(request.url)
        return {
            "created": "2026-11-06T00:00:00Z",
            "count": len(self.artists),
            "artists": self.artists,
        }


def test_the_gateway_searches_artists_once_through_the_configured_base() -> None:
    http = _Http(
        [
            {
                "id": NYCH,
                "name": "Neil Young & Crazy Horse",
                "sort-name": "Young, Neil & Crazy Horse",
                "score": 100,
                "aliases": [{"name": "Neil Young and Crazy Horse", "sort-name": "x"}],
            },
            {"id": NEIL, "name": "Neil Young", "score": "87", "disambiguation": "Canadian"},
            {"id": "not-an-id", "name": "Broken"},
        ]
    )
    cache = _Cache()
    gateway = MusicBrainzArtistProfileGateway(
        http_client=http,  # type: ignore[arg-type]
        cache=cache,  # type: ignore[arg-type]
        now=lambda: datetime(2026, 11, 6, tzinfo=UTC),
        base_url="http://mirror.test:5000/ws/2",
    )

    unknown = gateway.search_artists("Neil Young & Crazy Horse", fetch=False)
    first = gateway.search_artists("Neil Young & Crazy Horse")
    again = gateway.search_artists("Neil  Young & Crazy Horse", fetch=False)

    assert unknown is None
    assert first is not None and len(first) == 2
    assert first[0].artist_id == NYCH and first[0].aliases == ("Neil Young and Crazy Horse",)
    assert first[0].sort_name == "Young, Neil & Crazy Horse" and first[0].score == 100
    assert first[1].score == 87 and first[1].disambiguation == "Canadian"
    assert again is not None and [entry.artist_id for entry in again] == [NYCH, NEIL]
    assert again[0].from_cache
    assert len(http.urls) == 1
    assert http.urls[0].startswith("http://mirror.test:5000/ws/2/artist?query=")
    query = artist_search_query("Neil Young & Crazy Horse")
    assert 'artist:"Neil Young & Crazy Horse"' in query
    assert 'alias:"Neil Young and Crazy Horse"' in query
    assert 'artist:"Say \\"Hi\\""' in artist_search_query('Say "Hi"')
    # An empty answer is cached too.
    empty = MusicBrainzArtistProfileGateway(
        http_client=_Http([]),  # type: ignore[arg-type]
        cache=_Cache(),  # type: ignore[arg-type]
        now=lambda: datetime(2026, 11, 6, tzinfo=UTC),
    )
    assert empty.search_artists("Nobody & Noone") == ()
    assert empty.search_artists("Nobody & Noone", fetch=False) == ()
    assert empty.search_artists("x" * 400) == ()
