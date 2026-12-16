"""0.7.99 (unreleased): same-name acts in one Plex artist never get each other's MusicBrainz ids.

Example: the Plex artist "The Other Ones" held 26 tracks of
the Grateful Dead offshoot (MusicBrainz a4c13824..., US 1998-2002) and one track by the
Australian-German band (221bdb79..., disambiguation 'Australian-German band, hit single
"Holiday"'): ``Assorted\\The Other Ones - Holiday.mp3``, carrying its own act's id. After the
reviewer's guids choice of the offshoot, 0.7.98's ``file_ids`` next step offered every file whose
id contradicted the match, Holiday included. Now each such file is weighed on its own and Holiday
is reported ``distinct_act_same_name``. A fake Plex and fake MusicBrainz lookups only.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TCON, TDRC, TIT2, TPE1, TPE2, TXXX
from tests.unit.automation.test_v0797b_plex_agent_mismatch import (
    AUSSIE,
    GUID_AUSSIE,
    GUID_OFFSHOOT,
    OFFSHOOT,
    AgentPlex,
    _no_waits,
    _service,
)

from beatneat.audio.release_identity import read_musicbrainz_identifiers
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.service import AutomationService
from beatneat.domain.plex_agent_identity import (
    CandidateFacts,
    FilesContext,
    catalog_titles_found,
    judge_file_act,
    weigh,
)
from beatneat.providers.http import HttpRequest, ProviderHttpError
from beatneat.providers.musicbrainz_artist_profile import (
    ArtistCatalogTitles,
    ArtistProfile,
    MusicBrainzArtistProfileGateway,
)

__all__ = ["_no_waits"]  # the autouse fixture of the 0.7.97 tests applies here too

_PROFILES = {
    OFFSHOOT: ArtistProfile(
        artist_id=OFFSHOOT,
        name="The Other Ones",
        disambiguation="American rock band formed by former Grateful Dead members",
        country="US",
        area="United States",
        begin_area="San Francisco",
        life_begin="1998",
        life_end="2002",
    ),
    AUSSIE: ArtistProfile(
        artist_id=AUSSIE,
        name="The Other Ones",
        disambiguation='Australian-German band, hit single "Holiday"',
        country="DE",
        area="Germany",
        begin_area="Berlin",
        life_begin="1983",
        life_end="1993",
    ),
}
_CATALOGS = {
    OFFSHOOT: ArtistCatalogTitles(
        artist_id=OFFSHOOT,
        release_groups=("The Strange Remain",),
        recordings=("Banyan Tree", "Sappho", "Corrina"),
    ),
    AUSSIE: ArtistCatalogTitles(
        artist_id=AUSSIE,
        release_groups=("The Other Ones", "Holiday", "We Are What We Are"),
        recordings=("Holiday", "We Are What We Are", "Losing You"),
    ),
}


class _Lookups:
    """The MusicBrainz artist lookups (profiles and catalog titles), or a mirror that is down."""

    def __init__(self, *, down: bool = False) -> None:
        self.down = down
        self.asked: list[str] = []

    def _check(self) -> None:
        if self.down:
            raise ProviderHttpError(
                "MusicBrainz mirror is in a shared temporary cooldown.",
                status=None,
                retryable=True,
                failure_kind="circuit_breaker",
            )

    def profile(self, artist_id: str) -> ArtistProfile | None:
        self.asked.append(f"profile:{artist_id}")
        self._check()
        return _PROFILES.get(artist_id)

    def catalog_titles(self, artist_id: str) -> ArtistCatalogTitles | None:
        self.asked.append(f"titles:{artist_id}")
        self._check()
        return _CATALOGS.get(artist_id)


def _write_mp3(
    path: Path,
    *,
    title: str,
    artist_id: str | None,
    album: str,
    genre: str,
    date: str,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(mpeg_frames(layer=3, frames=120))
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=["The Other Ones"]))
    tags.add(TPE2(encoding=3, text=["The Other Ones"]))
    tags.add(TALB(encoding=3, text=[album]))
    tags.add(TCON(encoding=3, text=[genre]))
    tags.add(TDRC(encoding=3, text=[date]))
    if artist_id is not None:
        tags.add(TXXX(encoding=3, desc="MusicBrainz Album Artist Id", text=[artist_id]))
        tags.add(TXXX(encoding=3, desc="MusicBrainz Artist Id", text=[artist_id]))
    tags.save(path, v2_version=3)


# The offshoot's album folder. The base fixture also writes "The Strange Remain" files
# elsewhere under Music, so tests name the exact file: rglob order differs between Windows
# and Linux (CI).
OFFSHOOT_FOLDER = "Grateful Dead Family/The Other Ones/The Strange Remain"


def _offshoot_file(library: Path, name: str) -> Path:
    return library / OFFSHOOT_FOLDER / name


def _production(
    tmp_path: Path, *, down: bool = False, **settings: Any
) -> tuple[AutomationService, AgentPlex, Path, _Lookups]:
    """The offshoot's album (one file carries the Australian-German band's id by mistake) and the
    band's own "Holiday" in a collection folder, all under one Plex artist matched to the band."""

    service, plex = _service(
        tmp_path,
        backup_directory=str(tmp_path / "backups"),
        backup_strategy="full_file",
        **settings,
    )
    library = tmp_path / "Music"
    plex.tracks.clear()
    folder = OFFSHOOT_FOLDER
    files = [
        (f"{folder}/Banyan Tree.mp3", "Banyan Tree", AUSSIE, "The Strange Remain", "Rock", "1999"),
        (f"{folder}/Sappho.mp3", "Sappho", None, "The Strange Remain", "Rock", "1999"),
        (f"{folder}/Corrina.mp3", "Corrina", None, "The Strange Remain", "Rock", "1999"),
        ("Assorted/The Other Ones - Holiday.mp3", "Holiday", AUSSIE, "Holiday", "Pop", "1987"),
    ]
    for index, (relative, title, artist_id, album, genre, date) in enumerate(files, start=1):
        _write_mp3(
            library / relative,
            title=title,
            artist_id=artist_id,
            album=album,
            genre=genre,
            date=date,
        )
        plex.track(str(800 + index), "700", "/music/" + relative)
    plex.candidates = [
        {"guid": GUID_AUSSIE, "name": "The Other Ones", "score": 100, "year": 1986},
        {
            "guid": GUID_OFFSHOOT,
            "name": "The Other Ones",
            "score": 95,
            "year": 1998,
            "Guid": [{"id": f"mbid://{OFFSHOOT}"}],
        },
    ]
    plex.ids_of_guid[GUID_OFFSHOOT] = OFFSHOOT
    lookups = _Lookups(down=down)
    service._musicbrainz_artist_profiles = lambda: lookups  # type: ignore[method-assign]
    service.add_root(library)
    service.scan(roots=[library])
    return service, plex, library, lookups


