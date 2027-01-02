"""Only the copy explicitly unchecked should disappear from the removal request."""

from pathlib import Path
from types import SimpleNamespace

from beatneat.ui.duplicates_controller import DuplicatesController


def test_unchecking_one_copy_still_names_the_other_two(tmp_path: Path) -> None:
    names = [str(tmp_path / f"{stem}.mp3") for stem in ("Maße", "Masse", "Third")]
    item = {"members": [{"path": name} for name in names]}

    class Selection(SimpleNamespace):
        _related = DuplicatesController._related
        _shown_item = DuplicatesController._shown_item
        _candidates = staticmethod(DuplicatesController._candidates)

    controller = Selection(
        item=lambda _: item,
        _items=[item],
        _unchecked={"group": {names[0]}},
        _own={},
        _choices={},
        _recovery_revision=0,
        _remember={},
        _revisions={},
    )
    plan = DuplicatesController._plan_for(controller, "group")
    assert plan is not None
    assert plan.checked == tuple(names[1:])
    # The group is named whole, and the copy that stays is named as one to keep.
    assert plan.paths == tuple(names) and plan.kept == (names[0],)
