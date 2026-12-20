"""Reproducible one-directory Windows bundle for BeatNeat."""

from __future__ import annotations

from importlib import metadata
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

PROJECT_ROOT = Path(SPEC).resolve().parents[2]
SOURCE_ROOT = PROJECT_ROOT / "src"
RUNTIME_DISTRIBUTIONS = (
    "alembic",
    "annotated-types",
    "keyring",
    "Mako",
    "MarkupSafe",
    "mutagen",
    "platformdirs",
    "pydantic",
    "pydantic_core",
    "pydantic-settings",
    "PySide6",
    "PySide6_Addons",
    "PySide6_Essentials",
    "PySide6_Pdf",
    "PySide6_WebEngine",
    "python-dotenv",
    "Send2Trash",
    "shiboken6",
    "SQLAlchemy",
    "structlog",
    "typing_extensions",
    "typing-inspection",
)


def license_data() -> list[tuple[str, str]]:
    """Collect exact installed upstream license files into the frozen bundle."""

    collected: list[tuple[str, str]] = []
    for distribution_name in RUNTIME_DISTRIBUTIONS:
        distribution = metadata.distribution(distribution_name)
        destination = f"licenses/{distribution.metadata['Name']}"
        matches = []
        for file in distribution.files or ():
            filename = file.name.casefold()
            if any(marker in filename for marker in ("license", "copying", "notice")):
                source = Path(distribution.locate_file(file))
                if source.is_file():
                    matches.append(source)
        if not matches:
            metadata_path = Path(distribution._path) / "METADATA"
            if metadata_path.is_file():
                matches.append(metadata_path)
        collected.extend((str(source), destination) for source in sorted(set(matches)))
    return collected


datas = [
    # The sources that bridge_export.py joins into the standalone playback bridge.
    (str(SOURCE_ROOT / "beatneat" / "file_locations.py"), "beatneat"),
    (str(SOURCE_ROOT / "beatneat" / "loopback_http.py"), "beatneat"),
    (
        str(SOURCE_ROOT / "beatneat" / "automation" / "playback_bridge.py"),
        "beatneat/automation",
    ),
    (str(SOURCE_ROOT / "beatneat" / "assets"), "beatneat/assets"),
    (
        str(SOURCE_ROOT / "beatneat" / "db" / "migrations"),
        "beatneat/db/migrations",
    ),
    (str(PROJECT_ROOT / "LICENSE.md"), "."),
    (str(PROJECT_ROOT / "THIRD_PARTY_NOTICES.md"), "."),
    *license_data(),
]

analysis = Analysis(
    [str(SOURCE_ROOT / "beatneat" / "__main__.py")],
    pathex=[str(SOURCE_ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=[
        # Shipped Alembic scripts are data files, invisible to import discovery.
        "mp3_cleaner.db.compressed_text",
        "mp3_cleaner.db.review_spelling_index",
        "mp3_cleaner.db.migrations.atomic",
        "mp3_cleaner.db.migrations.versions",
        "mp3_cleaner.installer.ai_apps",
        *collect_submodules("keyring.backends"),
        # 0.7.95: the bundled SQLite (db/sqlite_library imports it by name at start).
        *collect_submodules("pysqlite3"),
        "logging.config",
        "sqlalchemy.dialects.sqlite",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "mypy", "ruff"],
    noarchive=False,
    optimize=1,
)
python_archive = PYZ(analysis.pure)


def build_executable(name: str, *, console: bool):
    return EXE(
        python_archive,
        analysis.scripts,
        [],
        exclude_binaries=True,
        name=name,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=console,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon=str(SOURCE_ROOT / "beatneat" / "assets" / "beatneat.ico"),
        version=str(PROJECT_ROOT / "packaging" / "windows" / "version_info.txt"),
    )


bundle = COLLECT(
    build_executable("BeatNeat Desktop", console=False),
    build_executable("beatneat", console=True),
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="BeatNeat",
)
