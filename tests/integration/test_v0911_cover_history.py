"""Cut the process at the boundaries of a cover Undo with a rebuilt original."""

from __future__ import annotations

import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.automation.test_v0752_reviewer_artwork import _image

from beatneat import cli
from beatneat.application.review_tag_history import history_bytes
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation import AutomationService

_CHILD = r"""
import json
import os
import sys
from pathlib import Path

from beatneat.automation import AutomationService
from beatneat.config import AppPaths
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore

paths, operation, stop = sys.argv[1:]
append = ArtworkTransactionEventStore.append_in_session

def cut(store, *args, **kwargs):
    if kwargs.get("transaction_kind") == "artwork_undo" and kwargs.get("event_type") == stop:
        os._exit(31)
    return append(store, *args, **kwargs)

ArtworkTransactionEventStore.append_in_session = cut
service = AutomationService.open(AppPaths(**{k: Path(v) for k, v in json.loads(paths).items()}))
service.undo_artwork(operation)
"""


@pytest.mark.parametrize(
    "stop",
    [
        "INTENT_RECORDED",
        "PREPARED",
        "PROMOTION_INTENT",
        "FILESYSTEM_COMMITTED",
        "PROJECTION_INTENT",
        "PROJECTION_UPDATED",
        "COMMITTED",
    ],
)
def test_interrupted_cover_undo_is_retryable_or_finished(tmp_path: Path, stop: str) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-cover-history")
    paths, song = seed.app_paths, seed.source_path
    old = song.read_bytes()
    picture = tmp_path / "front.png"
    picture.write_bytes(_image())
    with closing(AutomationService.open(paths)) as service:
        service.update_settings({"backup_strategy": "database_history"})
        plan = service.preview_cover_only(song, image_path=str(picture))
        result = service.execute_cover_only(
            song, confirmation_id=plan["confirmation_id"], synchronize_plex=False
        )
        (operation,) = result["undo"]["operation_ids"]
        assert not Path(result["receipts"][0]["backup_path"]).exists()
    new = song.read_bytes()
    assert new != old
    folders = {key: str(getattr(paths, key)) for key in type(paths).__dataclass_fields__}
    child = subprocess.run(
        [sys.executable, "-c", _CHILD, json.dumps(folders), operation, stop],
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert child.returncode == 31, child.stderr[-600:]
    assert song.read_bytes() in (old, new)
    with closing(AutomationService.open(paths)) as service:
        cli._run_startup_recovery(service, "start")
        if song.read_bytes() == new:
            service.undo_artwork(operation)
        assert song.read_bytes() == old
        assert history_bytes(service.session_factory) == 0
