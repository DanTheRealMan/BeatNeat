"""Follow the Help routes through the real window, without running a check or a write."""

from PySide6.QtWidgets import QLabel
from tests.ui.test_v099_every_tool_after_every_other import _open
from tests.ui.test_v099_every_tool_after_every_other import checks as checks
from tests.ui.test_v099_every_tool_after_every_other import window as window

from beatneat.ui.guide_tasks import TASK_TOPICS
from beatneat.ui.help_topics import help_topic, help_topics
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_catalog import TOOLS_BY_KEY


def test_walk_help_destinations(window, checks):
    mismatches = {}
    for key, tool in TOOLS_BY_KEY.items():
        topic = help_topic(TASK_TOPICS.get(key, tool.help_topic))
        page = _open(window, key)
        assert page and topic.directions().tool == key
        opened = window.guidance._topic_for(page)
        if opened != topic.topic_id:
            mismatches[key] = (opened, topic.topic_id)
    assert not mismatches, str(mismatches)
    # The fixture enables Plex in memory. Visit Settings last, since leaving
    # there with a changed preference asks the user whether to save it.
    for topic in sorted(
        help_topics(), key=lambda t: t.directions().workspace == Workspace.SETTINGS
    ):
        route = topic.directions()
        rail = window.navigation
        item = rail.item(route.workspace)
        assert item and not item.isHidden(), topic.topic_id
        assert route.where.split(" → ")[0] == item.text(), topic.topic_id
        if route.workspace == Workspace.DOCUMENTATION:
            assert topic.section_id in window.documentation_workspace.section_ids
        else:
            rail.setCurrentRow(route.workspace)
            assert window.workspace_stack.currentIndex() == route.workspace
    assert window.library_workspace.full_auto_button.objectName() == "fullAutoProcessButton"


def test_directions_precede_the_explanation_and_settings_stay_last(window, qtbot):
    window.resize(1440, 840)
    window.show()
    panel = window.help_panel
    window.guidance.show_topic("tool-credits")
    qtbot.waitUntil(lambda: bool(panel.findChildren(QLabel, "helpTopicAnswer")))
    labels = panel.findChildren(QLabel, "helpDirection")
    assert [label.accessibleName().split("\n")[0] for label in labels] == [
        "Where to find it",
        "What it changes",
        "How to undo it",
    ]
    assert "Repair earlier changes" in labels[0].text()
    assert "Activity" in labels[-1].text()
    from beatneat.ui.related_settings_widgets import RelatedSettings

    qtbot.waitUntil(lambda: not panel._rest)
    assert panel.content.findChild(RelatedSettings) is not None
