"""Fill adds the orchestra and soloists of one approved recording to empty fields only."""

from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import mutagen
import pytest
from mutagen.id3 import ID3, IPLS, TIPL, TMOO
from tests.unit.application.test_disc_titles import RECORDING, approve
from tests.unit.audio.test_conductor import _FORMATS
from tests.unit.audio.test_sort_names import _source
from tests.unit.automation.test_classical_review_apply import _execute, _preview
from tests.unit.automation.test_release_fill_batches import apply, preview
from tests.unit.providers.test_musicbrainz_classical_credits import orchestra, player, work_by
from tests.unit.providers.test_musicbrainz_performance_roles import (
    _SECOND_ARTIST,
    _conductor,
    _work,
    cache_performance,
)

from beatneat.application import uat_seed
from beatneat.audio.classical_credits import read_credit
from beatneat.audio.media import media_audio_payload_digest
from beatneat.automation import tag_editor_batches as batches
from beatneat.automation.service import AutomationService
from beatneat.db.repositories import ProviderCacheRepository

_PEOPLE = [["producer", "Sunrise"], ["engineer", "Twilight"]]
_BAND = "Lumen Harbor Orchestra"
_SOLO = ("Ana Vale (violin)", "Ben Ode (soprano vocals)")
_RELATIONS = [
    _work(),
    _conductor(),
    orchestra(),
    player("instrument", "violin"),
    player("vocal", "soprano vocals", artist_id=_SECOND_ARTIST, name="Ben Ode"),
]


def _write_fixture(path: Path, native: str) -> None:
    version = 4 if native == "id3v24" else 3
    _source(path, version=version)
    if native.startswith("id3"):
        tags = ID3(path, translate=False)
        if version == 4:
            # Keep the file at 2.4 through the earlier, unrelated Review Apply.
            tags.add(TMOO(encoding=3, text=["Calm"]))
            tags.add(TIPL(encoding=3, people=_PEOPLE))
        else:
            tags.add(IPLS(encoding=1, people=_PEOPLE))
        tags.save(path, v2_version=version)


def _finished(tmp_path: Path, monkeypatch, suffix: str, native: str):
    fmt = suffix.removeprefix(".")
    monkeypatch.setitem(uat_seed._SYNTHETIC_WRITERS, fmt, lambda path: _write_fixture(path, native))
    seeded = uat_seed.seed_synthetic_uat(tmp_path / "beatneat-uat-credits", media_format=fmt)
    return seeded


@pytest.mark.parametrize(("suffix", "native"), _FORMATS)
def test_confirmed_fill_adds_both_credits_once_and_undo_restores_exact_bytes(
    tmp_path: Path, monkeypatch, suffix: str, native: str
) -> None:
    seeded = _finished(tmp_path, monkeypatch, suffix, native)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        approve(service, seeded)
        path = Path(_execute(service, seeded, _preview(service, seeded))["target_path"])
        before = path.read_bytes()
        audio = media_audio_payload_digest(path)
        with service.session_factory.begin() as session:
            cache_performance(
                ProviderCacheRepository(session),
                RECORDING,
                now=datetime.now(UTC),
                relations=_RELATIONS,
            )
        service.update_settings({"fill_missing_orchestra": True, "fill_missing_soloists": True})
        proposed = preview(service, whole_library=True)
        soloists = native != "id3v23"
        expected = {"orchestra": 1, **({"soloists": 1} if soloists else {})}
        assert proposed["fields_changed"] == expected, proposed["left_out"]
        assert "conductor_counts" not in proposed
        assert proposed["orchestra_counts"]["ready"] == proposed["orchestra_counts"]["manual"] == 1
        assert proposed["soloist_counts"]["ready" if soloists else "id3v23"] == 1
        (item,) = proposed["items"]
        assert item["orchestra"]["recording_id"] == RECORDING
        assert item["notes"]["orchestra"] == item["orchestra"]["reason"]
        changes = {change["field"]: change["after"] for change in item["changes"]}
        assert changes.pop("orchestra") == [_BAND]
        assert changes == ({"soloists": list(_SOLO)} if soloists else {})
        if not soloists:
            assert "ID3v2.3" in item["soloists"]["reason"]
        assert path.read_bytes() == before

        result = apply(service, proposed)
        assert result["written"] == 1, result["left_out"]
        assert Path(item["backup_path"]).read_bytes() == before
        assert read_credit("orchestra", path).values == (_BAND,)
        assert read_credit("soloists", path).values == (_SOLO if soloists else ())
        assert media_audio_payload_digest(path) == audio
        if native.startswith("id3"):
            tags = ID3(path, translate=False)
            assert tags["TXXX:ORCHESTRA"].text == [_BAND]
            assert tags.version[1] == (4 if soloists else 3)
            assert tags["TIPL" if soloists else "IPLS"].people == _PEOPLE
            assert "TPE3" not in tags
        elif native == "vorbis":
            assert mutagen.File(path)["PERFORMER"] == list(_SOLO)
        again = preview(service, whole_library=True)
        assert again["write_count"] == 0 and "confirmation_id" not in again
        assert again["orchestra_counts"]["present"] == 1
        restored = service.invoke(batches.TAG_UNDO, {"operation_id": result["operation_id"]})
        assert restored["restored_count"] == 1
        assert path.read_bytes() == before


