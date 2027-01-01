"""0.8.37 part AI: the AI research report and cover reading runs, with fake providers only.

A synthetic library (generic paths, no real file) with research runs: the runs pick the hard
tracks, send only the dossier, store each answer as it arrives, never send twice for one answer,
stop at the budgets, between tracks when asked, and at once when the key is refused. The stored
answers then show in Review's Why area and join research's evidence."""

from __future__ import annotations

import io
import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from beatneat.application import ai_evidence
from beatneat.application.ai_evidence import AiEvidenceUnavailable
from beatneat.application.ai_evidence_runs import (
    CoverReadingRun,
    ResearchReportRun,
    prepare_picture,
    readings_listing,
    reports_listing,
    spend_summary,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.ai_evidence import AiUsage
from beatneat.domain.assistant import AssistantError
from beatneat.domain.identification import CandidateProposal, EvidenceItem
from beatneat.providers.ai_evidence_clients import EvidenceAnswer

NOW = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)
ROOT = Path("M:/Music")


def _answer(artist: str = "Grateful Dead", title: str = "Dark Star", album: str = "Veneta"):
    return json.dumps(
        {
            "summary": "Found it.",
            "candidates": [
                {
                    "artist": artist,
                    "title": title,
                    "album": album,
                    "date": "1972-08-27",
                    "confidence": 0.8,
                    "sources": ["https://example.org/show"],
                }
            ],
            "not_found": False,
        }
    )


class FakeClient:
    """A provider that answers from a script and records what it was sent."""

    web_search = True

    def __init__(
        self,
        provider: str = "claude",
        *,
        text: str | None = None,
        usage: AiUsage | None = None,
        errors: dict[int, AssistantError] | None = None,
        cover_text: str | None = None,
    ) -> None:
        self.provider_id = provider
        self.model = "claude-opus-5-5" if provider == "claude" else "gemma4:26b"
        self.web_search = provider == "claude"
        self.text = text or _answer()
        self.usage = usage or AiUsage(input_tokens=10_000, output_tokens=2_000, web_searches=3)
        self.errors = errors or {}
        self.cover_text = cover_text or json.dumps(
            {"album_title": "Veneta", "artist": "Grateful Dead", "confidence": 0.9}
        )
        self.sent: list[str] = []
        self.pictures: list[bytes] = []

    def research(self, system: str, user: str, *, max_searches: int, is_cancelled=None):
        index = len(self.sent)
        self.sent.append(user)
        if index in self.errors:
            raise self.errors[index]
        return EvidenceAnswer(
            text=self.text,
            usage=self.usage,
            model=self.model,
            searched_urls=("https://example.org/show",) if self.web_search else (),
        )

    def read_cover(self, image: bytes, media_type: str, *, is_cancelled=None):
        self.pictures.append(image)
        assert media_type == "image/jpeg"
        return EvidenceAnswer(text=self.cover_text, usage=AiUsage(1_500, 80), model=self.model)


def _factory(client: FakeClient) -> Callable[[Any], FakeClient]:
    return lambda _feature: client


