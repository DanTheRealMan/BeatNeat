import contextlib
from pathlib import Path
from types import SimpleNamespace as N

from beatneat.application.plex_integration import PlexIntegrationError
from beatneat.automation import runs
from beatneat.automation import service as s
from beatneat.ui.plex_sync_rows import found_text, sync_review

P = Path("C:/fake/1.mp3")


def fake():
    obj = object.__new__(s.AutomationService)
    obj._cached_plex_preview = lambda *a, **kw: None
    obj._settings = lambda: N(plex_sync_mode="manual", plex_various_artists_after_sync=False)
    return obj


def test_cancel_before_new_preview_lists_unsent_paths():
    result = fake().execute_plex_sync([P], confirmation_id="x", is_cancelled=lambda: True)
    assert result["cancelled"]
    assert result["sent_paths"] == result["part_sent_paths"] == [] and result["unsent_paths"] == [
        str(P)
    ]


def execute(monkeypatch, stop, with_cache=True):
    calls = []
    obj = fake()
    settings = N(
        plex_sync_mode="manual",
        plex_various_artists_after_sync=False,
        plex_library_key="1",
        plex_refresh_metadata=True,
        plex_poster_upload="once_per_album",
    )
    obj._settings = lambda: settings
    client = N(update_track_metadata=lambda *a, values: calls.append(values))
    obj._configured_plex = lambda: (settings, client, N())
    diffs = {"title": ["Song", "Old"], "date": ["2020", None]}
    item = dict(
        source_path=str(P),
        status="different",
        rating_key="4",
        effective_expected=dict(title="Song", date="2020"),
        differences=diffs,
    )
    preview = dict(preview_id="x", preview=dict(comparisons=[item], target_directories=[]))
    obj._plex_scan_plan = lambda *a, **kw: N(directories=[])
    obj._plex_activity_memory = {}
    obj.session_factory = None
    monkeypatch.setattr("beatneat.db.plex_fields.file_change", lambda *_: None)
    monkeypatch.setattr(s, "WorkflowActivityEventStore", lambda _: N(append=lambda **k: None))
    monkeypatch.setattr(s, "album_watermark", lambda *_: None)
    obj._run_plex_mutation = lambda f, *a, **kw: f(*a, **kw)
    op = "plex.sync.execute"
    st = runs._RunState("r", op, runs.spec_of(op), None, "api", {}, [], 1, "", "running")
    st.progress_document()
    seq = []
    messages = []

    def progress(*args):
        messages.append(args[-1])
        st.position_progress(*args)
        seq.append(st.progress_document()["percent"])

    if with_cache:
        obj._cached_plex_preview = lambda *a, **kw: preview
    else:

        def compare(*a, progress, **kw):
            s._PlexProgressTracker(total=2, callback=progress).complete(
                "completed", "Plex comparison complete"
            )
            return preview

        obj.preview_plex_sync = compare
    result = obj.execute_plex_sync(
        [P],
        confirmation_id="x",
        leave_out={P: ["date"]},
        allowed_fields={"title"},
        progress=progress,
        is_cancelled=lambda: (stop and len(seq) > 0) or bool(calls),
    )
    assert result["cancelled"]
    if not with_cache:
        assert messages[0].startswith("Step 1 of 2 · Comparing")
        assert messages[-1].startswith("Step 2 of 2 · Sending")
    return calls, seq


def test_cancel_before_write(monkeypatch):
    assert not execute(monkeypatch, True)[0]


def test_title_only_never_fills_a_blank_date(monkeypatch):
    assert execute(monkeypatch, False)[0] == [dict(title="Song")]


def test_new_preview_and_send_never_lose_progress(monkeypatch):
    _, seq = execute(monkeypatch, False, False)
    assert seq == sorted(seq), seq


