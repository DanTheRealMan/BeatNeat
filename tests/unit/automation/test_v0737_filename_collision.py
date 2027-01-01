"""0.7.37: every standardized rename skipped because another file holds the name is reported.

Example: 111 written files kept a non-standard name ("Patty Smyth - Goodbye To
You.mp3" tagged Scandal / "Goodbye To You") because a byte-identical twin written earlier already
held "Artist - Title.mp3" in the same folder. Only a no-change item said so; the 110 written
items reported ``target_path == path``, no filename operation and no warning. Nothing here
deletes, moves or renames the occupying file: it is only described. Synthetic fixtures only.
"""

from __future__ import annotations

import asyncio
import shutil
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mutagen.id3 import ID3, TXXX
from PIL import Image

import beatneat.automation.service as automation_module
from beatneat.application import uat_seed
from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.application.fingerprint_service import FingerprintService
from beatneat.application.identification_service import IdentificationService
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.fingerprint import FingerprintAvailability, FingerprintResult
from beatneat.audio.id3_writer import mp3_audio_payload_digest, mp3_audio_payload_length
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService, _filename_collision_warning
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage

# The seed's research proposal: title "Synthetic Verified Title" by "MP3 Cleaner UAT".
_STANDARD_NAME = "MP3 Cleaner UAT - Synthetic Verified Title.mp3"


class _Fingerprints:
    @staticmethod
    def availability() -> FingerprintAvailability:
        return FingerprintAvailability(True, "test-adapter", "Test adapter")

    def fingerprint(self, path: Path) -> FingerprintResult:
        del path
        return FingerprintResult(uat_seed._FINGERPRINT, 3.0)


def _seed(tmp_path: Path, name: str) -> tuple[UatSeedResult, AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    service.update_settings(
        {
            "path_update_mode": "standardized",
            "naming_template": "{artist} - {title}.mp3",
            "backup_directory": str(seeded.backup_directory),
        }
    )
    return seeded, service


def _occupant(
    service: AutomationService, seeded: UatSeedResult, name: str = _STANDARD_NAME
) -> Path:
    """A byte-identical copy of the seed's original under the standardized name, in Library."""

    occupant = seeded.source_path.with_name(name)
    shutil.copyfile(seeded.source_path, occupant)
    service.scan(selected_files=[occupant])
    FingerprintService(service.session_factory, _Fingerprints()).fingerprint_file(occupant)
    return occupant


def _retag(path: Path, value: str) -> None:
    tags = ID3(path)
    tags.add(TXXX(encoding=3, desc="MP3-CLEANER-UAT-COPY", text=[value]))
    tags.save(path, v2_version=3)


def test_review_apply_reports_the_file_that_holds_the_standardized_name(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "apply-collision")
    try:
        occupant = _occupant(service, seeded)
        occupant_bytes = occupant.read_bytes()
        service.approve(seeded.source_path, seeded.candidate_id)

        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        receipt = service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
        )
    finally:
        service.close()

    assert preview["skipped_occupied_destination"] == str(occupant)
    assert preview["filename_collision"] == {
        "path": str(occupant),
        "compared_with": str(seeded.source_path),
        "in_library": True,
        "size_bytes": len(occupant_bytes),
        "same_size": True,
        "byte_identical": True,
        "audio_identical": True,
        "fingerprint_identical": True,
    }
    assert receipt["target_path"] == str(seeded.source_path)
    assert receipt["skipped_occupied_destination"] == str(occupant)
    collision = receipt["filename_collision"]
    assert collision["path"] == str(occupant)
    assert collision["compared_with"] == str(seeded.source_path)
    # Written with other tags: the bytes differ, the audio does not.
    assert collision["byte_identical"] is False
    assert collision["audio_identical"] is True
    assert collision["fingerprint_identical"] is True
    # After the stale-cover warning of the album change (0.7.19).
    assert receipt["warnings"][-1] == (
        f'Filename update was skipped: the standardized name is taken by "{occupant}" (the same '
        'audio with other tags); "Synthetic Source.mp3" kept its name. Neither file was deleted, '
        "moved or renamed; decide about the duplicate."
    )
    assert occupant.read_bytes() == occupant_bytes  # never touched


