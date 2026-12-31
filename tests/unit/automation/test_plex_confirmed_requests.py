"""Synthetic Plex. A later observation never grants permission for a write."""

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from beatneat.application.plex_integration import PlexIntegrationError
from beatneat.automation import service as app
from beatneat.ui.plex_sync_parts import Sending, send_parts
from beatneat.ui.plex_sync_rows import Left, cancelled_review, sync_review


def song(key="1", parent="10", fields=("title", "artwork")):
    values = dict(title="Song " + key, artwork="present", date="1998")
    return dict(
        source_path=key + ".mp3",
        rating_key=key,
        artwork_rating_key=parent,
        status="different" if fields else "synchronized",
        expected=values,
        differences={k: (values[k], "old") for k in fields},
    )


def preview(*items):
    return dict(
        confirmation_id="confirmed",
        preview=dict(comparisons=list(items), sources=[dict(path=x["source_path"]) for x in items]),
    )


@pytest.fixture
def writer(monkeypatch):
    service = object.__new__(app.AutomationService)
    service._settings = lambda: SimpleNamespace(
        plex_poster_upload_max_pixels=1000, plex_poster_upload_jpeg_quality=90
    )
    service._run_plex_mutation = lambda fn, *a, **kw: fn(*a, **kw)
    picture = SimpleNamespace(data=b"picture", mime_type="image/png")
    monkeypatch.setattr(app, "read_media_embedded_front_cover", lambda _: picture)
    monkeypatch.setattr(app, "_plex_safe_artwork_for_upload", lambda x, **kw: x)
    return service


@pytest.mark.parametrize("moved", ["poll", "last_read", "missing", "unlisted"])
def test_a_cover_needs_the_same_confirmed_album_at_dispatch(writer, moved):
    original = song(fields=("artwork",))
    if moved == "unlisted":
        original.update(status="not_in_plex", rating_key=None, artwork_rating_key=None)
    client = Mock()
    client.list_tracks_by_rating_keys.return_value = (
        () if moved == "missing" else (SimpleNamespace(rating_key="1", parent_rating_key="20"),)
    )
    notes = app.SyncNotes()
    notes.seen([original])
    retry = song(parent="20" if moved == "poll" else "10", fields=("artwork",))
    writer._update_plex_comparison(client, "1", retry, notes=notes)
    client.set_item_artwork.assert_not_called()
    assert notes.outcome({"1.mp3": {"artwork"}})["unsent_paths"] == ["1.mp3"]


def test_a_retry_cannot_acquire_a_field_track_or_value(writer):
    client = Mock()
    notes = app.SyncNotes()
    notes.seen([song(fields=("title",))])
    for change in (dict(rating_key="9"), dict(expected=dict(title="Other")), {}):
        item = song(fields=("date", "title")) | change
        writer._update_plex_comparison(client, "1", item, notes=notes)
    assert [c.kwargs["values"] for c in client.update_track_metadata.call_args_list] == [
        {"title": "Song 1"}
    ]


@pytest.mark.parametrize("sent", ["sent_paths", "part_sent_paths"])
def test_continue_reads_back_instead_of_forgetting_the_send(sent):
    before = replace(sync_review(preview(song())), cuts=(1,))
    calls = Mock()
    calls.compare.side_effect = [preview(song()), preview(song(fields=()))]
    calls.send.return_value = {"cancelled": True, sent: ["1.mp3"], "unsent_paths": []}
    state = Sending(before, before.changing)
    for _ in range(2):
        state = send_parts(state, calls, lambda *_: None, stopped=lambda: False)
    assert state.done and calls.send.call_count == 1
    assert not state.outcome.get("matched_before_send")
    assert state.outcome["sent_paths"] == ["1.mp3"]
    assert state.outcome["verification"]["items"][0]["status"] == "synchronized"


def test_matching_cover_on_a_different_album_is_not_a_read_back():
    shown = sync_review(preview(song()))
    moved = sync_review(preview(song(parent="20", fields=())))
    assert shown.recheck({0}, moved).left == {0: Left.CHANGED}


def test_lost_answer_is_never_not_sent(writer):
    client = Mock()
    item = song(fields=("title",))
    client.update_track_metadata.side_effect = PlexIntegrationError("lost")
    notes = app.SyncNotes()
    notes.seen([item])
    with pytest.raises(PlexIntegrationError):
        writer._update_plex_comparison(client, "1", item, notes=notes)
    result = notes.outcome({"1.mp3": {"title"}})
    assert not result["unsent_paths"]
    assert "not confirmed" in cancelled_review(result, None).rows[0].after.lower()