def test_rejected_shared_cover_counts_for_no_song(monkeypatch):
    obj = fake()
    obj._run_plex_mutation = lambda f, *a, **kw: f(*a, **kw)
    obj._settings = lambda: N(plex_poster_upload_max_pixels=10, plex_poster_upload_jpeg_quality=80)
    monkeypatch.setattr(
        s, "read_media_embedded_front_cover", lambda p: N(data=b"cover", mime_type="image/jpeg")
    )
    monkeypatch.setattr(s, "_plex_safe_artwork_for_upload", lambda x, **kw: x)
    items = [
        dict(
            source_path=str(P.with_name(n + ".mp3")),
            rating_key=n,
            artwork_rating_key="9",
            differences={"artwork": ["present", None]},
            effective_expected={"artwork": "present"},
        )
        for n in ("1", "2")
    ]
    assert obj._mark_shared_poster_uploads(items, lambda _: {"artwork"}) == 1
    notes = s.SyncNotes()
    notes.seen(items)

    def refuse(*args):
        raise PlexIntegrationError("no")

    def client(send):
        return N(
            set_item_artwork=send,
            list_tracks_by_rating_keys=lambda keys: (N(rating_key=keys[0], parent_rating_key="9"),),
        )

    for item in items:
        with contextlib.suppress(PlexIntegrationError):
            obj._update_plex_comparison(client(refuse), "1", item, notes=notes)
    got = notes.outcome({i["source_path"]: {"artwork"} for i in items})
    assert not got["sent_paths"] and len(got["part_sent_paths"]) == 1, got
    assert notes.shared_count(items) == notes.covers == 0
    for item in items:
        obj._update_plex_comparison(client(lambda *_: None), "1", item, notes=notes)
    got = notes.outcome({i["source_path"]: {"artwork"} for i in items})
    assert got["sent_paths"] == [i["source_path"] for i in items]
    assert notes.shared_count(items) == notes.covers == 1


def test_cancel_after_comparison_discards_preview():
    obj = fake()
    settings = N(
        plex_library_key="1",
        plex_sync_mode="x",
        plex_refresh_metadata=True,
        plex_empty_field_policy="preserve_plex",
        plex_windows_root=str(P.parent),
        plex_server_root="/fake",
        plex_scan_parent_min_siblings=2,
        plex_scan_parent_max_subfolders=10,
        plex_merge_sync_album_splits=False,
    )
    obj._configured_plex = lambda: (settings, N(), N())
    obj._inventory_records = lambda *a, **kw: [N(path=P, size_bytes=10, modified_time_ns=1)]
    stop = []

    def compare(*a, **kw):
        stop.append(True)
        return dict(
            counts=dict(synchronized=1),
            items=[
                dict(
                    source_path=str(P),
                    status="synchronized",
                    differences={},
                    artist_rating_key="2",
                    effective_expected={"album_artist": "Vale"},
                )
            ],
            progress_events=[],
            progress_event_count=0,
        )

    obj.compare_plex = compare
    stored = []
    obj._store_plex_preview = lambda *a, **kw: stored.append(True)
    result = obj.preview_plex_sync([P], is_cancelled=lambda: bool(stop))
    assert stop
    assert result.get("cancelled") and not stored
    assert "confirmation_id" not in result
    assert "There is nothing to send" not in found_text(sync_review(result))


def send(item, client, fields, notes):
    svc = object.__new__(s.AutomationService)
    svc._run_plex_mutation = lambda f, *a, **k: f(*a, **k)
    svc._update_plex_comparison(client, "1", item, allowed_fields=fields, notes=notes)


def test_excluded_artist_blocks_coupled_album_write():
    item = dict(
        source_path=str(P),
        status="different",
        rating_key="7",
        effective_expected=dict(album="New", album_artist="Juniper"),
        differences={"album": ["New", "Old"], "album_artist": ["Juniper", "Vale"]},
    )
    review = sync_review(
        dict(
            preview=dict(comparisons=[item]),
            plex_artist_changes=[
                dict(paths=[str(P)], plex_artist="Vale", expected_album_artist="Juniper")
            ],
        )
    )
    assert review.left_fields() == {str(P): ["album_artist"]}
    allowed = s.fields_without(
        [str(P)], s._plex_sync_leave_out({"leave_out": review.left_fields()}), s._PLEX_SYNC_FIELDS
    )
    calls = []
    send(
        item,
        N(update_track_metadata=lambda *a, values: calls.append(values)),
        next(iter(allowed.values())),
        s.SyncNotes(),
    )
    assert not calls


def test_accepted_title_survives_rejected_cover_request(monkeypatch):
    item = dict(
        source_path=str(P),
        status="different",
        rating_key="7",
        effective_expected=dict(title="New", artwork="present"),
        differences={"title": ["New", "Old"], "artwork": ["present", None]},
    )
    monkeypatch.setattr(s, "read_media_embedded_front_cover", lambda *_: None)
    calls = []

    def refused(*a):
        raise s.PlexIntegrationError("refused")

    notes = s.SyncNotes()
    with contextlib.suppress(s.PlexIntegrationError):
        send(
            item,
            N(update_track_metadata=lambda *a, values: calls.append(values), refresh_item=refused),
            {"title", "artwork"},
            notes,
        )
    assert calls == [dict(title="New")]
    assert notes.outcome({str(P): {"title", "artwork"}})["part_sent_paths"] == [str(P)]


