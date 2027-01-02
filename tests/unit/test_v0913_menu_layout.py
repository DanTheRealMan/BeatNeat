"""Where the main menu's rows stand, and which form it takes (no window needed)."""

import pytest

from beatneat.ui.menu_layout import (
    PAGE_WIDTH,
    RETURN_ROOM,
    MenuSizes,
    choice_for,
    narrow_wanted,
    plan_rows,
)

BOXES = ((0,), (1, 2, 3, 4), (5, 7), (8, 9))


def _bottoms(sizes: MenuSizes, height: int, boxes: tuple[tuple[int, ...], ...] = BOXES):
    """The top of each row, and the end of the last box."""

    plan = plan_rows(boxes, sizes, height)
    tops, at = {}, 0
    for box in boxes:
        for row in box:
            at += plan.above[row]
            tops[row] = at
            at += sizes.row + plan.below[row]
    return plan, tops, at


@pytest.mark.parametrize("narrow", [False, True])
def test_the_last_box_stands_at_the_bottom_and_the_gaps_are_whole(narrow: bool) -> None:
    sizes = MenuSizes.of(10, narrow=narrow)
    _plan, tops, end = _bottoms(sizes, 760)
    assert end == 760
    assert tops[0] == sizes.top + sizes.box
    # Home's box ends, a whole gap, then the next box begins.
    assert tops[1] - (tops[0] + sizes.row) == 2 * sizes.box + sizes.gap
    assert tops[2] - tops[1] == sizes.row + sizes.between
    assert tops[8] - (tops[7] + sizes.row) > 2 * sizes.box + sizes.gap


@pytest.mark.parametrize("narrow", [False, True])
def test_a_low_menu_first_loses_room_between_the_boxes(narrow: bool) -> None:
    sizes = MenuSizes.of(10, narrow=narrow)
    least = plan_rows(BOXES, sizes, 0).least
    tight, tops, end = _bottoms(sizes, least)
    assert end == least and tight.least == least
    assert tops[1] - (tops[0] + sizes.row) == 2 * sizes.box + sizes.least_gap
    # Below that nothing shrinks further: the list scrolls.
    assert _bottoms(sizes, least - 40)[2] == least


def test_both_forms_fit_the_smallest_window() -> None:
    # 1080 x 700 leaves 592 px between the top bar and the Activity strip.
    for narrow in (False, True):
        sizes = MenuSizes.of(10, narrow=narrow)
        foot = sizes.button + 2 * sizes.foot
        assert plan_rows(BOXES, sizes, 0).least + foot <= 592


def test_a_hidden_page_leaves_no_hole() -> None:
    sizes = MenuSizes.of(10, narrow=False)
    fewer = ((0,), (1, 2, 4), (), (8, 9))
    plan, tops, _end = _bottoms(sizes, 700, fewer)
    assert plan.boxes == ((0,), (1, 2, 4), (8, 9))
    assert tops[4] - tops[2] == sizes.row + sizes.between
    assert plan_rows((), sizes, 700).boxes == ()


def test_every_size_grows_with_the_text() -> None:
    small, large = MenuSizes.of(9, narrow=False), MenuSizes.of(12, narrow=False)
    assert (small.row, large.row) == (32, 43)
    assert large.icon > small.icon and large.width > small.width


def test_the_window_chooses_the_form_until_the_user_does() -> None:
    limit = 204 + PAGE_WIDTH
    assert narrow_wanted("fit_window", limit - 1, 204)
    assert not narrow_wanted("fit_window", limit, 204)
    # A narrow menu waits for some more room, so the edge of the window does not flicker.
    assert narrow_wanted("fit_window", limit + RETURN_ROOM - 1, 204, narrow_now=True)
    assert not narrow_wanted("fit_window", limit + RETURN_ROOM, 204, narrow_now=True)
    assert not narrow_wanted("wide", 700, 204)
    assert narrow_wanted("narrow", 3000, 204)


def test_the_button_returns_to_fitting_the_window() -> None:
    assert choice_for(True, fitting=False) == "narrow"
    assert choice_for(False, fitting=True) == "wide"
    assert choice_for(True, fitting=True) == choice_for(False, fitting=False) == "fit_window"
