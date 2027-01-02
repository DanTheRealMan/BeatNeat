"""Open Compare through a waiting Inbox row, with actual encoded sound and tags."""

import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import current_thread, main_thread

import pytest
from mutagen.id3 import APIC, ID3, POPM
from PySide6.QtGui import QImage
from tests.ui import test_inbox_look as look
from tests.unit.automation import test_v0913_inbox_answer as cases

from beatneat.application.playlist_index import playlist_index_for
from beatneat.config import UserSettings
from beatneat.ui import inbox_answers
from beatneat.ui import messages_inbox as m
from beatneat.ui.image_decode import encode_image
from beatneat.ui.inbox_choices import MenuContext
from beatneat.ui.inbox_look import Badge, Words
from beatneat.ui.inbox_page import Compare, InboxPage
from beatneat.ui.storage_sizes import storage_size

world, shelf, pages = cases.world, cases.shelf, look.pages
real_covers = inbox_answers.read_covers


@pytest.fixture
def tmp_path(tmp_path):
    # Captures show the actual folders, without pytest's account and test names.
    if os.environ.get("BEATNEAT_COPY_PICTURES"):
        with TemporaryDirectory(prefix="Songs-") as folder:
            yield Path(folder)
    else:
        yield tmp_path


@pytest.fixture(autouse=True)
def close_playlist_cache(shelf):
    yield
    playlist_index_for(shelf.service.session_factory).close()


def encode(path, rate):
    encoder = shutil.which("ffmpeg")
    assert encoder
    path.parent.mkdir(parents=True, exist_ok=True)
    audio = ["-c:a", "flac"] if rate == "flac" else ["-c:a", "libmp3lame", "-b:a", f"{rate}k"]
    args = [encoder, "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=440:d=4", "-ac", "2"]
    for name, value in cases.lib.FLAC_TAGS.items():
        args.extend(["-metadata", f"{name}={value}"])
    subprocess.run([*args, *audio, str(path)], check=True, timeout=15)


def recordings(shelf, monkeypatch, rate, old_rate=256):
    shelf.allow(copies="ask")
    # Keep the actual scan values. Only recognition and the shared fingerprint are simulated.
    monkeypatch.setattr(shelf, "passed", lambda *paths: None)
    old = shelf.world.music / "Collection" / "Harbor.mp3"
    song = (
        shelf.world.inbox
        / "Coastlines"
        / ("01 - Harbor.flac" if rate == "flac" else "01 - Harbor.mp3")
    )
    encode(old, old_rate)
    tags = ID3(old)
    tags.add(POPM(email="player", rating=196, count=41))
    art = QImage(600, 480, QImage.Format.Format_RGB32)
    art.fill(0x2B6871)
    tags.add(APIC(mime="image/png", type=3, data=encode_image(art, b"PNG")))
    tags.save(old)
    shelf.service.scan(selected_files=[old])
    encode(song, rate)
    shelf.same(old, song)
    shelf.check()
    assert shelf.world.row(song).reason == "copy"
    return old, song


def open_pair(qtbot, page):
    page.reload()
    qtbot.waitUntil(lambda: page.waiting.rowCount() == 1)
    page.waiting._button(0, 2).click()
    compare = page._page
    assert isinstance(compare, Compare)
    if compare.picks.cards["new"].button.isEnabled():
        assert compare.picks.cards["new"].note.said == m.INBOX_TAKES_ANY()
    assert compare.picks.cards["both"].note.said == m.INBOX_BESIDE_ANY()
    before = [word.said for word in compare.sides["new"].findChildren(Words)]
    qtbot.waitUntil(lambda: not compare._reader.busy, timeout=15000)
    assert m.INBOX_FACT_FORMAT() in before
    assert before.count(m.INBOX_FACT_LOADING()) == 7
    return compare


@pytest.mark.parametrize(
    "rate,winner", [(96, "old"), ("flac", "new"), (256, None), ("damaged", None)]
)
def test_compare_reads_both_songs(qtbot, shelf, monkeypatch, rate, winner):
    old, song = recordings(shelf, monkeypatch, 96 if rate == "damaged" else rate)
    if rate == "damaged":
        song.write_bytes(b"broken")
    page = InboxPage(shelf.world.rules, MenuContext(UserSettings()), lambda: shelf.service)
    qtbot.addWidget(page)
    page.show()
    compare = open_pair(qtbot, page)
    for key, path in (("old", old), ("new", song)):
        side = compare.sides[key]
        words = [word.said for word in side.findChildren(Words)]
        assert all(label() in words for label in inbox_answers.FACTS.values())
        if key == "old":
            assert "MP3, 256 kbit/s" in words
            assert "4 stars, 41 plays" in words
            assert "600 x 480" in words
        elif rate == "damaged":
            assert "Could not read this file." in words
        else:
            assert ("FLAC, lossless" if rate == "flac" else f"MP3, {rate} kbit/s") in words
            assert "Not set" in words
        if key == "old" or rate != "damaged":
            assert storage_size(path.stat().st_size) in words
            assert "0:04" in words
        badges = [badge.text() for badge in side.findChildren(Badge) if badge.isVisible()]
        assert (m.INBOX_BETTER_SOUND() in badges) == (winner == key)
    assert compare.picks.cards["new"].note.said == m.INBOX_TAKES(format="MP3")
    assert compare.picks.cards["both"].note.said == m.INBOX_BESIDE(format="MP3")
    if rate != "damaged":
        # The comparison is independent of the person's choice to keep both.
        with qtbot.waitSignal(compare._preview.succeeded, timeout=15000) as signal:
            compare.picks.cards["both"].button.click()
        result = signal.args[1]["comparison"]
        assert result["better"] == {"old": "library", "new": "incoming", None: None}[winner]
        assert result["library"]["bitrate_kbps"] == 256
        assert result["incoming"]["format"] == ("FLAC" if rate == "flac" else "MP3")


