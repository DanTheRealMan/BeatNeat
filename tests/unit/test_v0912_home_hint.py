from beatneat.ui.navigation_map import NAV_ENTRIES, Workspace
from beatneat.ui.review_messages import NAV_HOME_TIP


def test_home_names_only_what_is_still_on_the_page() -> None:
    home = next(entry for entry in NAV_ENTRIES if entry.workspace == Workspace.HOME)
    assert (
        home.tooltip == NAV_HOME_TIP() == "See how your library is doing and what changed recently."
    )