def _library(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _track(
    factory: SessionFactory,
    name: str,
    *,
    score: float | None,
    title: str = "Track 07",
    artist: str = "Grateful Dead",
    approved: bool = False,
) -> Path:
    path = ROOT / "Grateful Dead" / "1972-08-27 Veneta" / f"{name}.mp3"
    with factory() as session:
        inventory = InventoryRepository(session)
        record = inventory.upsert_discovered_file(
            path=path, size_bytes=1_000, modified_time_ns=2_000, status="ok"
        )
        inventory.mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title=title,
            artist=artist,
            album=None,
            album_artist=None,
            track_number=7,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=1972,
            date=None,
            genre=None,
            artwork_count=1,
            duration_seconds=581.0,
            bitrate=192000,
            sample_rate=44100,
            channels=2,
        )
        work = IdentificationWorkRepository(session)
        work.attach_fingerprint(
            inventory_record_id=record.id,
            fingerprint_payload=f"fingerprint-{name}",
            duration_seconds=581.0,
            generated_at=NOW,
        )
        run = work.begin_identification_run(
            inventory_record_id=record.id,
            resolver_version="test-resolver",
            scoring_policy_version="test-policy",
            now=NOW,
        )
        proposals: tuple[CandidateProposal, ...] = ()
        if score is not None:
            proposals = (
                CandidateProposal(
                    provider="musicbrainz-deep-research",
                    provider_recording_id="recording-1",
                    provider_release_id=None,
                    title="Dark Star",
                    artist="Grateful Dead",
                    album="Europe '72",
                    release_group_id=None,
                    release_date="1972-11-05",
                    original_release_date="1972-11-05",
                    edition=None,
                    source_url=None,
                    confidence_score=score,
                    rank=1,
                    query_summary="Deep Research used canonical recording data.",
                    retrieved_at=NOW,
                    evidence=(
                        EvidenceItem(
                            source="MusicBrainz",
                            kind="duration_integrity",
                            supports=False,
                            weight=0.3,
                            summary="The lengths differ by 3 minutes.",
                            source_url=None,
                            retrieved_at=NOW,
                        ),
                        EvidenceItem(
                            source="Backup copy",
                            kind="backup_tags",
                            supports=True,
                            weight=0.6,
                            summary="The copy at M:\\Backup\\Music\\Album\\07 Title.mp3 agrees.",
                            source_url=None,
                            retrieved_at=NOW,
                        ),
                    ),
                ),
            )
        IdentificationReviewRepository(session).replace_candidates(
            path, proposals, identification_run_id=run.id, review_required=bool(proposals)
        )
        work.finish_identification_run(
            run.id,
            status="completed",
            final_disposition="review_required" if proposals else "unresolved",
            summary="Deep Research finished.",
            now=NOW,
        )
        session.commit()
    if approved:
        with factory() as session:
            session.execute(
                ai_evidence.text(
                    "UPDATE inventory_records SET review_state = 'approved' WHERE path = :path"
                ),
                {"path": str(path)},
            )
            session.commit()
    return path


def _settings(**values: Any) -> UserSettings:
    return UserSettings(
        ai_research_report_provider="claude",
        ai_cover_reading_provider="claude",
        **values,
    )


def test_a_run_needs_its_provider_and_an_ollama_model(tmp_path: Path) -> None:
    factory = _library(tmp_path)
    with pytest.raises(AiEvidenceUnavailable, match="ai_research_report_provider"):
        ResearchReportRun(factory, UserSettings()).run()
    with pytest.raises(AiEvidenceUnavailable, match="ai_research_report_ollama_model"):
        ResearchReportRun(factory, UserSettings(ai_research_report_provider="ollama")).run()
    with pytest.raises(AiEvidenceUnavailable, match="ai_cover_reading_provider"):
        CoverReadingRun(factory, UserSettings()).run()


@pytest.mark.parametrize(
    ("run_type", "prefix"),
    [(ResearchReportRun, "ai_research_report"), (CoverReadingRun, "ai_cover_reading")],
)
def test_custom_evidence_requires_both_prices_or_local_free(
    tmp_path: Path,
    run_type,
    prefix: str,
) -> None:
    factory = _library(tmp_path)
    configuration = {
        f"{prefix}_provider": "openai_compatible",
        f"{prefix}_model": "custom-model",
        "assistant_endpoint_url": "https://example.test/v1",
        "ai_evidence_custom_input_price_usd": 1.25,
    }
    settings = UserSettings.model_validate(configuration)
    with pytest.raises(AiEvidenceUnavailable, match="input and output prices"):
        run_type(factory, settings).run()
    configuration["ai_evidence_custom_free"] = True
    with pytest.raises(AiEvidenceUnavailable, match="Only an endpoint on this computer"):
        run_type(factory, UserSettings.model_validate(configuration)).run()


@pytest.mark.parametrize(
    ("prices", "cost_usd"),
    [
        (
            {
                "ai_evidence_custom_input_price_usd": 1.25,
                "ai_evidence_custom_output_price_usd": 2.5,
            },
            0.015,
        ),
        ({"ai_evidence_custom_free": True, "ai_research_report_monthly_budget_usd": 0.0}, 0.0),
    ],
)
def test_custom_research_uses_entered_price_or_free_and_only_provides_hints(
    tmp_path: Path, prices: dict[str, object], cost_usd: float
) -> None:
    factory = _library(tmp_path)
    path = _track(factory, "01 Track", score=0.5)
    client = FakeClient("ollama", usage=AiUsage(input_tokens=10_000, output_tokens=1_000))
    settings = UserSettings.model_validate(
        {
            "ai_research_report_provider": "openai_compatible",
            "ai_research_report_model": "custom-model",
            "assistant_endpoint_url": "http://127.0.0.1:1234/v1",
            **prices,
        }
    )
    result = ResearchReportRun(factory, settings, client_factory=_factory(client)).run(
        paths=[str(path)]
    )
    assert result["answered"] == 1
    assert result["cost_usd"] == cost_usd
    assert result["items"][0]["lead"]["cited"] is False


