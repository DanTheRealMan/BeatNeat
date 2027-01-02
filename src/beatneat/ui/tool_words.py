"""Present Tools in the reader's language while preserving the English search index."""

from __future__ import annotations

from datetime import datetime

from beatneat.application.tool_states import ToolState
from beatneat.messages import Message, viewing_draft
from beatneat.ui import messages_tools_audio as audio
from beatneat.ui import review_messages as m
from beatneat.ui.tool_places import GROUP_NAMES, group_keys
from beatneat.ui.tool_texts import tool_text

_CATALOG: dict[str, tuple[Message, Message]] = {
    "plex_sync": (m.TOOLS_CATALOG_PLEX_SYNC_NAME, m.TOOLS_CATALOG_PLEX_SYNC_DESCRIPTION),
    "plex_artists": (m.TOOLS_CATALOG_PLEX_ARTISTS_NAME, m.TOOLS_CATALOG_PLEX_ARTISTS_DESCRIPTION),
    "album_duplicates": (
        m.TOOLS_CATALOG_ALBUM_DUPLICATES_NAME,
        m.TOOLS_CATALOG_ALBUM_DUPLICATES_DESCRIPTION,
    ),
    "playlists": (m.LISTS_TITLE, m.LISTS_WHAT),
    "plex_sidecars": (
        m.TOOLS_CATALOG_PLEX_SIDECARS_NAME,
        m.TOOLS_CATALOG_PLEX_SIDECARS_DESCRIPTION,
    ),
    "media_servers": (m.SERVERS_NAME, m.SERVERS_ENTRY),
    "artist_names": (m.TOOLS_CATALOG_ARTIST_NAMES_NAME, m.TOOLS_CATALOG_ARTIST_NAMES_DESCRIPTION),
    "release_ids": (m.TOOLS_CATALOG_RELEASE_IDS_NAME, m.TOOLS_CATALOG_RELEASE_IDS_DESCRIPTION),
    "credits": (m.TOOLS_CATALOG_CREDITS_NAME, m.TOOLS_CATALOG_CREDITS_DESCRIPTION),
    "genres": (m.TOOLS_CATALOG_GENRES_NAME, m.TOOLS_CATALOG_GENRES_DESCRIPTION),
    "research": (m.TOOLS_CATALOG_RESEARCH_NAME, m.TOOLS_CATALOG_RESEARCH_DESCRIPTION),
    "missing_albums": (
        m.TOOLS_CATALOG_MISSING_ALBUMS_NAME,
        m.TOOLS_CATALOG_MISSING_ALBUMS_DESCRIPTION,
    ),
    "musicbrainz_recheck": (
        m.TOOLS_CATALOG_MUSICBRAINZ_RECHECK_NAME,
        m.TOOLS_CATALOG_MUSICBRAINZ_RECHECK_DESCRIPTION,
    ),
    "folder_art": (m.TOOLS_CATALOG_FOLDER_ART_NAME, m.TOOLS_CATALOG_FOLDER_ART_DESCRIPTION),
    "cover_only": (m.TOOLS_CATALOG_COVER_ONLY_NAME, m.TOOLS_CATALOG_COVER_ONLY_DESCRIPTION),
    "cover_facts": (m.TOOLS_CATALOG_COVER_FACTS_NAME, m.TOOLS_CATALOG_COVER_FACTS_DESCRIPTION),
    "look_alikes": (m.TOOLS_CATALOG_LOOK_ALIKES_NAME, m.TOOLS_CATALOG_LOOK_ALIKES_DESCRIPTION),
    "changed_files": (m.CHANGED_TITLE, m.CHANGED_DESCRIPTION),
    "decode_verify": (
        m.TOOLS_CATALOG_DECODE_VERIFY_NAME,
        m.TOOLS_CATALOG_DECODE_VERIFY_DESCRIPTION,
    ),
    "sound_workshop": (m.SOUND_TITLE, m.SOUND_DESCRIPTION),
    "split_album": (m.SPLIT_TITLE, m.SPLIT_WHAT),
    "audio_leveling": (
        m.TOOLS_CATALOG_AUDIO_LEVELING_NAME,
        m.TOOLS_CATALOG_AUDIO_LEVELING_DESCRIPTION,
    ),
    "audio_trim": (m.TOOLS_CATALOG_AUDIO_TRIM_NAME, m.TOOLS_CATALOG_AUDIO_TRIM_DESCRIPTION),
    "tempo_key": (m.TOOLS_CATALOG_TEMPO_KEY_NAME, m.TOOLS_CATALOG_TEMPO_KEY_DESCRIPTION),
    "mood": (m.TOOLS_CATALOG_MOOD_NAME, m.TOOLS_CATALOG_MOOD_DESCRIPTION),
    "lossless": (m.TOOLS_CATALOG_LOSSLESS_NAME, m.TOOLS_CATALOG_LOSSLESS_DESCRIPTION),
    "content_mismatch": (
        m.TOOLS_CATALOG_CONTENT_MISMATCH_NAME,
        m.TOOLS_CATALOG_CONTENT_MISMATCH_DESCRIPTION,
    ),
    "backup_compare": (
        m.TOOLS_CATALOG_BACKUP_COMPARE_NAME,
        m.TOOLS_CATALOG_BACKUP_COMPARE_DESCRIPTION,
    ),
}