_CHOICE = {"rating_keys": ["700"], "guids": {"700": GUID_OFFSHOOT}}


def test_the_minority_act_keeps_its_id_and_only_the_wrong_ids_are_offered(
    tmp_path: Path,
) -> None:
    service, _plex, library, _lookups = _production(tmp_path)
    holiday = library / "Assorted" / "The Other Ones - Holiday.mp3"
    banyan = _offshoot_file(library, "Banyan Tree.mp3")
    try:
        preview = service.invoke("plex.artists.agent_mismatch.preview", _CHOICE)
        (plan,) = preview["artists"]
        step = plan["file_ids"]["next_step"]
        rewrite = service.invoke(step["operation"], step["arguments"])
        both = service.invoke(
            "plex.artists.agent_mismatch.file_ids.preview",
            {**step["arguments"], "paths": [str(banyan), str(holiday)]},
        )
        included = service.invoke(
            "plex.artists.agent_mismatch.file_ids.preview",
            {
                **step["arguments"],
                "paths": [str(banyan), str(holiday)],
                "include_paths": [str(holiday)],
            },
        )
        written = service.invoke(
            "plex.artists.agent_mismatch.file_ids.execute",
            {**step["arguments"], "confirmation_id": rewrite["confirmation_id"]},
        )
        after_holiday = read_musicbrainz_identifiers(holiday)
        after_banyan = read_musicbrainz_identifiers(banyan)
    finally:
        service.close()

    assert preview["identity_check"] == "weighed"
    assert plan["status"] == "ready" and plan["target_musicbrainz_id"] == OFFSHOOT
    file_ids = plan["file_ids"]
    assert file_ids["count"] == 2
    assert file_ids["rewrite_count"] == 1 and file_ids["distinct_act_count"] == 1
    assert file_ids["distinct_acts"] == [str(holiday)]
    assert file_ids["identity_check"] == "weighed"
    assert "Plex groups a library's artists by name" in file_ids["split_note"]
    by_path = {entry["path"]: entry for entry in file_ids["contradicting"]}
    holiday_check = by_path[str(holiday)]["identity"]
    assert holiday_check["verdict"] == "distinct_act_same_name"
    assert holiday_check["own_catalog_titles"] == ["title", "album"]
    assert "holiday" in holiday_check["own_id"]["terms_found"]
    assert holiday_check["own_score"] > holiday_check["target_score"]
    assert by_path[str(banyan)]["identity"]["verdict"] == "rewrite"
    # Only the offshoot's file with the wrong id is offered.
    assert step["arguments"]["paths"] == [str(banyan)]
    assert rewrite["file_count"] == 1 and rewrite["skipped_count"] == 0
    # Named anyway, Holiday is skipped by the rewrite's own check, unless a reviewer includes it.
    assert both["file_count"] == 1
    (skipped,) = both["skipped"]
    assert skipped["reason"] == "distinct_act_same_name" and skipped["path"] == str(holiday)
    assert skipped["identity"]["verdict"] == "distinct_act_same_name"
    assert both["distinct_act_count"] == 1
    assert included["file_count"] == 2 and included["include_paths"]
    assert included["confirmation_id"] != both["confirmation_id"]
    assert written["status"] == "completed" and written["file_count"] == 1
    assert after_banyan is not None and after_banyan.album_artist_ids == (OFFSHOOT,)
    assert after_holiday is not None and after_holiday.album_artist_ids == (AUSSIE,)


