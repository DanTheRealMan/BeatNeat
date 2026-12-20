"""One atomic replacement, with recovery on either side of the call."""

import os
from pathlib import Path

import pytest
from tests.unit.application.test_v0865_apply_safety import (
    _apply,
    _complete_projection,
    _in_place_manifest,
)

from beatneat.application import file_recovery, metadata_mutation


def _transaction(tmp_path, family):
    if family.startswith("tags"):
        store, plan, source = _in_place_manifest(tmp_path, "interrupted-swap")
        executor = metadata_mutation.MetadataMutationExecutor(event_store=store)
        undo = family.endswith("undo")
        if undo:
            applied = _apply(store, plan)
            _complete_projection(store, applied.operation_id)

        def start():
            if undo:
                executor.undo(applied)
            else:
                _apply(store, plan)

        recover = file_recovery.recover_file_transactions
        key = "staged"
    else:
        from tests.integration import test_artwork_recovery as covers

        source = covers._source_mp3(tmp_path / "music" / "song.mp3").resolve()
        store = covers._store(tmp_path, source)
        writer = covers.ArtworkMutationExecutor(event_store=store)

        def write():
            return writer.apply(
                source=source,
                artwork=covers.EmbeddedArtwork(covers._PNG, "image/png"),
                backup_directory=tmp_path / "backups",
                provenance=covers._provenance(),
                authorization=covers.ArtworkMutationAuthorization(
                    covers._DECISION_ID, covers._CANDIDATE_ID, True
                ),
            )

        if family.endswith("undo"):
            from tests.unit.application.test_artwork_mutation import _finalize_projection

            parent = write()
            _finalize_projection(store, parent.operation_id)

        def start():
            if family.endswith("undo"):
                writer.undo(parent.operation_id)
            else:
                write()

        recover = covers.recover_artwork_transactions
        key = "staged_path"

    return source, store, start, recover, key


@pytest.mark.parametrize("family", ["tags", "tags undo", "picture", "picture undo"])
@pytest.mark.parametrize("cut", ["before", "after", "missing"])
def test_replacement_is_one_step_and_missing_songs_name_their_copies(
    tmp_path, monkeypatch, family, cut
):
    from beatneat.application.recovery_check import RecoveryCheckService

    source, store, start, recover, key = _transaction(tmp_path, family)
    old = source.read_bytes()
    replace = os.replace
    observed = {}

    def interrupt(incoming, target):
        if Path(target) != source:
            return replace(incoming, target)
        assert source.read_bytes() == old
        assert not list(source.parent.glob(".*.replacing"))
        observed["new"] = Path(incoming).read_bytes()
        if cut == "after":
            replace(incoming, target)
        raise SystemExit("atomic replace")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", interrupt)
        with pytest.raises(SystemExit, match="atomic replace"):
            start()
    event = store.list_incomplete()[0]
    assert event.event_type == "PROMOTION_INTENT"
    stage = Path(event.payload[key])
    assert source.read_bytes() == (observed["new"] if cut == "after" else old)
    if cut == "missing":
        source.unlink()
    result = recover(store)
    recover(store)
    if cut == "missing":
        assert result.recovery_required == 1 and not source.exists()
        check = RecoveryCheckService(store.session_factory).check(event.operation_id)
        paths = {Path(row.path) for row in check.paths if row.exists}
        assert stage in paths
        assert Path(event.payload.get("backup") or event.payload["backup_path"]) in paths
        if "undo_safety" in event.payload:
            assert Path(event.payload["undo_safety"]) in paths
    elif cut == "before":
        assert result.recovered_not_promoted == 1 and source.read_bytes() == old
        assert not stage.exists()
    else:
        assert result.recovered_committed == 1 and source.read_bytes() == observed["new"]
        assert not stage.exists()
