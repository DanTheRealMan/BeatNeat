"""Present approved credits without deriving names or IDs from display punctuation."""

from collections.abc import Sequence
from dataclasses import fields
from typing import Final

from beatneat.application.mutation_plan import MutationManifest
from beatneat.domain.song_artists import SongArtistPlan
from beatneat.ui import review_messages as words

_REASONS: Final = {
    "ready": words.SONG_ARTISTS_READY,
    "cleared": words.SONG_ARTISTS_CLEARED,
    "protected": words.SONG_ARTISTS_PROTECTED,
    "present": words.SONG_ARTISTS_PRESENT,
    "needs_research": words.SONG_ARTISTS_NEEDS_RESEARCH,
    "unsupported": words.SONG_ARTISTS_UNSUPPORTED,
    "mismatch": words.SONG_ARTISTS_MISMATCH,
    "single": words.SONG_ARTISTS_SINGLE,
    "id3v23": words.SONG_ARTISTS_ID3V23,
    "id3v23_kept": words.SONG_ARTISTS_ID3V23_KEPT,
    "id3v23_backup": words.SONG_ARTISTS_ID3V23_BACKUP,
    "unsafe": words.SONG_ARTISTS_UNSAFE,
    "changed": words.SONG_ARTISTS_CHANGED,
    "guest_title": words.SONG_ARTISTS_GUEST_TITLE,
    "invalid": words.SONG_ARTISTS_INVALID,
    "kept_artist": words.SONG_ARTISTS_KEPT_ARTIST,
    "missing_id": words.SONG_ARTISTS_MISSING_ID,
    "secondary": words.SONG_ARTISTS_SECONDARY,
}


def artist_list(names: Sequence[str], ids: Sequence[str] = ()) -> str:
    """Number full names so a comma, an ampersand or a semicolon stays part of the name."""
    return " · ".join(
        f"{index + 1}. {name}" + (f" ({ids[index]})" if ids else "")
        for index, name in enumerate(names)
    )


def recorded_artist_plan(value: object) -> SongArtistPlan | None:
    """Read a preview's typed evidence without inferring any names from the display text."""
    if not isinstance(value, dict):
        return None
    try:
        return SongArtistPlan.from_document(
            {
                field.name: value[field.name]
                for field in fields(SongArtistPlan)
                if field.name in value
            }
        )
    except (TypeError, ValueError):
        return None


def fill_artist_note(note: str) -> str:
    return next((message() for message in _REASONS.values() if message.text == note), note)


def artist_reason(plan: SongArtistPlan) -> str:
    if plan.status == "cleared" and plan.native == "id3v23":
        return words.SONG_ARTISTS_ID3V23_CLEARED()
    if plan.status in {"protected", "unsafe"} and plan.existing:
        return words.SONG_ARTISTS_STAY(names="; ".join(plan.existing))
    return " ".join(
        (
            *((words.SONG_ARTISTS_REPLACE(),) if plan.previous and plan.values else ()),
            _REASONS[plan.status](),
            *(
                words.SONG_ARTISTS_ALIAS(main=main, name=name)
                for name, main in zip(plan.values, plan.main_names, strict=False)
                if name != main
            ),
            *((words.SONG_ARTISTS_ID3V24(),) if plan.switch_from is not None else ()),
        )
    )


def tag_version_warning(count: int) -> str:
    """How many files also move to ID3v2.4, and which players may not read those."""
    if not count:
        return ""
    files = words.TAG_VERSION_ONE() if count == 1 else words.TAG_VERSION_MANY(n=count)
    return f"{files} {words.TAG_VERSION_NOTE()}"


def tag_version_count(manifests: Sequence[MutationManifest]) -> int:
    plans = (manifest.managed_values.song_artists for manifest in manifests)
    return sum(plan is not None and plan.switch_from is not None for plan in plans)


def song_artist_note(plan: SongArtistPlan) -> str:
    parts = [words.FIELD_SONG_ARTISTS(), artist_reason(plan)]
    if plan.display:
        parts.append(f"{words.FIELD_ARTIST()} — {plan.display}")
    if plan.previous:
        parts.append(f"{words.NOW()} — {artist_list(plan.previous, plan.previous_ids)}")
    if plan.existing and plan.status not in {"protected", "unsafe"}:
        parts.append(f"{words.NOW()} — {artist_list(plan.existing)}")
    if plan.values:
        parts.append(f"{words.AFTER()} — {artist_list(plan.values, plan.artist_ids)}")
    if plan.previous and not plan.values:
        parts.append(f"{words.AFTER()} — {words.RECIPE_PREVIEW_REMOVED()}")
    if plan.artist_ids and not plan.values:
        parts.append(f"{words.SONG_ARTISTS_IDS()} — {artist_list(plan.artist_ids)}")
    return " · ".join(parts)


def song_artist_summary(manifests: Sequence[MutationManifest]) -> str:
    plans = [p for m in manifests if (p := m.managed_values.song_artists) is not None]
    if not plans:
        return ""
    if len(plans) == 1:
        return f" {words.FIELD_SONG_ARTISTS()} · {artist_reason(plans[0])}"
    changed = sum(bool(p.changes()) for p in plans)
    return " " + words.SONG_ARTISTS_COUNTS(changed=changed, kept=len(plans) - changed)


def song_artist_details(manifests: Sequence[MutationManifest]) -> tuple[str, ...]:
    return tuple(
        f"{m.source.path.name} · {song_artist_note(plan)}"
        for m in manifests
        if (plan := m.managed_values.song_artists) is not None
    )
