"""0.9.11: a check of one typed name (or a few items) reads only what it depends on, and answers
what the check of the whole library answers for these items."""

from __future__ import annotations

import json
import random
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import insert, text
from tests.unit.automation.test_v0762_plex_artist_repair import FakePlex, Mapper

from beatneat.application import check_steps, plex_artist_scope
from beatneat.application.artist_alphabet import invalidate_alphabet_names
from beatneat.application.artist_names import alias_graph_key
from beatneat.application.check_steps import CheckStopped
from beatneat.application.plex_integration import PlexClient, PlexIntegrationError, PlexPathMapper
from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache
from beatneat.automation.plex_artist_merge_operations import PlexArtistMergeOperations
from beatneat.automation.plex_artist_repair_operations import (
    CLASSES,
    PlexArtistRepairOperations,
    invalidate_plex_artist_cache,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.artist_alphabet import ConvertedName, record_converted
from beatneat.db.models import (
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
    ProviderArtistAliasModel,
    ProviderResultModel,
)
from beatneat.db.repositories import normalize_path

NOW = datetime(2026, 1, 1, tzinfo=UTC)
ACTS = 96
STYLED = str.maketrans("aeou", "áëöü")
CYRILLIC = str.maketrans("abdefgiklmnoprstuvz", "абдефгиклмнопрстувз")


class FolderPlex(FakePlex):
    """Plex with the ``file`` filter of a section's list."""

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], _t: float, _m: int
    ) -> bytes:
        query = parse_qs(urlparse(url).query)
        if method == "GET" and "file" in query:
            self.requests.append((method, urlparse(url).path, query))
            wanted = query["file"][0].casefold()
            keys = [key for key, track in self.tracks.items() if wanted in track["file"].casefold()]
            return self._page([self._track_item(key) for key in keys], headers)
        return super().__call__(method, url, headers, _t, _m)

    def whole_lists(self) -> int:
        """How often every track of the library was asked for."""

        return sum(
            path == "/library/sections/1/all" and query["type"] == ["10"] and "file" not in query
            for _method, path, query in self.requests
        )


