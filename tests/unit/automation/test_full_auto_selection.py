"""One desktop question across bounded Full Auto previews."""

from pathlib import Path

import pytest
from tests.naming_fixtures import named_library
from tests.unit.automation.test_v0910_full_auto_run import researched
from tests.unit.automation.test_v0950_full_auto_names import _prepare, _songs


@pytest.mark.parametrize("count", [1, 200, 300, 600])
@pytest.mark.parametrize("strategy", ["database_history", "full_file"])
def test_space_and_limits(tmp_path, monkeypatch, count, strategy):
    from beatneat.automation.full_auto_selection import FullAutoSelection

    with named_library(tmp_path) as library:
        service = library.service
        _prepare(library, monkeypatch)
        service.update_settings({"backup_strategy": strategy, "recovery_max_file_count": 2})
        paths = tuple(tmp_path / f"{i}.mp3" for i in range(count))
        sizes = []

        def preview(part):
            sizes.append(len(part))
            return dict(
                confirmation_id=str(part[0]),
                preview=dict(sources=[dict(path=str(path), size_bytes=32) for path in part]),
            )

        monkeypatch.setattr(service, "preview_full_auto", preview)
        run = FullAutoSelection(service, paths)
        space = run.preview()["space"]
        assert sum(sizes) == count and max(sizes) <= 256
        full = strategy == "full_file"
        assert space.kept_files == (count if full else 0)
        assert space.kept_bytes == 32 * space.kept_files
        assert space.temporary_bytes == (0 if full else 32)
        assert bool(space.room) == (full and count > 2)
        assert service._settings().recovery_max_file_count == 2


@pytest.mark.parametrize("strategy", ["database_history", "full_file"])
def test_several_parts_one_undo(tmp_path, monkeypatch, strategy):
    from beatneat.automation import full_auto_selection

    with named_library(tmp_path) as library:
        service = library.service
        paths = tuple(_songs(library, "1999")[:3])
        before = [p.read_bytes() for p in paths]
        for path in paths:
            researched(library, path, approve=False, duration=0.7)
        _prepare(library, monkeypatch)
        service.update_settings({"backup_strategy": strategy, "recovery_max_file_count": 1})
        monkeypatch.setattr(full_auto_selection, "PAGE", 2)
        run = full_auto_selection.FullAutoSelection(service, paths)
        preview = run.preview()
        if strategy == "full_file":
            with pytest.raises(ValueError):
                run.execute(raise_limits=False)
            assert [p.read_bytes() for p in paths] == before
        result = run.execute(raise_limits=bool(preview["space"].room))
        assert result["applied_count"] == 3
        assert service._settings().recovery_max_file_count == 1
        assert service.undo_bulk_review_apply(result["operation_id"])["undone_count"] == 3
        assert [p.read_bytes() for p in paths] == before


def test_split_across_parts_and_single_use(tmp_path, monkeypatch):
    from beatneat.automation import full_auto_selection

    with named_library(tmp_path) as library:
        _prepare(library, monkeypatch)
        service = library.service
        paths = tuple(tmp_path / "Sea" / f"{n}.mp3" for n in range(3))
        monkeypatch.setattr(full_auto_selection, "PAGE", 2)
        monkeypatch.setattr(
            service,
            "preview_full_auto",
            lambda part: dict(
                confirmation_id=str(part[0]),
                preview=dict(sources=[dict(path=str(path), size_bytes=8) for path in part]),
            ),
        )

        def execute(part, **kwargs):
            assert kwargs["confirmation_id"] == str(part[0])
            if len(part) == 1:
                return dict(
                    items=[dict(path=str(part[0]), error="Busy")], song_results={"failed": 1}
                )
            return dict(
                items=[
                    dict(
                        path=str(path), applied=True, target_path=str(tmp_path / "New" / path.name)
                    )
                    for path in part
                ],
                song_results={"written": 2},
            )

        monkeypatch.setattr(service, "execute_full_auto", execute)
        run = full_auto_selection.FullAutoSelection(service, paths)
        run.preview()
        result = run.execute(raise_limits=False)
        assert result["split_albums"] == [str(tmp_path / "Sea")]
        with pytest.raises(ValueError):
            run.execute(raise_limits=False)


def test_three_hundred_thousand_in_slices(tmp_path, monkeypatch):
    from beatneat.automation.full_auto_selection import FullAutoSelection

    class Songs:
        def __len__(self):
            return 300_000

        def __getitem__(self, key):
            if isinstance(key, slice):
                assert key.stop - key.start <= 256
                return [tmp_path / "One.mp3"] * (key.stop - key.start)
            return tmp_path / str(key) / "One.mp3"

    with named_library(tmp_path) as library:
        _prepare(library, monkeypatch)
        service = library.service
        service.update_settings({"backup_strategy": "database_history"})

        def preview(part):
            return dict(
                confirmation_id="token",
                preview=dict(
                    sources=[dict(path="One.mp3", size_bytes=32)] * len(part),
                    media_server_review_holds=[dict(path="One.mp3", servers=["Emby"])] * len(part),
                ),
            )

        monkeypatch.setattr(service, "preview_full_auto", preview)
        result = FullAutoSelection(service, Songs()).preview()
        assert result["preview"]["held_count"] == 300_000
        assert len(result["preview"]["media_server_review_holds"]) <= 256


def test_history_covers_and_conversion(tmp_path, monkeypatch):
    from beatneat.automation.full_auto_selection import FullAutoSelection

    with named_library(tmp_path) as library:
        service = library.service
        _prepare(library, monkeypatch)
        service.update_settings(
            {"backup_strategy": "database_history", "lossless_conversion_enabled": True}
        )
        music, wav = tmp_path / "Spring.mp3", tmp_path / "Sun.wav"
        monkeypatch.setattr(
            service,
            "preview_full_auto",
            lambda part: dict(
                confirmation_id="one",
                preview=dict(
                    full_auto=dict(
                        sources=[dict(path=str(music), size_bytes=42)],
                        artwork_choices=[dict(path=str(music), image_id="photo")],
                    )
                ),
                lossless_conversion=dict(
                    ready_count=1,
                    ready_bytes=101,
                    replace_originals=True,
                    items=[dict(path=str(wav), status="ready")],
                ),
            ),
        )
        space = FullAutoSelection(service, (music, wav)).preview()["space"]
        assert space.kept_files == 2 and space.kept_bytes == 143
        assert space.conversions == 1 and Path(space.examples[0]).name == wav.name
        assert space.covers == 1
