"""Re-run fingerprint matches that agree with the tags when the album-choice rules change
(0.8.37 part AC2).

An AcoustID identification whose recording matches the file's current tags settles the track
without Deep Research (inventory reason ``PROVIDER_MATCHES_CURRENT_TAGS_REASON``), so a change of
the album-choice rules never reached it. The tags kept the file's existing album. Research
runs again on these tracks, once, whenever the album-choice rules change
version, rather than on every pass (more provider requests) or never.

The **album-choice rules version** (:func:`album_rules_version`) is
:data:`ALBUM_CHOICE_RULES_REVISION` (raised by a release whose album-choice rules can choose
another album) plus the stamp of the album-choice settings that differ from their defaults
(``AlbumChoicePolicy.research_stamp``). The first time each version is seen is kept in one
app-settings document (:data:`DOCUMENT_KEY`); a tag-matching track whose latest research run is
older than the current version's first sighting is due for Deep Research once. The first version
ever recorded counts as seen from the start, so turning this on does not research the whole
library at once.

``research_tag_match_rerun``: ``on_rules_change`` (default) as above; ``never`` (before 0.8.37).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Final

from beatneat.db.models import AppSettingModel

# Raise when an album-choice rule changes what research may choose for a track (0.8.37: every
# fingerprint match's releases reach the album-choice rules, research_fingerprint_leads).
ALBUM_CHOICE_RULES_REVISION: Final = "1"
DOCUMENT_KEY: Final = "album-choice-rules-versions-v1"
BEGINNING: Final = datetime(1970, 1, 1, tzinfo=UTC)
_MAX_VERSIONS: Final = 64


def album_rules_version(settings: Any) -> str:
    """The album-choice rules version of these settings."""

    from beatneat.application.provider_runtime import album_choice_policy

    stamp = album_choice_policy(settings).research_stamp()
    return ALBUM_CHOICE_RULES_REVISION + (f"-{stamp}" if stamp else "")


def _read(session: Any) -> dict[str, str] | None:
    model = session.get(AppSettingModel, DOCUMENT_KEY)
    if model is None:
        return None
    try:
        document = json.loads(model.value)
    except (TypeError, ValueError):
        return {}
    if not isinstance(document, dict) or document.get("schema_version") != 1:
        return {}
    versions = document.get("versions")
    if not isinstance(versions, dict):
        return {}
    return {str(key): str(value) for key, value in versions.items()}


def _parse(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return BEGINNING
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def first_seen(
    session_factory: Any,
    version: str,
    *,
    record: bool,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> datetime:
    """When ``version`` was first seen. ``record``: write a version not seen before (a planning
    read writes nothing and reads an unseen version as seen now). The first version ever
    recorded counts from :data:`BEGINNING`."""

    with session_factory() as session:
        versions = _read(session)
    if versions is not None and version in versions:
        return _parse(versions[version])
    seen = BEGINNING if versions is None else now()
    if record:
        with session_factory.begin() as session:
            current = _read(session)
            if current is not None and version in current:
                return _parse(current[version])
            stored = dict(current or {})
            stored[version] = seen.isoformat()
            if len(stored) > _MAX_VERSIONS:
                kept = sorted(stored.items(), key=lambda item: item[1])[-_MAX_VERSIONS:]
                stored = dict(kept)
            model = session.get(AppSettingModel, DOCUMENT_KEY)
            if model is None:
                model = AppSettingModel(key=DOCUMENT_KEY)
                session.add(model)
            model.value = json.dumps(
                {"schema_version": 1, "versions": stored},
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            model.updated_at = now()
    return seen
