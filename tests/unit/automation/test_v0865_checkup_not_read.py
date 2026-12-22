"""0.8.65: the Deep Check-up's list of files it did not read never names an MP3 that the glitch
check alone read.

The glitch check alone (the stream walk of an MP3 decoded before it existed) saves its finding
beside the stored decode result and keeps that result's verification time. The check-up's note
"the files it did not read" compared only that time with when the check-up began, so an MP3 it
had walked, and that became due again, was named as not read. Synthetic files and databases
only; the decoder and the stream walk are fakes.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from tests.unit.automation.test_v0864_decode_stream_followups import _finding, _walks
from tests.unit.automation.test_v0864_glitch_recheck import library
from tests.unit.automation.test_v0864_stream_pass import _store

from beatneat.automation import checkup_operations
from beatneat.db import decode_verify_repository
from beatneat.db.decode_verify_repository import verification_key

__all__ = ["library"]


def test_an_mp3_the_glitch_check_alone_read_is_not_named_as_not_read(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # On Windows the fixture decode and the check-up can share one clock tick.
    # Date only the saved decode earlier, leaving the real stream walk clock alone.
    start = datetime.now(UTC)
    with patch.object(decode_verify_repository, "datetime", wraps=datetime) as clock:
        clock.now.return_value = start - timedelta(days=1)
        service, ordered, calls = _walks(library, monkeypatch)
    walked, *others = ordered
    began = start.isoformat()

    result = service.audit_decodes(mode="stream_only", paths=[walked], workers=1)
    assert result["stored"] == 1 and calls == [str(walked)], result
    row = _store(service).get_many([verification_key(walked)])[verification_key(walked)]
    assert row.verified_at < began  # the walk kept the decode's time
    _finding(service, walked, current=True)  # then it became due again (a header finding)

    not_read = {verification_key(path) for path in checkup_operations._not_read(service, began)}

    assert verification_key(walked) not in not_read
    assert {verification_key(path) for path in others} <= not_read