def test_the_report_asks_about_hard_tracks_once_and_sends_no_path(tmp_path: Path) -> None:
    factory = _library(tmp_path)
    unresolved = _track(factory, "06 Track", score=None, title="", artist="")
    hard = _track(factory, "07 Track", score=0.52)
    _track(factory, "09 Track", score=0.97, title="Sugar Magnolia")  # confident
    _track(factory, "10 Track", score=0.40, title="China Cat", approved=True)  # settled
    lower = _track(factory, "11 Track", score=0.30, title="Bird Song")
    client = FakeClient()
    progress: list[tuple[int, int, str]] = []
    # By default: the hard tracks waiting in Review, the lowest score first.
    in_review = ResearchReportRun(factory, _settings(), client_factory=_factory(client))
    assert in_review.run(count_only=True)["selected"] == 2
    rows = ai_evidence.select_tracks(factory, _settings())
    assert [row.path for row in rows] == [str(lower), str(hard)]
    # With the tracks research found nothing for: those after the ones in Review.
    wider = _settings(ai_evidence_tracks="in_review_and_unresolved")
    rows = ai_evidence.select_tracks(factory, wider)
    assert [row.path for row in rows] == [str(lower), str(hard), str(unresolved)]
    ResearchReportRun(factory, wider, client_factory=_factory(client)).run(paths=[str(lower)])
    client.sent.clear()
    run = ResearchReportRun(factory, wider, client_factory=_factory(client), now=lambda: NOW)
    counted = run.run(count_only=True)
    assert counted["selected"] == 3 and counted["asked"] == 0 and client.sent == []
    assert counted["estimated_cost_ceiling_usd"] == 1.5  # three tracks at the $0.50 cap
    result = run.run(progress=lambda done, total, path: progress.append((done, total, path)))
    assert result["selected"] == 3 and result["asked"] == 2 and result["answered"] == 2
    assert result["cached"] == 1  # asked about above
    paths = [path for _done, _total, path in progress]
    assert paths == [str(lower), str(hard), str(unresolved), ""]
    assert progress[-1][:2] == (3, 3)
    # Opus 5.5: $0.04 + $0.04 + 3 searches = $0.11 a track.
    assert result["cost_usd"] == 0.22 and result["tokens"]["web_searches"] == 6
    sent = client.sent[0]
    assert "Title tag: Track 07" in sent and "Length: 9:41 (581 s)" in sent
    assert "The lengths differ by 3 minutes." in sent
    assert "M:" not in sent and "Backup" not in sent and "Veneta" not in sent
    # Answered tracks are never asked again; refresh asks again.
    again = ResearchReportRun(factory, _settings(), client_factory=_factory(client)).run()
    assert again["asked"] == 0 and again["cached"] == 2 and len(client.sent) == 2
    refreshed = ResearchReportRun(factory, _settings(), client_factory=_factory(client)).run(
        paths=[str(hard)], refresh=True
    )
    assert refreshed["asked"] == 1 and len(client.sent) == 3
    # The names go only when chosen.
    names = ResearchReportRun(
        factory,
        _settings(ai_research_report_sends="tags_and_names"),
        client_factory=_factory(client),
    ).run(paths=[str(hard)])
    assert names["asked"] == 1
    assert (
        "File name: 07 Track" in client.sent[-1] and "Folder: 1972-08-27 Veneta" in client.sent[-1]
    )
    assert "M:" not in client.sent[-1]


def test_openai_research_checks_the_budget_before_building_a_client(tmp_path: Path) -> None:
    factory = _library(tmp_path)
    _track(factory, "01 Track", score=0.5, title="Song")
    client = FakeClient()
    settings = UserSettings(
        ai_research_report_provider="openai",
        ai_research_report_monthly_budget_usd=0.0,
    )
    result = ResearchReportRun(factory, settings, client_factory=_factory(client)).run()
    assert result["asked"] == 0
    assert result["stop_reason"] == "budget_month"
    assert not client.sent


