"""Read-only summaries. Each owns its wording and links, never an editor."""

from collections.abc import Callable
from dataclasses import dataclass

from beatneat.config import UserSettings
from beatneat.messages import Message
from beatneat.ui import messages_settings_overviews as msg
from beatneat.ui.settings_overviews import albums, listening, pause, privacy, schedule, splits
from beatneat.ui.settings_overviews.row import Row


@dataclass(frozen=True, slots=True)
class Overview:
    group: str
    section: str
    title: Message
    rows: Callable[[UserSettings], tuple[Row, ...]]


OVERVIEWS = (
    Overview("albums", "album_choice", msg.ALBUMS, albums.rows),
    Overview("plex", "regroup", msg.SPLITS, splits.rows),
    Overview("duplicates", "user_data", msg.LISTENING, listening.rows),
    Overview("automation", "", msg.SCHEDULE, schedule.rows),
    Overview("automation", "", msg.PAUSE, pause.rows),
    Overview("automation", "", msg.PRIVACY, privacy.rows),
)
