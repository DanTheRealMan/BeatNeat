"""Reproducible offscreen Sync exercise. Set SYNC_PROOF=1 for the full size and timings."""

import os
import threading
import time
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import Qt, QTimer
from tests.ui.test_v099d_plex_sync import opened
from tests.unit.automation.plex_library import Song, opened_library

from beatneat.db.sync_tracks import ListedTracks
from beatneat.ui.job_choices import answer_with
from beatneat.ui.plex_sync_controller import _SyncService
from beatneat.ui.plex_sync_form import FOLDERS
from beatneat.ui.plex_sync_rows import ALL, MATCHES

__all__ = ["opened"]
FULL = os.getenv("SYNC_PROOF") == "1"


def test_large_question(qtbot):
    from beatneat.ui.plex_sync_confirm import sync_confirmation
    from beatneat.ui.plex_sync_rows import SyncReview, SyncRow, SyncTrack
    from beatneat.ui.write_confirmation import StructuredWriteDialog

    size = 180_000 if FULL else 2_000
    tracks = tuple(SyncTrack(f"Music/{i}.mp3", f"Song {i}") for i in range(size))
    rows = tuple(
        SyncRow("field", "title", (i,), track.title, "", "Title", track.title, "Old", track.title)
        for i, track in enumerate(tracks)
    )
    review = SyncReview(tracks, rows, sent=rows, changing=frozenset(range(size)))
    spec = sync_confirmation(review)
    dialog = StructuredWriteDialog(spec)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.panel.table.rowCount() > 0, timeout=30000)
    assert dialog.isVisible() and len(dialog.spec.rows) == size
    assert dialog.spec.rows[-1].after == tracks[-1].title
    if picture := os.getenv("SYNC_QUESTION"):
        assert dialog.grab().save(picture)
    dialog.reject()