@pytest.mark.parametrize("cap", ["track", "run", "monthly"])
def test_grok_refuses_when_any_budget_cannot_cover_the_request(tmp_path: Path, cap: str) -> None:
    factory = _library(tmp_path)
    _track(factory, "01 Track", score=0.5)
    settings = UserSettings.model_validate(
        {"ai_research_report_provider": "xai", f"ai_research_report_{cap}_budget_usd": 0.01}
    )

    def unexpected_client(_feature):
        pytest.fail("A provider was opened before the budget check")

    result = ResearchReportRun(factory, settings, client_factory=unexpected_client).run()
    assert result["asked"] == 0
    assert (
        result["stop_reason"]
        == {"track": "budget_item", "run": "budget_run", "monthly": "budget_month"}[cap]
    )


@pytest.mark.parametrize(
    ("cost", "run_limit", "month_limit", "stop_reason", "requests"),
    [
        (550_000, 5.0, 20.0, "budget_item", 1),
        (250_000, 0.5, 20.0, "budget_run", 2),
        (400_000, 5.0, 0.7, "budget_month", 2),
    ],
)
def test_grok_records_reported_spend_and_stops_at_each_limit(
    tmp_path: Path, cost: int, run_limit: float, month_limit: float, stop_reason: str, requests: int
) -> None:
    factory = _library(tmp_path)
    for index in range(3):
        _track(factory, f"0{index} Track", score=0.5, title=f"Song {index}")

    class Grok(FakeClient):
        def research(self, system, user, *, max_searches, is_cancelled=None):
            self.sent.append(user)
            return EvidenceAnswer(
                text=self.text,
                usage=AiUsage(input_tokens=10, output_tokens=10, web_searches=2),
                model="grok-4.7",
                searched_urls=("https://example.org/show",),
                billed_cost_microusd=cost,
            )

    client = Grok()
    settings = UserSettings(
        ai_research_report_provider="xai",
        ai_research_report_run_budget_usd=run_limit,
        ai_research_report_monthly_budget_usd=month_limit,
    )
    result = ResearchReportRun(
        factory, settings, client_factory=_factory(client), now=lambda: NOW
    ).run()
    assert len(client.sent) == result["asked"] == requests
    assert result["stop_reason"] == stop_reason
    assert result["tokens"]["web_searches"] == 2 * requests
    spent = spend_summary(factory, settings, now=lambda: NOW)["features"]["research_report"]
    assert spent["requests"] == requests
    assert spent["cost_usd"] == (cost * requests) / 1_000_000


def test_the_budgets_stop_a_run_before_a_track_they_cannot_cover(tmp_path: Path) -> None:
    factory = _library(tmp_path)
    for index in range(4):
        _track(factory, f"0{index} Track", score=0.5, title=f"Song {index}")
    client = FakeClient()
    run = ResearchReportRun(
        factory,
        _settings(
            ai_research_report_track_budget_usd=0.1,
            ai_research_report_run_budget_usd=0.25,
        ),
        client_factory=_factory(client),
        now=lambda: NOW,
    )
    result = run.run()
    # $0.11 a track: after two ($0.22) the run's $0.25 cannot cover another $0.10 cap.
    assert result["asked"] == 2 and result["stop_reason"] == "budget_run"
    assert result["over_item_cap"] == 2 and result["cancelled"] is False
    assert "run's budget" in result["message"]
    month = ResearchReportRun(
        factory,
        _settings(
            ai_research_report_track_budget_usd=0.1,
            ai_research_report_monthly_budget_usd=0.3,
        ),
        client_factory=_factory(client),
        now=lambda: NOW,
    ).run()
    assert month["asked"] == 0 and month["stop_reason"] == "budget_month"
    # The summary reads the month of the runs' clock (not today's, which may be a later month).
    spend = spend_summary(factory, _settings(), now=lambda: NOW)
    assert spend["features"]["research_report"]["cost_usd"] == 0.22
    assert spend["features"]["research_report"]["requests"] == 2
    # A local model is never limited by a budget.
    local = FakeClient("ollama", usage=AiUsage(input_tokens=500, output_tokens=100))
    free = ResearchReportRun(
        factory,
        UserSettings(
            ai_research_report_provider="ollama",
            ai_research_report_ollama_model="qwen3:30b-a3b",
            ai_research_report_monthly_budget_usd=0.0,
        ),
        client_factory=_factory(local),
    ).run()
    assert free["asked"] == 4 and free["cost_usd"] == 0.0 and free["stop_reason"] is None


