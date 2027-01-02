"""Release corroboration is separate from the persisted Review proposal."""

from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest

from beatneat.application.settings_profile import (
    V0860_PROFILE_FIELDS,
    V0861_PROFILE_FIELDS,
    V0862_PROFILE_FIELDS,
    V0863_PROFILE_FIELDS,
    V0864_PROFILE_FIELDS,
    V0865_PLEX_FOLLOWUP_PROFILE_FIELDS,
    V0910_PROFILE_FIELDS,
    V09100_PROFILE_FIELDS,
    V0911_PROFILE_FIELDS,
    V0913_PROFILE_FIELDS,
    V0920_PROFILE_FIELDS,
    V0940_PROFILE_FIELDS,
    V0950_PROFILE_FIELDS,
    V0960_PROFILE_FIELDS,
    V0980_PROFILE_FIELDS,
    V0990_PROFILE_FIELDS,
    SettingsProfileService,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.models import IdentificationCandidateModel
from beatneat.providers.wikidata import WikidataReleaseCorroboration

OPERATION = "review.release_corroboration.get"


def test_read_only_release_lookup_has_a_specific_reason(tmp_path: Path) -> None:
    with closing(AutomationService.open(AppPaths.from_base(tmp_path))) as service:
        service.derived_writes_gate = lambda: False
        outcome = service.invoke(OPERATION, {"candidate_id": "synthetic-candidate"})
        assert outcome["status"] == "read_only"
        assert "save the lookup's cache" in outcome["reason"]


def test_profiles_carry_the_setting_from_v103(tmp_path: Path) -> None:
    current = UserSettings(wikidata_release_corroboration_enabled=False)
    profiles = SettingsProfileService()
    path = tmp_path / "settings.json"
    document = profiles.portable_document(UserSettings())
    assert document["settings"]["wikidata_release_corroboration_enabled"] is True
    profiles.export(UserSettings(), path)
    preview = profiles.preview_import(path, current)
    assert preview.settings.wikidata_release_corroboration_enabled
    # A v102 profile (0.8.59) predates it: this computer keeps its own choice.
    document["schema"] = "mp3-cleaner-settings-profile-v102"
    for field in (
        V0860_PROFILE_FIELDS
        | V0861_PROFILE_FIELDS
        | V0862_PROFILE_FIELDS
        | V0863_PROFILE_FIELDS
        | V0864_PROFILE_FIELDS
        | V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | V0910_PROFILE_FIELDS
        | V0920_PROFILE_FIELDS
        | V0940_PROFILE_FIELDS
        | V0950_PROFILE_FIELDS
        | V0960_PROFILE_FIELDS
        | V0980_PROFILE_FIELDS
        | V0990_PROFILE_FIELDS
        | V09100_PROFILE_FIELDS
        | V0911_PROFILE_FIELDS
        | V0913_PROFILE_FIELDS
    ):
        document["settings"].pop(field)
    older = profiles.preview_document(document, current)
    assert not older.settings.wikidata_release_corroboration_enabled


def test_explicit_review_lookup_respects_both_switches_and_preserves_proposal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-review")
    service = AutomationService.open(AppPaths.from_base(seeded.root))
    try:
        candidate_id = service.get_review_why(path=seeded.source_path)["candidate_id"]
        assert service.invoke(OPERATION, {"candidate_id": candidate_id})["status"] == "disabled"
        service.update_settings({"online_lookup_enabled": True})
        assert service.invoke(OPERATION, {"candidate_id": candidate_id})["status"] == "musicbrainz"
        with service.session_factory.begin() as session:
            candidate = session.get(IdentificationCandidateModel, candidate_id)
            assert candidate is not None
            candidate.provider_release_id = None
            candidate.release_group_id = None
            candidate.album = "Example Record"
            candidate.album_artist = "An Example Band"
        before = service.get_dossier(candidate_id)
        calls = []

        class Gateway:
            def corroborate_release(self, *, title, artist, is_cancelled):
                calls.append((title, artist))
                return WikidataReleaseCorroboration(
                    "Q100",
                    title,
                    artist,
                    "Q100$00000000-0000-4000-8000-000000000001",
                    ("https://www.wikidata.org/wiki/Q200",),
                    datetime(2026, 8, 8, tzinfo=UTC),
                )

        monkeypatch.setattr(
            "beatneat.application.release_corroboration.create_wikidata_gateway",
            lambda *args, **kwargs: Gateway(),
        )
        args = {"candidate_id": candidate_id}
        service.update_settings({"wikidata_release_corroboration_enabled": False})
        assert service.invoke(OPERATION, args)["status"] == "disabled"
        assert calls == []
        assert service.get_dossier(candidate_id) == before
        service.update_settings({"wikidata_release_corroboration_enabled": True})
        result = service.invoke(OPERATION, args)
        assert calls == [("Example Record", "An Example Band")]
        assert result["status"] == "matched"
        assert result["source_urls"] == ["https://www.wikidata.org/wiki/Q200"]
        assert result["statement_url"].startswith("https://www.wikidata.org/wiki/Q100#")
        assert service.get_dossier(candidate_id) == before
    finally:
        service.close()