class Made:
    """A made-up library: its rows, its Plex items, and the names worth asking about."""

    def __init__(self, seed: int, root: Path) -> None:
        self.random = random.Random(seed)
        self.root = root
        self.plex = FolderPlex()
        self.rows: dict[type, list[dict[str, Any]]] = {
            model: []
            for model in (
                InventoryRecordModel,
                IdentificationRunModel,
                IdentificationCandidateModel,
                ProviderResultModel,
                ProviderArtistAliasModel,
            )
        }
        self.aliases: set[tuple[str, str]] = set()
        self.names: list[str] = []
        self.converted: dict[str, ConvertedName] = {}
        self._albums = 0
        self._words = set[str]()

    def word(self, parts: int) -> str:
        syllables = [first + second for first in "bdfgklmnprstvz" for second in "aeiou"]
        while True:
            word = "".join(self.random.choice(syllables) for _ in range(parts)).capitalize()
            if word not in self._words:
                self._words.add(word)
                return word

    def item(self, title: str, guid: str | None = None) -> str:
        key = str(1000 + len(self.plex.artists))
        self.plex.artist(key, title, guid)
        return key

    def album(
        self,
        item: str | None,
        artist: str,
        album_artist: str,
        *,
        research: tuple[str, str] | None = None,
        known: bool = True,
        tracks: int = 2,
    ) -> list[int]:
        """An album of files; in Plex under ``item``. ``research``: MusicBrainz's artist and
        what it calls them."""

        self._albums += 1
        folder = f"{self._albums % 7}/Album {self._albums}"
        if item is not None:
            self.plex.album(f"a{self._albums}", item, f"Album {self._albums}")
        records = []
        for number in range(tracks):
            name = f"{folder}/Song {number}.mp3"
            if item is not None:
                key = str(500_000 + len(self.plex.tracks))
                self.plex.track(key, f"a{self._albums}", f"/music/{name}")
            if known:
                records.append(self._file(name, artist, album_artist, research))
        return records

    def _file(
        self, name: str, artist: str, album_artist: str, research: tuple[str, str] | None
    ) -> int:
        path = self.root / name
        record_id = len(self.rows[InventoryRecordModel]) + 1
        run = f"run-{record_id}" if research else None
        self.rows[InventoryRecordModel].append(
            {
                "id": record_id,
                "path": str(path),
                "normalized_path": normalize_path(path),
                "filename": path.name,
                "size_bytes": 1,
                "modified_time_ns": 1,
                "status": "ok",
                "discovered_at": NOW,
                "inspected_at": NOW,
                "title": path.stem,
                "artist": artist,
                "album_artist": album_artist,
                "album": path.parent.name,
                "current_identification_run_id": run,
            }
        )
        if research is None:
            return record_id
        self.rows[IdentificationRunModel].append(
            {
                "id": run,
                "inventory_record_id": record_id,
                "fingerprint_id": 1,
                "source_size_bytes": 1,
                "source_modified_time_ns": 1,
                "resolver_version": "1",
                "scoring_policy_version": "1",
                "status": "completed",
                "created_at": NOW,
            }
        )
        self.rows[IdentificationCandidateModel].append(
            {
                "id": f"candidate-{record_id}",
                "inventory_record_id": record_id,
                "identification_run_id": run,
                "provider": "acoustid+musicbrainz",
                "provider_recording_id": f"recording-{record_id}",
                "title": path.stem,
                "artist": artist,
                "confidence_score": 0.9,
                "rank": 1,
                "status": "proposed",
                "query_summary": "",
                "retrieved_at": NOW,
            }
        )
        self.rows[ProviderResultModel].append(
            {
                "id": f"result-{record_id}",
                "identification_run_id": run,
                "provider": "musicbrainz",
                "result_kind": "recording",
                "external_id": f"recording-{record_id}",
                "payload": json.dumps(
                    {
                        "artist_identities": [
                            {
                                "artist_id": research[0],
                                "credited_name": artist.split(" feat. ")[0],
                                "canonical_name": research[1],
                            }
                        ]
                    }
                ),
                "retrieved_at": NOW,
            }
        )
        return record_id

    def alias(self, artist_id: str, name: str) -> None:
        if (artist_id, alias_graph_key(name)) in self.aliases:
            return
        self.aliases.add((artist_id, alias_graph_key(name)))
        self.rows[ProviderArtistAliasModel].append(
            {
                "provider": "musicbrainz",
                "provider_artist_id": artist_id,
                "normalized_alias": alias_graph_key(name),
                "alias": name,
                "retrieved_at": NOW,
            }
        )

    def acts(self, count: int) -> None:
        """Artists of every kind, one after the other, and misfiled albums among them."""

        for number in range(count):
            act = f"{self.word(2)} {self.word(3)}"
            mbid = f"00000000-0000-4000-8000-{number:012d}"
            guid = f"plex://artist/{number:024x}"
            styled = act.translate(STYLED)
            research = (mbid, act)
            other = self.random.choice(self.names) if self.names else act
            self.names.append(act)
            kind = number % 24
            if kind == 0:  # nothing to say
                self.album(self.item(act, guid), act, act, research=research)
            elif kind == 1:  # another spelling of the title
                self.album(self.item(styled, guid), act, act, research=research)
            elif kind == 2:  # another act's title
                self.album(self.item(self.word(4), guid), act, act, research=research)
            elif kind == 3:  # two artists in one item
                item = self.item(act, guid)
                self.album(item, act, act, research=research)
                self.album(item, other, other, tracks=1)
            elif kind == 4:  # two items of one name, and a third in another spelling
                for title in (act, act, act.upper()):
                    self.album(self.item(title, guid), act, act, research=research)
            elif kind == 5:  # files the library does not have
                self.album(self.item(act, guid), act, act, known=False)
            elif kind == 6:
                self.item(act, guid)
            elif kind == 7:  # credits with a guest
                guest = self.word(4)
                item = self.item(f"{act} feat. {guest}", guid)
                self.album(item, f"{act} feat. {guest}", act, research=research)
                self.album(self.item(act), act, f"{act} feat. {guest}")
            elif kind == 8:  # compilations
                item = self.item("Various Artists" if number % 48 == 8 else "Various")
                self.album(item, act, "Various Artists", research=research)
                self.album(item, act, "VA")
                self.album(item, act, act)
            elif kind == 9:  # another name of the same artist, known from MusicBrainz's aliases
                old = f"{self.word(2)} {self.word(2)}"
                self.alias(mbid, old)
                self.alias(mbid, act)
                self.album(self.item(act, guid), act, act, research=research)
                self.album(self.item(old), old, old)
                self.names.append(old)
            elif kind == 10:  # MusicBrainz writes it otherwise
                self.album(self.item(act.upper()), act.upper(), act.upper(), research=(mbid, act))
            elif kind == 11:  # an album under someone else's item, beside its own
                self.album(self.item(act, guid), act, act, research=research)
                self.album(self.item(self.word(3)), act, act)
            elif kind == 12:  # "Tal, Miro"
                first, last = act.split(" ")
                self.album(self.item(f"{last}, {first}"), act, act, research=research)
                self.album(self.item(act, guid), act, act)
            elif kind == 13:  # with and without "The"
                self.album(self.item(f"The {act}", guid), act, act, research=research)
                self.album(self.item(act), f"The {act}", f"The {act}")
            elif kind == 14:  # joint credits
                partner = self.word(3)
                self.album(self.item(f"{act} & {partner}"), act, f"{act} & {partner}")
                self.album(self.item(act, guid), act, act, research=research)
                self.album(self.item(partner), partner, f"{act}; {partner}")
            elif kind == 15:  # not in Plex yet, and one album that is, in another act's item
                self.album(None, act, act, research=research)
                self.album(self.item(self.word(3)), act.lower(), act.lower())
            elif kind == 16:  # another alphabet
                native = act.lower().translate(CYRILLIC).title()
                self.alias(mbid, native)
                self.alias(mbid, act)
                self.album(self.item(native, guid), native, native, research=(mbid, native))
                self.album(self.item(act), act, act, research=(mbid, native))
                self.names.append(native)
            elif kind == 17:  # converted to your alphabet before
                native = act.lower().translate(CYRILLIC).title()
                records = self.album(self.item(native, guid), act, act, research=(mbid, native))
                self.album(self.item(self.word(3)), native, native)
                self.converted[act.replace(" ", "").casefold()] = ConvertedName(
                    mbid, native, records=frozenset(records)
                )
                self.names.append(native)
            elif kind == 18:  # one tag in two spellings, the title in a third
                item = self.item(act.replace(" ", "-"), guid)
                self.album(item, act, act, research=research)
                self.album(item, styled, styled, research=(mbid, styled))
            elif kind == 19:  # research is not of one mind
                self.album(self.item(act, guid), act, act, research=(mbid, act), tracks=3)
                self.album(self.item(styled), act, act, research=("other-" + mbid, styled))
            elif kind == 20:  # names your settings write
                self.album(self.item(f"{number} Degrees"), f"{number} Degrees", f"{number}°")
                self.album(self.item(f"{number}°"), f"{number}°", f"{number} Degrees")
                self.names += [f"{number} Degrees", f"{number}°"]
            elif kind == 21:  # an album without an album artist
                self.album(self.item(act, guid), act, "", research=research)
            elif kind == 22:  # unknown and known files together
                item = self.item(styled, guid)
                self.album(item, act, act, research=research)
                self.album(item, act, act, known=False)
            else:  # an item that holds albums of three others
                item = self.item(self.word(3), guid)
                for name in (act, other, self.random.choice(self.names)):
                    self.album(item, name, name, tracks=1)

    def store(self, service: AutomationService) -> None:
        with service.session_factory.begin() as session:
            session.execute(text("PRAGMA defer_foreign_keys = ON"))
            session.execute(
                text(
                    "INSERT INTO fingerprints (id, algorithm, algorithm_version, duration_ms, "
                    "fingerprint_payload, fingerprint_digest, generated_at) "
                    "VALUES (1, 'chromaprint', '1', 1, 'AQAA', :digest, :now)"
                ),
                {"digest": "d" * 64, "now": "2026-01-01 00:00:00.000000"},
            )
            for model, rows in self.rows.items():
                if rows:
                    session.execute(insert(model), rows)
            record_converted(session, self.converted, now=NOW)


