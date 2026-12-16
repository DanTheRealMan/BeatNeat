"""A failed companion's parent, companions and saved copies stay as the owner left them."""

from pathlib import Path

import pytest
from tests.unit.automation import test_review_lyrics as lyrics
from tests.unit.automation.test_review_lyrics import library

from beatneat.application import companion_creation as creation
from beatneat.application import volume_reachability
from beatneat.application.earlier_failures import check_earlier_failures

__all__ = ["library"]


@pytest.mark.parametrize("undo", [False, True])
def test_an_interrupted_companion_needs_publication_and_the_matching_parent(
    library, monkeypatch, undo
):
    service, source = library
    lyrics._enable(service, monkeypatch)
    service.update_settings({"lyrics_write_lrc": True})
    preview = lyrics._preview(service, source)
    append = creation.CompanionCreationService._next

    def lose_access(self, event, phase, *args):
        if phase == ("UNDONE" if undo else "COMMITTED"):
            raise PermissionError("Synthetic loss of access")
        return append(self, event, phase, *args)

    with monkeypatch.context() as patch:
        patch.setattr(creation.CompanionCreationService, "_next", lose_access)
        result = lyrics._execute(service, source, preview["confirmation_id"])
        if undo:
            service.invoke("review.undo", {"operation_id": result["operation_id"]})

    factory = service.session_factory
    store = creation.CompanionCreationService(factory).store
    operation = result["sidecar"]["operation_id"]
    events = store.load(operation)
    assert events[-1].event_type == "RECOVERY_REQUIRED"
    target = source.with_suffix(".lrc")
    if undo:
        assert not target.exists()
        token = events[-2].details["parent_undo"]
        kept = creation._recovery_path(creation._plan(events[0]), operation, token)
    else:
        kept = target
    assert kept.read_bytes() == lyrics.SYNCED_LYRICS.encode()
    audio = source.read_bytes()
    with monkeypatch.context() as away:
        away.setattr(volume_reachability, "volume_answers", lambda *_a, **_kw: False)
        assert check_earlier_failures(factory).items[0].finding == "waiting"
    for _ in range(2):
        (row,) = check_earlier_failures(factory).items
        assert row.operation_id == operation and row.undo == undo
        assert row.recorded_at == events[-1].occurred_at
        assert row.planned == (
            "Undo the lyrics file creation." if undo else "Create a lyrics file."
        )
        assert row.outcome == "Recovery was needed."
        assert row.finding == ("removed" if undo else "output")
    if undo:
        target.write_bytes(b"new lyrics in the same place")
        assert check_earlier_failures(factory).items[0].finding == "uncertain"
        target.rename(source.parent / "kept.lrc")
    else:
        # Merely recreating the lyrics byte for byte does not prove ownership.
        parked = target.rename(source.parent / "kept.lrc")
        target.write_bytes(parked.read_bytes())
        assert check_earlier_failures(factory).items[0].finding == "uncertain"
    kept.write_bytes(b"x" * kept.stat().st_size)
    assert check_earlier_failures(factory).items[0].finding == "uncertain"
    assert store.load(operation) == events
    assert source.read_bytes() == audio


def test_a_companion_without_its_parent_cannot_prove_a_published_change(library, monkeypatch):
    from beatneat.application.metadata_mutation import MetadataMutationExecutor

    service, source = library
    lyrics._enable(service, monkeypatch)
    service.update_settings({"lyrics_write_lrc": True})
    preview = lyrics._preview(service, source)

    def interrupt(*args, **kwargs):
        raise SystemExit("Synthetic interruption")

    with monkeypatch.context() as patch:
        patch.setattr(MetadataMutationExecutor, "apply", interrupt)
        with pytest.raises(SystemExit):
            lyrics._execute(service, source, preview["confirmation_id"])
    factory = service.session_factory
    companions = creation.CompanionCreationService(factory)
    (pending,) = companions.store.pending()
    assert pending.event_type == "PUBLISHED"
    companions._next(pending, "RECOVERY_REQUIRED")
    (row,) = check_earlier_failures(factory).items
    assert row.finding == "uncertain"
    assert Path(row.path).read_bytes() == lyrics.SYNCED_LYRICS.encode()
