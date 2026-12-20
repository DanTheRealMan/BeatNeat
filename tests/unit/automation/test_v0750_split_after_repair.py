"""0.7.50: albums a sync split and stale release groups kept apart merge once the ids agree.

Example: after a Plex sync, Sinéad O'Connor's "I Do Not Want What I
Haven't Got" stayed in three single-track containers of one folder and "Universal Mother" in two,
with reason ``keep_separate``: one file still named the compilation "So Far... The Best Of" and
so another MusicBrainz release group. The fake Plex of 0.7.49 splits every reparented track into
a new container; the sync keeps the split it made because the release groups conflict. Once the
files name one release group (what ``library.release_ids.repair`` writes), the duplicate-album
rules, which read every file's identifiers again, consolidate the sync's containers.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from mutagen.id3 import ID3, TXXX
from tests.unit.automation.test_v0749_plex_album_splits import (
    _buddha,
    _fast,
    _scanner_album,
    _service,
    _sync,
)

from beatneat.automation.plex_album_duplicate_operations import invalidate_album_catalog_cache

__all__ = ["_fast"]  # the 0.7.49 autouse fixture (no verification delays)

ALBUM_GROUP = "b9ed79e9-b925-3631-bf80-98258226e5c6"
COMPILATION_GROUP = "0a3b5b6c-1111-4222-8333-944455556666"


def _release_group(path: Path, value: str) -> None:
    tags = ID3(path)
    tags.delall("TXXX:MusicBrainz Release Group Id")
    tags.add(cast(Any, TXXX)(encoding=3, desc="MusicBrainz Release Group Id", text=[value]))
    tags.save(path, v2_version=3)


def test_the_sync_split_kept_apart_by_release_groups_merges_once_the_ids_agree(
    tmp_path: Path,
) -> None:
    files = _buddha()
    for index, tags in enumerate(files.values()):
        tags["release_group"] = COMPILATION_GROUP if index < 2 else ALBUM_GROUP
    service, library, plex = _service(tmp_path, files)
    paths = sorted((library / "Blink 182/Buddha").glob("*.mp3"))
    _scanner_album(plex, library, paths)
    try:
        synced = _sync(service, paths)
        own = sorted({plex.album_of(path) for path in paths})
        before = service.audit_plex_album_duplicates(details=True)
        # The repair: the stale files now name the album's release group.
        for path in paths:
            if ID3(path).getall("TXXX:MusicBrainz Release Group Id")[0].text == [COMPILATION_GROUP]:
                _release_group(path, ALBUM_GROUP)
        invalidate_album_catalog_cache()
        after = service.audit_plex_album_duplicates(details=True)
        group_ids = [item["group_id"] for item in after["items"] if item["status"] == "consolidate"]
        preview = service.preview_plex_album_consolidation(group_ids)
        merged = service.execute_plex_album_consolidation(
            group_ids, confirmation_id=preview["confirmation_id"]
        )
    finally:
        service.close()

    [remaining] = synced["album_consolidation_remaining"]
    assert "release_group_conflict" in remaining["keep_separate_reasons"]
    assert len(own) == 4
    [kept] = [item for item in before["items"] if item["title"] == "Buddha"]
    assert kept["status"] == "keep_separate"
    assert "release_group_conflict" in kept["keep_separate_reasons"]
    [mergeable] = [item for item in after["items"] if item["title"] == "Buddha"]
    assert mergeable["status"] == "consolidate" and mergeable["container_count"] == 4
    assert merged["verified_count"] == 1
    assert len({plex.album_of(path) for path in paths}) == 1