@pytest.mark.parametrize("policy", ["skip", "number", "ask", "compare"])
def test_explicit_policy_in_review_preview_never_reuses_an_old_plan(
    tmp_path: Path, policy: str
) -> None:
    seeded, service = _seed(tmp_path, "choice")
    try:
        service.update_settings({"tranche_filename_collisions": policy})
        source = seeded.source_path
        occupant = _occupant(service, seeded)
        original = source.read_bytes()
        service.approve(source, seeded.candidate_id)
        preview = service.preview_review_apply(source, seeded.candidate_id)
        if policy in ("skip", "compare"):
            assert preview["skipped_occupied_destination"] == str(occupant)
            assert not preview["requires_source_removal"]
            return
        target = occupant.with_stem(occupant.stem + " (2)")
        assert preview["filename_numbered"]["written"] == str(target)
        assert preview["filename_numbered"]["occupied"] == str(occupant)
        assert preview["filename_numbered"]["ask"] == (policy == "ask")
        target.write_bytes(b"arrived later")
        with pytest.raises(ValueError):
            service.execute_review_apply(
                source, seeded.candidate_id, confirmation_id=preview["confirmation_id"]
            )
        assert target.read_bytes() == b"arrived later" and source.read_bytes() == original
        assert occupant.read_bytes() == original
        assert not occupant.with_stem(occupant.stem + " (3)").exists()
    finally:
        service.close()


@pytest.mark.parametrize("suffix", [".mp2", ".flac"])
def test_extension_changes_only_take_the_numbered_path_in_the_preview(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, suffix: str
) -> None:
    from beatneat.audio import mp2_conversion
    from beatneat.audio.synthetic_media import write_flac

    monkeypatch.setattr(mp2_conversion, "encoder_available", lambda *_: False)
    seeded, service = _seed(tmp_path, "extension")
    try:
        service.update_settings(
            {"tranche_filename_collisions": "number", "mp2_in_mp3_container": "rename_to_mp2"}
        )
        source = seeded.source_path.with_name("Sample.mp3")
        if suffix == ".mp2":
            source.write_bytes((b"\xff\xfd\xa4\x04" + bytes(572)) * 40)
        else:
            write_flac(source, comments={"TITLE": "Sample"})
        taken = source.with_suffix(suffix)
        taken.write_bytes(b"occupied")
        service.scan(selected_files=[source])
        original = source.read_bytes()
        expected = taken.with_stem("Sample (2)")
        if suffix == ".mp2":
            plan = service.preview_mp2_in_mp3([source])
            assert plan["items"][0]["rename_target"] == str(expected)
            result = service.execute_mp2_in_mp3([source], confirmation_id=plan["confirmation_id"])
            assert expected.read_bytes() == original
            service.invoke("library.mp2_in_mp3.undo", {"run_id": result["run_id"]})
        else:
            audit = service.invoke("library.content_mismatch.audit", {"paths": [str(source)]})
            [entry] = audit["items"]
            assert entry["suggested_path"] == str(expected)
            assert not entry["suggested_path_exists"] and "next_step" in entry
            plan = service.preview_content_mismatch_rename([source])
            assert plan["items"][0]["target_path"] == str(expected)
            result = service.execute_content_mismatch_rename(
                [source], confirmation_id=plan["confirmation_id"]
            )
            assert expected.read_bytes() == original
            service.invoke(
                "library.content_mismatch.rename.undo", {"operation_id": result["operation_id"]}
            )
        assert source.read_bytes() == original and not expected.exists()
        assert taken.read_bytes() == b"occupied"
    finally:
        service.close()


