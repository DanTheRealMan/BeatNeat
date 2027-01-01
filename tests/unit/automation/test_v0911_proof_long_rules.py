"""0.9.11 proof: a saved rule that fills a long Plex playlist in parts, stopped at the first, a
middle and the last part.

A refresh of more than 500 songs takes the old songs out one by one from the end, and adds the new
ones in pages of 250. BeatNeat ends there, Plex's answer gets lost, or a person presses Cancel, and
perhaps somebody changes the playlist before the next start. Undo must bring the old order back, or
say clearly why it doesn't, and the way to the old order must stay open. The lists of 10,000 and
100,000 songs are in ``tests/performance/test_v0911_proof_long_playlists_scale.py``."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import insert
from tests.fake_plex_server import Crash, Fault
from tests.unit.automation.test_v0911_proof_long_playlists import (
    PARTS,
    STOPS,
    PartsPlex,
    number_of,
    shuffled,
    somebody,
)

from beatneat.application.plex_integration import PlexIntegrationError, PlexPathMapper
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation.playlist_settlements import PlaylistSettlements
from beatneat.automation.plex_playlist_operations import PlexPlaylistOperations
from beatneat.automation.plex_playlist_recipes import PlexPlaylistRecipes
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel

FIRST = 200_000
TAKES, ADDS = ("DELETE", ""), ("PUT", "/items")


@dataclass
class Rule:
    """A library of ``size`` songs, a playlist in Plex with other songs among them, and a rule that
    puts all songs of the library there in their order."""

    folder: Path
    patch: pytest.MonkeyPatch
    size: int
    plex: PartsPlex = field(default_factory=PartsPlex)
    service: Any = None
    key: str = ""
    rule: str = ""
    old: list[tuple[int, str]] = field(default_factory=list)

    def open(self) -> None:
        music = self.folder / "music"
        settings = SimpleNamespace(
            plex_playlist_refresh_existing=True,
            mood_playlist_include_low_confidence=True,
            plex_windows_root=str(music),
            plex_library_key="1",
        )
        mapper = PlexPathMapper(str(music), "/music")
        self.service = AutomationService.open(AppPaths.from_base(self.folder / "app"))
        self.patch.setattr(
            self.service, "_configured_plex", lambda: (settings, self.plex.client(), mapper)
        )

    def fill(self) -> None:
        """The library. Finding its songs in Plex isn't what is tested here."""

        rows = []
        for number in range(FIRST, FIRST + self.size):
            path = self.folder / "music" / f"{number}.mp3"
            rows.append(
                {
                    "id": number,
                    "path": str(path),
                    "normalized_path": normalize_path(path),
                    "filename": path.name,
                    "size_bytes": 100,
                    "modified_time_ns": 10,
                    "discovered_at": datetime.now(UTC),
                    "status": "ok",
                    "year": 1975,
                    "playlist_audio_ready": True,
                }
            )
            self.plex.library[str(number)] = f"Song {number}"
        with self.service.session_factory.begin() as session:
            session.execute(insert(InventoryRecordModel), rows)
        self.patch.setattr(
            PlexPlaylistRecipes,
            "_resolve",
            staticmethod(
                lambda _c, _m, _l, selection, _s, _k: tuple(
                    frozenset({Path(row.path).stem}) for row in selection.tracks
                )
            ),
        )

    @property
    def ops(self) -> PlexPlaylistRecipes:
        return PlexPlaylistRecipes(self.service)

    @property
    def rows(self) -> list[tuple[int, str]]:
        return self.plex.lists[self.key].rows

    @property
    def songs(self) -> list[str]:
        return self.plex.lists[self.key].songs

    @property
    def wanted(self) -> list[str]:
        return [str(number) for number in range(FIRST, FIRST + self.size)]

    @property
    def before(self) -> list[str]:
        return [song for _entry, song in self.old]

    def fresh(self) -> str:
        """The playlist as a person has it: other songs, another order. The confirmed preview."""

        songs = self.wanted
        songs = [songs[place] for place in shuffled(self.size)][::-1]
        songs[0], songs[self.size // 2] = "900001", "900002"
        self.key = self.plex.add(f"Evening Drive {len(self.plex.lists)}", songs)
        self.old = list(self.rows)
        self.rule = self.ops.save(
            {
                "name": f"Seventies {self.key}",
                "rule": {"decade": 1970},
                "playlist_key": self.key,
            }
        )["recipe_id"]
        shown = self.ops.preview(self.rule)
        assert shown["status"] == "ready" and shown["kept_count"] == self.size, shown["status"]
        return str(shown["confirmation_id"])

    def start_anew(self) -> None:
        self.service.close()
        self.plex.arm()
        self.plex.watch("", ADDS, None)
        self.open()
        recover_media_transactions(self.service.session_factory)

    def undo(self, change: str) -> str:
        """Undo; "" when it is done, otherwise what BeatNeat says."""

        try:
            result = self.ops.undo(change)
        except (ValueError, PlexIntegrationError) as exc:
            return str(exc)
        assert result["status"] == "undone", result
        return ""

    def ask(self) -> list[dict[str, Any]]:
        return PlaylistSettlements(self.service).rows()

    def restore(self) -> None:
        """What BeatNeat asks after a page that Plex never confirmed: bring the old order back."""

        settle, operations = (
            PlaylistSettlements(self.service),
            PlexPlaylistOperations(self.service),
        )
        (row,) = settle.rows()
        assert row["choices"] == ["restore", "leave"], row
        shown = settle.choose(operations, row["carry_id"], "restore", None)
        done = settle.choose(operations, row["carry_id"], "restore", shown["confirmation_id"])
        assert done["status"] == "settled", done

    def close_open(self, change: str) -> None:
        """Make room for the next round: one unfinished change holds up all others."""

        with suppress(ValueError):
            asked = self.ops.undo(change, mode="preview_keep")
            self.ops.undo(change, mode="keep", confirmation_id=asked["confirmation_id"])


@pytest.fixture
def rule(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Rule]:
    made = Rule(tmp_path, monkeypatch, 501)
    made.open()
    made.fill()
    try:
        yield made
    finally:
        made.service.close()


def stop_in(rule: Rule, token: str, kind: tuple[str, str], number: int, how: str) -> str:
    """Refresh until the stop; the change's ID."""

    change = token.partition(".")[0]
    if how == "cancel":
        rule.plex.watch(rule.key, kind, None)
        done = rule.ops.execute(
            rule.rule,
            token,
            is_cancelled=lambda: rule.plex.seen >= number,
            position=lambda *_a: None,
        )
        assert done["status"] == "stopped" and done["change_id"] == change, done
        return change
    rule.plex.watch(rule.key, kind, (number, how))  # type: ignore[arg-type]
    if how == "lost":
        with pytest.raises(ValueError, match="interrupted"):
            rule.ops.execute(rule.rule, token)
    else:
        with pytest.raises(Crash):
            rule.ops.execute(rule.rule, token)
    assert rule.plex.stop is None
    return change


@pytest.mark.parametrize("how", (*STOPS, "cancel"))
@pytest.mark.parametrize("part", PARTS)
def test_a_refresh_that_stops_while_songs_leave_is_undone_exactly(
    rule: Rule, part: str, how: str
) -> None:
    token = rule.fresh()
    change = stop_in(rule, token, TAKES, number_of(part, rule.size), how)
    left = list(rule.rows)
    assert left == rule.old[: len(left)]
    rule.start_anew()
    assert not rule.undo(change) and rule.songs == rule.before
    assert rule.rows[: len(left)] == left


@pytest.mark.parametrize("how", (*STOPS, "cancel"))
@pytest.mark.parametrize("part", PARTS)
def test_a_refresh_that_stops_while_songs_come_is_undone_exactly(
    rule: Rule, part: str, how: str
) -> None:
    token = rule.fresh()
    number = number_of(part, 3)
    if how == "cancel" and part == "last":
        number = 2  # after the last page there is nothing left to stop
    change = stop_in(rule, token, ADDS, number, how)
    rule.start_anew()
    said = rule.undo(change)
    if how == "cancel":
        assert not said
    else:
        # Nobody can prove which entries are BeatNeat's own, so a person chooses.
        assert "couldn't confirm" in said, said
        rule.restore()
    assert rule.songs == rule.before


@pytest.mark.parametrize("how", STOPS)
@pytest.mark.parametrize("kind", (TAKES, ADDS))
def test_an_undo_that_stops_in_a_part_ends_in_the_old_order(
    rule: Rule, kind: tuple[str, str], how: Fault
) -> None:
    token = rule.fresh()
    change = token.partition(".")[0]
    assert rule.ops.execute(rule.rule, token)["status"] == "applied"
    assert rule.songs == rule.wanted
    rule.plex.watch(rule.key, kind, (number_of("middle", rule.size if kind == TAKES else 3), how))
    with suppress(Crash):
        assert rule.undo(change)
    rule.start_anew()
    said = rule.undo(change)
    if kind == ADDS:
        assert "couldn't confirm" in said, said
        rule.restore()
    else:
        assert not said
    assert rule.songs == rule.before


@pytest.mark.parametrize("what", ("adds", "removes", "moves"))
@pytest.mark.parametrize("kind", (TAKES, ADDS))
def test_the_old_order_stays_within_reach_after_a_change_by_somebody_else(
    rule: Rule, kind: tuple[str, str], what: str
) -> None:
    """The playlist is half empty then, and BeatNeat has its old order. It may not overwrite the
    other change without a word, but a person must be able to get the old songs back."""

    token = rule.fresh()
    number = number_of("middle", rule.size if kind == TAKES else 3)
    change = stop_in(rule, token, kind, number, "crash_after")
    rule.start_anew()
    somebody(rule.plex, rule.key, what)
    now = list(rule.rows)
    said = rule.undo(change)
    assert said and rule.rows == now, said
    assert [row["choices"] for row in rule.ask()] == [["restore", "leave"]], said
    rule.restore()
    assert set(rule.before) <= set(rule.songs) and rule.songs[: rule.size] == rule.before


def test_the_rule_can_run_again_after_a_stop_and_a_change_by_somebody_else(rule: Rule) -> None:
    token = rule.fresh()
    change = stop_in(rule, token, TAKES, number_of("middle", rule.size), "crash_after")
    rule.start_anew()
    somebody(rule.plex, rule.key, "adds")
    assert rule.undo(change)
    asked = rule.ops.undo(change, mode="preview_keep")
    rule.ops.undo(change, mode="keep", confirmation_id=asked["confirmation_id"])
    shown = rule.ops.preview(rule.rule)
    assert shown["status"] == "ready", shown.get("reason")
    assert rule.ops.execute(rule.rule, str(shown["confirmation_id"]))["status"] == "applied"
    assert rule.songs == rule.wanted


def test_leave_closes_a_stopped_rule_without_changing_any_entry(rule: Rule) -> None:
    change = stop_in(rule, rule.fresh(), TAKES, 1, "crash_after")
    somebody(rule.plex, rule.key, "adds")
    now = list(rule.rows)
    (row,) = rule.service._plex_playlists().recovery_rows()
    assert row["choices"] == ["restore", "leave"] and not row["unconfirmed_add"]
    args = {"carry_ids": [change], "settle": "leave"}
    preview = rule.service.invoke("plex.playlists.carry.preview", args)
    assert rule.rows == now
    rule.service.invoke(
        "plex.playlists.carry.execute", {**args, "confirmation_id": preview["confirmation_id"]}
    )
    assert not rule.ask() and rule.rows == now


def test_a_new_playlist_that_stops_in_a_part_takes_only_its_own_songs_back(rule: Rule) -> None:
    for how in (*STOPS, "cancel"):
        for part in PARTS:
            made = rule.ops.save({"name": f"New {how} {part}", "rule": {"decade": 1970}})
            shown = rule.ops.preview(made["recipe_id"])
            others = set(rule.plex.lists)
            number = number_of(part, 3) - (how == "cancel" and part == "last")
            # The new playlist gets the next number of this Plex.
            rule.rule, rule.key = made["recipe_id"], str(rule.plex._next + 1)
            change = stop_in(rule, str(shown["confirmation_id"]), ADDS, number, how)
            assert set(rule.plex.lists) - others == {rule.key}
            rule.start_anew()
            said = rule.undo(change)
            if said or rule.key in rule.plex.lists:
                # A page without an answer may be somebody else's: it stays, and that is said.
                assert how != "cancel", said
                rule.close_open(change)
                assert not rule.ask()
                del rule.plex.lists[rule.key]
            assert set(rule.plex.lists) == others


__all__ = ["ADDS", "TAKES", "Rule", "stop_in"]
