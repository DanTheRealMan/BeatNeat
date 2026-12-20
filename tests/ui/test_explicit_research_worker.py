"""Opt-in lookups run in the desktop worker lane for the selected songs."""

import pytest

from beatneat.application.identification_service import IdentificationOutcome
from beatneat.application.manual_research import is_manual_research
from beatneat.ui.background_workers import IdentificationWorker, ScanCancellationToken


@pytest.mark.parametrize("count", [1, 3])
def test_desktop_marks_each_selected_track_inside_the_research_worker(tmp_path, count):
    observed = {}

    class Processor:
        def identify(self, path, *, is_cancelled):
            observed[path] = is_manual_research() and not is_cancelled()
            return IdentificationOutcome(
                disposition="unresolved", candidate_count=0, run_id="test", summary="Done"
            )

    paths = tuple(tmp_path / f"Selection {i}.mp3" for i in range(count))
    worker = IdentificationWorker(
        Processor, paths, ScanCancellationToken(), maximum_parallel_tracks=3
    )
    worker.run()
    assert observed == dict.fromkeys(paths, True)
    assert not is_manual_research()
