from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace as N

from beatneat.application.plex_integration import PlexIntegrationError
from beatneat.automation import service as s
from beatneat.automation.plex_album_covers import settle_album_covers
from beatneat.automation.plex_artist_changes import artist_item_changes

P = Path("C:/fake/1.mp3")


def test_unread_album_members_defer_cover():
    a, b = "0" * 16, "f" * 16
    choices = [(str(P), a), (str(P.with_name("2.mp3")), b), (str(P.with_name("3.mp3")), b)]

    def compare(n):
        records = [
            N(path=Path(p), album="City", artist="A", album_artist="A", artwork_count=1)
            for p, _ in choices[:n]
        ]
        tracks = {
            str(i): N(album="City", parent_rating_key="5", artwork_path="thumb") for i in range(n)
        }
        paths = {p: str(i) for i, (p, _) in enumerate(choices[:n])}
        svc = N(
            session_factory=lambda: nullcontext(
                N(
                    execute=lambda stmt: (
                        []
                        if "scan_roots" in str(stmt)
                        else [("City", p, 50, 100) for p, _ in choices]
                    )
                )
            ),
            _local_cover_fingerprints=lambda rs: (
                {str(r.path): dict(choices)[str(r.path)] for r in rs},
                0,
            ),
            _known_poster_fingerprint=lambda _: b,
            _folder_art=lambda: N(
                _cached_analyses=lambda *_: {}, _folder_image_fingerprints=lambda _: {}
            ),
        )

        def fail(*_):
            raise PlexIntegrationError("unreachable")

        return settle_album_covers(
            svc,
            N(list_album_tracks=fail),
            None,
            records=records,
            mapped=paths,
            tracks_by_path=tracks,
            equivalence={str(P): False, **{p: True for p, _ in choices[1:]}},
            findings={},
        )

    assert str(P) in compare(3)
    assert compare(1)[str(P)].get("membership_unread")


def test_each_other_path_is_mapped_once():
    def scope(n):
        others = [
            ("Greatest Hits", str(P.with_name("other" + str(i) + ".mp3")), 1, 1) for i in range(n)
        ]
        rows = [
            N(
                path=P.with_name(str(i) + ".mp3"),
                artist="A" + str(i),
                album_artist="A" + str(i),
                album="Greatest Hits",
                artwork_count=1,
            )
            for i in range(n)
        ]
        tracks = {
            str(i): N(album="Greatest Hits", parent_rating_key=str(i), artwork_path="thumb")
            for i in range(n)
        }
        mapped = {str(r.path): str(i) for i, r in enumerate(rows)}
        svc = N(
            session_factory=lambda: nullcontext(
                N(execute=lambda stmt: [] if "scan_roots" in str(stmt) else others)
            ),
            _local_cover_fingerprints=lambda rs: ({str(r.path): "0" * 16 for r in rs}, 0),
        )
        maps = []
        mapper = N(to_plex=lambda p: maps.append(p) or p.stem)
        client = N(list_album_tracks=lambda key: [N(file_path=key), N(file_path="other" + key)])
        settle_album_covers(
            svc,
            client,
            mapper,
            records=rows,
            mapped=mapped,
            tracks_by_path=tracks,
            equivalence=dict.fromkeys(mapped, False),
            findings={},
        )
        return len(maps)

    small, big = scope(64), scope(128)
    assert big <= 2 * small, (small, big)


def test_artist_names_members_and_inventory_are_grouped(monkeypatch):
    calls = []

    class Client:
        def list_artists(self, *a, **kw):
            calls.append("names")
            return []

        def list_track_membership(self, *a, **kw):
            calls.append("members")
            return [
                N(file_paths=(str(i),), artist_rating_key=str(i), album_rating_key="9")
                for i in range(100)
            ]

        def has_artist_named(self, *a):
            calls.append("name")
            return False

        def list_artist_tracks(self, k):
            calls.append("tracks")
            return [N(file_path=k)]

    items = [
        dict(
            source_path=str(i),
            artist_rating_key=str(i),
            differences={"album_artist": ["Artist " + str(i), "Old name"]},
            effective_expected=dict(album_artist="Artist " + str(i)),
        )
        for i in range(100)
    ]
    obj = object.__new__(s.AutomationService)
    obj._settings = lambda: N(plex_various_artists_tag_authority="enforce")
    obj.session_factory = lambda: nullcontext(None)

    def records(paths, **kw):
        calls.append("inventory")
        return [N(album_artist="Artist " + p.stem, artist="Artist " + p.stem) for p in paths]

    obj._inventory_records = records
    monkeypatch.setattr(
        "beatneat.db.review_repository.IdentificationReviewRepository",
        lambda _: N(paths_with_applied_marker=lambda *_: set()),
    )
    result = artist_item_changes(
        obj,
        Client(),
        N(to_windows=lambda n: P.with_name(n + ".mp3")),
        library_key="1",
        items=items,
        checks=[],
        own_names={str(i) for i in range(100)},
    )
    assert len(result) == 100
    assert sorted(calls) == ["inventory", "members", "names"]


def test_only_current_library_files_vote():
    from beatneat.automation.plex_album_covers import _files_not_compared

    queries = []

    def read(statement):
        sql = str(statement)
        queries.append(sql)
        if "scan_roots" in sql:
            return [(str(P.parent), True)]
        return []

    obj = N(session_factory=lambda: nullcontext(N(execute=read)))
    _files_not_compared(obj, {("plex", "5", ""): [N(album="Dunes")]}, set())
    assert "inventory_records.normalized_path" in queries[-1]
    assert "inventory_records.status" in queries[-1]


def test_unchecked_album_never_becomes_a_match_or_upload():
    from beatneat.automation.plex_album_covers import leave_album_cover
    from beatneat.automation.plex_sync_coverage import item_not_compared, not_compared

    item = dict(
        source_path=str(P),
        status="different",
        differences={"artwork": ["present", "missing"]},
        expected={"artwork": "present"},
    )
    leave_album_cover(item, {"membership_unread": True})
    assert not item["differences"] and "album_cover" not in item
    item["not_compared"] = item_not_compared("ok", item, covers=True)
    (gap,) = not_compared([item])
    assert gap["paths"] == [str(P)]
    assert gap["reason"] == "membership_unread"
    assert "songs on this album" in gap["message"]


def test_incomplete_membership_is_no_vote():
    import pytest

    from beatneat.application.plex_integration import PlexClient

    def answer(*args):
        return (
            b'{"MediaContainer":{"Metadata":[{"ratingKey":"2",'
            b'"Media":[{"Part":[{"file":"/song"}]}]},{"ratingKey":"3"}]}}'
        )

    client = PlexClient("https://plex.invalid", transport=answer)
    with pytest.raises(PlexIntegrationError):
        client.list_track_membership("1", require_complete=True)
