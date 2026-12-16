from pathlib import Path

import pytest

from beatneat import installation_stamp
from beatneat.installation_guard import write_installation_stamp
from beatneat.installation_stamp import read_installation_stamp


def _source(tmp_path: Path) -> Path:
    package = tmp_path / "synthetic_package"
    package.mkdir()
    (package / "__init__.py").write_text('__version__ = "1.0"\n', encoding="utf-8")
    return package


def test_install_stamp_publishes_a_new_generation_for_identical_sources(tmp_path: Path) -> None:
    package = _source(tmp_path)
    assert read_installation_stamp(package) is None
    write_installation_stamp(package, version="1.0", commit="e" * 40)
    first = read_installation_stamp(package)
    assert first is not None and first.commit == "e" * 40
    write_installation_stamp(package, version="1.0", commit="e" * 40)
    second = read_installation_stamp(package)
    assert second is not None and second.version == first.version
    assert second.source_stamp == first.source_stamp
    assert second.generation != first.generation


def test_stamp_generation_does_not_publish_if_source_changes_mid_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package = _source(tmp_path)
    write_installation_stamp(package, version="1.0")
    original = read_installation_stamp(package)
    read_source_files = installation_stamp._source_files

    def changed_after_read(root: Path) -> dict[str, tuple[int, int]]:
        files = read_source_files(root)
        (package / "new_file.py").write_text("EXAMPLE = 1\n", encoding="utf-8")
        return files

    monkeypatch.setattr(installation_stamp, "_source_files", changed_after_read)
    with pytest.raises(OSError, match="source files changed"):
        write_installation_stamp(package, version="1.0")
    assert read_installation_stamp(package) == original
    assert not tuple(package.glob(".installation-stamp-*"))
