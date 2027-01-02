"""Activity's link to repairs of earlier writes."""

from beatneat.messages import Message

REPAIR_EARLIER = Message(
    "activity.repair_earlier",
    "Repair earlier changes",
    "Activity. Open the three tools for changes made by older versions.",
)
