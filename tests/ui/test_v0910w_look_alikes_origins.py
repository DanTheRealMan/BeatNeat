"""Fingerprint look-alikes suggests what is proven, and asks where it is not (0.9.10).

A FLAC file made from an MP3 file has the MP3 file's fingerprint; an MP3 file made from a FLAC
file has one of its own. So a lossless copy in such a group is not the better one just because it
is lossless. The table goes through every pair of copies: what the page suggests, whether the
group is sure, what "Keep suggested in the sure groups" marks, and what the removal then moves.

Synthetic files and conversions written into the journal: no FFmpeg, no fpcalc.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from itertools import count
from pathlib import Path
from typing import Any

import pytest
from tests.lossy_made_fixtures import journal_conversion
from tests.unit.automation.test_v0761_duplicate_copies import _fingerprint, _scan
from tests.unit.automation.test_v099_lossy_made_everywhere import _analysed, _store

from beatneat.application import duplicate_service
from beatneat.application.duplicate_service import DuplicateAnalysisService
from beatneat.application.look_alikes import LookAlike, LookAlikeCheck, chosen
from beatneat.audio.synthetic_media import mpeg_frames, write_flac
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.domain.audit_currency import AUDIT_VERSION
from beatneat.ui.look_alikes_cards import fact_words, suggestion_words
from beatneat.ui.look_alikes_model import sure_words
from beatneat.ui.look_alikes_page import LookAlikesPage

NONE = "none"

# Two copies with one fingerprint: which one BeatNeat suggests, and whether the group is sure.
#   flac       a FLAC file that nothing is known of
#   made 320   a FLAC file that BeatNeat made from an MP3 file with 320 kbps ("made 128": 128)
#   changed    such a FLAC file, changed by another program since: its origin is not certain
#   damaged …  a copy that failed the integrity check
TABLE: tuple[tuple[str, str, str, bool], ...] = (
    ("flac", "mp3 320", NONE, False),
    ("flac", "mp3 128", NONE, False),
    ("flac", "made 320", "flac", True),
    ("flac", "flac", "either", True),
    ("made 320", "source 320", "source 320", True),
    ("made 128", "mp3 320", "mp3 320", True),
    ("made 320", "mp3 128", "made 320", True),
    ("made 320", "made 128", "made 320", True),
    ("changed", "mp3 320", NONE, False),
    ("mp3 320", "mp3 128", "mp3 320", True),
    ("damaged mp3 320", "mp3 128", NONE, False),
    ("damaged mp3 320", "damaged mp3 128", NONE, False),
    ("damaged flac", "flac", NONE, False),
    # A lossless copy never goes for a lossy one by itself, not even a damaged one.
    ("damaged flac", "mp3 320", NONE, False),
    ("damaged made 320", "mp3 128", NONE, False),
    ("damaged flac", "damaged mp3 320", NONE, False),
)


class Shelf:
    """A library of synthetic pairs, and the page after a check of it."""

    def __init__(self, base: Path, qtbot: Any) -> None:
        self.service = AutomationService.open(AppPaths.from_base(base / "app"))
        self.music = base / "Music"
        self.music.mkdir()
        self.service.update_settings({"backup_directory": str(base / "backups")})
        self.service.add_root(self.music)
        self.qtbot = qtbot
        # Every FLAC file is a little longer: the same audio twice would share its origin.
        self._length = (2.0 + number / 100 for number in count())
        self.groups: list[tuple[Path, ...]] = []
        self.damaged: list[Path] = []

    def pair(self, first: str, second: str) -> tuple[Path, Path]:
        """The two copies, named so that the last tie-break of the ranking takes the first."""

        song, kinds = len(self.groups), (first, second)
        paths = [self.music / f"{song:03} {folder}" / "Low Tide" for folder in "AB"]
        paths = [self._copy(path, kind) for path, kind in zip(paths, kinds, strict=True)]
        for path, kind in zip(paths, kinds, strict=True):
            name, _, rate = kind.removeprefix("damaged ").partition(" ")
            if name in {"made", "changed"}:
                beside = next(
                    (other for other, of in zip(paths, kinds, strict=True) if of.startswith("so")),
                    None,
                )
                self._convert(path, beside, float(rate or 320), changed=name == "changed")
        self.groups.append((paths[0], paths[1]))
        return paths[0], paths[1]

    def _copy(self, stem: Path, kind: str) -> Path:
        name, _, rate = kind.removeprefix("damaged ").partition(" ")
        path = stem.with_suffix(".mp3" if name in {"mp3", "source"} else ".flac")
        if path.suffix == ".mp3":
            path.parent.mkdir(parents=True)
            path.write_bytes(mpeg_frames(layer=3, frames=80, kbps=int(rate)))
        else:
            self._flac(path)
        if kind.startswith("damaged "):
            self.damaged.append(path)
        return path

    def _convert(self, made: Path, source: Path | None, kbps: float, *, changed: bool) -> None:
        """BeatNeat made this FLAC file from ``source`` (None: from a file outside the library)."""

        if source is None:
            source = self.music.parent / "sources" / f"{made.parent.name}.mp3"
            source.parent.mkdir(exist_ok=True)
            source.write_bytes(mpeg_frames(layer=3, frames=80, kbps=int(kbps)))
        journal_conversion(
            self.service.session_factory, source, made, kbps=kbps, marked=not changed
        )
        if changed:
            made.unlink()
            self._flac(made)

    def _flac(self, path: Path, *, sample_rate: int = 44_100) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        return write_flac(
            path, seconds=next(self._length), sample_rate=sample_rate, channels=2, comments={}
        )

    def check(self) -> tuple[LookAlike, ...]:
        """The groups, as a check of the page finds them."""

        _scan(self.service, self.music)
        for number, paths in enumerate(self.groups):
            _fingerprint(self.service, list(paths), f"{number + 1:064x}")
        for path in self.damaged:
            self._damage(path)
        return self.read()

    def read(self) -> tuple[LookAlike, ...]:
        settings = self.service._settings()
        analysis = DuplicateAnalysisService.for_settings(self.service.session_factory, settings)
        done = LookAlikeCheck(analysis, settings).read(lambda *_: None, lambda: False)
        self.covered = done.covered(datetime.now(UTC))
        order = {normalize_path(paths[0]): number for number, paths in enumerate(self.groups)}
        return tuple(
            sorted(
                done.found,
                key=lambda each: min(
                    order.get(normalize_path(member.path), len(order)) for member in each.members
                ),
            )
        )

    def _damage(self, path: Path) -> None:
        with self.service.session_factory.begin() as session:
            row = (
                session.query(InventoryRecordModel)
                .filter_by(normalized_path=normalize_path(path))
                .one()
            )
            row.audio_integrity_state = "fail"
            row.audio_integrity_findings = (
                '[{"code": "decode_failure", "severity": "fail", "summary": "Synthetic"}]'
            )
            row.audio_integrity_version = AUDIT_VERSION

    def page(self, found: tuple[LookAlike, ...]) -> LookAlikesPage:
        page = LookAlikesPage(
            self.service.session_factory,
            writing=lambda: False,
            running=lambda: False,
            duration=lambda seconds: f"{seconds:.0f} s",
        )
        self.qtbot.addWidget(page)
        page.cards.cards["all"].button.click()
        page.check_started()
        page.show_checked(found, self.covered)
        return page

    def remove(self, page: LookAlikesPage) -> None:
        """What Remove does with the marked copies, after a Yes."""

        groups = tuple(chosen(row.found, row.marked) for row in page.model.marks())
        plan = self.service.preview_duplicate_copies_removal(
            paths=(), chosen=groups, synchronize_plex=False
        )
        self.service.execute_duplicate_copies_removal(
            paths=(),
            chosen=groups,
            confirmation_id=str(plan["confirmation_id"]),
            synchronize_plex=False,
        )


@pytest.fixture
def shelf(tmp_path: Path, qtbot: Any) -> Iterator[Shelf]:
    made = Shelf(tmp_path, qtbot)
    try:
        yield made
    finally:
        made.service.close()


@pytest.mark.parametrize("model", ["basic", "detailed"])
@pytest.mark.parametrize("turned", [False, True], ids=["first ahead", "second ahead"])
def test_every_pair_is_suggested_marked_and_removed_only_when_it_is_proven(
    shelf: Shelf, model: str, turned: bool
) -> None:
    shelf.service.update_settings({"duplicate_copies_quality_model": model})
    pairs = [
        shelf.pair(*((second, first) if turned else (first, second)))
        for first, second, _, _ in TABLE
    ]
    found = shelf.check()
    assert len(found) == len(TABLE)
    page = shelf.page(found)
    page.bar.all_button.click()  # Keep suggested in the sure groups
    marked = {path for row in page.model.marks() for path in row.marked}
    automatic = {
        Path(path)
        for group in shelf.service.preview_auto_deduplicate()["plan"]["groups"]
        for path in group["remove_paths"]
    }

    wrong: list[str] = []
    gone: set[Path] = set()
    for (first, second, expected, sure), pair, each in zip(TABLE, pairs, found, strict=True):
        copies = dict(zip((second, first) if turned else (first, second), pair, strict=True))
        best = pair[0] if expected == "either" else copies.get(expected)
        goes = set(pair) - {best} if best is not None and sure else set()
        gone |= goes
        seen = (each.suggested, each.sure, marked & set(pair), automatic & set(pair))
        # Without a proof the group is never sure, nothing is marked, and nothing goes.
        if seen != (best, sure, goes, goes):
            wrong.append(f"{first} + {second}: {seen}, {each.held}, {each.doubts}")
    assert wrong == []

    shelf.remove(page)
    there = {path for pair in pairs for path in pair if path.exists()}
    assert there == {path for pair in pairs for path in pair} - gone


def test_a_person_may_keep_either_copy_where_nothing_is_suggested(shelf: Shelf) -> None:
    flac, mp3 = shelf.pair("flac", "mp3 320")
    (found,) = shelf.check()
    for stays, goes in ((flac, mp3), (mp3, flac)):
        plan = shelf.service.preview_duplicate_copies_removal(
            paths=(), chosen=(chosen(found, frozenset({goes})),), synchronize_plex=False
        )
        (group,) = plan["groups"]
        assert group["kept_path"] == str(stays) and group["remove_paths"] == [str(goes)]


def test_the_card_says_what_a_file_was_made_from(shelf: Shelf) -> None:
    shelf.pair("made 320", "mp3 128")
    (found,) = shelf.check()
    made = next(member for member in found.members if member.path.suffix == ".flac")
    assert fact_words(made, "quality", str).endswith("made from an MP3 file, 320 kbps")
    # Its own bit rate says nothing of its sound, so it is never called the better one for it.
    assert found.differs["quality"] == frozenset()


def test_a_higher_sample_rate_that_nothing_proves_waits_for_a_person(shelf: Shelf) -> None:
    plain = shelf._flac(shelf.music / "A" / "Low Tide.flac")
    claims = shelf._flac(shelf.music / "B" / "Low Tide.flac", sample_rate=48_000)
    shelf.groups.append((plain, claims))
    (found,) = shelf.check()
    assert found.order[0] == claims and found.suggested is None and not found.sure
    assert "sample rate" in suggestion_words(found) and "nothing proves" in sure_words(found)
    (group,) = shelf.service.preview_auto_deduplicate()["plan"]["groups"]
    assert [each["reason"] for each in group["refused"]] == ["kept_copy_detail_unproven"]


@pytest.mark.parametrize("code", ["kept_copy_lossy", "carry_failed", "a_reason_of_tomorrow"])
def test_every_hold_of_the_duplicates_ranking_is_taken_with_its_reason(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, code: str
) -> None:
    """The page has no list of its own: whatever the ranking holds, the page holds, too."""

    from beatneat.ui.duplicate_refusals import display_reasons

    shelf.pair("mp3 320", "mp3 128")
    assert shelf.check()[0].sure
    monkeypatch.setattr(duplicate_service, "unproven_replacement", lambda *_a, **_k: code)
    (found,) = shelf.read()
    assert found.held == code and found.suggested is None and not found.sure
    words = suggestion_words(found)
    assert display_reasons.get(code, "BeatNeat suggests no copy of this group.") in words
    assert "kept_copy" not in words and "a_reason" not in words
    page = shelf.page((found,))
    page.keep_suggested_in_sure_groups()
    assert not page.model.marks()


def test_the_origins_come_with_every_way_to_read_a_group(shelf: Shelf) -> None:
    shelf.pair("made 320", "mp3 128")
    (found,) = shelf.check()
    analysis = DuplicateAnalysisService(shelf.service.session_factory)
    (listed,), (again,) = analysis.list_groups(), analysis.read_look_alikes(keys=[found.key])
    for group in (listed, again, found.group):
        made = next(member for member in group.members if member.path.suffix == ".flac")
        assert made.made_from is not None and made.counted_bitrate == 320_000
        assert not made.lossless and replace(made, made_from=None).lossless


def test_an_analysis_settles_what_only_a_header_claims(shelf: Shelf) -> None:
    plain = shelf._flac(shelf.music / "A" / "Low Tide.flac")
    claims = shelf._flac(shelf.music / "B" / "Low Tide.flac", sample_rate=48_000)
    shelf.groups.append((plain, claims))
    assert shelf.check()[0].suggested is None
    _store(shelf.service, plain, _analysed())
    _store(shelf.service, claims, _analysed(16, 48_000, 23_800.0))
    (found,) = shelf.read()
    assert found.suggested == claims and found.sure


def test_a_flac_that_ends_early_waits_unless_the_other_copy_ends_there_too(shelf: Shelf) -> None:
    kept, other = shelf.pair("flac", "flac")
    assert shelf.check()[0].suggested == kept
    _store(shelf.service, kept, _analysed(cutoff=8_000.0))
    (found,) = shelf.read()
    assert found.order[0] == kept and found.held == "kept_copy_origin_unclear"
    assert found.suggested is None and not found.sure
    # No lossy copy is there, so the page doesn't speak of one: it has the words of Duplicates.
    words = suggestion_words(found)
    assert words.startswith("No suggestion. ") and "the lossy one" not in words
    # Within 0.1 kHz both end at the same place. Further up, the other copy would win (0.9.9).
    _store(shelf.service, other, _analysed(cutoff=8_050.0))
    (found,) = shelf.read()
    assert found.suggested == kept and found.sure