def test_review_apply_without_a_collision_says_so(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "apply-free")
    try:
        service.approve(seeded.source_path, seeded.candidate_id)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        receipt = service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
    finally:
        service.close()

    assert preview["filename_collision"] is None
    assert Path(receipt["target_path"]).name == _STANDARD_NAME
    assert receipt["skipped_occupied_destination"] is None
    assert receipt["filename_collision"] is None
    assert not any("Filename update" in warning for warning in receipt.get("warnings", []))


def test_bulk_apply_reports_each_collision(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "bulk-collision")
    try:
        # Other audio keeps its name and asks for attention (0.7.96); since 0.7.97 the default
        # (report_duplicates) gives it a numbered name (test_v0797a_title_repeats.py).
        service.update_settings({"tranche_filename_collisions": "attention_only"})
        other = seeded.media_directory / "Other" / "Synthetic Source.mp3"
        other.parent.mkdir()
        shutil.copyfile(seeded.source_path, other)
        _retag(other, "other")
        service.scan(selected_files=[other])
        FingerprintService(service.session_factory, _Fingerprints()).fingerprint_file(other)
        IdentificationService(
            session_factory=service.session_factory,
            acoustid=uat_seed._SyntheticAcoustId(),
            musicbrainz=uat_seed._SyntheticMusicBrainz(),
            now=lambda: uat_seed._FIXED_TIME,
        ).identify(other)
        other_candidate = service.list_candidates(other)["items"][0]["id"]
        # A different recording already holds the seed track's standardized name.
        occupant = seeded.source_path.with_name(_STANDARD_NAME)
        occupant.write_bytes(b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x64other" * 40)
        selections = [
            {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
            {"path": str(other), "candidate_id": str(other_candidate)},
        ]
        service.approve(seeded.source_path, seeded.candidate_id)
        service.approve(other, str(other_candidate))
        preview = service.preview_bulk_review_apply(selections)
        receipt = service.execute_bulk_review_apply(
            selections,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
    finally:
        service.close()

    assert preview["skipped_occupied_destinations"] == [str(occupant)]
    [collision] = preview["filename_collisions"]
    assert collision["path"] == str(occupant)
    assert collision["in_library"] is False
    assert collision["byte_identical"] is False
    assert collision["audio_identical"] is False
    assert collision["fingerprint_identical"] is None
    assert receipt["skipped_occupied_destinations"] == [str(occupant)]
    assert [item["path"] for item in receipt["filename_collisions"]] == [str(occupant)]
    assert receipt["warnings"] == [
        f'Filename update was skipped: the standardized name is taken by "{occupant}" (other '
        'audio); "Synthetic Source.mp3" kept its name. Neither file was deleted, moved or '
        "renamed; decide about the duplicate."
    ]
    assert occupant.exists()


def _png() -> bytes:
    buffer = BytesIO()
    # 0.7.83: a reviewed cover is at least reviewed_cover_min_pixels (300) a side.
    Image.new("RGB", (320, 320), "navy").save(buffer, format="PNG")
    return buffer.getvalue()


class _Artwork:
    """Offers one reviewed cover to every candidate; the full image is a small PNG."""

    url = "https://coverartarchive.org/release/87654321-4321-4321-8321-cba987654321/7.jpg"

    def discover(self, release_id: str | None, **kwargs: Any) -> ArtworkDiscovery:
        candidate = ArtworkCandidate(
            image=CoverArtImage(
                image_id=7,
                image_url=self.url,
                thumbnail_urls=(),
                types=("Front",),
                front=True,
                back=False,
                approved=True,
                comment=None,
            ),
            thumbnail=None,
        )
        return ArtworkDiscovery(
            release=None, candidates=(candidate,), context_id=str(kwargs["context_id"])
        )

    def fetch_full_resolution(
        self, discovery: ArtworkDiscovery, candidate: ArtworkCandidate
    ) -> ArtworkImageBytes:
        assert candidate in discovery.candidates
        return ArtworkImageBytes(
            url=self.url,
            content_type="image/png",
            data=_png(),
            width=320,
            height=320,
            final_url=self.url,
        )


def _full_auto(
    service: AutomationService,
    seeded: UatSeedResult,
    choice: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> dict[str, Any]:
    service.update_settings({"full_auto_processing_enabled": True, "online_lookup_enabled": True})
    monkeypatch.setattr(
        automation_module, "create_artwork_discovery_service", lambda *_a, **_k: _Artwork()
    )
    monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
    monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
    choices = {str(seeded.source_path): choice}
    preview = service.preview_full_auto([seeded.source_path], artwork_choices=choices)
    return service.execute_full_auto(
        [seeded.source_path],
        confirmation_id=str(preview["confirmation_id"]),
        artwork_choices=choices,
    )


@pytest.mark.parametrize(
    ("choice", "single_rewrite"),
    [
        ({"keep_current": True}, False),
        ({"provider_key": "coverartarchive", "image_id": 7}, True),
    ],
    ids=["tags-only-apply", "tags-and-cover-single-rewrite"],
)
def test_full_auto_reports_a_written_track_whose_standard_name_is_taken(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    choice: dict[str, Any],
    single_rewrite: bool,
) -> None:
    seeded, service = _seed(tmp_path, "full-auto-collision")
    try:
        # The byte-identical twin written earlier holds "Artist - Title.mp3".
        occupant = _occupant(service, seeded)
        occupant_bytes = occupant.read_bytes()
        service.approve(seeded.source_path, seeded.candidate_id)
        result = _full_auto(service, seeded, choice, monkeypatch)
    finally:
        service.close()

    [item] = result["items"]
    assert item["outcome"] == "applied", item["warnings"]
    assert bool(item.get("artwork_committed_with_metadata")) is single_rewrite
    assert item["target_path"] == str(seeded.source_path)
    assert item["filename_operation_id"] is None
    collision = item["filename_collision"]
    assert collision["path"] == str(occupant)
    assert collision["audio_identical"] is True
    assert collision["fingerprint_identical"] is True
    assert item["requires_attention"] is True
    assert any(
        warning.startswith("Filename update was skipped: the standardized name is taken by")
        and str(occupant) in warning
        for warning in item["warnings"]
    )
    assert result["filename_collision_count"] == 1
    assert occupant.read_bytes() == occupant_bytes
    assert seeded.source_path.exists()


def test_full_auto_numbered_path_is_visible_and_bound_before_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(tmp_path, "numbers")
    try:
        service.update_settings(
            {
                "tranche_filename_collisions": "number",
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
            }
        )
        monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {})
        monkeypatch.setattr(
            automation_module, "create_artwork_discovery_service", lambda *_a, **_k: _Artwork()
        )
        occupant = _occupant(service, seeded)
        source = seeded.source_path
        service.approve(source, seeded.candidate_id)
        choices = {str(source): {"keep_current": True}}
        preview = service.preview_full_auto([source], artwork_choices=choices)
        numbered = occupant.with_stem(occupant.stem + " (2)")
        assert {
            "path": str(source),
            "occupied": str(occupant),
            "target_path": str(numbered),
        } in preview["preview"]["numbered_names"]
        numbered.write_bytes(b"arrived later")
        with pytest.raises(ValueError):
            service.execute_full_auto(
                [source], artwork_choices=choices, confirmation_id=preview["confirmation_id"]
            )
        assert source.exists() and numbered.read_bytes() == b"arrived later"
        assert not occupant.with_stem(occupant.stem + " (3)").exists()
        _full_auto(service, seeded, {"keep_current": True}, monkeypatch)
        assert occupant.with_stem(occupant.stem + " (3)").exists()
        assert occupant.exists() and numbered.read_bytes() == b"arrived later"
    finally:
        service.close()


def test_full_auto_cannot_answer_ask_for_a_numbered_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(tmp_path, "ask")
    try:
        service.update_settings({"tranche_filename_collisions": "ask"})
        occupant = _occupant(service, seeded)
        service.approve(seeded.source_path, seeded.candidate_id)
        result = _full_auto(service, seeded, {"keep_current": True}, monkeypatch)
        assert seeded.source_path.exists()
        assert not occupant.with_stem(occupant.stem + " (2)").exists()
        assert result["filename_collision_count"] == 1
    finally:
        service.close()


def test_full_auto_reports_a_rename_only_collision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(tmp_path, "full-auto-rename-only")
    try:
        # The file's own tags render "MP3 Cleaner UAT - Synthetic Source.mp3"; a twin holds it.
        occupant = _occupant(service, seeded, "MP3 Cleaner UAT - Synthetic Source.mp3")
        service.approve(
            seeded.source_path,
            seeded.candidate_id,
            lock_title=True,
            lock_artist=True,
            lock_album=True,
            lock_date=True,
            lock_genre=True,
            lock_composer=True,
            lock_producer=True,
            lock_publisher=True,
        )
        result = _full_auto(service, seeded, {"keep_current": True}, monkeypatch)
    finally:
        service.close()

    [item] = result["items"]
    assert item["metadata_operation_id"] is None
    assert item["filename_collision"]["path"] == str(occupant)
    assert item["filename_collision"]["byte_identical"] is True
    assert any(
        f'taken by "{occupant}" (a byte-identical copy)' in warning for warning in item["warnings"]
    )
    assert result["filename_collision_count"] == 1
    assert occupant.exists() and seeded.source_path.exists()


def test_warning_wording_follows_the_comparison() -> None:
    kept = Path("Patty Smyth - Goodbye To You.mp3")
    base = {"path": r"M:\Music\Scandal - Goodbye To You.mp3"}
    assert "(a byte-identical copy)" in _filename_collision_warning(
        kept, {**base, "byte_identical": True, "audio_identical": True}
    )
    assert "(the same audio fingerprint, other audio bytes)" in _filename_collision_warning(
        kept,
        {**base, "byte_identical": False, "audio_identical": False, "fingerprint_identical": True},
    )
    assert "(not compared)" in _filename_collision_warning(kept, base)


def test_audio_payload_ignores_tags(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-payload")
    copy = seeded.source_path.with_name("copy.mp3")
    shutil.copyfile(seeded.source_path, copy)
    _retag(copy, "a value that outgrows the padding of the ID3v2 tag " * 100)
    assert copy.stat().st_size != seeded.source_path.stat().st_size
    assert mp3_audio_payload_length(copy) == mp3_audio_payload_length(seeded.source_path)
    assert mp3_audio_payload_digest(copy) == mp3_audio_payload_digest(seeded.source_path)
    with copy.open("ab") as stream:
        stream.write(b"\xff\xfb\x90\x64more")
    assert mp3_audio_payload_length(copy) != mp3_audio_payload_length(seeded.source_path)


@pytest.mark.allow_loopback
def test_every_interface_returns_the_same_collision_report(tmp_path: Path) -> None:
    """The shared service, ``automation call`` (``invoke``), HTTP and MCP agree."""

    seeded, service = _seed(tmp_path, "collision-parity")
    try:
        occupant = _occupant(service, seeded)
        service.approve(seeded.source_path, seeded.candidate_id)
        arguments = {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id}
        direct = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        invoked = service.invoke("review.apply.preview", dict(arguments))
        with TestClient(create_api_app(service, api_token="test-token")) as client:
            response = client.post(
                "/v1/review/apply/preview",
                json=arguments,
                headers={"Authorization": "Bearer test-token"},
            )
        assert response.status_code == 200
        http = response.json()

        async def call_mcp() -> dict[str, Any]:
            async with Client(create_mcp_server(service)) as mcp:
                result = await mcp.call_tool("review_apply_preview", arguments)
                assert result.is_error is False
                return dict(result.structured_content or {})

        mcp_result = asyncio.run(call_mcp())
    finally:
        service.close()

    expected = direct["filename_collision"]
    assert expected is not None and expected["path"] == str(occupant)
    for result in (invoked, http, mcp_result):
        assert result["skipped_occupied_destination"] == str(occupant)
        assert result["filename_collision"] == expected
