"""Fill in Library shows the orchestra and soloists beside the conductor and writes once."""

from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from PySide6.QtCore import Qt
from tests.unit.automation.test_classical_review_apply import _execute, _preview
from tests.unit.providers.test_musicbrainz_classical_credits import orchestra, player
from tests.unit.providers.test_musicbrainz_performance_roles import _work, cache_performance

from beatneat.application import uat_seed
from beatneat.audio.classical_credits import read_credit
from beatneat.automation.service import AutomationService
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.ui.release_fill_dialog import ReleaseFillDialog


def test_orchestra_and_soloists_counts_columns_and_write(qtbot, tmp_path):
    seed = uat_seed.seed_synthetic_uat(tmp_path / "beatneat-uat-credits-dialog")
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.approve(seed.source_path, seed.candidate_id)
        path = Path(_execute(service, seed, _preview(service, seed))["target_path"])
        with service.session_factory.begin() as session:
            cache_performance(
                ProviderCacheRepository(session),
                uat_seed._RECORDING_ID,
                now=datetime.now(UTC),
                relations=[_work(), orchestra(), player("instrument", "violin")],
            )
        service.update_settings({"fill_missing_orchestra": True, "fill_missing_soloists": True})
        dialog = ReleaseFillDialog(
            lambda: service,
            track_source=lambda: iter(()),
            selected_count=0,
            disc=False,
            sorts=False,
            credits=("orchestra", "soloists"),
            confirm=lambda *_: True,
        )
        qtbot.addWidget(dialog)
        dialog.show()
        assert "Orchestra · Soloists" in dialog.intro.text()
        assert dialog.only_manual.isVisibleTo(dialog) and dialog.research.isVisibleTo(dialog)
        dialog.preview.click()
        qtbot.waitUntil(
            lambda: (
                not dialog._runner.busy
                and dialog._run.get("status") == "completed"
                and dialog.table.model().rowCount() > 0
            ),
            timeout=20000,
        )
        report = dialog._report
        assert report["fields_changed"] == {"orchestra": 1}
        counts = dialog.conductor_counts.text()
        assert "Orchestra: to add 1" in counts
        assert "Soloists: to add 0" in counts and "Unsupported 1" in counts
        model = dialog.table.model()
        headers = [
            model.headerData(i, Qt.Orientation.Horizontal) for i in range(model.columnCount())
        ]
        assert "Orchestra" in headers and "Soloists" in headers
        row = [model.index(0, i).data() for i in range(model.columnCount())]
        assert "Lumen Harbor Orchestra" in row
        assert "ID3v2.3" in row[-1]
        with qtbot.waitSignal(dialog.changed, timeout=20000):
            dialog.write.click()
        assert dialog._report["written"] == 1
        assert read_credit("orchestra", path).values == ("Lumen Harbor Orchestra",)
        assert not read_credit("soloists", path).values