def test_stop_halfway_and_compare_again(opened, tmp_path, monkeypatch, qtbot, qapp):
    from contextlib import ExitStack

    from beatneat.application.interpreter_lock import answer_while_working
    from beatneat.ui.gui_thread_priority import collections_in_the_event_loop, track_gui_activity

    size, changes = (300_000, 10_000) if FULL else (12_000, 100)
    # Plex can accept the five scalar changes of a song in a single request.
    changed_songs = changes // 5
    with ExitStack() as desktop:
        # Use the desktop's worker scheduling and Qt collector, restoring both on exit.
        desktop.callback(answer_while_working())
        desktop.enter_context(collections_in_the_event_loop(qapp))
        desktop.callback(track_gui_activity(qapp))
        library = desktop.enter_context(
            opened_library(tmp_path, monkeypatch, [Song("Side", "Seed")])
        )
        service = library.service
        sent = []
        accepted = set()
        lock = threading.Lock()

        def update(_key, key, *, values):
            time.sleep(0.035)
            with lock:
                sent.append((int(key), len(values)))
                accepted.add(int(key))

        def compare(paths, **options):
            time.sleep(0.035)
            items = []
            for path in paths:
                key = int(path.stem)
                title = f"Song {key}"
                diff = key <= changed_songs + 1 and key not in accepted
                tags = {"title": title}
                if 1 < key <= changed_songs + 1:
                    tags.update(artist="River", album="Water", album_artist="River", date="2001")
                items.append(
                    dict(
                        source_path=str(path),
                        rating_key=str(key),
                        status="different" if diff else "synchronized",
                        expected=tags,
                        effective_expected=tags,
                        plex_parents={"album": "Previous", "album_artist": "Previous"},
                        differences={k: [v, "Previous"] for k, v in tags.items()} if diff else {},
                    )
                )
            if tell := options.get("progress"):
                tell(len(items), len(items), "Compared songs")
            return dict(
                items=items,
                count=len(items),
                progress_events=[],
                progress_event_count=1,
                counts={"different": sum(bool(i["differences"]) for i in items)},
            )

        def songs(_roots, _paths, tell):
            from beatneat.application.gui_yield import pause_for_gui

            records = ListedTracks()
            for start in range(1, size + 1, 1000):
                records.extend(
                    (str(library.root / f"{i}.mp3"), f"Song {i}", str(i // 10), "", None)
                    for i in range(start, min(start + 1000, size + 1))
                )
                pause_for_gui()
                tell(len(records))
            return records, []

        monkeypatch.setattr(
            service,
            "_inventory_records",
            lambda paths, **_kw: [
                SimpleNamespace(path=path, size_bytes=42, modified_time_ns=100) for path in paths
            ],
        )
        monkeypatch.setattr(service, "compare_plex", compare)
        monkeypatch.setattr(library.plex, "update_track_metadata", update)
        if FULL:
            from beatneat.ui.write_confirmation import StructuredWriteDialog

            def confirm(parent, spec):
                opened.specs.append(spec)
                question = StructuredWriteDialog(spec, parent)
                QTimer.singleShot(350, question, question.panel.confirm_button.click)
                QTimer.singleShot(5000, question, question.reject)
                return bool(question.exec())

            monkeypatch.setattr("beatneat.ui.plex_sync_controller.confirm_write", confirm)

        holder = _SyncService(lambda: service)
        monkeypatch.setattr(opened.controller, "_new_sync_service", lambda: holder)
        page = opened.page
        page._count_tracks = lambda *_: size
        page._read_songs = songs
        page.set_scope(3, (library.root,))
        laps = [time.perf_counter()]
        timer = QTimer(page)

        def heartbeat():
            now = time.perf_counter()
            if now - laps[-1] > 0.17:
                print(
                    "Sync proof delay",
                    round(now - laps[-1], 3),
                    page.phase,
                    len(accepted),
                    round(now - laps[0], 2),
                    page._progress_count,
                )
            laps.append(now)

        timer.timeout.connect(heartbeat)
        timer.setTimerType(Qt.TimerType.PreciseTimer)
        timer.start(5)

        def idle():
            return not (page.reading or page.busy or opened.controller.sync_job.active())

        page.scope_cards.cards[FOLDERS].button.click()
        qtbot.waitUntil(idle, timeout=15000)
        assert len(page.songs.songs) == size
        page.compare_button.click()
        qtbot.waitUntil(idle, timeout=44000)
        assert page.review and page.review.compared == size
        assert page.review.count(ALL) == changes + 1
        assert not page.table.rows.off, "no album is split here"
        page.table.rows.tick(page.review.sent[0], False)
        page.apply_button.click()
        qtbot.waitUntil(
            lambda: len(sent) >= changed_songs // 2 or (idle() and bool(opened.specs)),
            timeout=55000,
        )
        assert len(opened.specs) == 1 and len(opened.specs[0].rows) == changes, (
            page.outcome.message_label.text()
        )
        assert not idle(), page.outcome.message_label.text()
        assert (
            "left" in page.run_line.progress_label.text()
            and " of " in page.run_line.progress_label.text()
        )
        start = time.perf_counter()
        with answer_with(cancel=True):
            page.run_line.cancel_button.click()
        qtbot.waitUntil(idle, timeout=5000)
        stopped = time.perf_counter() - start
        assert len(sent) == len(accepted) and 1 not in accepted
        # One row for each change, also for those that Plex did not get.
        assert len(page.review.rows) == changes
        assert len({page.review.tracks[row.tracks[0]].path for row in page.review.rows}) == (
            changed_songs
        )
        assert all(n == 5 for _, n in sent)
        page.compare_button.click()
        qtbot.waitUntil(idle, timeout=44000)
        timer.stop()
        pending = {
            int(Path(page.review.tracks[row.tracks[0]].path).stem) for row in page.review.sent
        }
        assert pending.isdisjoint(accepted) and pending | accepted == set(
            range(1, changed_songs + 2)
        )
        assert len(page.review.sent) + sum(n for _, n in sent) == changes + 1
        assert page.review.count(MATCHES) + len(pending) == size
        gap = max(b - a for a, b in pairwise(laps))
        print(
            f"Sync proof: {size} songs, {sum(n for _, n in sent)} accepted, "
            f"{len(page.review.sent)} pending, {stopped:.3f}s cancel, {gap:.3f}s longest gap"
        )
        if FULL:
            assert stopped < 2 and gap < 0.25


def test_a_split_mixed_covers_and_joint_credit_together(tmp_path, monkeypatch):
    from beatneat.application.plex_integration import PlexAlbum
    from beatneat.ui.plex_sync_rows import sync_review

    songs = [
        Song("One", "Rise", album="Beam"),
        Song("One", "Set", album="Beam"),
        Song("Two", "East", cover="Blue"),
        Song("Two", "West", cover="Amber"),
        Song("Two", "North", cover="Blue"),
        Song(
            "Three",
            "Day",
            artist="River & Hill",
            album_artist="River",
            album="Sky",
            plex={"title": "Morning"},
        ),
    ]
    with opened_library(tmp_path, monkeypatch, songs, posters={"Second Pot": "Green"}) as library:
        service, plex = library.service, library.plex
        parents = {key: plex._album_key(item) for key, item in plex.items.items()}
        parents[next(key for key, item in plex.items.items() if item.title == "Rise")] = "92233"
        monkeypatch.setattr(plex, "_album_key", lambda item: parents[item.rating_key])

        def albums(keys):
            return tuple(
                PlexAlbum(k, t.album, t.artist_rating_key, t.album_artist, 2011)
                for k in keys
                if (tracks := plex.list_album_tracks(k))
                for t in tracks[:1]
            )

        def merge(primary, others):
            for song, key in parents.items():
                if key in others:
                    parents[song] = primary

        monkeypatch.setattr(plex, "read_albums", albums, raising=False)
        monkeypatch.setattr(
            plex,
            "list_albums_of_artist",
            lambda *a, **kw: albums(set(parents.values())),
            raising=False,
        )
        monkeypatch.setattr(plex, "merge_metadata_items", merge, raising=False)
        before = library.preview()
        review = sync_review(before)
        assert {"title", "split", "artwork"} <= {row.chip for row in review.sent}
        result = service.execute_plex_sync(
            library.paths,
            confirmation_id=before["confirmation_id"],
            merges_confirmed=True,
            scan_required=False,
        )
        assert result["failed_count"] == 0
        after = sync_review(library.preview())
        assert not [(row.title, row.label) for row in after.sent]
        assert after.proven
