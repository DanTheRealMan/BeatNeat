"""Words for the first identification and Undo choices."""

from beatneat.messages import Message

UNDO = Message("setup.undo", "Recovery folder for Undo copies", "Editable folder label.")
LATER = Message("setup.undo_later", "Leave blank to choose later", "Empty folder hint.")
SOUND = Message("setup.sound", "Recognising songs by sound", "Local fingerprint tool heading.")
SETUP_READY = Message(
    "setup.sound_ready", "Ready", "The tool is available. Its path is in the tooltip."
)