def _service(
    tmp_path: Path, seed: int = 1, acts: int = ACTS, **settings_update: Any
) -> tuple[AutomationService, Made]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    library = tmp_path / "Music"
    made = Made(seed, library)
    made.acts(acts)
    made.store(service)
    settings = service._settings().model_copy(
        update={
            "plex_enabled": True,
            "plex_credential_ref": "keyring:synthetic",
            "plex_library_key": "1",
            "plex_windows_root": str(library),
            "plex_server_root": "/music",
            "artist_name_preferred_spellings": "\n".join(
                f"{number} Degrees = {number}°" for number in range(20, acts, 24)
            ),
            **settings_update,
        }
    )
    service._settings = lambda: settings  # type: ignore[method-assign]
    client = PlexClient("http://127.0.0.1:32400", transport=made.plex)
    service._configured_plex = lambda **_kwargs: (settings, client, Mapper(library))  # type: ignore[method-assign]
    return service, made


def _forget() -> None:
    invalidate_plex_artist_cache()
    invalidate_artist_name_model_cache()
    invalidate_alphabet_names()


@pytest.fixture(autouse=True)
def _fresh() -> Iterator[None]:
    _forget()
    yield
    _forget()


def _answer(check: PlexArtistRepairOperations, **question: Any) -> dict[str, Any]:
    """What the audit says of the items (not how much was read for it)."""

    answer = check.audit(classes=list(CLASSES), limit=500, **question)
    return {
        "items": {item["rating_key"]: item for item in answer["items"]},
        **{key: answer[key] for key in ("total", "count", "partly_known_count", "next_action")},
    }


