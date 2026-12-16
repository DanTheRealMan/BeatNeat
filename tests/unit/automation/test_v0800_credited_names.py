"""0.8.0 (unreleased): credited names of one artist are not joint credits.

Example (after 0.7.99): ``plex.check`` reported ``id_names_one_member``
for ``Eric Burdon & War - Spill the Wine.m4a``, but MusicBrainz credits the release "Eric Burdon
Declares 'War'" to ONE artist, War, under the credited name "Eric Burdon & War": the file's id is
right and Plex shows the entity's own name. Now the stored id's credit on the file's release (its
release group, its recording) is read first: such a file is ``credited_name``, an accepted
difference left out of the resync; a real joint credit (a release credited to Eric Burdon AND War)
is still ``id_names_one_member``. Synthetic files, a fake Plex and fake MusicBrainz lookups only.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TXXX
from tests.unit.automation.test_v0782_plex_check import _item, _mp3, _World
from tests.unit.automation.test_v0782_plex_check import world as _world_fixture

from beatneat.domain.joint_credit_ids import CreditName, credited_name
from beatneat.providers.http import HttpRequest
from beatneat.providers.musicbrainz_artist_profile import (
    ArtistProfile,
    CreditedArtist,
    MusicBrainzArtistProfileGateway,
)

WAR = "3e6bbdb8-66c8-439c-a3d9-87391ce88740"
BURDON = "7b0d6a88-2c6b-4a66-9fd3-0d5f1d7c2b22"
# "Eric Burdon Declares 'War'": credited to War alone, as "Eric Burdon & War".
DECLARES = "3ac5f3e5-dc42-39ca-b323-a1c1d3e77605"
# A (synthetic) release credited to both acts.
JOINT = "a1b2c3d4-0000-4e00-8000-000000000044"
GROUP = "b2c3d4e5-0000-4e00-8000-000000000055"

world = _world_fixture


class _Lookups:
    """MusicBrainz's names of the stored ids and the releases' (or groups') artist credits."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def profile(self, artist_id: str, *, fetch: bool = True) -> ArtistProfile | None:
        self.asked.append(f"profile:{artist_id}:{fetch}")
        return ArtistProfile(
            artist_id=artist_id, name={WAR: "War", BURDON: "Eric Burdon"}.get(artist_id)
        )

    def artist_credit(
        self, entity: str, entity_id: str, *, fetch: bool = True
    ) -> tuple[CreditedArtist, ...] | None:
        self.asked.append(f"credit:{entity}:{entity_id}:{fetch}")
        if entity_id in {DECLARES, GROUP}:
            return (CreditedArtist(name="Eric Burdon & War", artist_id=WAR, artist_name="War"),)
        if entity_id == JOINT:
            return (
                CreditedArtist(name="Eric Burdon", artist_id=BURDON, join_phrase=" & "),
                CreditedArtist(name="War", artist_id=WAR, artist_name="War"),
            )
        return None


def _tagged(path: Path, *, release: str | None = None, release_group: str | None = None) -> Path:
    tags = ID3(path)
    tags.add(TXXX(encoding=3, desc="MusicBrainz Album Artist Id", text=[WAR]))
    tags.add(TXXX(encoding=3, desc="MusicBrainz Artist Id", text=[WAR]))
    if release is not None:
        tags.add(TXXX(encoding=3, desc="MusicBrainz Album Id", text=[release]))
    if release_group is not None:
        tags.add(TXXX(encoding=3, desc="MusicBrainz Release Group Id", text=[release_group]))
    tags.save(path, v2_version=3)
    return path


def _song(
    world: _World,
    name: str,
    *,
    album: str,
    release: str | None = None,
    release_group: str | None = None,
    marker: bytes = b"AAAA",
) -> Path:
    path = _mp3(
        world.music / "Device Copies" / "Alex's Music" / album / f"Eric Burdon & War - {name}.mp3",
        title=name,
        artist="Eric Burdon & War",
        album=album,
        date="1970",
        marker=marker,
    )
    return _tagged(path, release=release, release_group=release_group)


def _under_war(world: _World, paths: list[tuple[Path, str]]) -> None:
    """Plex files every album under the artist War (it matches the albums by War's id)."""

    world.plex.artist("10", "War")
    for position, (path, album) in enumerate(paths):
        world.plex.album(str(20 + position), album, "10", year=1970)
        world.plex.track(
            str(200 + position),
            [world.plex_path(path)],
            title=path.stem.split(" - ", 1)[1],
            album_key=str(20 + position),
            artist="Eric Burdon & War",
            date="1970-01-01",
        )


@pytest.fixture
def lookups(world: _World) -> Iterator[_Lookups]:
    fake = _Lookups()
    world.service._musicbrainz_artist_profiles = lambda: fake  # type: ignore[method-assign]
    world.service.update_settings(
        {
            "backup_directory": str(world.music.parent / "backups"),
            "backup_strategy": "full_file",
        }
    )
    yield fake


def _both(world: _World) -> tuple[Path, Path]:
    spill = _song(world, "Spill the Wine", album="Boogie Nights", release=DECLARES)
    joint = _song(world, "Tobacco Road", album="Love Is All Around", release=JOINT, marker=b"BBBB")
    world.scan()
    _under_war(world, [(spill, "Boogie Nights"), (joint, "Love Is All Around")])
    return spill, joint


def test_plex_check_accepts_a_credited_name_and_still_diagnoses_a_joint_credit(
    world: _World, lookups: _Lookups
) -> None:
    spill, joint = _both(world)

    result = world.check([spill, joint])

    credited = _item(result, spill)
    assert credited["status"] == "synchronized"
    assert credited["credited_name"]["code"] == "credited_name"
    assert credited["credited_name"]["artist_id"] == WAR
    assert credited["credited_name"]["artist_name"] == "War"
    assert credited["credited_name"]["source"] == "musicbrainz_release_credit"
    assert "the file's MusicBrainz id is right" in credited["credited_name"]["message"]
    assert "id_diagnosis" not in credited
    fields = {entry["field"] for entry in credited["accepted_differences"]}
    assert "album_artist" in fields
    assert all(entry["reason"] == "credited_name" for entry in credited["accepted_differences"])
    assert "album_artist" not in credited["different_fields"]
    # The real joint credit keeps 0.7.99's diagnosis and offer.
    diagnosed = _item(result, joint)
    assert diagnosed["status"] == "different"
    assert diagnosed["id_diagnosis"]["code"] == "id_names_one_member"
    assert diagnosed["id_diagnosis"]["credit_check"] == "no_credited_name"
    assert result["resync_paths"] == []
    assert result["credited_name_count"] == 1 and result["id_diagnosis_count"] == 1
    assert result["credited_names"]["paths"] == [str(spill)]
    assert result["credited_names"]["setting"] == "accept"
    assert result["joint_credit_ids"]["next_step"]["arguments"]["paths"] == [str(joint)]
    assert result["credit_lookups"]["online"] >= 1


def test_report_keeps_the_difference_and_both_stay_out_of_the_resync(
    world: _World, lookups: _Lookups
) -> None:
    spill, joint = _both(world)
    world.service.update_settings({"plex_check_credited_names": "report"})

    result = world.check([spill, joint])
    resync = world.service.invoke("plex.check.resync.preview", {"paths": [str(spill), str(joint)]})

    reported = _item(result, spill)
    assert reported["status"] == "different"
    assert reported["id_diagnosis"]["code"] == "credited_name"
    assert reported["credited_name"]["credited_name"] == "Eric Burdon & War"
    assert result["resync_paths"] == []
    # Only the joint credit is offered the id rewrite.
    assert result["joint_credit_ids"]["count"] == 1
    assert result["credited_names"]["setting"] == "report"
    # 0.7.99 left them out of the check's resync_paths only; the resync preview leaves them out
    # too now, and says why.
    assert resync["resync_paths"] == [] and resync["confirmation_id"] is None
    reasons = {entry["path"]: entry["reason"] for entry in resync["left_out"]}
    assert reasons == {str(spill): "credited_name", str(joint): "id_names_one_member"}


def test_the_release_group_credit_tells_it_too(world: _World, lookups: _Lookups) -> None:
    spill = _song(world, "Spill the Wine", album="Boogie Nights", release_group=GROUP)
    world.scan()
    _under_war(world, [(spill, "Boogie Nights")])

    result = world.check([spill])

    item = _item(result, spill)
    assert item["status"] == "synchronized"
    assert item["credited_name"]["source"] == "musicbrainz_release-group_credit"
    assert f"credit:release-group:{GROUP}:True" in lookups.asked


def test_cached_only_lookups_ask_nothing_online(world: _World, lookups: _Lookups) -> None:
    spill, _joint = _both(world)
    world.service.update_settings({"joint_credit_ids_lookups": "cached_only"})

    world.check([spill])

    credit_calls = [entry for entry in lookups.asked if entry.startswith("credit:")]
    assert credit_calls and all(entry.endswith(":False") for entry in credit_calls)


def test_the_audit_classifies_joint_credits_and_credited_names(
    world: _World, lookups: _Lookups
) -> None:
    spill, joint = _both(world)

    audit = world.service.invoke("library.joint_credit_ids.audit", {})
    by_path = {item["path"]: item for item in audit["items"]}
    preview = world.service.invoke(
        "library.joint_credit_ids.preview", {"paths": [str(spill), str(joint)]}
    )

    assert by_path[str(spill)]["status"] == "credited_name"
    assert by_path[str(spill)]["credited_name"]["credited_name"] == "Eric Burdon & War"
    assert by_path[str(joint)]["status"] == "id_names_one_member"
    assert audit["counts"]["credited_name"] == 1 and audit["counts"]["id_names_one_member"] == 1
    classification = audit["classification"]
    assert classification["joint_credit"] == 1 and classification["credited_name"] == 1
    assert "1 credited name(s) of one artist" in classification["line"]
    # Only the joint credit is offered for the rewrite.
    assert audit["next_step"]["arguments"]["paths"] == [str(joint)]
    assert audit["settings"]["plex_check_credited_names"] == "accept"
    # The preview skips the credited name (its id is right) and plans the joint credit.
    assert preview["file_count"] == 1
    (skipped,) = preview["skipped"]
    assert skipped["reason"] == "credited_name" and skipped["path"] == str(spill)
    assert skipped["credited_name"]["artist_id"] == WAR


def test_the_domain_rule() -> None:
    credited = credited_name(
        "Eric Burdon & War",
        [WAR],
        [("musicbrainz_release_credit", [CreditName("Eric Burdon & War", WAR, "War")])],
        plex_artist="War",
    )
    assert credited is not None and credited.artist_name == "War"
    assert "Plex shows the artist's own name, 'War'" in credited.document()["message"]
    # A credit naming each member separately is a joint credit, never a credited name.
    assert (
        credited_name(
            "Eric Burdon & War",
            [WAR],
            [
                (
                    "musicbrainz_release_credit",
                    [CreditName("Eric Burdon", BURDON), CreditName("War", WAR, "War")],
                )
            ],
        )
        is None
    )
    # Another artist's credit under the name does not count for the stored id.
    assert (
        credited_name(
            "Eric Burdon & War",
            [WAR],
            [("musicbrainz_release_credit", [CreditName("Eric Burdon & War", BURDON)])],
        )
        is None
    )
    assert credited_name(None, [WAR], []) is None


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

    def __init__(self) -> None:
        self.urls: list[str] = []

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        self.urls.append(request.url)
        return {
            "id": GROUP,
            "artist-credit": [{"name": "Eric Burdon & War", "artist": {"id": WAR, "name": "War"}}],
        }


def test_the_gateway_reads_a_release_groups_credit_once() -> None:
    http = _Http()
    gateway = MusicBrainzArtistProfileGateway(
        http_client=http,  # type: ignore[arg-type]
        cache=_Cache(),  # type: ignore[arg-type]
        now=lambda: datetime(2026, 11, 4, tzinfo=UTC),
    )

    first = gateway.artist_credit("release-group", GROUP)
    again = gateway.artist_credit("release-group", GROUP)

    assert first == again
    assert first is not None and first[0].name == "Eric Burdon & War"
    assert first[0].artist_name == "War"
    assert len(http.urls) == 1
    assert http.urls[0].startswith(f"https://musicbrainz.org/ws/2/release-group/{GROUP}?")
    with pytest.raises(ValueError, match="release group"):
        gateway.artist_credit("artist", GROUP)
