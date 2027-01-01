"""File comparison must not reuse the ordinary duplicates digest for legacy M4A."""

from sqlalchemy import text
from tests.unit.application.test_legacy_m4a_comparison import _legacy
from tests.unit.automation.test_changed_files import engine, song
from tests.unit.automation.test_changed_files import library as _fixture

from beatneat.application.file_checks import FileCheckMemory, check_version, identity_of
from beatneat.audio.mp4_writer import mp4_media_payload_digest
from beatneat.audio.synthetic_media import mp4_aac_bytes

library = _fixture


def test_no_false_sound_change_from_duplicates_only(library):
    path = song(library, "unbranded.m4a", data=_legacy())
    memory = FileCheckMemory(library.session_factory, may_store=True)
    assert memory.remember(
        str(path),
        "audio_payload",
        {"digest": mp4_media_payload_digest(path).hex()},
        identity_of(str(path)),
    )
    memory.flush()
    check = engine(library)
    assert check.run()["counts"] == {"audio_unknown": 1}


def test_separate_legacy_records_distinguish_titles_from_damaged_headers(library):
    path = song(library, "unbranded.m4a", data=_legacy())
    check = engine(library)
    assert check.run(remember=True)["counts"] == {"remembered": 1}
    with library.session_factory() as session:
        version = session.scalar(text("select audio_version from file_comparisons"))
    assert version and version != check_version("audio_payload", str(path))
    path.write_bytes(_legacy(title="Longer title here"))
    assert check.run()["counts"] == {"tags": 1}
    path.write_bytes(_legacy()[:150])
    assert check.run()["counts"] == {"sound_lost": 1}
    path.write_bytes(mp4_aac_bytes(title="New container"))
    assert check.run()["counts"] == {"different": 1}
    assert check.preview(use_filter="everything")["use_count"] == 0
