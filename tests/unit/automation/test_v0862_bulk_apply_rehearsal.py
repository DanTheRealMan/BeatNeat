"""0.8.62: a Bulk Apply leaves out, at its preview, a file the writer would refuse, instead of
stopping at it after writing the files before it.

Example (synthetic): of three approved files, the middle one is MPEG Layer II audio under an .mp3
name. The single Apply rehearses its write before the confirmation and refuses it there; Bulk
Apply did not, so the batch wrote the first file, stopped at that one ("The source is not a
verified MPEG Layer III stream"), and put the first one back. The rehearsal now runs for every
member that needs no repair first (a repaired member is rehearsed after its repair, as before).
It catches the writer refusals it can predict; the writer still checks each file as it writes.
"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

from tests.unit.automation.test_v0861_repair_on_apply import _rewrite, _second_track, _seeded

from beatneat.audio.media import inspect_media
from beatneat.audio.synthetic_media import mpeg_frames


def _as_layer_two(service: object, path: Path) -> bytes:
    """Keep the file's ID3v2 tag; replace its audio by MPEG-1 Layer II frames (an MP2 stream
    under an .mp3 name), keeping its research and approval bound to it."""

    tagged = path.read_bytes()
    size = (tagged[6] << 21) | (tagged[7] << 14) | (tagged[8] << 7) | tagged[9]
    tag_end = 10 + size + (10 if tagged[5] & 0x10 else 0)
    _rewrite(service, path, tagged[:tag_end] + mpeg_frames(layer=2, frames=200))  # type: ignore[arg-type]
    return path.read_bytes()


def test_bulk_preview_leaves_out_a_file_the_writer_would_refuse(tmp_path: Path) -> None:
    seeded, service = _seeded(tmp_path, "bulk-rehearsal")
    with closing(service):
        healthy, healthy_candidate = _second_track(service, seeded, "Healthy.mp3", "Healthy Title")
        layer2, layer2_candidate = _second_track(
            service, seeded, "Layer Two.mp3", "Layer Two Title"
        )
        layer2_bytes = _as_layer_two(service, layer2)
        selections = [
            {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
            {"path": str(layer2), "candidate_id": layer2_candidate},
            {"path": str(healthy), "candidate_id": healthy_candidate},
        ]

        preview = service.preview_bulk_review_apply(selections)

        # Named and left out at the preview, with the reason (0.8.63: the conversion's name, no
        # longer the writer's "not a verified MPEG Layer III stream"); the others stay.
        (left_out,) = preview["refused"]
        assert left_out["path"] == str(layer2)
        assert "MPEG Layer II audio under a .mp3 name" in left_out["message"]
        assert "Convert it to a real MP3 first" in left_out["message"]
        assert left_out["next_step"]["operation"] == "library.mp2_in_mp3.preview"
        sources = {member["manifest"]["source"]["path"] for member in preview["plan"]["members"]}
        assert sources == {str(seeded.source_path), str(healthy)}

        result = service.execute_bulk_review_apply(
            selections, confirmation_id=str(preview["confirmation_id"])
        )

        # The other two are written; the refused file is exactly as it was.
        assert [item["path"] for item in result["refused"]] == [str(layer2)]
        assert inspect_media(healthy).metadata.title == "Healthy Title"
        assert layer2.read_bytes() == layer2_bytes