SETTINGS: dict[str, dict[str, Any]] = {
    "as shipped": {},
    "MusicBrainz first": {"artist_name_canonical_source": "musicbrainz"},
    "your alphabet": {"artist_names_alphabet": True},
    "track artists on compilations": {"plex_various_artists_tag_authority": "allow_track_artist"},
}


def _questions(made: Made) -> list[dict[str, Any]]:
    """Every name and title, parts of names, and items chosen by their keys."""

    names = [
        *made.names,
        *(artist["title"] for artist in made.plex.artists.values()),
        *(value[2:5] for value in made.names[::7]),
        *(value[3:9].upper() for value in made.names[::7]),
        "various artists",
        "various",
        "degrees",
        "feat",
        "nobody at all",
        "&",
    ]
    items = list(made.plex.artists)
    return [
        *({"query": value} for value in dict.fromkeys(" ".join(name.split()) for name in names)),
        *({"rating_keys": made.random.sample(items, count)} for count in (1, 1, 3, 8) * 8),
    ]


@pytest.mark.parametrize("name", SETTINGS)
def test_a_typed_name_gets_the_answer_of_the_whole_check(tmp_path: Path, name: str) -> None:
    service, made = _service(tmp_path, seed=len(name), **SETTINGS[name])
    # Some albums are in the item of an artist that has nothing to do with them.
    for album in made.plex.albums.values():
        if made.random.random() < 0.15:
            album["artist"] = made.random.choice(list(made.plex.artists))
    # And Plex lists some files twice, in items of two artists.
    for track in list(made.plex.tracks.values()):
        if made.random.random() < 0.05:
            key = str(800_000 + len(made.plex.tracks))
            made.plex.track(key, made.random.choice(list(made.plex.albums)), track["file"])
    check = PlexArtistRepairOperations(service)
    questions = _questions(made)
    try:
        apart = []
        for number, question in enumerate(questions):
            if number % 25 == 0:
                _forget()  # nothing kept of the questions before
            apart.append(_answer(check, **question))
        _forget()
        assert {analysis.item_class for analysis in _whole(check).result.ordered()} == set(CLASSES)
        merges = 0
        for question, answer in zip(questions, apart, strict=True):
            assert answer == _answer(check, **question), question
            merges += any(item["class"] == "duplicate_items" for item in answer["items"].values())
        assert merges > 5
    finally:
        service.close()


def _whole(check: PlexArtistRepairOperations) -> Any:
    settings, client, mapper = check._context()
    return check._snapshot(settings, client, mapper, refresh=False)[0]


def _bare(preview: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in preview.items()
        if key not in {"confirmation", "preview_id", "performance", "generated_at", "sources"}
    }


def test_previews_of_a_few_items_never_list_every_track(tmp_path: Path) -> None:
    service, made = _service(tmp_path, seed=3)
    repairs = PlexArtistRepairOperations(service)
    merges = PlexArtistMergeOperations(service)
    try:
        page = repairs.audit(classes=list(CLASSES), limit=500, repairable_only=True)["items"]
        keys = [item["rating_key"] for item in page][:12]
        twins = [
            analysis.facts.rating_key
            for analysis in _whole(repairs).result.ordered()
            if analysis.item_class == "duplicate_items"
        ][:9]
        assert keys and twins
        whole = _bare(repairs.preview(keys)), _bare(merges.preview_merge(twins))
        now = repairs.items_now(keys[:3])

        _forget()
        made.plex.requests.clear()
        assert (_bare(repairs.preview(keys)), _bare(merges.preview_merge(twins))) == whole
        _forget()
        assert repairs.items_now(keys[:3]) == now
        assert made.plex.whole_lists() == 0
    finally:
        service.close()


