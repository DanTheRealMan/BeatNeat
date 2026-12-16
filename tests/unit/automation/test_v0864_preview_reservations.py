"""0.8.64: a preview's recovery check reserves no room; its write's own check does.

Every preview of the automation service (the API, the MCP server and the desktop's tool windows
call them) reserved its write's room in the recovery folder, and the write reserved it again. A
preview declined or abandoned kept that room until the next count of the folder; one followed by
its write was counted twice meanwhile. Now a preview reserves nothing. A write whose check is its
own run of the preview (the removals) reserves there. Synthetic data only.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from tests.unit.automation.test_v0861_repair_on_apply import _seeded

import beatneat.application.recovery_capacity as capacity
from beatneat.application.recovery_capacity import recovery_root_key
from beatneat.automation.service import AutomationService


@pytest.fixture(autouse=True)
def _fresh_cache() -> object:
    capacity.clear_recovery_usage_cache()
    yield
    capacity.clear_recovery_usage_cache()


def _reserved(service: AutomationService) -> list[tuple[int, int, int]]:
    root = Path(str(service._settings().backup_directory))
    with capacity._USAGE_CACHE_LOCK:
        cached = capacity._USAGE_CACHE.get(recovery_root_key(root))
        return [] if cached is None else list(cached.reservations)


def _counted(service: AutomationService) -> None:
    """A count of the recovery folder exists (the checks answer from it and reserve in it)."""

    root = Path(str(service._settings().backup_directory))
    root.mkdir(parents=True, exist_ok=True)
    capacity.measure_recovery_usage(root)


def test_previews_reserve_nothing(tmp_path: Path) -> None:
    seeded, service = _seeded(tmp_path, "preview-reserves-nothing")
    try:
        _counted(service)
        for _attempt in range(2):  # previewed twice, declined twice
            preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
            assert preview["recovery_capacity"]["allowed"] is True
            removal = service.preview_library_delete([seeded.source_path])
            assert removal["confirmation_id"]
        assert _reserved(service) == []
    finally:
        service.close()


def test_a_removal_reserves_in_its_own_run_of_the_preview(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "removal-reserves-at-write")
    source = seeded.source_path
    try:
        _counted(service)
        service.update_settings({"local_removal_destination": "managed_recovery"})
        preview = service.preview_library_delete([source])
        assert _reserved(service) == []
        size = source.stat().st_size
        service.execute_library_delete(
            [source], confirmation_id=str(preview["confirmation_id"]), rescan_plex=False
        )
        assert not source.exists()
        # The write's check (its run of the preview) holds the room of the copy it kept.
        reserved = _reserved(service)
        assert sum(files for _order, files, _size in reserved) >= 1
        assert sum(kept for _order, _files, kept in reserved) >= size
    finally:
        service.close()


def test_a_folder_image_removal_reserves_in_its_own_run_of_the_preview(tmp_path: Path) -> None:
    from tests.unit.automation.test_v0743_folder_art_operations import _club

    service, _library, folder = _club(tmp_path)
    try:
        service.update_settings({"local_removal_destination": "managed_recovery"})
        _counted(service)
        preview = service.preview_folder_art_quarantine([folder])
        assert preview["recovery_capacity"]["allowed"] is True
        assert _reserved(service) == []
        result = service.execute_folder_art_quarantine(
            [folder], confirmation_id=preview["confirmation_id"]
        )
        assert result["moved_count"] == 3
        assert sum(files for _order, files, _size in _reserved(service)) >= 3
    finally:
        service.close()


# The automation writes (and the checks only writes make): their capacity check reserves. Every
# other capacity check of the automation package says itself whether it reserves.
_WRITES = {
    ("apply_repairs.py", "_run_step"),
    ("artist_name_operations.py", "execute"),
    ("audio_leveling_writes.py", "_require_capacity"),
    ("audio_leveling_writes.py", "execute_leveling"),
    ("audio_repair_operations.py", "_execute"),
    ("comment_frame_operations.py", "execute"),
    ("content_mismatch_operations.py", "execute"),
    ("credits_operations.py", "execute"),
    ("folder_art_operations.py", "quarantine_compilation_sleeves"),
    ("genre_repair_operations.py", "execute"),
    ("joint_credit_ids.py", "execute"),
    ("loudness_operations.py", "execute"),
    ("lyrics_operations.py", "execute"),
    ("mp2_in_mp3_operations.py", "execute"),
    ("plex_agent_file_ids.py", "execute"),
    ("release_id_operations.py", "execute"),
    ("riff_wrapped_mp3_operations.py", "execute"),
    ("service.py", "_apply_full_auto_filename_only"),
    ("service.py", "_execute_artwork_plan"),
    ("service.py", "_execute_full_auto_single_rewrite"),
    ("service.py", "_full_auto_repair_duration_header_before_write"),
    ("service.py", "_full_auto_repair_truncated_frame_before_write"),
    ("service.py", "_reassess_converted"),
    ("service.py", "_reserve_conversion_peak"),
    ("service.py", "execute_bulk_review_apply"),
    ("service.py", "_rename_previewed"),
    ("service.py", "execute_review_apply"),
    ("tag_editor_batches.py", "apply"),
    ("tempo_key_batch_write.py", "execute"),
    ("tempo_key_operations.py", "_apply_payload"),
}


def test_every_other_capacity_check_says_whether_it_reserves() -> None:
    """A new preview (or a helper a preview and its write share) decides it; none reserves by
    default."""

    import beatneat.automation as package

    undecided = []
    writes = set()
    for path in sorted(Path(str(package.__file__)).parent.rglob("*.py")):
        tree = ast.parse(path.read_bytes())
        functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)]
        for call in ast.walk(tree):
            if not (
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr == "_recovery_capacity"
            ):
                continue
            inner = max(
                (
                    node
                    for node in functions
                    if node.lineno <= call.lineno <= (node.end_lineno or 0)
                ),
                key=lambda node: node.lineno,
            )
            if any(keyword.arg == "reserve" for keyword in call.keywords):
                continue
            where = (path.name, inner.name)
            writes.add(where)
            if where not in _WRITES:
                undecided.append((*where, call.lineno))
    assert undecided == []
    assert writes == _WRITES  # and the list names no function that is gone
