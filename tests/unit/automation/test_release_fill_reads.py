"""Hash a song only if its native tags leave an addition for confirmation."""

import os
from pathlib import Path

from tests.unit.automation.test_release_fill_batches import finished as finished
from tests.unit.automation.test_release_fill_batches import preview

from beatneat.application import release_fill
from beatneat.automation import release_fill as planner
from beatneat.automation import tag_editor


def test_preview_reads_tags_before_a_single_hash_only_for_additions(finished, monkeypatch):
    service, tracks, _, _ = finished
    filled, missing = (Path(track["path"]).name for track in tracks[:2])
    events = []
    original = planner.capture_source_identity
    real = release_fill.plan

    def capture(path):
        events.append(("hash", path.name))
        return original(path)

    def look(session, settings, record, decision):
        events.append(("tags", record.path.name))
        if record.path.name == filled:
            return release_fill.Fill("unchanged", None, {"disc_title": "already filled"})
        return real(session, settings, record, decision)

    monkeypatch.setattr(planner, "capture_source_identity", capture)
    monkeypatch.setattr(tag_editor, "capture_source_identity", capture)
    monkeypatch.setattr(release_fill, "plan", look)
    plan = preview(service, tracks=tracks[:2])
    assert (plan["write_count"], plan["unchanged_count"]) == (1, 1)
    assert [name for phase, name in events if phase == "hash"] == [missing]
    assert events.index(("tags", missing)) < events.index(("hash", missing))


def test_exchange_between_native_read_and_hash_with_the_same_stamp_is_refused(
    finished, monkeypatch
):
    service, tracks, _, _ = finished
    real = release_fill.plan

    def exchange(session, settings, record, decision):
        result = real(session, settings, record, decision)
        path = Path(record.path)
        other = path.with_suffix(".other")
        stamp = path.stat().st_mtime_ns
        other.write_bytes(path.read_bytes().replace(b"By the shed", b"By the club"))
        os.utime(other, ns=(stamp, stamp))
        path.rename(path.with_suffix(".earlier"))
        other.rename(path)
        return result

    monkeypatch.setattr(release_fill, "plan", exchange)
    result = preview(service, tracks=tracks[:1])
    assert result["write_count"] == 0 and "changed" in result["left_out"][0]["reason"]
