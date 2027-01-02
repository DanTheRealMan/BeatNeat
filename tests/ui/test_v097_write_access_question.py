"""0.9.7 (owner ruling, 21 Dec 2026): a click that needs writing asks while the window is read-only.

"If the user requests a process in the UI which requires write access while it is in read-only
mode, the system should explain why the action is blocked and ask the user if they want to switch
to write mode." The window says at the click which program writes now and asks "Switch this window
to writing?" in one box: the server's status is read first, so with no work in flight Yes takes
over at once, and with work in flight the same box offers to switch once it is idle or now (the
take-over's drain, lease and startup recovery, unchanged). Then the action starts again, only on
what was clicked; No changes nothing. Where this window cannot take writing over (an AI app's
helper, another window), the box explains who writes and how writing is freed. The tools that
used to refuse to open (Fingerprint look-alikes, Read cover facts, Loudness tags, Check matched
tracks against MusicBrainz, Research) open read-only; only their write buttons ask.

Everything is synthetic: the 0.7.80 harness (a temporary database, a fake lease another process
holds, a fake server transport) and fake dialogs that record the question and answer it.
"""

from __future__ import annotations

import ast
import socket
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QMessageBox
from tests.ui.test_v0775_writer_takeover_window import (
    SERVER,
    _flush,
    _idle,
    _no_confirmation,
    _publish,
    _window,
)

from beatneat.application.plex_attention import ARTIST_MISMATCH, AttentionNote, stored_notes
from beatneat.db.plex_followup_repository import (
    PlexAttentionDocument,
    PlexFollowUpCheckpoint,
    PlexFollowUpScope,
    PlexKeptArtist,
)
from beatneat.db.writer_lease import LeaseHolder
from beatneat.filesystem.path_identity import library_key
from beatneat.messages import Message
from beatneat.ui import plex_sync_controller as plex_sync
from beatneat.ui import review_messages
from beatneat.ui.action_availability import WriterOffer
from beatneat.ui.desktop_writer import DESKTOP_WRITER_KIND
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.write_access_question import (
    NOW_RUNNING_TEXT,
    QUESTION_NAME,
    SWITCH_QUESTION,
    WAIT_SWITCH_TEXT,
    WriteAccessAsk,
    WriteAccessDialogs,
    who_writes,
)
from beatneat.ui.writer_takeover import MCP_SERVER_KIND

HOST = socket.gethostname()
HELPER = LeaseHolder(MCP_SERVER_KIND, 5151, f"{HOST}:5151:feed0001")
OTHER_WINDOW = LeaseHolder(DESKTOP_WRITER_KIND, 5252, f"{HOST}:5252:feed0002")
_SOURCE = Path(__file__).resolve().parents[2] / "src" / "beatneat" / "ui"


@dataclass
class _Questions:
    """The question at the click, answered by the test as its buttons allow: "yes" (no work in
    flight), "wait" or "now" (work in flight), "no"; ``None`` leaves it open."""

    answer: str | None = "no"
    asked: list[WriteAccessAsk] = field(default_factory=list)

    def ask(
        self, _parent: object, ask: WriteAccessAsk, answered: Callable[[str | None], None]
    ) -> object:
        self.asked.append(ask)
        if self.answer is None:
            return None
        if not ask.can_switch or self.answer == "no":
            answered(None)
        elif self.answer == "yes":
            assert not ask.waits, "with work in flight the box offers wait or now"
            answered("wait")
        else:
            assert ask.waits, "with no work in flight the box offers Yes"
            answered(self.answer)
        return None


def _read_only(
    qtbot: Any, tmp_path: Path, holder: LeaseHolder = SERVER, *, answer: str | None = "no"
) -> tuple[MainWindow, Any, Any, Any, Any, _Questions]:
    window, writer, lease, threads, transport = _window(qtbot, tmp_path, holder)
    questions = _Questions(answer)
    window.writer_lease_controller.write_access_dialogs = questions  # type: ignore[assignment]
    assert window.database_writer_state == "read_only"
    return window, writer, lease, threads, transport, questions


# -- the words ----------------------------------------------------------------------------------


def test_the_question_names_who_writes_and_asks_to_switch() -> None:
    ask = WriteAccessAsk("approve", SERVER, WriterOffer.TAKE_OVER, can_switch=True, continues=True)
    assert ask.text.startswith("To approve, BeatNeat must write to the library.")
    assert f"The background server (process {SERVER.process_id}) writes it now" in ask.text
    assert ask.informative.startswith(SWITCH_QUESTION())
    assert "continues where you clicked" in ask.informative
    assert "No: nothing changes." in ask.informative
    later = WriteAccessAsk("edit tags", SERVER, WriterOffer.CHECK, can_switch=True, continues=False)
    assert "start it again here" in later.informative


def test_each_kind_of_writer_is_named_in_plain_words() -> None:
    assert who_writes(HELPER).startswith("An AI app's helper (process 5151)")
    assert who_writes(OTHER_WINDOW).startswith("Another BeatNeat window (process 5252)")
    remote = LeaseHolder(SERVER.kind, 7, "far-away-pc:7:feed0003")
    assert who_writes(remote, host=HOST).startswith("The background server on far-away-pc")
    odd = LeaseHolder("automation call", 8, f"{HOST}:8:feed0004")
    assert "Another BeatNeat program (automation call, process 8)" in who_writes(odd)
    assert who_writes(None) == "Another BeatNeat program writes it now, so this window only reads."
    for text in (who_writes(HELPER), who_writes(SERVER)):
        assert "lease" not in text.casefold()


