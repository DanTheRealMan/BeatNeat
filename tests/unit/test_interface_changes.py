"""The comparison of two versions' operation reference, for the changelog."""

from __future__ import annotations

import time
from pathlib import Path

from scripts.interface_changes import _ACCEPTED, REFERENCE, read_operations, table

from beatneat.automation.service import _CAPABILITIES

_OLD = """
<summary><code>songs.check</code>: Check songs.</summary>

- **Arguments:** `paths`, *`limit`*. `limit` (up to 100).
- **Result:** `count`, `lines` and
  `problem`.
- **Effect:** read-only.

</details>
<summary><code>songs.same</code>: Nothing new here.</summary>

- **Arguments:** none.
- **Result:** `count`.

</details>
<summary><code>songs.gone</code>: Not in the next version.</summary>

- **Arguments:** none.

</details>
"""
_NEW = """
<summary><code>songs.check</code>: Check songs, also <code>gone</code> ones.</summary>

- **Arguments:** `paths`, `folder`, *`every_song`*. `folder` holds `lines`.
- **Result:** `count`, `lines` and `not_checked`.
- **Settings:** `a_setting`.
- **Effect:** read-only; an execute echoes its preview's `operation_id`.

</details>
<summary><code>songs.same</code>: Nothing new here, in other words.</summary>

- **Arguments:** none.
- **Result:** the `count`.

</details>
<summary><code>songs.new</code>: New.</summary>

- **Arguments:** `paths`, *`limit`*.
- **Result:** `count`.

</details>
"""


def test_the_table_names_what_is_new_and_marks_what_is_gone() -> None:
    lines = table(read_operations([_OLD]), read_operations([_NEW])).splitlines()

    assert lines[2:] == [
        "| `songs.check` | `every_song`, `folder` (**breaking:** needed now), "
        "`limit` (**breaking:** gone) "
        "| `gone`, `not_checked`, `problem` (**breaking:** gone) |",
        "| `songs.gone` | **breaking:** the operation is gone |  |",
        "| `songs.new` (new operation) | `paths` (needed), `limit` | `count` |",
    ]
    same = read_operations([_NEW])
    assert table(same, same) == "No operation, argument, field or value changed."


def test_the_script_reads_every_operation_of_the_reference() -> None:
    """A new layout of the reference must not make the comparison miss operations or arguments."""

    pages = (Path(__file__).resolve().parents[2] / REFERENCE).glob("*.md")
    found = read_operations(page.read_text(encoding="utf-8") for page in pages)

    assert set(found) == {item.name for item in _CAPABILITIES}
    clean = found["media_servers.kodi.clean"]
    assert (clean.needed, clean.optional) == ({"confirmation_id"}, {"deleted_folders"})


def test_a_long_broken_list_of_arguments_is_refused_at_once() -> None:
    """Every name could be taken in two ways once: 30 of them kept the script busy for minutes."""

    assert _ACCEPTED.match("`needed`, *`optional`*.")
    began = time.perf_counter()
    assert _ACCEPTED.match("`0`" * 5_000) is None
    assert _ACCEPTED.match("`0`, " * 5_000) is None
    assert time.perf_counter() - began < 1
