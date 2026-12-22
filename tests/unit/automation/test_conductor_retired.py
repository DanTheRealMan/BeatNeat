"""A missing MusicBrainz recording needs Review, not more lookup attempts."""

from tests.unit.automation.test_classical_review_apply import _preview
from tests.unit.automation.test_conductor_apply import _save
from tests.unit.automation.test_conductor_apply import approved as approved
from tests.unit.automation.test_conductor_fill import origin as origin
from tests.unit.automation.test_conductor_fill import page
from tests.unit.automation.test_conductor_fill import song as song
from tests.unit.automation.test_conductor_fill_reads import _no_media
from tests.unit.automation.test_conductor_research import OP
from tests.unit.automation.test_release_fill_batches import preview

from beatneat.application import conductor, provider_runtime
from beatneat.automation import release_fill
from beatneat.providers.http import ProviderHttpError

REASON = "MusicBrainz no longer has this recording. Check the song's identification in Review."


def _retire(service, monkeypatch, status):
    class Http:
        requests_per_second = 1.0
        calls = 0

        def request_json(self, request):
            self.calls += 1
            raise ProviderHttpError("Gone", status=status, retryable=False)

    http = Http()
    monkeypatch.setattr(provider_runtime, "musicbrainz_http_client", lambda *a, **kw: http)
    service.update_settings(
        {
            "online_lookup_enabled": True,
            "musicbrainz_enabled": True,
            "credit_model_work_lookups": "cached_only",
            "fill_missing_conductor": True,
        }
    )
    scope = {"whole_library": True}
    count = service.invoke(OP, scope)
    service.invoke(OP, dict(scope, confirmation_id=count["confirmation_id"]))
    assert http.calls == 1


def test_review_apply_counts_retired_songs_until_current_credit_arrives(approved, monkeypatch):
    service, seed = approved
    before = seed.source_path.read_bytes()
    _retire(service, monkeypatch, 404)
    report = _preview(service, seed)
    (row,) = report["conductors"]
    assert row["status"] == "retired" and row["reason"] == REASON
    assert not row["value"] and report["conductor_counts"]["retired"] == 1
    _save(service)
    updated = _preview(service, seed)
    assert updated["conductors"][0]["status"] == "ready"
    assert updated["conductor_counts"]["retired"] == 0
    assert seed.source_path.read_bytes() == before


def test_fill_counts_retired_without_stat_read_or_retry(song, monkeypatch):
    service, path, selection, save = song
    before = path.read_bytes()
    _retire(service, monkeypatch, 410)
    with monkeypatch.context() as patch:
        patch.setattr(release_fill, "_require_readable_song", _no_media)
        patch.setattr(conductor, "read_conductor", _no_media)
        report = preview(service, **selection)
    assert report["conductor_counts"]["retired"] == 1
    assert report["needs_research_count"] == report["write_count"] == 0
    assert "confirmation_id" not in report
    row = page(service, report, "left_out")["conductor"]
    assert row["status"] == "retired" and row["reason"] == REASON
    save()
    assert preview(service, **selection)["conductor_counts"]["ready"] == 1
    assert path.read_bytes() == before