# One title per track, one cover per album and one merge. Every subset of these
# six rows is possible, including a merge without a single field change.
_PARENTS = {"1": "10", "2": "10", "3": "20"}
_CHOICES = (
    ("title", "1"),
    ("title", "2"),
    ("title", "3"),
    ("artwork", "10"),
    ("artwork", "20"),
    ("album_merge", "10+20"),
)


class PlexModel:
    """An independent request log. A lost answer arrives after the server applied the edit."""

    def __init__(self, writer, chosen, move, boundary, fault):
        self.writer = writer
        self.chosen = chosen
        self.parents = _PARENTS.copy()
        self.move = move
        self.boundary = boundary
        self.fault = fault
        self.requests = []
        self.stopped = False
        self.edits = set()

    def step(self, kind, key):
        self.requests.append((kind, key))
        if kind != "read":
            assert (kind, key) in self.chosen, (self.requests, self.chosen)
            self.edits.add((kind, key))
        self.move_if_due()
        if len(self.requests) == abs(self.fault):
            self.stopped = True
            if self.fault < 0:
                raise PlexIntegrationError("lost")

    def move_if_due(self):
        if self.move and len(self.requests) == self.boundary:
            self.parents[self.move] = "20" if self.parents[self.move] == "10" else "10"
            self.move = None

    def list_tracks_by_rating_keys(self, keys):
        (key,) = keys
        track = SimpleNamespace(rating_key=key, parent_rating_key=self.parents[key])
        self.step("read", key)
        return (track,)

    def update_track_metadata(self, library, key, *, values):
        assert values == {"title": "Song " + key}
        self.step("title", key)

    def set_item_artwork(self, key, data, mime):
        assert key == _PARENTS[self.current]
        self.step("artwork", key)

    def item(self, key):
        parent = self.parents[key]
        fields = []
        if ("title", key) not in self.edits:
            fields.append("title")
        if key != "2" and ("artwork", parent) not in self.edits:
            fields.append("artwork")
        item = song(key, parent, fields)
        item["expected"].update(album_artist="Band", album="Bay")
        return item | dict(
            effective_expected=item["expected"], plex_path="/" + key, artist_rating_key="6"
        )

    def compare(self, paths, progress):
        items = [self.item(p.stem) for p in paths]
        self.doc = preview(*items)
        if len(paths) == 3 and ("album_merge", "10+20") not in self.edits:
            self.doc["album_split_merges"] = [
                dict(
                    album="Bay",
                    album_artist="Band",
                    plex_album_count=2,
                    paths=[str(p) for p in paths],
                )
            ]
        return self.doc

    def reached(self, exc):
        raise exc

    def exact_cohort(self, **kw):
        assert kw["expected_members"] == frozenset(_PARENTS.items())
        kw["on_dispatch"]()
        try:
            self.step("album_merge", "+".join(sorted(kw["parents"])))
        except PlexIntegrationError:
            outcome = "failed"
        else:
            outcome = "unverified" if self.stopped else "verified"
        return dict(
            status="merged",
            outcome=dict(outcome=outcome, duplicate_rating_keys=["20"]),
        )

    def send(self, paths, confirmation, omit, progress):
        original = self.doc["preview"]["comparisons"]
        notes = app.SyncNotes()
        notes.seen(original)
        merging = bool(self.doc.get("album_split_merges")) and not any(
            "album_merge" in skip for skip in omit.values()
        )
        wanted = {}
        for item in original:
            path = item["source_path"]
            selected = set(item["differences"]) - set(omit.get(path, ()))
            if merging:
                selected.add("album_merge")
            wanted[path] = selected
        self.move_if_due()
        for item in original:
            if self.stopped:
                break
            self.current = item["rating_key"]
            try:
                self.writer._update_plex_comparison(
                    self,
                    "1",
                    item,
                    notes=notes,
                    allowed_fields=wanted[item["source_path"]],
                    is_cancelled=lambda: self.stopped,
                )
            except PlexIntegrationError:
                break
        if merging and not self.stopped:
            plan = app.MergeableSplits(frozenset([app.MergeableSplits.members(original)]), {})
            self.writer._consolidate_plex_album_parents(
                self,
                dict(items=[self.item(p.stem) for p in paths]),
                is_cancelled=lambda: self.stopped,
                tracker=SimpleNamespace(total=0, emit=lambda *_: None, advance=lambda *_: None),
                failed_items=[],
                repair=self,
                mergeable=plan,
                notes=notes,
            )
        items = [] if self.stopped else [self.item(p.stem) for p in paths]
        return notes.outcome(wanted, verified=items) | (
            {"cancelled": True} if self.stopped else {"verification": {"items": items}}
        )

    def check(self, state):
        result = state.outcome
        actual = set()
        for kind, key in self.edits:
            if kind == "album_merge":
                actual.update((k + ".mp3", kind) for k in _PARENTS)
            elif kind == "title":
                actual.add((key + ".mp3", kind))
            else:
                actual.add(("1.mp3" if key == "10" else "3.mp3", kind))
        rows = result.get("sync_rows", [])
        said = {(r["path"], r["field"]) for r in rows if r["state"] != "unsent"}
        assert said == actual, (self.requests, rows, self.chosen)
        listed = cancelled_review(result, None)
        words = {
            (listed.tracks[r.tracks[0]].path, r.label) for r in listed.rows if "Sent" in r.after
        }
        labels = {"title": "Title", "artwork": "Cover", "album_merge": "Split album"}
        assert words == {(p, labels[k]) for p, k in actual}, (words, actual)

        assert not {p for p, _ in actual}.intersection(result.get("matched_before_send", ()))
        assert not {p for p, _ in actual}.intersection(result.get("unsent_paths", ()))
        for r in rows:
            if r["state"] == "verified":
                key = Path(r["path"]).stem
                if r["field"] == "artwork":
                    assert self.parents[key] == _PARENTS[key], (
                        self.chosen,
                        self.requests,
                        self.boundary,
                        self.fault,
                        result,
                    )
                assert r["field"] not in self.item(key)["differences"]