def test_unreachable():
    p = "C:/fake/A.mp3"
    was = sync_review(
        dict(
            preview=dict(
                comparisons=[
                    dict(source_path=p, status="different", differences=dict(title=["A", "B"]))
                ]
            )
        )
    )
    now = sync_review(
        dict(
            preview=dict(
                comparisons=[dict(source_path="C:/fake/other.mp3", status="synchronized")]
            ),
            not_compared=[dict(check="tags", reason="not_reached", paths=[p])],
        )
    )
    assert now.away
    again = was.recheck({0}, now)
    assert not again.matched and again.unread == {0}, (again.matched, again.unread)


def test_worker_stops_between_edit_and_clear():
    item = dict(
        source_path=str(P),
        rating_key="7",
        empty_field_policy="clear_plex",
        effective_expected=dict(title="New", date=None),
        differences={"title": ["New", "Old"], "date": [None, "2020"]},
    )
    calls = []
    client = N(
        update_track_metadata=lambda *a, **kw: calls.append("title"),
        clear_track_metadata=lambda *a, **kw: calls.append("date"),
    )
    obj = fake()
    obj._run_plex_mutation = lambda f, *a, **kw: f(*a, **kw)
    notes = s.SyncNotes()
    obj._update_plex_comparison(client, "1", item, notes=notes, is_cancelled=lambda: bool(calls))
    assert calls == ["title"]
    assert notes.outcome({str(P): {"title", "date"}})["part_sent_paths"] == [str(P)]


def test_preview_explains_why_album_waits():
    item = dict(
        source_path=str(P),
        status="different",
        rating_key="7",
        effective_expected=dict(album="New", album_artist="Juniper"),
        differences={"album": ["New", "Old"], "album_artist": ["Juniper", "Vale"]},
    )
    review = sync_review(
        dict(
            preview=dict(comparisons=[item]),
            plex_artist_changes=[
                dict(paths=[str(P)], plex_artist="Vale", expected_album_artist="Juniper")
            ],
        )
    )
    assert not review.sent
    assert any("together" in row.why for row in review.rows)


def test_cancel_stops_next_page_and_upload():
    import pytest

    from beatneat.application.plex_integration import PlexClient

    calls = []

    def send(*args):
        calls.append(args[0])
        return b'{"MediaContainer":{"Metadata":[{"ratingKey":"1","title":"Wave"}]}}'

    client = PlexClient("https://plex.invalid", transport=send, upload_transport=send)
    guarded = client.with_request_guard(lambda: bool(calls))
    with pytest.raises(PlexIntegrationError):
        guarded.list_artists("1", page_size=1)
    with pytest.raises(PlexIntegrationError):
        guarded.set_item_artwork("1", b"cover", "image/jpeg")
    assert calls == ["GET"]


def test_folder_sync_reads_the_last_page_past_one_hundred_thousand(monkeypatch):
    obj = fake()
    obj.session_factory = lambda: contextlib.nullcontext(None)
    monkeypatch.setattr(
        s,
        "RootRepository",
        lambda _: N(list_roots=lambda: [N(path=P.parent, available=True, recursive=True)]),
    )
    pages = []

    def page(*, limit, offset, inventory_filter):
        pages.append(offset)
        return [N()] * min(limit, 100_002 - offset)

    monkeypatch.setattr(s, "InventoryRepository", lambda _: N(list_page=page))
    rows, _ = obj._plex_folder_records([P.parent])
    assert len(rows) == 100_002 and pages[-1] == 100_000


def test_cancel_while_fetching_posters_does_not_cache_a_failed_read(monkeypatch):
    from threading import Lock

    obj = fake()
    obj._settings = lambda: N(
        plex_check_unfetchable_poster="poster_missing",
        plex_check_poster_size="off",
        plex_poster_upload_max_pixels=100,
    )
    obj._plex_artwork_fingerprint_cache = {}
    obj._plex_artwork_fingerprint_cache_lock = Lock()
    obj._local_cover_fingerprints = lambda records: ({}, 0)
    sent = []

    def fetch(client, path):
        sent.append(path)
        raise PlexIntegrationError("cancelled")

    monkeypatch.setattr(s, "_plex_poster_fetch", fetch)
    paths = [P.with_name(f"Song {i}.mp3") for i in range(8)]
    obj._plex_artwork_equivalence(
        N(),
        records=[N(path=path, artwork_count=1) for path in paths],
        mapped={str(path): str(i) for i, path in enumerate(paths)},
        tracks_by_path={str(i): N(has_artwork=True, artwork_path=str(i)) for i in range(8)},
        is_cancelled=lambda: bool(sent),
    )
    assert len(sent) == 1 and not obj._plex_artwork_fingerprint_cache