def test_only_the_visible_pair_is_inspected_on_the_worker(qtbot, shelf, monkeypatch):
    from beatneat.automation import inbox_comparison

    old, song = cases.waiting(shelf, several=True)
    reads = []
    inspect = inbox_comparison.inspect_media

    def watch(path):
        reads.append((path, current_thread()))
        return inspect(path)

    monkeypatch.setattr(inbox_comparison, "inspect_media", watch)
    page = InboxPage(shelf.world.rules, MenuContext(UserSettings()), lambda: shelf.service)
    qtbot.addWidget(page)
    page.show()
    compare = open_pair(qtbot, page)
    assert [path for path, _ in reads] == [song, old]
    assert all(thread != main_thread() for _, thread in reads)
    assert not compare.picks.cards["old"].button.isEnabled()
    assert not compare.picks.cards["new"].button.isEnabled()
    assert all(badge.text() != m.INBOX_BETTER_SOUND() for badge in compare.findChildren(Badge))


def test_local_history_and_playlists_are_shown_alongside_file_ratings(qtbot, shelf, monkeypatch):
    from sqlalchemy import select

    from beatneat.automation import duplicate_plex_refresh
    from beatneat.db.models import InventoryRecordModel as Record
    from beatneat.db.plex_facts import PlexFact, PlexFactIdentity, PlexFactsScope, PlexFactsStore
    from beatneat.domain.scope import ScanRoot

    old, _song = recordings(shelf, monkeypatch, 256)
    api = shelf.service
    monkeypatch.setattr(duplicate_plex_refresh, "configuration_key", lambda _: "local")
    monkeypatch.setattr(api, "_configured_plex", lambda: pytest.fail("No network"))
    with api.session_factory() as session:
        row = session.scalars(select(Record).where(Record.path == str(old))).one()
        identity = PlexFactIdentity(
            row.id, row.normalized_path, row.size_bytes, row.modified_time_ns
        )
        year = row.discovered_at.year
    store = PlexFactsStore(api.paths.cache_dir)
    refresh = store.open_refresh(PlexFactsScope("group", "server", "library", "local"))
    refresh = store.checkpoint(refresh, [PlexFact(identity, "1", None, 10, 54)], 1)
    store.publish(refresh, {}, [])
    (old.parent / "Favourites.m3u").write_text(old.name + "\n", encoding="utf-8")
    playlist_index_for(api.session_factory).refresh([ScanRoot(shelf.world.music)], lanes=1)
    page = InboxPage(shelf.world.rules, MenuContext(UserSettings()), lambda: api)
    qtbot.addWidget(page)
    page.show()
    compare = open_pair(qtbot, page)
    side = compare.sides["old"]
    words = " ".join(word.said for word in side.findChildren(Words))
    assert "4 stars, 41 plays" in words and "5 stars, 54 plays" in words
    assert "Favourites" in words
    assert m.INBOX_SINCE_YEAR(year=str(year)) in [b.text() for b in side.findChildren(Badge)]


@pytest.mark.parametrize(
    "pages",
    [(theme, lang, "medium") for theme in ("light", "dark") for lang in ("en", "de")],
    indirect=True,
    ids=["daylight-en", "daylight-de", "midnight-en", "midnight-de"],
)
def test_window_with_real_pair(qtbot, shelf, monkeypatch, pages, request):
    recordings(shelf, monkeypatch, 256, 96)
    monkeypatch.setattr(inbox_answers, "read_covers", real_covers)
    inbox = pages.inbox()
    inbox.rules = shelf.world.rules
    inbox.folder = shelf.world.inbox
    inbox.service = lambda: shelf.service
    inbox.waiting.setRowCount(0)
    compare = open_pair(qtbot, inbox)
    assert any("256" in word.said for word in compare.sides["new"].findChildren(Words))
    for width, height in ((1440, 900), (1080, 700)):
        pages.window.resize(width, height)
        look.settle()
        if directory := os.environ.get("BEATNEAT_COPY_PICTURES"):
            target = Path(directory) / f"{request.node.callspec.id}-{width}x{height}.png"
            assert pages.window.grab().save(str(target))
