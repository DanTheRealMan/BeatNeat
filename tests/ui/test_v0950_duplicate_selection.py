"""Only the copy explicitly unchecked should disappear from the removal request."""

from pathlib import Path
from types import SimpleNamespace

from beatneat.ui.duplicates_controller import DuplicatesController


def test_unchecking_one_copy_still_names_the_other_two(tmp_path: Path) -> None:
    names = [str(tmp_path / f"{stem}.mp3") for stem in ("Maße", "Masse", "Third")]
    item = {"members": [{"path": name} for name in names]}
    controller = SimpleNamespace(
        item=lambda _: item,
        _unchecked={"group": {names[0]}},
        _own={},
        _choices={},
        _recovery_revision=0,
    )
    plan = DuplicatesController._plan_for(controller, "group")
    assert plan is not None
    assert plan.paths == tuple(names[1:])