def test_what_a_name_read_is_kept_for_the_next_question(tmp_path: Path) -> None:
    service, made = _service(tmp_path)
    check = PlexArtistRepairOperations(service)
    title = made.names[0]
    try:
        first = check.audit(classes=list(CLASSES), query=title, refresh=True)
        assert first["sources"]["whole_library"] is False
        assert first["summary"]["items"] == first["total"] == 1
        asked = len(made.plex.requests)
        again = check.audit(classes=list(CLASSES), query=title)
        assert again["performance"]["cached"] is True
        assert again["items"] == first["items"]
        assert len(made.plex.requests) == asked

        # Plex's list of artists is a little old by now: Check reads it again.
        key = first["items"][0]["rating_key"]
        made.plex.artists[key]["title"] = "Someone Else"
        check.audit(classes=list(CLASSES), query=title, refresh=True)
        assert check.audit(classes=["unrelated"], query=title)["items"][0]["title"] == (
            "Someone Else"
        )
        # A check of everything answers from then on, until a name is read anew.
        assert check.audit(refresh=True)["sources"]["whole_library"] is True
        assert check.audit(query=title)["sources"]["whole_library"] is True
        assert check.audit(query=title, refresh=True)["sources"]["whole_library"] is False
        assert made.plex.whole_lists() == 1
    finally:
        service.close()


def test_a_question_that_reaches_too_far_is_the_whole_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, made = _service(tmp_path)
    check = PlexArtistRepairOperations(service)
    said: list[tuple[int, int | None, str]] = []
    try:
        monkeypatch.setattr(plex_artist_scope, "MAX_SCOPE_ITEMS", 20)
        answer = check.audit(
            classes=list(CLASSES),
            query="a",
            progress=lambda done, total, text: said.append((done, total, text)),
        )
        assert answer["sources"]["whole_library"] is True
        assert answer["total"] > 20
        assert made.plex.whole_lists() == 1
        positions = [done for done, _total, _text in said]
        assert positions == sorted(positions)
        assert {total for _done, total, _text in said} == {len(made.rows[InventoryRecordModel])}
        assert said[0][2].startswith("Step 1 of 5. Reading Plex")
    finally:
        service.close()


def test_an_artists_folders_are_asked_for_as_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, made = _service(tmp_path)
    check = PlexArtistRepairOperations(service)
    act = made.names[0]
    own = next(key for key, item in made.plex.artists.items() if item["title"] == act)
    others = [key for key in made.plex.artists if key != own][:6]
    for other in others:
        made.album(other, act, act)

    def folders() -> list[str]:
        asked = [query["file"][0] for _m, _path, query in made.plex.requests if "file" in query]
        made.plex.requests.clear()
        return asked

    try:
        with service.session_factory.begin() as session:
            session.execute(insert(InventoryRecordModel), made.rows[InventoryRecordModel][-12:])
        found = _answer(check, query=act)
        assert set(found["items"]) == {own, *others}
        # A small library is one folder; what was asked for is not asked again.
        assert folders() == ["/music/"]
        assert _answer(check, query=act.upper()) == found
        assert folders() == []

        _forget()
        monkeypatch.setattr(plex_artist_scope, "MAX_FOLDER_FILES", 3)
        monkeypatch.setattr(check_steps, "REPORT_SECONDS", 0.0)
        said: list[str] = []
        assert _answer(check, query=act, progress=lambda *step: said.append(step[2])) == found
        folder_step = "Step 5 of 5. Asking Plex which artists hold these files"
        assert f"{folder_step}: 1 of 7 folders" in said
        assert f"{folder_step}: 7 of 7 folders" in said
        asked = folders()
        assert len(asked) == 7
        assert all(name.startswith(tuple("0123456")) for name in (part[1:] for part in asked))

        _forget()
        monkeypatch.setattr(plex_artist_scope, "MAX_FOLDER_LOOKUPS", 6)
        assert made.plex.whole_lists() == 0
        assert _answer(check, query=act) == found
        assert made.plex.whole_lists() == 1
    finally:
        service.close()