def test_a_blind_check_says_so_and_offers_nothing(tmp_path: Path) -> None:
    service, _plex, _library, _lookups = _production(tmp_path, down=True)
    try:
        preview = service.invoke("plex.artists.agent_mismatch.preview", _CHOICE)
    finally:
        service.close()

    assert preview["identity_check"] == "unavailable"
    assert "MusicBrainz did not answer" in preview["identity_check_note"]
    (plan,) = preview["artists"]
    assert plan["identity_check"] == "unavailable"
    assert plan["musicbrainz_lookup_problems"]
    verdicts = {candidate["identity"]["verdict"] for candidate in plan["candidates"]}
    assert "neutral" not in verdicts and "unknown" in verdicts
    assert all(candidate["identity"]["blind"] for candidate in plan["candidates"])
    file_ids = plan["file_ids"]
    assert file_ids["identity_check"] == "unavailable"
    assert file_ids["rewrite_count"] == 0 and file_ids["identity_unknown_count"] == 2
    assert "next_step" not in file_ids
    assert "explicitly include those files in the next preview" in file_ids["include_note"]


def test_rewrite_all_offers_every_contradicting_file_as_before(tmp_path: Path) -> None:
    service, _plex, _library, lookups = _production(
        tmp_path, plex_agent_match_same_name_acts="rewrite_all"
    )
    try:
        preview = service.invoke("plex.artists.agent_mismatch.preview", _CHOICE)
    finally:
        service.close()

    (plan,) = preview["artists"]
    assert plan["file_ids"]["same_name_acts"] == "rewrite_all"
    assert len(plan["file_ids"]["next_step"]["arguments"]["paths"]) == 2
    assert "distinct_acts" not in plan["file_ids"]
    assert not any(item.startswith("titles:") for item in lookups.asked)