def guide_labels(key: str) -> tuple[Message, Message]:
    if key == "repair_files":
        return audio.REPAIR_FILES_NAME, audio.REPAIR_FILES_SUBTITLE
    return _CATALOG[key]


def guide_groups(*, display: bool = False) -> tuple[tuple[str, str], ...]:
    """The guide follows the directory, including tasks that share one line."""

    def label(message: Message) -> str:
        return message() if display else message.text

    names = {key: pair[0] for key, pair in _CATALOG.items()}
    names.update(integrity=audio.INTEGRITY_CHECK_NAME, repair_files=audio.REPAIR_FILES_NAME)
    return tuple(
        (
            label(title),
            ", ".join(
                label(names[key]) for key in group_keys(group, listed=True) if key != "duplicates"
            ),
        )
        for group, title in GROUP_NAMES.items()
    )


def tool_name(key: str, original: str) -> str:
    labels = _CATALOG.get(key)
    name = labels[0] if labels else GROUP_NAMES.get(key)
    return name() if name is not None and original == name.text else tool_text(original)


def tool_description(key: str, original: str) -> str:
    labels = _CATALOG.get(key)
    return labels[1]() if labels and original == labels[1].text else tool_text(original)


_INITIAL = {
    message.text: message
    for message in (
        m.TOOLS_HUB_READING,
        m.TOOLS_HUB_READING_TIP,
        m.TOOLS_HUB_NO_SAVED,
        m.CHANGED_PREVIOUS,
        m.TOOLS_HUB_HISTORY_TIP,
        m.TOOLS_HUB_LEVELING_TIP,
        m.TOOLS_HUB_TRIM_TIP,
        m.TOOLS_HUB_TEMPO_TIP,
        m.TOOLS_BADGE_NEVER,
        m.TOOLS_BADGE_NO_AUDIT,
        m.TOOLS_BADGE_NO_CONVERSION,
        m.TOOLS_BADGE_NO_REPAIR,
        m.TOOLS_BADGE_NO_ARTIST,
        m.TOOLS_BADGE_NO_MERGE,
        m.TOOLS_BADGE_NO_ALBUMS,
        m.TOOLS_BADGE_NO_CHANGE,
        m.TOOLS_BADGE_NO_FOLDER,
        m.TOOLS_BADGE_NO_FRAME,
        m.TOOLS_BADGE_SELECTED,
        m.TOOLS_BADGE_CHOOSE,
        m.TOOLS_BADGE_UP_TO_DATE,
        m.TOOLS_BADGE_RECHECKED,
        m.TOOLS_BADGE_NO_AUDIO,
        m.TOOLS_BADGE_NO_COVERS,
        m.TOOLS_BADGE_NO_SYNC,
        m.TOOLS_BADGE_LAST_RUN,
        m.TOOLS_BADGE_LAST_CONVERSION,
        m.TOOLS_BADGE_UNDONE,
        m.TOOLS_BADGE_FAILED,
        m.TOOLS_BADGE_BLOCKED,
        m.TOOLS_BADGE_UNDO_FAILED,
        m.TOOLS_BADGE_LAST_UPDATE,
        m.TOOLS_BADGE_LAST_REPAIR,
        m.TOOLS_BADGE_LAST_MERGE,
        m.TOOLS_BADGE_LAST_CHANGE,
        m.TOOLS_BADGE_SYNC_FAILED,
        m.TOOLS_BADGE_STOPPED,
    )
}


