"""0.7.97 part A: ruling (dh) and P3-8.

(dh): a song title repeated inside one album or show gets "(2)",
"(3)" on its later copies so every file gets the standard "{artist} - {title}" name (bootlegs:
Saint Stephen twice at Cornell 1977, "Jam" five times). The tranche preview numbers a document's
repeated titles; a standardized name a distinct track of the same album holds is written
numbered (with the title row that numbers its title) instead of skipping the rename.

P3-8: a taken standardized name is classified with the duplicate model: the same audio stays a
duplicate for the duplicates lane (follow-up preview), other audio takes a numbered name.
Synthetic seed only.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any, cast

import pytest
from mutagen.id3 import ID3, TRCK
from tests.unit.automation.test_v0797a_frames_only_rows import tagged_copy

from beatneat.application import title_repeats
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.automation.service import AutomationService

SHOW = "Cornell 1977-05-08"
DEAD = "Grateful Dead"


def _open(tmp_path: Path, name: str) -> tuple[UatSeedResult, AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    service.update_settings(
        {"path_update_mode": "standardized", "naming_template": "{artist} - {title}.mp3"}
    )
    return seeded, service


def _show_track(
    service: AutomationService,
    seeded: UatSeedResult,
    *,
    name: str,
    title: str,
    track: int,
    album: str = SHOW,
    variant: bytes = b"",
    folder: str = SHOW,
) -> Path:
    path = tagged_copy(
        service,
        seeded,
        folder,
        title=name,
        artist=DEAD,
        album=album,
        album_artist=DEAD,
        date="1977-05-08",
        stale=False,
        identify=False,
    )
    tags = ID3(path)
    tags.setall("TIT2", [cast(Any, type(tags["TIT2"]))(encoding=3, text=[title])])
    tags.setall("TRCK", [cast(Any, TRCK)(encoding=3, text=[str(track)])])
    tags.save(path, v2_version=3)
    if variant:
        # Another recording: the audio payload differs (the tags are not part of it).
        with path.open("ab") as handle:
            handle.write(variant * 32)
    # tagged_copy scanned the file a moment ago; a retag of the same size can land within the
    # file system's timestamp tick, so the scan would rightly see an unchanged file (size and
    # modification time) and keep the old tags. Move the modification time on, as a later edit.
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
    service.scan(selected_files=[path])
    return path


def test_the_tranche_preview_numbers_a_documents_repeated_titles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.automation.test_v0782_full_auto_plan import enable

    seeded, service = _open(tmp_path, "dh-tranche")
    try:
        enable(service, seeded, monkeypatch)
        service.update_settings(
            {
                "tranche_pilot_size": 1,
                "path_update_mode": "standardized",
                "naming_template": "{artist} - {title}.mp3",
            }
        )
        first = _show_track(service, seeded, name="d1t09", title="St. Stephen", track=9)
        later = _show_track(
            service, seeded, name="d1t11", title="St. Stephen", track=11, variant=b"B"
        )
        items = [
            {
                "path": str(path),
                "decision": "values",
                "values": {"title": "Saint Stephen"},
                "note": "Cornell 1977-05-08 setlist (folder and file names).",
            }
            for path in (first, later)
        ]
        preview = service.preview_tranche(items, name="cornell")
        off = None
        service.update_settings({"title_repeat_suffix": "off"})
        off = service.preview_tranche(items, name="cornell")
        service.update_settings({"title_repeat_suffix": "numbered"})
        result = service.execute_tranche(
            items, confirmation_id=preview["confirmation_id"], name=preview["name"]
        )
        written = sorted(
            (inspect_media(Path(item["current_path"])).to_record()["title"], item["current_path"])
            for item in result["items"]
        )
    finally:
        service.close()

    assert preview["problems"] == []
    assert preview["title_repeat_count"] == 1
    (change,) = preview["title_repeats"]
    assert change["given"] == "Saint Stephen" and change["numbered"] == "Saint Stephen (2)"
    assert preview["items"][1]["values"]["title"] == "Saint Stephen (2)"
    # 0.8.36: the rule by its setting and name, no code.
    assert preview["items"][1]["title_repeat"] == {
        "given": "Saint Stephen",
        "numbered": "Saint Stephen (2)",
        "setting": "title_repeat_suffix",
        "rule": "Repeated titles",
    }
    assert preview["items"][0]["values"]["title"] == "Saint Stephen"
    assert off is not None and off["title_repeat_count"] == 0
    assert off["items"][1]["values"]["title"] == "Saint Stephen"
    assert result["status"] == "completed", result
    assert [title for title, _path in written] == ["Saint Stephen", "Saint Stephen (2)"]
    assert [Path(path).name for _title, path in written] == [
        "Grateful Dead - Saint Stephen.mp3",
        "Grateful Dead - Saint Stephen (2).mp3",
    ]


def _apply_values(service: AutomationService, path: Path, **values: Any) -> dict[str, Any]:
    approval = service.approve_values(path, evidence_note="synthetic show values", **values)
    candidate = str(approval["candidate_id"])
    preview = service.preview_review_apply(path, candidate)
    result = service.execute_review_apply(
        path,
        candidate,
        confirmation_id=str(preview["confirmation_id"]),
        source_removal_confirmation_id=preview.get("source_removal_confirmation_id"),
        synchronize_plex=False,
    )
    return {"preview": preview, "result": result}


def test_a_name_a_distinct_track_of_the_same_show_holds_is_numbered_with_a_title_row(
    tmp_path: Path,
) -> None:
    seeded, service = _open(tmp_path, "dh-collision")
    try:
        holder = _show_track(service, seeded, name="holder", title="Saint Stephen", track=9)
        holder_named = holder.with_name(f"{DEAD} - Saint Stephen.mp3")
        shutil.move(holder, holder_named)
        service.scan(selected_files=[holder_named])
        later = _show_track(
            service, seeded, name="d2t03", title="St Stephen", track=11, variant=b"C"
        )
        done = _apply_values(service, later, title="Saint Stephen")
    finally:
        service.close()

    result = done["result"]
    assert Path(result["target_path"]).name == f"{DEAD} - Saint Stephen (2).mp3"
    assert result["skipped_occupied_destination"] is None
    numbered = result["filename_numbered"]
    assert numbered["class"] == "repeated_title"
    assert numbered["occupied"] == str(holder_named)
    assert numbered["title_row"]["values"] == {"title": "Saint Stephen (2)"}
    assert numbered["title_row"]["note"].startswith("Repeated titles: ")
    assert "Repeated titles" in numbered["title_row"]["note"]
    assert holder_named.exists()


def test_other_audio_takes_a_numbered_name_and_the_same_audio_stays_a_duplicate(
    tmp_path: Path,
) -> None:
    seeded, service = _open(tmp_path, "p38")
    try:
        other_album = _show_track(
            service,
            seeded,
            name="other",
            title="Sugaree",
            track=1,
            album="Steal Your Face",
            folder="Mixed",
        )
        taken = other_album.with_name(f"{DEAD} - Sugaree.mp3")
        shutil.move(other_album, taken)
        service.scan(selected_files=[taken])
        another = _show_track(
            service,
            seeded,
            name="another",
            title="Sugaree (live)",
            track=2,
            album="Reckoning",
            folder="Mixed",
            variant=b"D",
        )
        numbered = _apply_values(service, another, title="Sugaree")["result"]
        same = _show_track(
            service,
            seeded,
            name="same",
            title="Sugaree x",
            track=3,
            album="Steal Your Face",
            folder="Mixed",
        )
        duplicate = _apply_values(service, same, title="Sugaree")["result"]
        service.update_settings({"tranche_filename_collisions": "attention_only"})
        last = _show_track(
            service,
            seeded,
            name="last",
            title="Sugaree y",
            track=4,
            album="Dick's Picks",
            folder="Mixed",
            variant=b"E",
        )
        kept = _apply_values(service, last, title="Sugaree")["result"]
    finally:
        service.close()

    assert Path(numbered["target_path"]).name == f"{DEAD} - Sugaree (2).mp3"
    assert numbered["filename_numbered"]["class"] == "other_audio"
    assert "title_row" not in numbered["filename_numbered"]
    assert duplicate["filename_numbered"] is None
    assert Path(duplicate["target_path"]) == same
    collision = duplicate["filename_collision"]
    assert collision["class"] == "same_audio"
    assert collision["follow_up"]["operation"] == "library.duplicates.remove.preview"
    assert Path(kept["target_path"]) == last
    assert kept["filename_numbered"] is None
    assert kept["skipped_occupied_destination"] == str(taken)


def test_the_title_repeats_audit_lists_albums_and_tranche_rows(tmp_path: Path) -> None:
    seeded, service = _open(tmp_path, "dh-audit")
    try:
        for index, track in enumerate((2, 5, 7, 9, 12)):
            _show_track(service, seeded, name=f"jam{index}", title="Jam", track=track)
        _show_track(service, seeded, name="other", title="Sugaree", track=1)
        audit = service.invoke("library.title_repeats.audit", {"limit": 10})
        service.update_settings({"title_repeat_suffix": "off"})
        listed = service.invoke("library.title_repeats.audit", {})
    finally:
        service.close()

    (album,) = audit["albums"]
    assert album["album"] == SHOW
    (repeat,) = album["repeated"]
    assert [track.get("proposed_title") for track in repeat["tracks"]] == [
        None,
        "Jam (2)",
        "Jam (3)",
        "Jam (4)",
        "Jam (5)",
    ]
    assert [row["values"]["title"] for row in audit["tranche_items"]] == [
        "Jam (2)",
        "Jam (3)",
        "Jam (4)",
        "Jam (5)",
    ]
    assert {row["decision"] for row in audit["tranche_items"]} == {"values"}
    assert listed["tranche_items"] == [] and listed["albums_total"] == 1
    # 0.8.36: the rule by its setting and name, no code.
    assert (audit["setting"], audit["rule"]) == ("title_repeat_suffix", "Repeated titles")
    assert "ruling" not in audit
    assert {row["note"] for row in audit["tranche_items"]} == {title_repeats.NOTE}
    assert title_repeats.NOTE.startswith("Repeated titles: ")