def test_the_catalog_titles_can_be_left_out(tmp_path: Path) -> None:
    service, _plex, _library, lookups = _production(tmp_path, plex_agent_match_catalog_titles="off")
    try:
        preview = service.invoke("plex.artists.agent_mismatch.preview", _CHOICE)
    finally:
        service.close()

    (plan,) = preview["artists"]
    # The profiles alone still tell the band's "Holiday" (its description and years) apart.
    assert plan["file_ids"]["distinct_act_count"] == 1
    assert not any(item.startswith("titles:") for item in lookups.asked)


def test_judge_file_act_and_the_catalog_titles() -> None:
    holiday = FilesContext.of(
        folder_names=["Assorted"], tag_texts=["Holiday", "Pop"], dates=["1987"]
    )
    own = weigh(
        CandidateFacts(
            AUSSIE, "The Other Ones", 'Australian-German band, hit single "Holiday"', None, None,
            None, 1983, 1993,
        ),
        artist_title="The Other Ones",
        context=holiday,
    )  # fmt: skip
    target = weigh(
        CandidateFacts(OFFSHOOT, "The Other Ones", "American rock band", None, None, None, 1998),
        artist_title="The Other Ones",
        context=holiday,
    )
    found = catalog_titles_found(["Holiday (Remastered)"], title="Holiday", album="Hits")
    assert found == ("title",)
    distinct = judge_file_act(own, target, own_titles=found)
    assert distinct.verdict == "distinct_act_same_name"
    assert judge_file_act(target, own).verdict == "rewrite"
    even = judge_file_act(target, target)
    assert even.verdict == "identity_unknown"
    blind = judge_file_act(None, target)
    assert blind.verdict == "identity_unknown" and blind.blind
    assert "blind" in blind.reasons[0]
    assert catalog_titles_found(None, title="Holiday", album=None) == ()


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
        assert request.headers["User-Agent"].startswith("BeatNeat/")
        if "/release-group?" in request.url:
            return {
                "release-groups": [{"title": "Holiday"}, {"title": "The Other Ones"}],
                "release-group-count": 2,
            }
        return {"recordings": [{"title": "Holiday"}, {"title": None}], "recording-count": 2}


def test_the_gateway_browses_the_catalog_once_and_caches_it() -> None:
    http = _Http()
    cache = _Cache()
    gateway = MusicBrainzArtistProfileGateway(
        http_client=http,  # type: ignore[arg-type]
        cache=cache,  # type: ignore[arg-type]
        now=lambda: datetime(2026, 11, 4, tzinfo=UTC),
    )

    first = gateway.catalog_titles(AUSSIE)
    again = gateway.catalog_titles(AUSSIE)

    assert first is not None and again is not None
    assert first.release_groups == ("Holiday", "The Other Ones")
    assert first.recordings == ("Holiday",)
    assert again.from_cache and again.release_groups == first.release_groups
    assert len(http.urls) == 2
    assert http.urls[0].startswith("https://musicbrainz.org/ws/2/release-group?artist=" + AUSSIE)
    assert "limit=100" in http.urls[1]
    assert gateway.catalog_titles(OFFSHOOT, fetch=False) is None


@pytest.mark.parametrize("payload", [{"release-groups": "x"}, {}])
def test_an_invalid_browse_is_refused(payload: dict[str, object]) -> None:
    class _Bad(_Http):
        def request_json(self, request: HttpRequest) -> dict[str, object]:
            return payload

    from beatneat.providers.http import ProviderResponseError

    gateway = MusicBrainzArtistProfileGateway(
        http_client=_Bad(),  # type: ignore[arg-type]
        cache=_Cache(),  # type: ignore[arg-type]
        now=lambda: datetime(2026, 11, 4, tzinfo=UTC),
    )
    with pytest.raises(ProviderResponseError):
        gateway.catalog_titles(AUSSIE)
