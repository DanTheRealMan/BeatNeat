"""Progress lines on Home and in Library."""

from beatneat.messages import Message

MEASURING = Message("work.measuring_time", "Working out the time", "No reliable pace yet.")
WORK_STAGE = Message(
    "work.stage_left", "{time} for this step", "Current stage only.", fields={"time": "text"}
)
PACE = Message(
    "work.stage_pace",
    "The time left for this step comes from recently finished songs.",
    "How the time is measured.",
)
WORK_SCAN = Message(
    "work.scan_pace",
    "The time left comes from recently scanned files. "
    "The folder count is approximate until the scan finishes.",
    "Scan progress.",
)