def test_all_selections_moves_stops_and_lost_answers(writer):
    paths = [Path(k + ".mp3") for k in _PARENTS]
    scope = PlexModel(writer, set(), None, 0, 0).compare(paths, None)
    review = replace(sync_review(scope), cuts=(3,))
    assert len(review.sent) == len(_CHOICES)
    cases = 0
    for mask in range(1 << len(_CHOICES)):
        chosen = {row for i, row in enumerate(_CHOICES) if mask & (1 << i)}
        omitted = {}
        for row in review.sent:
            key = review.tracks[row.tracks[0]].item["rating_key"]
            choice = (
                ("album_merge", "10+20")
                if row.kind == "split"
                else (row.chip, _PARENTS[key] if row.chip == "artwork" else key)
            )
            if choice not in chosen:
                for t in row.tracks:
                    omitted.setdefault(review.tracks[t].path, set()).add(row.chip)
        shown = review.excluding(omitted)
        initial = Sending(shown, shown.changing)
        n = len(chosen) + sum(k == "artwork" for k, _ in chosen)
        moves = [(None, 0)] + [(track, i) for track in _PARENTS for i in range(n + 1)]
        for track, i in moves:
            for fault in range(-n, n + 1):
                fake = PlexModel(writer, chosen, track, i, fault)
                state = send_parts(
                    initial, fake, lambda *_: None, stopped=lambda fake=fake: fake.stopped
                )
                fake.check(state)
                if not state.done:
                    fake.stopped = False
                    state = send_parts(
                        state, fake, lambda *_: None, stopped=lambda fake=fake: fake.stopped
                    )
                    assert state.done
                    fake.check(state)
                sent = len(fake.requests)
                sync_review(fake.compare(paths, None))
                assert len(fake.requests) == sent
                cases += 1
    assert cases == 10368


def test_no_green_result_for_a_matching_track_on_the_wrong_album():
    from beatneat.ui.plex_sync_rows import needs_review, read_back

    item = song(fields=("artwork",))
    result = dict(
        verification=dict(items=[song(parent="20", fields=())]),
        sync_rows=[dict(path="1.mp3", field="artwork", state="unsent")],
    )
    shown = sync_review(preview(item))
    assert not read_back(result, shown).matched
    assert "not sent" in needs_review(result, shown).rows[0].after.lower()


