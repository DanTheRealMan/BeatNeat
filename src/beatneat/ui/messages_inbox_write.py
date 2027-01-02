"""Reasons an Inbox preview or write was refused."""

from beatneat.messages import Message

INBOX_WRITE_BATCH = Message(
    "inbox.write.batch",
    "Choose up to 250 different songs.",
    "Inbox. Why this song cannot be saved.",
)
INBOX_WRITE_CHOICES = Message(
    "inbox.write.choices",
    "Choose the exact tags, playback levels or cover to save.",
    "Inbox. Why this song cannot be saved.",
)
INBOX_WRITE_COVER = Message(
    "inbox.write.cover",
    "The cover must match the one you reviewed.",
    "Inbox. Why this song cannot be saved.",
)
INBOX_WRITE_MISMATCH = Message(
    "inbox.write.mismatch",
    "The saved tags differ from the preview.",
    "Inbox. Why this song cannot be saved.",
)
INBOX_WRITE_SCOPE = Message(
    "inbox.write.scope",
    "An Inbox write can only save the fields in the preview.",
    "Inbox. Why this song cannot be saved.",
)