def test_a_file_that_plex_lists_twice_is_shown_in_both_items(tmp_path: Path) -> None:
    service, made = _service(tmp_path)
    act, stranger = made.names[0], made.names[7]
    own, other = (
        next(key for key, item in made.plex.artists.items() if item["title"] == name)
        for name in (act, stranger)
    )
    # A NAS volume has two names, and Plex read the music folder under each of them.
    plain, volume = "/share/Media/Music", "/share/CACHEDEV1_DATA/Media/Music"
    file = next(
        track["file"]
        for track in made.plex.tracks.values()
        if made.plex.albums[track["album"]]["artist"] == own
    )
    album = next(key for key, item in made.plex.albums.items() if item["artist"] == other)
    for track in made.plex.tracks.values():
        track["file"] = track["file"].replace("/music", plain)
    made.plex.track("900001", album, file.replace("/music", volume))
    settings, client, mapper = service._configured_plex()
    mapper = PlexPathMapper(str(mapper.root), plain)
    service._configured_plex = lambda **_kwargs: (settings, client, mapper)  # type: ignore[method-assign]
    check = PlexArtistRepairOperations(service)
    try:
        found = _answer(check, query=act)
        assert set(found["items"]) == {own, other}
        assert made.plex.whole_lists() == 0
        _forget()
        check.audit()
        assert _answer(check, query=act) == found
    finally:
        service.close()


@pytest.mark.parametrize("question", [{"query": "a"}, {}])
def test_cancel_ends_a_check_and_leaves_nothing_half_read(
    tmp_path: Path, question: dict[str, Any]
) -> None:
    service, _made = _service(tmp_path, acts=48)
    check = PlexArtistRepairOperations(service)
    try:
        whole = _answer(check, **question)
        _forget()
        ended = 0
        for polls in (0, 1, 2, 3, 5, 8, 13, 21, 34, 55):
            left = iter(range(polls))
            try:
                check.audit(is_cancelled=lambda left=left: next(left, None) is None, **question)
            except CheckStopped:
                ended += 1
            assert _answer(check, **question) == whole
            if polls % 2:
                _forget()
        assert ended >= 3
    finally:
        service.close()


def test_a_plex_that_stops_answering_is_said(tmp_path: Path) -> None:
    service, made = _service(tmp_path, acts=24)
    check = PlexArtistRepairOperations(service)
    answer = made.plex.__class__.__call__

    class Broken(FolderPlex):
        def __call__(self, method: str, url: str, *rest: Any) -> bytes:
            if "type=10" in url or "allLeaves" in url:
                raise PlexIntegrationError("Plex did not answer.")
            return answer(made.plex, method, url, *rest)

    client = PlexClient("http://127.0.0.1:32400", transport=Broken())
    settings, _client, mapper = service._configured_plex()
    service._configured_plex = lambda **_kwargs: (settings, client, mapper)  # type: ignore[method-assign]
    try:
        for question in ({"query": made.names[0]}, {}):
            with pytest.raises(ValueError, match="did not answer"):
                check.audit(**question)
    finally:
        service.close()


def test_name_index_and_progress_ignore_files_missing_from_the_library(tmp_path: Path) -> None:
    from sqlalchemy import update

    from beatneat.application.artist_name_slice import read_name_index, read_record_ids
    from beatneat.application.artist_names import count_library_songs

    service, _ = _service(tmp_path, acts=24)
    try:
        factory = service.session_factory
        index = read_name_index(factory)
        assert index.tags and read_record_ids(factory, index, index.tags)
        with factory.begin() as session:
            session.execute(update(InventoryRecordModel).values(status="missing"))
        assert not read_name_index(factory).tags
        assert not read_record_ids(factory, index, index.tags)
        assert count_library_songs(factory) == 0
    finally:
        service.close()


def test_accented_plex_title_has_the_same_match_in_a_short_check(tmp_path: Path) -> None:
    service, made = _service(tmp_path, acts=24)
    try:
        key = next(iter(made.plex.artists))
        made.plex.artists[key]["title"] = "Café North"
        check = PlexArtistRepairOperations(service)
        found = check.audit(classes=list(CLASSES), query="cafe north", refresh=True)
        assert [item["rating_key"] for item in found["items"]] == [key]
        assert not found["sources"]["whole_library"]
    finally:
        service.close()
