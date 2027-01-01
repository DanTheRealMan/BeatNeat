from PySide6.QtWidgets import QPushButton, QWidget

from beatneat.ui.toast import CompletionMessage, ToastHost


def test_completion_message_keeps_the_review_buttons_clear(qtbot):
    panel = QWidget()
    qtbot.addWidget(panel)
    panel.resize(850, 500)
    approve = QPushButton("Approve", panel)
    approve.setObjectName("approveProposalButton")
    approve.setGeometry(620, 410, 100, 35)
    host = ToastHost(panel)
    panel.show()
    host.show_message(CompletionMessage("Done"))
    assert not host.geometry().intersects(approve.geometry())