def state_text(original: str) -> str:
    message = _INITIAL.get(original)
    return message() if message else original


def tool_age(moment: datetime, now: datetime) -> str:
    """Relative audit time, keeping the cutoffs used by the English tool state."""
    seconds = max(0, int((now - moment).total_seconds()))
    if seconds < 60:
        return m.TOOLS_CHECK_JUST()
    if seconds < 3600:
        return m.HOME_MINUTES_AGO(count=seconds // 60)
    if seconds < 86400:
        return m.HOME_HOURS_AGO(count=seconds // 3600)
    days = seconds // 86400
    if days < 7:
        return m.HOME_DAYS_AGO(n=days)
    return m.TOOLS_CHECK_WEEKS(n=days // 7)


def open_words(unread: int, unsolved: int, never: int) -> str:
    """What a check without findings leaves open, in a badge's few words; "" for nothing."""

    if unread:
        return m.TOOL_PAGE_UNREAD(n=unread + never)
    if unsolved:
        return m.TOOL_PAGE_UNSOLVED(n=unsolved)
    return m.DECODE_NEVER(n=never) if never else ""


def badge_words(state: ToolState) -> tuple[str, str]:
    """Format only our badges. Preserve audit summaries and original server messages."""
    if not viewing_draft():
        return state.text, state.tooltip or state.text
    facts = state.badge
    label = state_text(state.text)
    tip = state_text(state.tooltip) if state.tooltip else label
    if facts is None:
        if state.audit and state.text == f"{state.audit.found:,} to fix":
            label = m.TOOLS_BADGE_TO_FIX(count=state.audit.found)
        return label, tip if state.tooltip else label
    when = tool_age(facts.moment, facts.now) if facts.moment and facts.now else ""
    suffix = f" · {when}" if when else ""
    number = facts.count
    left_open = open_words(facts.unread, facts.unsolved, facts.never)
    if facts.kind in {"audit", "again"}:
        if number:
            label = m.TOOLS_BADGE_TO_FIX(count=number)
        elif facts.kind == "again":
            label = m.TOOLS_CHECK_AGAIN()
        else:
            label = left_open or f"OK{suffix}"
        if state.audit is not None:
            tip = m.TOOLS_BADGE_AUDIT(summary=state.audit.summary, when=when)
    elif facts.kind == "integrity":
        if number:
            label = m.TOOLS_BADGE_DAMAGED(count=number)
            tip = m.TOOLS_BADGE_DAMAGED_COUNT(count=number, total=facts.total, age=suffix)
        else:
            label = left_open or f"OK{suffix}"
            tip = m.TOOLS_BADGE_INTACT(total=facts.total)
    elif facts.kind == "outdated":
        label = (
            m.TOOLS_BADGE_TO_CHECK(count=number) if number else m.TOOL_PAGE_UNREAD(n=facts.unread)
        )
        tip = m.TOOLS_BADGE_EARLIER(n=number or facts.unread)
    elif facts.kind == "covers":
        if number:
            label = m.TOOLS_BADGE_TO_READ(count=number)
        elif facts.unread:
            label = m.TOOL_PAGE_UNREAD(n=facts.unread)
        else:
            label = f"OK{suffix}"
        tip = m.TOOLS_BADGE_READ(count=facts.total - number, total=facts.total)
        if facts.stale:
            tip += ", " + m.TOOLS_BADGE_STALE(n=facts.stale)
        # The time stands in the label only beside OK.
        tip += (suffix if number or facts.unread else "") + "."
    else:
        label = state_text(state.text.partition(" · ")[0]) + suffix
        if facts.kind == "conversion":
            tip = m.TOOLS_BADGE_RUN_TIP(label=label)
        elif facts.kind == "preset":
            tip = m.TOOLS_BADGE_PRESET(label=label)
        else:
            tip = tool_text(state.tooltip) if state.tooltip else label
    return label, tip