def test_a_run_stops_between_tracks_and_continue_sends_only_the_rest(tmp_path: Path) -> None:
    factory = _library(tmp_path)
    for index in range(3):
        _track(factory, f"0{index} Track", score=0.5, title=f"Song {index}")
    client = FakeClient()
    asked: list[int] = []

    def stop_after_one() -> bool:
        return len(client.sent) >= 1

    first = ResearchReportRun(factory, _settings(), client_factory=_factory(client)).run(
        is_cancelled=stop_after_one,
        progress=lambda done, total, _path: asked.append(done),
    )
    assert first["cancelled"] is True and first["asked"] == 1
    resumed = ResearchReportRun(factory, _settings(), client_factory=_factory(client)).run()
    assert resumed["cached"] == 1 and resumed["asked"] == 2 and len(client.sent) == 3


def test_a_refused_key_ends_the_run_and_a_busy_provider_is_asked_again_later(
    tmp_path: Path,
) -> None:
    factory = _library(tmp_path)
    for index in range(3):
        _track(factory, f"0{index} Track", score=0.5, title=f"Song {index}")
    busy = FakeClient(errors={0: AssistantError("busy", "Claude is busy.")})
    result = ResearchReportRun(factory, _settings(), client_factory=_factory(busy)).run()
    assert result["failed"] == 1 and result["answered"] == 2 and result["stop_reason"] is None
    retry = ResearchReportRun(factory, _settings(), client_factory=_factory(busy)).run()
    assert retry["asked"] == 1 and retry["cached"] == 2
    refused = FakeClient(errors={0: AssistantError("key_refused", "Claude refused the key.")})
    stopped = ResearchReportRun(factory, _settings(), client_factory=_factory(refused)).run(
        refresh=True
    )
    assert stopped["stop_reason"] == "provider_key_refused" and stopped["asked"] == 1


def test_three_failures_in_a_row_end_the_run(tmp_path: Path) -> None:
    factory = _library(tmp_path)
    for index in range(5):
        _track(factory, f"0{index} Track", score=0.5, title=f"Song {index}")
    silent = AssistantError("network", "Ollama could not be reached.")
    loading = FakeClient("ollama", errors={0: silent, 1: silent, 2: silent})
    settings = UserSettings(
        ai_research_report_provider="ollama", ai_research_report_ollama_model="gemma4:26b"
    )
    result = ResearchReportRun(factory, settings, client_factory=_factory(loading)).run()
    assert result["stop_reason"] == "provider_unavailable" and result["failed"] == 3
    assert "Continue tries again" in result["message"] and len(loading.sent) == 3
    # Continue asks the failed tracks again (the model has loaded meanwhile).
    resumed = ResearchReportRun(factory, settings, client_factory=_factory(loading)).run()
    assert resumed["answered"] == 5 and resumed["stop_reason"] is None


def _png(color: tuple[int, int, int], size: int = 1600) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (size, size), color).save(buffer, format="PNG")
    return buffer.getvalue()


def test_cover_reading_reads_each_picture_once(tmp_path: Path) -> None:
    factory = _library(tmp_path)
    paths = [_track(factory, f"0{index} Track", score=0.5, title=f"S{index}") for index in range(4)]
    pictures = {
        str(paths[0]): (_png((200, 0, 0)), "image/png"),
        str(paths[1]): (_png((200, 0, 0)), "image/png"),  # the same cover
        str(paths[2]): None,  # no picture
        str(paths[3]): (b"not a picture", "image/jpeg"),
    }
    client = FakeClient()
    run = CoverReadingRun(
        factory,
        _settings(),
        client_factory=_factory(client),
        picture_reader=lambda path: pictures[path],
        now=lambda: NOW,
    )
    result = run.run()
    assert result["asked"] == 1 and result["cached"] == 1 and result["skipped"] == 2
    assert {item["outcome"] for item in result["items"]} >= {"no_picture", "picture_unreadable"}
    sent = Image.open(io.BytesIO(client.pictures[0]))
    assert sent.format == "JPEG" and max(sent.size) == 1024
    again = CoverReadingRun(
        factory,
        _settings(),
        client_factory=_factory(client),
        picture_reader=lambda path: pictures[path],
    ).run()
    assert again["asked"] == 0 and len(client.pictures) == 1
    listing = readings_listing(
        factory, _settings(), [str(paths[0])], picture_reader=lambda path: pictures[path]
    )
    assert listing["tracks"][0]["readings"][0]["reading"]["album_title"] == "Veneta"
    assert prepare_picture(b"junk") is None