def test_only_songs_i_approved_myself_skips_a_proven_full_auto_approval(tmp_path) -> None:
    seed = uat_seed.seed_synthetic_uat(tmp_path / "beatneat-uat-credits-auto")
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.approve(seed.source_path, seed.candidate_id, decision_origin="full_auto")
        path = Path(_execute(service, seed, _preview(service, seed))["target_path"])
        before = path.read_bytes()
        with service.session_factory.begin() as session:
            cache_performance(
                ProviderCacheRepository(session),
                RECORDING,
                now=datetime.now(UTC),
                relations=_RELATIONS,
            )
        service.update_settings({"fill_missing_orchestra": True})
        report = preview(service, whole_library=True, conductor_only_manual=True)
        assert report["conductor_only_manual"] is True
        counts = report["orchestra_counts"]
        assert counts["manual"] == counts["ready"] == 0
        assert counts["excluded"] + counts["unproven"] == 1
        assert report["write_count"] == 0
        assert path.read_bytes() == before


def test_disabled_credits_leave_previews_and_documents_unchanged(tmp_path) -> None:
    seed = uat_seed.seed_synthetic_uat(tmp_path / "beatneat-uat-credits-off")
    with closing(AutomationService.open(seed.app_paths)) as service:
        approve(service, seed)
        _execute(service, seed, _preview(service, seed))
        with service.session_factory.begin() as session:
            cache_performance(
                ProviderCacheRepository(session),
                RECORDING,
                now=datetime.now(UTC),
                relations=_RELATIONS,
            )
        service.update_settings({"fill_missing_conductor": True})
        report = preview(service, whole_library=True)
        assert report["fields_changed"] == {"conductor": 1}
        assert "orchestra_counts" not in report and "soloist_counts" not in report
        assert "orchestra" not in report["items"][0]


_POP = [
    _work(),
    player("vocal", "lead vocals"),
    player("instrument", "guitar", artist_id=_SECOND_ARTIST, name="Ben Ode"),
]


@pytest.mark.parametrize(
    ("relations", "settings", "added"),
    [
        (_POP, {}, None),
        (_POP[1:], {}, None),
        ([_work(), orchestra(), player("instrument", "violin")], {}, ("Ana Vale (violin)",)),
        (
            [_work(), _conductor(), player("vocal", "soprano vocals")],
            {},
            ("Ana Vale (soprano vocals)",),
        ),
        (
            [work_by("Ludwig van Beethoven"), player("instrument", "piano")],
            {},
            ("Ana Vale (piano)",),
        ),
        (
            _POP,
            {"credit_model_composer_names": "A. North"},
            ("Ana Vale (lead vocals)", "Ben Ode (guitar)"),
        ),
    ],
    ids=["pop", "pop-without-work", "concerto", "conducted", "sonata", "own-composer"],
)
def test_soloists_reach_only_classical_recordings(
    tmp_path: Path, monkeypatch, relations, settings, added
) -> None:
    seeded = _finished(tmp_path, monkeypatch, ".flac", "vorbis")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        approve(service, seeded)
        path = Path(_execute(service, seeded, _preview(service, seeded))["target_path"])
        with service.session_factory.begin() as session:
            cache_performance(
                ProviderCacheRepository(session),
                RECORDING,
                now=datetime.now(UTC),
                relations=relations,
            )
        service.update_settings({"fill_missing_soloists": True, **settings})
        proposed = preview(service, whole_library=True)
        counts = proposed["soloist_counts"]
        if added is None:
            assert counts["not_classical"] == 1 and counts["ready"] == 0
            assert proposed["write_count"] == 0 and "confirmation_id" not in proposed
            return
        assert counts["ready"] == 1 and counts["not_classical"] == 0
        (item,) = proposed["items"]
        assert item["soloists"]["values"] == list(added)
        assert apply(service, proposed)["written"] == 1
        assert read_credit("soloists", path).values == added


def test_an_id3v23_mp3_says_why_before_asking_for_research(tmp_path: Path) -> None:
    seed = uat_seed.seed_synthetic_uat(tmp_path / "beatneat-uat-credits-v23")
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.approve(seed.source_path, seed.candidate_id)
        path = Path(_execute(service, seed, _preview(service, seed))["target_path"])
        assert ID3(path).version[1] == 3
        service.update_settings({"fill_missing_orchestra": True, "fill_missing_soloists": True})
        proposed = preview(service, whole_library=True)
        assert proposed["soloist_counts"]["id3v23"] == 1
        assert proposed["soloist_counts"]["needs_research"] == 0
        # The orchestra fits ID3v2.3, so it still needs the research.
        assert proposed["orchestra_counts"]["needs_research"] == 1