def test_without_a_way_to_switch_the_box_explains_with_one_button(qtbot: Any) -> None:
    ask = WriteAccessAsk("approve", HELPER, WriterOffer.HELPER, can_switch=False, continues=True)
    box = WriteAccessDialogs.build(None, ask)
    qtbot.addWidget(box)
    assert box.objectName() == QUESTION_NAME
    assert box.standardButtons() == QMessageBox.StandardButton.Ok
    assert SWITCH_QUESTION() not in box.informativeText()
    assert "Close the AI app" in box.informativeText()
    switch = WriteAccessAsk(
        "approve", SERVER, WriterOffer.TAKE_OVER, can_switch=True, continues=True
    )
    box = WriteAccessDialogs.build(None, switch)
    qtbot.addWidget(box)
    assert box.standardButtons() == (QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    assert box.escapeButton() is box.button(QMessageBox.StandardButton.No)
    # As the take-over's confirmation: Enter asks nothing of the server.
    assert box.defaultButton() is box.button(QMessageBox.StandardButton.No)


def test_with_work_in_flight_the_one_box_offers_wait_or_now(qtbot: Any) -> None:
    busy = WriteAccessAsk(
        "approve",
        SERVER,
        WriterOffer.TAKE_OVER,
        can_switch=True,
        continues=True,
        details="The server has work in flight:",
        waits=True,
        running=True,
    )
    box = WriteAccessDialogs.build(None, busy)
    qtbot.addWidget(box)
    names = {button.objectName(): button for button in box.buttons()}
    assert set(names) == {"writeAccessWaitButton", "writeAccessNowButton", "writeAccessKeepButton"}
    assert names["writeAccessWaitButton"].text() == WAIT_SWITCH_TEXT()
    assert names["writeAccessNowButton"].text() == NOW_RUNNING_TEXT()
    assert box.defaultButton() is names["writeAccessKeepButton"]
    assert box.escapeButton() is names["writeAccessKeepButton"]
    assert "work in flight" in box.informativeText()


def test_the_real_box_opens_without_blocking_and_no_answers_no(qtbot: Any, tmp_path: Path) -> None:
    window, _writer, _lease, _threads, transport = _window(qtbot, tmp_path)
    window.show()
    seen: list[str | None] = []
    switch = WriteAccessAsk(
        "approve", SERVER, WriterOffer.TAKE_OVER, can_switch=True, continues=True
    )
    box = WriteAccessDialogs.ask(window, switch, seen.append)
    assert box.isVisible()
    box.button(QMessageBox.StandardButton.No).click()
    assert seen == [None]
    box = WriteAccessDialogs.ask(window, switch, seen.append)
    box.button(QMessageBox.StandardButton.Yes).click()
    assert seen == [None, "wait"], "Yes with no work in flight: the idle wait passes at once"
    assert transport.requests == []


# -- Yes: take over writing, then the action starts again ---------------------------------------


def test_yes_takes_over_writing_and_then_starts_the_action_again(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, writer, _lease, threads, transport, questions = _read_only(
        qtbot, tmp_path, answer="yes"
    )
    _publish(tmp_path)
    _no_confirmation(monkeypatch)  # one box: no second confirmation
    transport.release.set()  # the server exits once it is asked to drain
    ran: list[str] = []
    controller = window.writer_lease_controller

    assert controller.ask_to_write("approve", retry=lambda: ran.append("approve"))
    assert questions.asked == [], "the server's status is read before the box opens"
    _idle(qtbot, window)  # the status read
    [ask] = questions.asked
    assert ask.can_switch and ask.action == "approve" and ask.continues
    assert not ask.waits, "the synthetic server has no work in flight"
    assert "no work in flight" in ask.details
    _idle(qtbot, window)  # the take-over
    assert transport.drains() == 1
    assert writer.state == "recovering" and ran == []
    assert controller.write_continues == "approve"
    threads.targets[0]()  # startup recovery ends
    qtbot.waitUntil(lambda: ran == ["approve"], timeout=10_000)
    assert writer.state == "ready" and controller.write_continues is None
    _flush(qtbot)
    assert ran == ["approve"], "the action starts once"


def test_no_changes_nothing_and_asks_nothing_of_the_server(qtbot: Any, tmp_path: Path) -> None:
    window, writer, _lease, _threads, transport, questions = _read_only(qtbot, tmp_path)
    _publish(tmp_path)
    ran: list[str] = []

    window.writer_lease_controller.ask_to_write("approve", retry=lambda: ran.append("x"))
    _idle(qtbot, window)

    assert len(questions.asked) == 1
    _flush(qtbot)
    assert transport.drains() == 0 and ran == []
    assert writer.state == "read_only"
    assert "nothing changed" in window.status_label.text()


def test_with_work_in_flight_switch_now_drains_without_a_second_box(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, writer, _lease, threads, transport, questions = _read_only(
        qtbot, tmp_path, answer="now"
    )
    _publish(tmp_path)
    _no_confirmation(monkeypatch)
    transport.writing = True  # a write runs on the server
    transport.release.set()
    ran: list[str] = []
    controller = window.writer_lease_controller

    controller.ask_to_write("approve", retry=lambda: ran.append("approve"))
    _idle(qtbot, window)
    [ask] = questions.asked
    assert ask.waits and ask.running
    assert "library.full_auto.execute" in ask.details, "the box names the server's work"
    _idle(qtbot, window)

    assert transport.drains() == 1 and writer.state == "recovering"
    threads.targets[0]()
    qtbot.waitUntil(lambda: ran == ["approve"], timeout=10_000)


def test_a_status_that_cannot_be_read_is_explained_with_one_button(
    qtbot: Any, tmp_path: Path
) -> None:
    window, writer, _lease, _threads, transport, questions = _read_only(
        qtbot, tmp_path, answer="yes"
    )
    _publish(tmp_path)
    transport.busy_error = OSError("synthetic: no answer")
    ran: list[str] = []

    window.writer_lease_controller.ask_to_write("approve", retry=lambda: ran.append("x"))
    _idle(qtbot, window)

    [ask] = questions.asked
    assert not ask.can_switch and ask.unreadable
    assert "could not be read" in ask.informative
    assert transport.drains() == 0 and ran == [] and writer.state == "read_only"


def test_a_writer_that_cannot_be_taken_over_is_explained_not_offered(
    qtbot: Any, tmp_path: Path
) -> None:
    window, _writer, _lease, _threads, transport, questions = _read_only(
        qtbot, tmp_path, HELPER, answer="yes"
    )
    ran: list[str] = []

    window.writer_lease_controller.ask_to_write("approve", retry=lambda: ran.append("x"))

    [ask] = questions.asked
    assert not ask.can_switch and ask.offer is WriterOffer.HELPER
    assert "AI app's helper" in ask.text
    _flush(qtbot)
    assert transport.requests == [] and ran == []
    assert window.writer_lease_controller.write_continues is None


def test_a_window_that_writes_is_never_asked(qtbot: Any, tmp_path: Path) -> None:
    window = MainWindow(_factory(tmp_path))
    qtbot.addWidget(window)
    questions = _Questions()
    window.writer_lease_controller.write_access_dialogs = questions  # type: ignore[assignment]
    assert not window.writer_lease_controller.ask_to_write("approve")
    assert questions.asked == []


def _factory(tmp_path: Path) -> Any:
    from beatneat.db.engine import create_database, create_session_factory

    return create_session_factory(create_database(tmp_path / "plain.sqlite3"))


# -- every write entry point asks at the click --------------------------------------------------

_PLEX_SONG = Path("C:/Synthetic/Example Band/Example Song.mp3")
_PLEX_REASON = "Plex lists this song under The Example Band."


def _plex_artist_offer(window: MainWindow, *, kept: bool) -> Path:
    """The follow-up's banner offers Keep Plex's artist for a synthetic song (or, ``kept``,
    its Undo), as a sync whose Plex lists the song under another artist leaves it."""

    controller = window.plex_sync_controller
    if kept:
        controller._kept_artists = (
            PlexKeptArtist(
                path=_PLEX_SONG,
                plex_artist="The Example Band",
                expected_album_artist="Example Band",
                message=_PLEX_REASON,
                kept_at=datetime.now(UTC),
            ),
        )
    else:
        controller._attention_notes[_PLEX_SONG] = AttentionNote(
            _PLEX_SONG,
            ARTIST_MISMATCH,
            _PLEX_REASON,
            ("review_tags", "keep_plex_artist"),
            "The Example Band",
            "Example Band",
        )
        controller._failed_automatic = plex_sync._FailedAutomaticSync(
            (_PLEX_SONG,), False, plex_sync._AutomaticExtras()
        )
    return _PLEX_SONG


_ENTRY_POINTS: dict[str, Callable[[MainWindow], object]] = {
    "a change that is not a database write first": lambda window: (
        window.writer_lease_controller.change_refused(
            window.status_label.setText, action="prune backups", ask=True
        )
    ),
    "a Review decision": lambda window: window.writer_lease_controller.refuse_review_change(
        "Not approved", "approve", window.status_label.setText, retry=lambda: None
    ),
    "Approve all": lambda window: window.review_approvals_controller.approve_all_proposals(),
    # 0.9.8 (owner ruling): Genres, Audio leveling and Tempo and key open read-only; their
    # clicks that write ask.
    "Genres (a tool only this window runs): Audit": lambda window: (
        window.tools_wiring.open_tool("genres"),
        window.tools_workspace.show_genres().start_plan(),
    ),
    "Plex: synchronize the files that did not update": lambda window: (
        window.plex_sync_controller.synchronize_failed_automatic()
    ),
    "Home: try a file recovery again": lambda window: window.shell.home_cards.retry_file(
        "synthetic-operation"
    ),
    "a selected-track job the server cannot run": lambda window: (
        window.track_menu_controller.run_selected_on_server(
            "library.fingerprint", (Path("C:/Synthetic/a.mp3"),), action="fingerprint"
        )
    ),
    "Library: edit tags": lambda window: window.library_page.open_tag_editor(),
    "Library: import tags": lambda window: window.library_page.import_tags(),
    # 0.9.7 review: the click refusals that only said why in a status line.
    "Duplicates: a write on the page": lambda window: (
        window.look_alikes_controller._duplicate_write_refusal("remove copies", ask=True)
    ),
    "Review: record a decision": lambda window: (
        window.reviewer_decisions_controller.review_decision_blocker(
            (Path("C:/Synthetic/a.mp3"),), ask=True
        )
    ),
    "Assistant: apply a change": lambda window: window.assistant_hooks._assistant_write_blocker(
        (), ask=True
    ),
    "Library: level audio, Measure": lambda window: (
        window.tools_wiring.open_audio_leveling(Workspace.LIBRARY),
        window.tools_workspace._sound_leveling_page.notice.switch_button.click(),  # type: ignore[union-attr]
    ),
    "Library: tempo and key, Measure": lambda window: (
        window.tools_wiring.open_tempo_key(Workspace.LIBRARY),
        window.tools_workspace._tempo_key_page.notice.switch_button.click(),  # type: ignore[union-attr]
    ),
    # 0.9.7 join (parts P and W): the follow-up's Keep Plex's artist and its Undo.
    "Plex: keep Plex's artist": lambda window: window.plex_sync_controller.keep_plex_artist(
        _plex_artist_offer(window, kept=False)
    ),
    "Plex: undo Keep Plex's artist": lambda window: window.plex_sync_controller.reopen_plex_artist(
        _plex_artist_offer(window, kept=True)
    ),
}


@pytest.mark.parametrize("name", sorted(_ENTRY_POINTS))
def test_each_write_entry_point_asks_while_read_only(qtbot: Any, tmp_path: Path, name: str) -> None:
    # An AI app's helper writes: nothing routes to a server, so every entry point refuses.
    window, _writer, _lease, _threads, transport, questions = _read_only(qtbot, tmp_path, HELPER)

    _ENTRY_POINTS[name](window)

    assert len(questions.asked) == 1, f"{name}: no question at the click"
    assert "AI app's helper" in questions.asked[0].text
    assert transport.requests == []


def test_keep_plex_artist_asks_and_no_keeps_nothing(qtbot: Any, tmp_path: Path) -> None:
    """0.9.7 join: Keep Plex's artist needs writing. In a read-only window the click says
    why and asks whether to switch; No records nothing and the banner still offers Keep."""

    window, _writer, _lease, _threads, transport, questions = _read_only(qtbot, tmp_path)
    controller = window.plex_sync_controller
    path = _plex_artist_offer(window, kept=False)

    controller.keep_plex_artist(path)
    _idle(qtbot, window)  # the server's status is read before the box opens

    assert [ask.action for ask in questions.asked] == ["keep Plex's artist"]
    assert questions.asked[0].text.startswith("To keep Plex's artist, BeatNeat must write")
    assert window.status_label.text().startswith(review_messages.SYNC_DIALOG_KEEP_WRITER())
    assert controller._kept_artists == ()
    assert path in controller._attention_notes
    assert not controller._checkpoint_writes
    assert transport.requests == []


_PRIMITIVES = frozenset({"change_refused", "refuse_review_change"})
_SAYS = frozenset({"ask", "retry"})
# Where a read-only reason is read (0.9.7: a ``ReadOnlyReason``; the click asks).
_REASONS = frozenset(
    {"change_blocker", "server_change_blocker", "unrouted_tool_reason", "read_only_reason_for"}
)
_ASKS = frozenset(
    {
        "ask_to_write",
        "ask_at_click",
        "ask_if_read_only",
        "report_blocker",
        "refuse_unrouted",
        "refuse_without_server",
        *_PRIMITIVES,
    }
)
_SHOWS = frozenset({"setText", "set_status", "show_notice", "show_banner", "_set_message"})
# Reasons shown where nobody clicked: a timer's retry, the Review menu's tooltips. The cover tool
# hands its reason to the shared page, which asks at Write.
_NOT_AT_A_CLICK = frozenset(
    {
        ("reviewer_decisions_controller.py", "open_cover_tool"),
        ("navidrome_moves.py", "_start_next"),
        ("review_selection_controller.py", "sync_review_menu_actions"),
        ("write_confirmation.py", "_update_confirmation_enabled"),  # the button's state
    }
)


def _called(call: ast.Call) -> str | None:
    function = call.func
    if isinstance(function, ast.Attribute):
        return function.attr
    return function.id if isinstance(function, ast.Name) else None


def _referred(node: ast.AST) -> str | None:
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else None


def _functions(trees: dict[Path, ast.Module]) -> list[tuple[Path, ast.FunctionDef]]:
    return [
        (path, node)
        for path, tree in trees.items()
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef)
    ]


def _own_call(call: ast.Call) -> bool:
    """``self.name(...)`` or ``name(...)``: a function of the same module."""

    function = call.func
    return isinstance(function, ast.Name) or (
        isinstance(function, ast.Attribute)
        and isinstance(function.value, ast.Name)
        and function.value.id == "self"
    )


def _is_helper(call: ast.Call, path: Path, own: set[tuple[Path, str]], names: set[str]) -> bool:
    name = _called(call)
    if name is None:
        return False
    if name in _PRIMITIVES:
        return True
    # A function this module defines, called as its own: by module and name; anything else (a
    # hook, an attribute a helper is kept in, another controller's method): by name.
    if _own_call(call) and name in _DEFINED.get(path, ()):
        return (path, name) in own
    return name in names


_DEFINED: dict[Path, set[str]] = {}


def _refusal_helpers(trees: dict[Path, ast.Module]) -> tuple[set[tuple[Path, str]], set[str]]:
    """The functions that forward their own ``ask``/``retry`` to a primitive or another such
    helper (by module and name), and every name such a helper is reached under: its own, a
    hook's keyword it is passed as, an attribute it is kept in."""

    own: set[tuple[Path, str]] = set()
    names: set[str] = set()
    functions = _functions(trees)
    for path, function in functions:
        _DEFINED.setdefault(path, set()).add(function.name)
    nested = {
        (path, inner.name)
        for path, function in functions
        for inner in ast.walk(function)
        if inner is not function and isinstance(inner, ast.FunctionDef)
    }
    # A message takes finished words, never a function: a server's answer of the same name
    # (``msg.WRITER_ACCESS_REFUSAL(reason=outcome.write_refusal)``) is no helper.
    # Index the possible aliases once. New helper names can expose more aliases
    # on each pass, but the source and the excluded message arguments never change.
    aliases: list[tuple[str, str]] = []
    for tree in trees.values():
        words: set[ast.keyword] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and (_called(node) or "").isupper():
                words.update(node.keywords)
            elif isinstance(node, ast.keyword) and node.arg and node not in words:
                if (source := _referred(node.value)) is not None:
                    aliases.append((source, node.arg))
            elif isinstance(node, ast.Assign) and (source := _referred(node.value)) is not None:
                for target in node.targets:
                    if (name := _referred(target)) is not None:
                        aliases.append((source, name))
    while True:
        before = len(own) + len(names)
        for path, function in functions:
            arguments = function.args
            parameters = {argument.arg for argument in (*arguments.args, *arguments.kwonlyargs)}
            if (path, function.name) in own or not parameters & _SAYS:
                continue
            for call in ast.walk(function):
                if (
                    isinstance(call, ast.Call)
                    and _is_helper(call, path, own, names)
                    and any(
                        keyword.arg in _SAYS
                        and isinstance(keyword.value, ast.Name)
                        and keyword.value.id in parameters
                        for keyword in call.keywords
                    )
                ):
                    own.add((path, function.name))
                    if (path, function.name) not in nested:  # a closure stays its own
                        names.add(function.name)
                    break
        for source, name in aliases:
            if source in names:
                names.add(name)
        if len(own) + len(names) == before:
            return own, names


def test_following_refusal_aliases_does_not_rescan_the_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tree = ast.parse(
        "last = middle\n"
        "middle = first\n"
        "first = refuse\n"
        "def refuse(ask): change_refused(ask=ask)\n"
        "connect(callback=last)\n"
        "MESSAGE(reason=last)\n"
    )
    scans = 0
    walk = ast.walk

    def counted(node: ast.AST) -> Any:
        nonlocal scans
        if node is tree:
            scans += 1
        return walk(node)

    monkeypatch.setattr(ast, "walk", counted)
    path = Path("sample.py")
    monkeypatch.setitem(_DEFINED, path, set())
    own, names = _refusal_helpers({path: tree})
    assert own == {(path, "refuse")}
    assert names == {"refuse", "first", "middle", "last", "callback"}
    assert scans <= 2


def test_every_click_refusal_in_the_source_says_whether_it_asks() -> None:
    """0.9.7 review: no allow-list. Each ``change_refused`` and ``refuse_review_change`` says at
    its call whether it asks (``ask`` or ``retry``); so does every call of a helper that passes
    its own ``ask`` on to them (a hook such as the Duplicates page's ``write_refusal``, the
    Review decision and Assistant blockers), by its name or the name it is passed under."""

    trees = {
        path: ast.parse(path.read_text(encoding="utf-8")) for path in sorted(_SOURCE.glob("*.py"))
    }
    own, names = _refusal_helpers(trees)
    assert {"_duplicate_write_refusal", "write_refusal", "review_decision_blocker"} <= names
    assert {"_assistant_write_blocker", "_write_refusal"} <= names
    missing: list[str] = []
    for path, tree in trees.items():
        for call in ast.walk(tree):
            if (
                isinstance(call, ast.Call)
                and _is_helper(call, path, own, names)
                and not {keyword.arg for keyword in call.keywords} & _SAYS
            ):
                missing.append(f"{path.name}:{call.lineno} {_called(call)}")
    assert missing == []


def test_a_read_only_reason_shown_at_a_click_also_asks() -> None:
    """A function that reads why this window can't write (or calls a helper of this module
    that returns it) and shows that reason must also ask (``ask_to_write``, ``ask_at_click``,
    ``report_blocker``...), unless nobody clicked there."""

    trees = {
        path: ast.parse(path.read_text(encoding="utf-8")) for path in sorted(_SOURCE.glob("*.py"))
    }
    functions = _functions(trees)
    reasons = set(_REASONS)
    nested = {
        id(inner)
        for _path, function in functions
        for inner in ast.walk(function)
        if inner is not function and isinstance(inner, ast.FunctionDef)
    }
    for _path, function in functions:  # one level of helpers that return such a reason
        if id(function) in nested:
            continue  # a closure's name is its own
        returned = [node.value for node in ast.walk(function) if isinstance(node, ast.Return)]
        if any(
            isinstance(call, ast.Call) and _called(call) in _REASONS
            for value in returned
            if value is not None
            for call in ast.walk(value)
        ):
            reasons.add(function.name)
    missing: list[str] = []
    for path, function in functions:
        if (path.name, function.name) in _NOT_AT_A_CLICK or function.name in reasons:
            continue
        called = {
            name
            for call in ast.walk(function)
            if isinstance(call, ast.Call) and (name := _called(call))
        }
        if called & reasons and called & _SHOWS and not called & _ASKS:
            missing.append(f"{path.name}:{function.lineno} {function.name}")
    assert missing == []


def _followup_store(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch, gate: threading.Event | None = None
) -> dict[str, Any]:
    """An in-memory follow-up for the window's Plex controller, standing in for the database:
    one song Plex lists under another artist. Its reads wait for ``gate`` when given."""

    path = _PLEX_SONG
    note = AttentionNote(
        path,
        ARTIST_MISMATCH,
        _PLEX_REASON,
        ("review_tags", "keep_plex_artist"),
        "The Example Band",
        "Example Band",
    )
    store: dict[str, Any] = {
        "state": PlexFollowUpCheckpoint(
            failed=PlexFollowUpScope(paths=(path,), scan_required=False)
        ),
        "attention": PlexAttentionDocument(notes=(note.stored(),)),
    }

    def read(_factory: object, _profile: str) -> object:
        if gate is not None:
            assert gate.wait(10)
        state = store["state"]
        failed = () if state.failed is None else state.failed.paths
        return state, store["attention"], {item: library_key(item) for item in failed}

    def update(_factory: object, _profile: str, change: Any) -> None:
        store["attention"] = change(store["attention"])

    def save(_factory: object, _profile: str, state: Any, notes: Any) -> None:
        store["state"] = state
        if notes is not None:
            failed = () if state.failed is None else state.failed.paths
            store["attention"] = store["attention"].model_copy(
                update={"notes": stored_notes(notes, failed)}
            )

    monkeypatch.setattr(plex_sync, "_read_followup", read)
    monkeypatch.setattr(plex_sync, "_update_attention", update)
    monkeypatch.setattr(plex_sync, "_save_followup", save)
    monkeypatch.setattr(
        window.plex_sync_controller, "_configured_followup_profile", lambda: "synthetic"
    )
    return store


def test_yes_to_keep_plex_artist_keeps_it_once_the_window_writes(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.7 join: the follow-up was read while this window was read-only. After Yes, Keep
    starts again once the window writes: the song's artist is kept and the follow-up no longer
    lists the song (an in-memory follow-up store stands in for the database)."""

    window, writer, _lease, threads, transport, questions = _read_only(
        qtbot, tmp_path, answer="yes"
    )
    _publish(tmp_path)
    _no_confirmation(monkeypatch)
    transport.release.set()
    controller = window.plex_sync_controller
    path = _PLEX_SONG
    store = _followup_store(window, monkeypatch)
    controller._load_automatic_checkpoint()  # read as this read-only window reads it
    qtbot.waitUntil(lambda: controller._checkpoint_reader is None, timeout=10_000)
    assert path in controller._attention_notes and not controller._checkpoint_owns_writer

    controller.keep_plex_artist(path)
    _idle(qtbot, window)  # the server's status read
    assert [ask.action for ask in questions.asked] == ["keep Plex's artist"]
    _idle(qtbot, window)  # the take-over
    threads.targets[0]()  # startup recovery ends
    qtbot.waitUntil(lambda: writer.state == "ready", timeout=10_000)
    qtbot.waitUntil(
        lambda: (
            bool(controller._kept_artists)
            and controller._checkpoint_reader is None
            and not controller._checkpoint_writes
        ),
        timeout=10_000,
    )
    _flush(qtbot)

    assert [kept.path for kept in controller._kept_artists] == [path]
    assert [kept.path for kept in store["attention"].kept] == [path]
    assert controller._failed_automatic is None
    assert store["state"].failed is None, "the follow-up no longer lists the kept song"


def test_keep_and_its_undo_wait_for_a_reread_and_never_end_silently(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.7 final review: a re-read of the follow-up (the overnight timer's, or the one after
    a switch to writing) empties the notes and kept artists while it runs. A Keep or Undo
    clicked then waits for the read and runs after it; one with nothing left to act on says
    so instead of doing nothing."""

    window = MainWindow(_factory(tmp_path))  # this window writes
    qtbot.addWidget(window)
    controller = window.plex_sync_controller
    gate = threading.Event()
    gate.set()
    store = _followup_store(window, monkeypatch, gate)
    controller._load_automatic_checkpoint()
    qtbot.waitUntil(lambda: controller._checkpoint_reader is None, timeout=10_000)
    assert _PLEX_SONG in controller._attention_notes and controller._checkpoint_owns_writer

    gate.clear()  # the next read waits
    controller._checkpoint_owns_writer = False  # as the overnight timer finds it after a switch
    controller._load_automatic_checkpoint()
    assert controller._checkpoint_reader is not None and controller._attention_notes == {}
    controller.keep_plex_artist(_PLEX_SONG)
    assert controller._kept_artists == () and store["attention"].kept == ()

    gate.set()
    qtbot.waitUntil(
        lambda: (
            bool(controller._kept_artists)
            and controller._checkpoint_reader is None
            and not controller._checkpoint_writes
        ),
        timeout=10_000,
    )
    assert [kept.path for kept in store["attention"].kept] == [_PLEX_SONG]
    assert store["state"].failed is None

    # Undo waits the same way.
    gate.clear()
    controller._checkpoint_owns_writer = False
    controller._load_automatic_checkpoint()
    controller.reopen_plex_artist(_PLEX_SONG)
    gate.set()
    qtbot.waitUntil(
        lambda: (
            not controller._kept_artists
            and controller._checkpoint_reader is None
            and not controller._checkpoint_writes
        ),
        timeout=10_000,
    )
    assert store["attention"].kept == () and _PLEX_SONG in controller._attention_notes

    # Nothing left to act on: the click says so.
    other = Path("C:/Synthetic/Example Band/Another Song.mp3")
    controller.keep_plex_artist(other)
    assert window.status_label.text() == "Not started · this song no longer needs you"
    controller.reopen_plex_artist(other)
    assert window.status_label.text() == (
        "Not started · Plex's artist is no longer kept for this song"
    )


# Words that refuse a click because this window does not hold the writing role (0.9.7 join:
# part P's Keep Plex's artist refusal said only this, in the status line).
_ROLE_WORDS = ("needs write access", "writing role")


def test_a_writing_role_refusal_shown_at_a_click_also_asks() -> None:
    """A function that shows words saying an action needs the writing role (a literal, or a
    message of ``review_messages`` that says so) must also ask whether to switch to writing,
    unless nobody clicked there."""

    trees = {
        path: ast.parse(path.read_text(encoding="utf-8")) for path in sorted(_SOURCE.glob("*.py"))
    }
    role_messages = {
        name
        for name, value in vars(review_messages).items()
        if isinstance(value, Message) and any(words in value.text for words in _ROLE_WORDS)
    }
    assert "SYNC_DIALOG_KEEP_WRITER" in role_messages

    def says_role(node: ast.AST) -> bool:
        return any(
            (
                isinstance(inner, ast.Constant)
                and isinstance(inner.value, str)
                and any(words in inner.value for words in _ROLE_WORDS)
            )
            or (isinstance(inner, ast.Call) and _called(inner) in role_messages)
            for inner in ast.walk(node)
        )

    shown: list[str] = []
    missing: list[str] = []
    for path, function in _functions(trees):
        if path.name == "review_messages.py" or (path.name, function.name) in _NOT_AT_A_CLICK:
            continue
        calls = [node for node in ast.walk(function) if isinstance(node, ast.Call)]
        if not any(
            _called(call) in _SHOWS and any(says_role(argument) for argument in call.args)
            for call in calls
        ):
            continue
        shown.append(f"{path.name}:{function.name}")
        if not {_called(call) for call in calls} & _ASKS:
            missing.append(f"{path.name}:{function.lineno} {function.name}")
    assert "plex_sync_controller.py:_attention_writer_profile" in shown
    assert missing == []


# Where a refusal helper may say ``ask=False``: nobody clicked there (a queued Apply, a worker's
# answer, a check reached only while this window writes, a group of duplicates that is drawn).
_ASK_FALSE_NOT_A_CLICK = frozenset(
    {
        ("duplicates_controller.py", "_show"),
        ("duplicates_controller.py", "refresh_write_access"),
        ("plex_sync_controller.py", "_tool_writer_current"),
        ("review_apply_controller.py", "_start_recorded_queued_apply"),
        ("review_approvals_controller.py", "written"),
        ("review_approvals_controller.py", "review"),
    }
)


def _innermost(tree: ast.Module) -> dict[int, str]:
    """Each node's innermost function name (outer functions are walked first)."""

    owner: dict[int, str] = {}
    for function in ast.walk(tree):
        if isinstance(function, ast.FunctionDef):
            for node in ast.walk(function):
                owner[id(node)] = function.name
    return owner


# This source audit reads the entire desktop tree under coverage (102 s on a hosted runner).
@pytest.mark.timeout(240)
def test_ask_false_is_said_only_where_nobody_clicked() -> None:
    """0.9.7 review: ``ask=False`` to a refusal helper means "no question"; at a click (a
    confirmation's too) it would hide the question again."""

    trees = {
        path: ast.parse(path.read_text(encoding="utf-8")) for path in sorted(_SOURCE.glob("*.py"))
    }
    own, names = _refusal_helpers(trees)
    found: list[str] = []
    for path, tree in trees.items():
        owner = None
        for call in ast.walk(tree):
            if not (isinstance(call, ast.Call) and _is_helper(call, path, own, names)):
                continue
            for keyword in call.keywords:
                if (
                    keyword.arg == "ask"
                    and isinstance(keyword.value, ast.Constant)
                    and keyword.value.value is False
                ):
                    if owner is None:
                        owner = _innermost(tree)
                    if (path.name, owner.get(id(call), "")) not in _ASK_FALSE_NOT_A_CLICK:
                        found.append(f"{path.name}:{call.lineno} {owner.get(id(call))}")
    assert found == []


def test_a_read_only_blocker_passed_into_a_dialog_asks_where_it_is_shown() -> None:
    """0.9.7 review: a blocker handed to a dialog or tool (a lambda or a function that reads why
    this window can't write, without asking) is followed into that class: each method that
    calls it and shows the reason must also ask."""

    trees = {
        path: ast.parse(path.read_text(encoding="utf-8")) for path in sorted(_SOURCE.glob("*.py"))
    }
    functions = _functions(trees)

    def calls(node: ast.AST) -> set[str]:
        return {
            name
            for call in ast.walk(node)
            if isinstance(call, ast.Call) and (name := _called(call))
        }

    nested = {
        id(inner)
        for _path, function in functions
        for inner in ast.walk(function)
        if inner is not function and isinstance(inner, ast.FunctionDef)
    }
    reasons = set(_REASONS)
    for _round in range(3):  # helpers that return a reason without asking
        for _path, function in functions:
            returned = [node.value for node in ast.walk(function) if isinstance(node, ast.Return)]
            if (
                id(function) not in nested
                and any(value is not None and calls(value) & reasons for value in returned)
                and not calls(function) & _ASKS
            ):
                reasons.add(function.name)
    classes = {
        node.name: node
        for tree in trees.values()
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef)
    }

    def silent(value: ast.expr) -> bool:
        if isinstance(value, ast.Lambda):
            used = calls(value.body)
            return bool(used & reasons) and not used & _ASKS
        return _referred(value) in reasons

    passed = 0
    missing: list[str] = []
    for path, tree in trees.items():
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call) or _referred(call.func) not in classes:
                continue
            target = classes[_referred(call.func)]  # type: ignore[index]
            init = next(
                (
                    node
                    for node in target.body
                    if isinstance(node, ast.FunctionDef) and node.name == "__init__"
                ),
                None,
            )
            for keyword in call.keywords:
                if init is None or not keyword.arg or not silent(keyword.value):
                    continue
                passed += 1
                kept = {
                    name
                    for node in ast.walk(init)
                    if isinstance(node, ast.Assign)
                    and isinstance(node.value, ast.Name)
                    and node.value.id == keyword.arg
                    for target_node in node.targets
                    if (name := _referred(target_node)) is not None
                }
                for method in target.body:
                    if not isinstance(method, ast.FunctionDef):
                        continue
                    used = calls(method)
                    if used & kept and used & _SHOWS and not used & _ASKS:
                        missing.append(f"{target.name}.{method.name} <- {path.name}:{call.lineno}")
    assert passed >= 2, "the walk finds the blockers handed to dialogs (Plex NFO, whole rename)"
    assert missing == []


# -- the tools that did not open ----------------------------------------------------------------


@pytest.mark.parametrize(
    "key", ["look_alikes", "cover_facts", "loudness_tags", "musicbrainz_recheck", "research"]
)
def test_the_tools_that_did_not_open_open_read_only(qtbot: Any, tmp_path: Path, key: str) -> None:
    window, _writer, _lease, _threads, _transport, questions = _read_only(qtbot, tmp_path)
    window.show()
    wiring = window.tools_wiring
    window.navigation.setCurrentRow(Workspace.LIBRARY)

    if key == "loudness_tags":
        # It acts on the Library's selection (without one, Tools says to select tracks first).
        wiring.open_loudness_dialog()
    else:
        wiring.open_tool_window(key)
    _flush(qtbot)

    assert questions.asked == [], "opening reads only: nothing to ask"
    if key == "loudness_tags":
        assert wiring._loudness_dialog is not None and wiring._loudness_dialog.isVisible()
    elif key == "musicbrainz_recheck":
        page = wiring._musicbrainz_recheck_dialog
        assert page is not None and page.isVisible()
    else:
        assert window.navigation.currentRow() == Workspace.TOOLS


def test_their_write_buttons_ask(qtbot: Any, tmp_path: Path) -> None:
    window, _writer, _lease, _threads, _transport, questions = _read_only(qtbot, tmp_path, HELPER)
    window.show()
    wiring = window.tools_wiring

    wiring.open_loudness_dialog()
    loudness = wiring._loudness_dialog
    assert loudness is not None
    loudness._preview = {"confirmation_id": "synthetic", "executable": True, "items": [{}]}
    loudness._write()
    assert [ask.action for ask in questions.asked] == ["write loudness tags"]
    _flush(qtbot)  # each click is its own event (one click asks once)

    wiring.open_tool_window("musicbrainz_recheck")
    recheck = wiring._musicbrainz_recheck_dialog
    assert recheck is not None
    recheck._start()
    assert questions.asked[-1].action == "check matched tracks"
    assert recheck._job.run.get("status") not in {"queued", "running"}
    _flush(qtbot)

    window.open_cover_facts_dialog()
    facts = window._cover_facts_page
    assert facts is not None
    assert facts.start() is False
    assert questions.asked[-1].action == "read cover facts"


def test_a_routed_tool_runs_on_the_server_without_asking(qtbot: Any, tmp_path: Path) -> None:
    # The automation API server writes: Read cover facts goes to it, so nothing is asked.
    window, _writer, _lease, _threads, _transport, questions = _read_only(qtbot, tmp_path)
    blocked = window.writer_lease_controller.refuse_without_server("read cover facts")
    assert blocked is False and questions.asked == []