def test_stored_answers_show_in_review_and_join_research(tmp_path: Path) -> None:
    factory = _library(tmp_path)
    path = _track(factory, "07 Track", score=0.52)
    client = FakeClient(text=_answer(album="Veneta"))
    ResearchReportRun(factory, _settings(), client_factory=_factory(client)).run()
    picture = _png((0, 0, 200), size=300)
    CoverReadingRun(
        factory,
        _settings(),
        client_factory=_factory(client),
        picture_reader=lambda _path: (picture, "image/png"),
    ).run()
    rows = ai_evidence.select_tracks(factory, _settings(), paths=[str(path)])
    evidence = ai_evidence.track_evidence(
        factory,
        inventory_record_id=rows[0].inventory_record_id,
        image_sha256=ai_evidence.picture_digest(picture),
    )
    assert evidence.report is not None and evidence.reading is not None
    shown = ai_evidence.why_sources(
        evidence, {"title": "Dark Star", "artist": "Grateful Dead", "album": "Europe '72"}
    )
    assert [source.name for source in shown] == ["AI research report", "Cover image reading"]
    assert [source.verdict for source in shown] == ["disagrees", "disagrees"]
    assert "Sources: https://example.org/show" in shown[0].detail
    agreeing = ai_evidence.why_sources(
        evidence, {"title": "Dark Star", "artist": "Grateful Dead", "album": "Veneta"}
    )
    assert [source.verdict for source in agreeing] == ["agrees", "agrees"]
    suggestions = ai_evidence.suggestions(evidence)
    assert [(s.kind, s.scope, s.album) for s in suggestions] == [
        ("ai_research_report", "release", "Veneta"),
        ("ai_cover_reading", "release", "Veneta"),
    ]
    listing = reports_listing(factory, _settings(), [str(path)])
    report = listing["tracks"][0]["reports"][0]
    assert report["status"] == "answered" and "Title tag: Track 07" in report["sent"]
    # Research reads them back (the database only) with the setting on: by the path, the report
    # (the reading needs the cover facts' picture, which this library has not read).
    source = ai_evidence.research_source(factory, _settings())
    assert source is not None
    found = source.suggestions(str(path))
    assert [item.kind for item in found] == ["ai_research_report"]
    assert source.suggestions(str(ROOT / "not in the library.mp3")) == []
    assert ai_evidence.research_source(factory, _settings(ai_evidence_in_research="off")) is None
    # Research's hard-track step: with every other source off, the stored answers alone make it,
    # and a proposal under the threshold gets their evidence (its values and score unchanged).
    from beatneat.application.hard_track_runtime import build_hard_track_evidence

    step = build_hard_track_evidence(_settings(), factory, now=lambda: NOW)
    assert step is not None
    with factory() as session:
        inventory = InventoryRepository(session).get_by_path(path)
        proposals = tuple(
            IdentificationReviewRepository(session).list_current_candidates(path, limit=5)
        )
    lead = CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id=None,
        provider_release_id=None,
        title=proposals[0].title,
        artist=proposals[0].artist,
        album=proposals[0].album,
        release_group_id=None,
        release_date=None,
        original_release_date=None,
        edition=None,
        source_url=None,
        confidence_score=0.52,
        rank=1,
        query_summary="Deep Research used canonical recording data.",
        retrieved_at=NOW,
        evidence=(),
    )
    annotated = step(inventory, (lead,))
    assert annotated[0].confidence_score == 0.52 and annotated[0].album == "Europe '72"
    kinds = {item.kind: item for item in annotated[0].evidence}
    assert kinds["ai_research_report"].supports is False  # it names another album
    assert "Veneta" in kinds["ai_research_report"].summary
    (tmp_path / "empty").mkdir()
    empty = _library(tmp_path / "empty")
    assert build_hard_track_evidence(_settings(), empty) is None  # no answer stored yet


