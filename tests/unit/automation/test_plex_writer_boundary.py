"""Every Plex item mutation must pass the recorded identity gate."""

import ast
from pathlib import Path


def test_only_the_verified_writer_issues_playlist_commands():
    root = Path(__file__).parents[3] / "src"
    forbidden = {
        "add_playlist_item",
        "add_playlist_items",
        "move_playlist_item",
        "remove_playlist_item",
    }
    found = []
    for file in root.rglob("*.py"):
        text = file.read_text(encoding="utf-8")
        if "RecordedEntries" not in text and not any(name in text for name in forbidden):
            continue
        tree = ast.parse(text)
        if file == root / "beatneat/application/plex_playlist_writer.py":
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef):
                    commands = [
                        part
                        for part in ast.walk(node)
                        if isinstance(part, ast.Attribute) and part.attr in forbidden
                    ]
                    for command in commands:
                        if command.attr.startswith("add_"):
                            assert node.name == "append_verified"
                        else:
                            assert node.name in {"move", "remove"}
                            assert ast.unparse(node.body[0]) == "self._require(entry)"
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in forbidden:
                found.append((file.name, node.lineno, node.attr))
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and node.value in forbidden
            ):
                found.append((file.name, node.lineno, node.value))
    assert not found


def test_unrecorded_id_cannot_cross_either_mutation_gate():
    from unittest.mock import Mock

    import pytest

    from beatneat.application.plex_integration import PlexIntegrationError
    from beatneat.application.plex_playlist_writer import RecordedEntries

    client = Mock()
    entries = RecordedEntries([(1, "40")])
    for unknown in (900, 0, -1, True):
        with pytest.raises(PlexIntegrationError):
            entries.move(client, "9", unknown, None)
        with pytest.raises(PlexIntegrationError):
            entries.remove(client, "9", unknown)
        with pytest.raises(PlexIntegrationError):
            entries.move(client, "9", 1, unknown)
    assert not client.mock_calls


def test_only_journalled_or_reviewed_sources_can_authorize_moves_or_removals():
    root = Path(__file__).parents[3] / "src/beatneat"
    # Pin each authority construction. An arbitrary fresh read cannot confer ownership.
    allowed = {
        "playlist_pages.py": {"identities(before)"},
        # Entries of the journal: what an addition added, for its own Undo.
        "plex_playlist_refill.py": {"(*reviewed, *rows[len(reviewed):])"},
        "static_plex_playlist.py": {"identities(edit.before)"},
        "plex_playlist_repeat_writer.py": {"self.before"},
        "plex_playlist_operations.py": {"pairs(place['base'])"},
        "playlist_recovery.py": {"saved"},
        "playlist_add_programs.py": {"recorded"},
        "playlist_repair_operations.py": {
            "[reviewed]",
            "[reviewed, (new_entry, cast(str, item.target_key))]",
            "targets",
            "[(new_entry, ids[new_entry])]",
        },
    }
    sources = {}
    for file in root.rglob("*.py"):
        text = file.read_text(encoding="utf-8")
        if "RecordedEntries" not in text:
            continue
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, ast.Expr):
                # Standalone calls only validate the supplied order.
                continue
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.Call) and ast.unparse(child.func) == "RecordedEntries":
                    sources.setdefault(file.name, set()).add(ast.unparse(child.args[0]))
    assert sources == allowed


def test_arranging_records_only_the_exact_immediate_reply():
    from unittest.mock import Mock

    import pytest

    from beatneat.application.plex_integration import (
        PlexIntegrationError,
        PlexPlaylistItem,
        PlexUnavailableError,
    )
    from beatneat.application.plex_playlist_refill import PlaylistWrites

    client = Mock()
    record = Mock()
    writes = PlaylistWrites(client, "server", Mock(), received=record)
    first = PlexPlaylistItem(1, "40", None, None, None, ())
    other = PlexPlaylistItem(2, "40", None, None, None, ())
    last = PlexPlaylistItem(3, "41", None, None, None, ())
    before = ((1, "40"),)
    client.list_playlist_items.side_effect = [(other, last), (first,)]
    with pytest.raises(PlexIntegrationError):
        writes.append("7", before, ("41", "42"))
    assert client.add_playlist_items.call_count == 1
    record.assert_not_called()
    client.add_playlist_items.side_effect = PlexUnavailableError("No answer", cause="timeout")
    with pytest.raises(PlexUnavailableError):
        writes.append("7", before, ("41",))
    record.assert_not_called()
    client.add_playlist_items.side_effect = None
    client.list_playlist_items.side_effect = [(first, last)]
    assert writes.append("7", before, ("41",)) == (*before, (3, "41"))
    record.assert_called_once_with("7", ((3, "41"),))
