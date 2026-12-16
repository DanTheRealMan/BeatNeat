"""An overlapping Review Apply cannot override an already promised original."""

from contextlib import closing, suppress
from pathlib import Path

from tests.unit.automation.test_v0863_rolled_back_approvals import _library

from beatneat.application.metadata_mutation import MetadataMutationError


def test_a_second_confirmed_apply_cannot_release_the_first_calls_retained_backup(
    tmp_path: Path,
) -> None:
    service, items = _library(tmp_path, "overlapping-backup-choices", 1)
    with closing(service):
        source, candidate = Path(items[0]["path"]), items[0]["candidate_id"]
        original = source.read_bytes()
        keep = service.preview_review_apply(source, candidate, path_update_mode="keep_current")
        service.update_settings({"backup_strategy": "database_history"})
        release = service.preview_review_apply(source, candidate, path_update_mode="keep_current")
        assert keep["backup_retained"] and not release["backup_retained"]
        retained: list[Path] = []

        def finish_first(_step: str) -> bool:
            first = service.execute_review_apply(
                source,
                candidate,
                path_update_mode="keep_current",
                confirmation_id=keep["confirmation_id"],
            )
            retained.append(Path(first["backup_path"]))
            assert first["backup_retained"] and retained[0].read_bytes() == original
            return True

        with suppress(ValueError, MetadataMutationError):
            service.execute_review_apply(
                source,
                candidate,
                path_update_mode="keep_current",
                confirmation_id=release["confirmation_id"],
                begin_write=finish_first,
            )
        assert len(retained) == 1
        assert retained[0].is_file() and retained[0].read_bytes() == original