def test_an_uncited_local_answer_is_shown_but_never_counted(tmp_path: Path) -> None:
    factory = _library(tmp_path)
    path = _track(factory, "07 Track", score=0.52)
    local = FakeClient("ollama", text=_answer(album="Europe '72"))
    settings = UserSettings(
        ai_research_report_provider="ollama", ai_research_report_ollama_model="qwen3:30b-a3b"
    )
    ResearchReportRun(factory, settings, client_factory=_factory(local)).run()
    rows = ai_evidence.select_tracks(factory, settings, paths=[str(path)])
    evidence = ai_evidence.track_evidence(factory, inventory_record_id=rows[0].inventory_record_id)
    assert evidence.report is not None
    # A local model searched nothing, so its named sources are dropped and the answer is uncited.
    lead = evidence.report.candidates[0]
    assert lead.sources == () and lead.dropped_sources == 1 and not lead.cited
    # Review shows it as a hint (never "agrees", even when it repeats research's proposal) ...
    shown = ai_evidence.why_sources(
        evidence, {"title": "Dark Star", "artist": "Grateful Dead", "album": "Europe '72"}
    )
    assert shown[0].verdict == "none" and "cites no source" in shown[0].detail
    # ... and research never counts it.
    assert ai_evidence.suggestions(evidence) == []


def test_common_limit_counts_reports_before_cover_reading(tmp_path: Path) -> None:
    factory = _library(tmp_path)
    _track(factory, "Track", score=0.5, title="Song")
    settings = _settings(
        ai_evidence_monthly_ceiling_usd=0.15,
        ai_research_report_track_budget_usd=0.1,
    )
    client = FakeClient()
    run = ResearchReportRun(factory, settings, client_factory=_factory(client), now=lambda: NOW)
    assert run.run()["asked"] == 1
    summary = spend_summary(factory, settings, now=lambda: NOW)
    assert summary["combined"]["month_left_usd"] == 0.04
    result = CoverReadingRun(
        factory,
        settings,
        client_factory=lambda _: pytest.fail("paid call above ceiling"),
        picture_reader=lambda _: (_png((0, 0, 0), size=100), "image/png"),
        now=lambda: NOW,
    ).run()
    assert result["stop_reason"] == "budget_combined"
    assert result["asked"] == 0
    next_month = NOW.replace(year=NOW.year + 1)
    assert (
        spend_summary(factory, settings, now=lambda: next_month)["combined"]["month_left_usd"]
        == 0.15
    )


@pytest.mark.parametrize("provider", ["claude", "xai"])
def test_a_saved_zero_blocks_an_older_run_even_with_individual_room(tmp_path, provider):
    from beatneat.db.settings_repository import UserSettingsRepository

    factory = _library(tmp_path)
    _track(factory, "Track", score=0.5, title="Song")
    prior = UserSettings(ai_research_report_provider=provider)
    run = ResearchReportRun(factory, prior, client_factory=lambda _: pytest.fail("paid call"))
    with factory.begin() as session:
        UserSettingsRepository(session).save(UserSettings(ai_evidence_monthly_ceiling_usd=0.0))
    assert run.run()["stop_reason"] == "budget_combined"


def test_two_paid_runs_cannot_both_spend_the_same_balance(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    factory = _library(tmp_path)
    _track(factory, "Track", score=0.5, title="Song")
    settings = _settings(
        ai_evidence_monthly_ceiling_usd=0.15, ai_research_report_track_budget_usd=0.1
    )
    entered, finish, competing = Event(), Event(), Event()

    class Waiting(FakeClient):
        def research(self, *args, **kwargs):
            entered.set()
            assert finish.wait(5)
            return super().research(*args, **kwargs)

    def run(client):
        return ResearchReportRun(
            factory, settings, client_factory=_factory(client), now=lambda: NOW
        ).run(refresh=True)

    class Another(FakeClient):
        def research(self, *args, **kwargs):
            competing.set()
            return super().research(*args, **kwargs)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(run, Waiting())
        try:
            assert entered.wait(5)
            second = pool.submit(run, Another())
            assert not competing.wait(0.2)
        finally:
            finish.set()
        assert first.result(timeout=5)["asked"] == 1
        assert second.result(timeout=5)["stop_reason"] == "budget_combined"