def test_unanswered_cover_is_not_verified_by_metadata(writer):
    item = song(fields=("artwork",))
    notes = app.SyncNotes()
    notes.seen([item])
    client = Mock()
    client.list_tracks_by_rating_keys.return_value = [
        SimpleNamespace(rating_key="1", parent_rating_key="10")
    ]
    writer._update_plex_comparison(client, "1", item, notes=notes)
    unread = song(fields=()) | dict(
        artwork_content_status="presence_only", not_compared={"artwork": "no_answer"}
    )
    result = notes.outcome({"1.mp3": {"artwork"}}, verified=[unread])
    assert result["sync_rows"][0]["state"] == "unconfirmed"


def test_crash_and_lost_answer_leave_the_request_in_activity(writer):
    events = []
    activity = SimpleNamespace(append=lambda **event: events.append(event))
    notes = app.SyncNotes(activity)
    item = song(fields=("title",))
    notes.seen([item])

    class Crash(BaseException):
        pass

    def interrupted(*args, **kwargs):
        assert events[-1]["event_type"] == "STARTED"
        assert "Title" in events[-1]["message"]
        raise Crash

    with pytest.raises(Crash):
        writer._update_plex_comparison(
            SimpleNamespace(update_track_metadata=interrupted), "1", item, notes=notes
        )
    assert len(events) == 1
    assert "compare again" in events[0]["message"].lower()


def test_a_retry_cannot_change_the_paired_album_value(writer):
    client = Mock()
    source = song(fields=())
    source.update(
        expected=dict(album_artist="Band", album="Bay"),
        differences={"album": ("Bay", "Sea")},
        status="different",
    )
    notes = app.SyncNotes()
    notes.seen([source])
    retry = source | dict(expected=dict(album_artist="Other band", album="Bay"))
    writer._update_plex_comparison(client, "1", retry, notes=notes)
    client.update_track_metadata.assert_not_called()


def test_activity_links_verified_values_to_the_request(writer):
    events = []
    item = song(fields=("title",))
    notes = app.SyncNotes(SimpleNamespace(append=lambda **e: events.append(e)))
    notes.seen([item])

    def send(*args, **kw):
        assert len(events) == 1 and events[0]["event_type"] == "STARTED"

    writer._update_plex_comparison(
        SimpleNamespace(update_track_metadata=send), "1", item, notes=notes
    )
    assert events[1]["event_type"] == "COMPLETED"
    assert events[0]["operation_id"] == events[1]["operation_id"]
    notes.record_result(notes.outcome({"1.mp3": {"title"}}, verified=[song(fields=())]))
    assert "Sent and checked in Plex" in events[-1]["message"]


def test_local_journal_failure_blocks_dispatch(writer):
    client = Mock()
    store = Mock()
    store.append.side_effect = ValueError("busy")
    notes = app.SyncNotes(store)
    item = song(fields=("title",))
    notes.seen([item])
    with pytest.raises(ValueError):
        writer._update_plex_comparison(client, "1", item, notes=notes)
    client.update_track_metadata.assert_not_called()
    assert notes.outcome({"1.mp3": {"title"}})["unsent_paths"] == ["1.mp3"]


def test_read_back_of_tags_does_not_depend_on_cover_read_back(writer):
    item = song(fields=("title",))
    notes = app.SyncNotes()
    notes.seen([item])
    writer._update_plex_comparison(Mock(), "1", item, notes=notes)
    read = song(fields=()) | dict(not_compared={"artwork": "no_answer"})
    result = notes.outcome({"1.mp3": {"title"}}, verified=[read])
    assert result["sync_rows"][0]["state"] == "verified"


def test_a_moved_track_does_not_borrow_another_tracks_upload(writer):
    first, second = (song(key, fields=("artwork",)) for key in ("1", "2"))
    notes = app.SyncNotes()
    notes.seen([first, second])
    client = Mock()
    client.list_tracks_by_rating_keys.side_effect = [
        [SimpleNamespace(rating_key="1", parent_rating_key="10")],
        [SimpleNamespace(rating_key="2", parent_rating_key="20")],
    ]
    for item in (first, second):
        writer._update_plex_comparison(client, "1", item, notes=notes)
    result = notes.outcome({"1.mp3": {"artwork"}, "2.mp3": {"artwork"}})
    assert client.set_item_artwork.call_count == 1
    assert result["sent_paths"] == ["1.mp3"]
    assert result["unsent_paths"] == ["2.mp3"]
