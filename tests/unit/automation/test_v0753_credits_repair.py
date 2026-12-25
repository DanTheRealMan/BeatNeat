"""0.7.54: the credits audit and repair restore what earlier writes dropped, from evidence.

A read-only measurement: of the writes whose original is still in a
retained backup or a byte-identical copy, metadata writes dropped involved-people roles (engineer,
mix ...), collapsed several producers into one "A; B" entry, kept only the first of several label
values, and ID3v2.3 saves joined several ISRC, catalog-number, remixer or comment values with "/".
These tests write a file the old way (the preservation check bypassed, as before 0.7.54), keep a
byte-identical copy of its original, and check that the audit finds every loss, the repair writes
it back exactly through the metadata transaction, and Undo restores the written file. Synthetic
fixtures only.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

import pytest
from mutagen.id3 import ID3, TIPL, TMCL, TPUB, TSRC, TXXX

import beatneat.application.metadata_mutation as mutation_module
import beatneat.audio.id3_writer as id3_writer_module
import beatneat.audio.tag_preservation as preservation_module
import beatneat.automation.service as service_module
from beatneat.application import uat_seed
from beatneat.application.credits_audit import (
    compare_credits,
    joined_frames,
    not_repaired_losses,
)
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.tag_preservation import CreditView, TagItem, TagSnapshot, credit_view
from beatneat.automation.service import AutomationService

ROLES = [
    ["engineer", "Ronnie S. Champagne"],
    ["producer", "Perry Farrell"],
    ["producer", "Dave Jerden"],
    ["mix", "Perry Farrell"],
]


def _credits(path: Path) -> None:
    tags = ID3(path)
    tags.delall("TIPL")
    tags.add(cast(Any, TIPL)(encoding=3, people=ROLES))
    tags.add(cast(Any, TMCL)(encoding=3, people=[["guitar", "Dave Navarro"]]))
    tags.add(cast(Any, TPUB)(encoding=3, text=["Warner Bros.", "Triple X"]))
    tags.add(cast(Any, TSRC)(encoding=3, text=["USWB18800001", "USWB19900002"]))
    tags.add(cast(Any, TXXX)(encoding=3, desc="ARTISTS", text=["Perry Farrell", "Dave Navarro"]))
    tags.save(path, v2_version=4)


@pytest.fixture(autouse=True)
def _credited_seed(monkeypatch: pytest.MonkeyPatch) -> None:
    original = uat_seed._SYNTHETIC_WRITERS["mp3"]

    def write(path: Path) -> None:
        original(path)
        _credits(path)

    monkeypatch.setitem(uat_seed._SYNTHETIC_WRITERS, "mp3", write)


@contextmanager
def _pre_0753(monkeypatch: pytest.MonkeyPatch, *, journal: bool) -> Iterator[None]:
    """Writes as before 0.7.54 (and, for TIPL, before 0.7.51): roles dropped, the second label
    value lost, multi-values joined with "/", and no preservation check."""

    replace = id3_writer_module._replace_managed_frames

    def lossy(tags: Any, values: Any) -> None:
        replace(tags, values)
        for frame in tags.getall("TIPL"):
            frame.people = [pair for pair in frame.people if pair[0] == "producer"]
            frame.people = [["producer", "; ".join(pair[1] for pair in frame.people)]]
        for frame in tags.getall("TPUB"):
            frame.text = frame.text[:1]
        for key in ("TSRC", "TXXX:ARTISTS"):
            frame = tags.get(key)
            if frame is not None:
                frame.text = ["/".join(frame.text)]

    with monkeypatch.context() as patch:
        patch.setattr(id3_writer_module, "_replace_managed_frames", lossy)
        patch.setattr(preservation_module, "require_preserved", lambda *_a, **_k: None)
        patch.setattr(id3_writer_module, "_verify_involved_people", lambda *_a, **_k: None)
        # ... and no rehearsal of the Apply (0.7.56), which would refuse such a write.
        patch.setattr(service_module, "apply_write_refusal", lambda *_a, **_k: None)
        if not journal:
            patch.setattr(mutation_module, "journal_tag_before_state_enabled", lambda _s: False)
        yield


def _written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, journal: bool, copy: bool
) -> tuple[AutomationService, UatSeedResult, Path | None]:
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-credits-{journal}-{copy}")
    service = AutomationService.open(seeded.app_paths)
    original: Path | None = None
    if copy:
        original = seeded.media_directory / "iPod Backup" / "Synthetic Source.mp3"
        original.parent.mkdir()
        shutil.copyfile(seeded.source_path, original)
        service.scan(selected_files=[original])
    # A common strategy: the write's backup is released once it commits.
    service.update_settings({"backup_strategy": "database_history"})
    with _pre_0753(monkeypatch, journal=journal):
        service.approve(seeded.source_path, seeded.candidate_id)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview.get("source_removal_confirmation_id"),
        )
    # The repair itself keeps its backup, so its Undo can be shown.
    service.update_settings({"backup_strategy": "full_file"})
    return service, seeded, original


def _written_path(service: AutomationService, seeded: UatSeedResult) -> Path:
    history = service.history()["file_transactions"]
    targets = [Path(str(item["target_path"])) for item in history if item.get("target_path")]
    return targets[0] if targets else seeded.source_path


def _people(path: Path) -> list[list[str]]:
    return [
        [str(role), str(person)]
        for frame in ID3(path, translate=False).getall("TIPL")
        for role, person in frame.people
    ]


@pytest.mark.parametrize(
    ("journal", "copy", "kind"),
    [
        (False, True, "byte_identical_copy"),
        (True, False, "journal_before_state"),
    ],
)
def test_the_audit_finds_the_losses_and_the_repair_writes_them_back(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    journal: bool,
    copy: bool,
    kind: str,
) -> None:
    service, seeded, _original = _written(tmp_path, monkeypatch, journal=journal, copy=copy)
    try:
        target = _current_target(service, seeded)
        assert _people(target) == [["producer", "Perry Farrell; Dave Jerden"]]
        before_repair = target.read_bytes()

        audit = service.audit_credits(paths=[target])

        assert audit["count"] == 1, audit
        item = audit["items"][0]
        assert item["status"] == "lost" and item["evidence"]["kind"] == kind
        comparison = item["comparison"]
        assert comparison["lost_roles"] == [
            ["engineer", "Ronnie S. Champagne"],
            ["mix", "Perry Farrell"],
        ]
        assert comparison["producer_collapsed"] is True
        assert comparison["publisher_lost"] == ["Triple X"]
        assert set(comparison["joined_frames"]) == {"TSRC", "TXXX:ARTISTS"}
        assert audit["summary"]["lost_role_credits"] == 2

        preview = service.preview_credits_repair(paths=[target])
        assert preview["file_count"] == 1, preview
        result = service.execute_credits_repair(
            confirmation_id=str(preview["confirmation_id"]), paths=[target]
        )

        assert result["status"] == "completed", result
        repaired = ID3(target, translate=False)
        assert _people(target) == ROLES
        assert [list(pair) for pair in repaired["TMCL"].people] == [["guitar", "Dave Navarro"]]
        assert repaired["TPUB"].text == ["Warner Bros.", "Triple X"]
        assert repaired["TSRC"].text == ["USWB18800001", "USWB19900002"]
        assert repaired["TXXX:ARTISTS"].text == ["Perry Farrell", "Dave Navarro"]
        assert service.audit_credits(paths=[target], statuses=["ok"])["count"] == 1
        # The repair's own Apply journaled the file's tags before it (0.7.54).
        undo = service.undo_credits_repair(str(result["undo"]["operation_id"]))
        assert undo["restored_count"] == 1
        assert target.read_bytes() == before_repair
    finally:
        service.close()


def _current_target(service: AutomationService, seeded: UatSeedResult) -> Path:
    items = service.audit_credits(statuses=["lost", "ok", "unverifiable", "changed_since_write"])
    paths = [Path(str(item["path"])) for item in items["items"]]
    assert paths, items
    return next(path for path in paths if "iPod Backup" not in str(path))


def test_an_unread_move_allows_restoring_credit_roles_without_waiting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, seeded, _original = _written(tmp_path, monkeypatch, journal=True, copy=False)
    try:
        target = _current_target(service, seeded)
        monkeypatch.setattr(service, "unread_navidrome_moves", lambda _: frozenset({target}))
        monkeypatch.setattr(
            service, "let_navidrome_read_moves", lambda *_a, **_k: pytest.fail("waited for a scan")
        )
        preview = service.preview_credits_repair(paths=[target])
        result = service.execute_credits_repair(
            confirmation_id=str(preview["confirmation_id"]), paths=[target]
        )
        assert result["status"] == "completed"
        assert _people(target) == ROLES
    finally:
        service.close()


def test_without_evidence_the_file_is_unverifiable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, seeded, _original = _written(tmp_path, monkeypatch, journal=False, copy=False)
    try:
        target = _current_target(service, seeded)
        item = service.audit_credits(paths=[target])["items"][0]
        assert item["status"] == "unverifiable"
        assert item["probable_collapse"] is True
        preview = service.preview_credits_repair(paths=[target])
        assert preview["file_count"] == 0 and preview["refused"][0]["reason"] == "unverifiable"
        with pytest.raises(ValueError, match="Nothing to repair"):
            service.execute_credits_repair(confirmation_id="x" * 64, paths=[target])
    finally:
        service.close()


def test_a_file_changed_after_the_write_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, seeded, _original = _written(tmp_path, monkeypatch, journal=True, copy=False)
    try:
        target = _current_target(service, seeded)
        tags = ID3(target)
        tags.add(cast(Any, TXXX)(encoding=3, desc="EDITED", text=["by another tagger"]))
        tags.save(target, v2_version=3)
        # 0.9.9: nobody knows the change until a scan has seen it. Then it is somebody's own.
        item = service.audit_credits(paths=[target])["items"][0]
        assert item["status"] == "changed_since_scan"
        service.scan(selected_files=[target])
        item = service.audit_credits(paths=[target])["items"][0]
        assert item["status"] == "changed_since_write"
    finally:
        service.close()


def test_undo_names_only_a_credits_repair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service, _seeded, _original = _written(tmp_path, monkeypatch, journal=True, copy=False)
    try:
        operation = str(service.history()["file_transactions"][0]["operation_id"])
        with pytest.raises(ValueError, match="not a credits repair"):
            service.undo_credits_repair(operation)
        with pytest.raises(ValueError, match="32-hex"):
            service.undo_credits_repair("nope")
    finally:
        service.close()


# --- the pure comparison ----------------------------------------------------------------------


def _view(**fields: Any) -> CreditView:
    return CreditView(fields.pop("tag_system", "vorbis"), **fields)


def test_a_collapsed_flac_producer_and_composer_are_planned_as_separate_values() -> None:
    evidence = _view(producer=("A", "B"), composer=("C1", "C2"), publisher=("L",))
    current = _view(producer=("A; B",), composer=("C1",), publisher=("L",))

    comparison = compare_credits(evidence, current)

    assert comparison.producer_collapsed and comparison.composer_lost == ("C2",)
    assert comparison.plan is not None and comparison.plan.exact is not None
    assert comparison.plan.exact.producer == ("A", "B")
    assert comparison.plan.exact.composer == ("C1", "C2")
    assert comparison.plan.producer == "A; B" and comparison.plan.composer == "C1"


def test_an_approved_producer_change_is_kept_and_only_lost_roles_return() -> None:
    evidence = _view(
        tag_system="id3",
        people=(("IPLS", "engineer", "E"), ("IPLS", "producer", "Old")),
        producer=("Old",),
    )
    current = _view(tag_system="id3", people=(("TIPL", "producer", "New"),), producer=("New",))

    comparison = compare_credits(evidence, current, id3_version=3)

    assert comparison.producer_changed and not comparison.producer_collapsed
    assert comparison.plan is not None and comparison.plan.involved_people is not None
    assert comparison.plan.involved_people.frame_id == "IPLS"
    assert comparison.plan.involved_people.pairs == (("engineer", "E"), ("producer", "New"))
    unchanged = compare_credits(evidence, evidence)
    assert unchanged.plan is None


def test_joined_frames_ignore_managed_and_musicbrainz_fields_but_restore_genres() -> None:
    def snapshot(*items: tuple[str, str, str | None]) -> TagSnapshot:
        return TagSnapshot("id3", tuple(TagItem(*item) for item in items))

    before = snapshot(
        ("ID3:TSRC", '{"text":["A","B"]}', None),
        ("ID3:TCON", '{"text":["Rock","Pop"]}', "genre"),
        (
            "ID3:TXXX:MusicBrainz Album Type",
            '{"desc":"x","text":["album","live"]}',
            "musicbrainz:album_type",
        ),
        ("ID3:TPE4", '{"text":["R1","R2"]}', None),
    )
    after = snapshot(
        ("ID3:TSRC", '{"text":["A/B"]}', None),
        ("ID3:TCON", '{"text":["Rock/Pop"]}', "genre"),
        (
            "ID3:TXXX:MusicBrainz Album Type",
            '{"desc":"x","text":["album/live"]}',
            "musicbrainz:album_type",
        ),
        ("ID3:TPE4", '{"text":["R1","R2"]}', None),
    )

    # 0.7.56: joined genres are restored too (the shared genre rule), after the other frames.
    assert joined_frames(before, after) == (("TSRC", ("A", "B")), ("TCON", ("Rock", "Pop")))
    assert credit_view(before).tag_system == "id3"


def test_joined_frames_a_repair_cannot_write_are_named_not_planned() -> None:
    # A 0.7.54 audit: a comment whose language is not three letters, and a frame
    # with a value over 4,096 characters, stopped the whole audit with a ValueError. 0.7.56:
    # values up to 32,768 characters are written back (such as 5,231-character MusicMatch
    # biographies); a longer one is still named, not planned.
    def snapshot(*items: tuple[str, str]) -> TagSnapshot:
        return TagSnapshot("id3", tuple(TagItem(key, value) for key, value in items))

    long_value = "x" * 40_000
    before = snapshot(
        ("ID3:COMM:note:XXX", '{"text":["one","two"]}'),
        ("ID3:COMM:zero:\u0000\u0000\u0000", '{"text":["three","four"]}'),
        ("ID3:TSRC", json.dumps({"text": [long_value, "B"]})),
    )
    after = snapshot(
        ("ID3:COMM:note:XXX", '{"text":["one/two"]}'),
        ("ID3:COMM:zero:\u0000\u0000\u0000", '{"text":["three/four"]}'),
        ("ID3:TSRC", json.dumps({"text": [long_value + "/B"]})),
    )

    frames = joined_frames(before, after)
    assert frames == (
        ("COMM:note:XXX", ("one", "two")),
        ("COMM:zero:\u0000\u0000\u0000", ("three", "four")),
    )
    assert not_repaired_losses(before, after) == ["joined_frame_not_writable"]
    view = credit_view(before)
    comparison = compare_credits(view, credit_view(after), id3_version=3, frames=frames)
    assert comparison.plan is not None
    assert comparison.joined_frames == ("COMM:note:XXX", "COMM:zero:\u0000\u0000\u0000")

    biography = ("", "", ":MusicMatch_Bio", "Originally a hard-driving rocker. " * 158)
    assert len(biography[-1]) > 5000
    bio_before = snapshot(("ID3:COMM::eng", json.dumps({"text": list(biography)})))
    bio_after = snapshot(("ID3:COMM::eng", json.dumps({"text": ["/".join(biography)]})))
    assert joined_frames(bio_before, bio_after) == (("COMM::eng", biography),)
    assert not_repaired_losses(bio_before, bio_after) == []


@pytest.mark.allow_loopback
def test_every_interface_reaches_the_same_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import anyio
    from fastapi.testclient import TestClient

    from beatneat.automation.api import create_api_app
    from beatneat.automation.mcp_server import create_mcp_server

    service, seeded, _original = _written(tmp_path, monkeypatch, journal=True, copy=False)
    try:
        target = _current_target(service, seeded)
        direct = service.audit_credits(paths=[target])["items"]
        generic = service.invoke("library.credits.audit", {"paths": [str(target)]})["items"]
        with TestClient(create_api_app(service, api_token="test-token")) as client:
            headers = {"Authorization": "Bearer test-token"}
            http = client.post(
                "/v1/library/credits/audit", json={"paths": [str(target)]}, headers=headers
            ).json()["items"]
            preview = client.post(
                "/v1/library/credits/repair/preview",
                json={"paths": [str(target)]},
                headers=headers,
            ).json()
            refused = client.post(
                "/v1/library/credits/repair/execute",
                json={"paths": [str(target)], "confirmation_id": "stale"},
                headers=headers,
            )
        server = create_mcp_server(service)

        async def call() -> Any:
            return await server.call_tool("library_credits_audit", {"paths": [str(target)]})

        mcp = anyio.run(call)
        catalog = {item["name"] for item in service.capabilities()["operations"]}

        assert [item["status"] for item in direct] == ["lost"]
        assert [item["status"] for item in generic] == ["lost"]
        assert [item["status"] for item in http] == ["lost"]
        assert preview["file_count"] == 1 and refused.status_code == 400
        assert "lost" in json.dumps(mcp.structured_content or {}, default=str)
        assert {
            "library.credits.audit",
            "library.credits.repair.preview",
            "library.credits.repair.execute",
            "library.credits.repair.undo",
        } <= catalog
    finally:
        service.close()


def test_cover_writes_journaled_under_unc_paths_join_the_drive_spelled_lineage() -> None:
    from beatneat.application.credits_audit import path_key

    roots = ((r"\\nas\media" + "\\", "M:\\"),)
    unc = r"\\NAS\Media\Music\A - B.mp3"
    assert path_key(unc, roots) == path_key(r"M:\Music\A - B.mp3")
    assert path_key(r"C:\Music\x.mp3", roots) == path_key(r"C:\Music\x.mp3")
