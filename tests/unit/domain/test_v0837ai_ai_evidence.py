"""0.8.37 part AI: the AI evidence's shared rules (prices, budgets, the dossier, the parsers)."""

from __future__ import annotations

import json

import pytest

from beatneat.domain import ai_evidence as ai
from beatneat.domain.ai_evidence import (
    AiUsage,
    Budget,
    CoverReading,
    DossierProposal,
    DossierTrack,
    ReportCandidate,
    Spend,
)

TRACK = DossierTrack(
    artist="Grateful Dead",
    title="Track 07",
    album="",
    year="1972",
    duration_seconds=581.4,
    track_number=7,
    file_name="07 Dark Star",
    folders=("1972-08-27 Veneta", "Grateful Dead"),
    proposals=(DossierProposal("Grateful Dead", "Dark Star", "Europe '72", "1972-11", 0.52),),
    evidence=(
        "MusicBrainz (contradicts): the lengths differ by 3 minutes.",
        "Backup (supports): the copy at M:\\Music\\Artist\\Album\\07 Title.mp3 has the same tags.",
    ),
)


def test_the_cost_of_a_request_follows_the_price_list_and_never_rounds_down() -> None:
    usage = AiUsage(input_tokens=10_000, output_tokens=2_000, web_searches=3)
    # Opus 5.5: 10,000 x $4 + 2,000 x $20 per million = $0.04 + $0.04, plus 3 x $0.01.
    assert ai.cost_microusd("claude", "claude-opus-5-5", usage) == 110_000
    assert ai.cost_microusd("claude", "claude-sonnet-5-5", usage) == 70_000
    # Haiku 5.5 bills a prompt over 100,000 tokens at the long rates.
    long = AiUsage(input_tokens=120_000, output_tokens=1_000)
    assert ai.cost_microusd("claude", "claude-haiku-5-5", long) == 120_000 * 0.5 + 1_000 * 2.5
    # Cache writes cost 1.25 x the input price, reads the cache price.
    cached = AiUsage(cache_creation_input_tokens=1_000, cache_read_input_tokens=10_000)
    assert ai.cost_microusd("claude", "claude-opus-5-5", cached) == 5_000 + 2_000
    # A fraction of a micro-dollar is rounded up; a local model costs nothing.
    assert ai.cost_microusd("claude", "claude-haiku-5-5", AiUsage(input_tokens=1)) == 1
    assert ai.cost_microusd("ollama", "gemma4:26b", usage) == 0
    # An unknown model is priced as the most expensive listed one.
    assert ai.cost_microusd("claude", "claude-future", usage) == 110_000
    assert ai.dollars(110_000) == "$0.11" and ai.dollars(1_234) == "$0.0012"
    assert ai.dollars(42) == "under $0.0001" and ai.dollars(0) == "$0.00"
    assert ai.to_microusd(0.5) == 500_000


def test_a_paid_request_starts_only_while_both_budgets_cover_the_item_cap() -> None:
    budget = Budget(run=1_000_000, month=5_000_000, item=500_000)
    assert ai.budget_refusal(budget, Spend(run=0, month=0), paid=True) is None
    assert ai.budget_refusal(budget, Spend(run=500_000, month=0), paid=True) is None
    assert ai.budget_refusal(budget, Spend(run=500_001, month=0), paid=True) == "run"
    assert ai.budget_refusal(budget, Spend(run=0, month=4_600_000), paid=True) == "month"
    # The month is checked first; a local model is never refused.
    assert ai.budget_refusal(budget, Spend(run=900_000, month=4_900_000), paid=True) == "month"
    spent = Spend(run=9_000_000_000, month=9_000_000_000)
    assert ai.budget_refusal(budget, spent, paid=False) is None
    sentence = ai.refusal_sentence("run", "research_report", budget)
    assert "$1.00" in sentence and "$0.50" in sentence and "Nothing more was sent" in sentence


def test_the_dossier_sends_tags_and_findings_and_names_only_when_chosen() -> None:
    tags_only = ai.dossier_text(TRACK, "tags")
    assert "Artist tag: Grateful Dead" in tags_only
    assert "Album tag: (empty)" in tags_only
    assert "Length: 9:41 (581 s)" in tags_only
    assert '"Grateful Dead - Dark Star" on "Europe \'72" (1972-11) score 52 %' in tags_only
    assert "07 Dark Star" not in tags_only and "Veneta" not in tags_only
    # An evidence summary that names a path is never sent.
    assert "the lengths differ by 3 minutes" in tags_only
    assert "M:" not in tags_only and "Backup" not in tags_only
    for text in ("M:\\Music\\x.mp3", "\\\\server\\share", "see /music/album/ here"):
        assert ai.PATH_LIKE.search(text), text
    assert not ai.PATH_LIKE.search("AC/DC - Back in Black, 4:15")
    with_names = ai.dossier_text(TRACK, "tags_and_names")
    assert "File name: 07 Dark Star" in with_names
    assert "Folder: 1972-08-27 Veneta" in with_names
    assert "Parent folder: Grateful Dead" in with_names
    # Control characters never leave the computer.
    noisy = DossierTrack(artist="A\x00B\nC", title="T\tT")
    assert "Artist tag: A B C" in ai.dossier_text(noisy, "tags")


def test_the_track_key_is_the_identity_sent_not_researchs_findings() -> None:
    key = ai.track_key(TRACK, "tags")
    assert key.startswith("tags:") and len(key) == 5 + 64
    other_findings = DossierTrack(
        artist="grateful dead", title="TRACK 07", year="1972", duration_seconds=581.0
    )
    assert ai.track_key(other_findings, "tags") == key
    assert ai.track_key(TRACK, "tags_and_names") != ai.track_key(other_findings, "tags_and_names")
    longer = DossierTrack(artist="Grateful Dead", title="Track 07", duration_seconds=600)
    assert ai.track_key(longer, "tags") != key


def test_a_report_keeps_only_sources_the_search_returned() -> None:
    text = (
        "Here is what I found.\n```json\n"
        + json.dumps(
            {
                "summary": "The 1972-08-27 show.",
                "candidates": [
                    {
                        "artist": "Grateful Dead",
                        "title": "Dark Star",
                        "album": "Sunshine Daydream",
                        "date": "2013-09-17T00:00",
                        "release_kind": "Live",
                        "confidence": 85,
                        "sources": [
                            "https://www.example.org/show/1972-08-27/",
                            "https://invented.example.net/page",
                            "http://insecure.example.org/",
                            "javascript:alert(1)",
                        ],
                    },
                    {"artist": "", "title": "No artist"},
                    "not an object",
                ],
                "not_found": False,
            }
        )
        + "\n```"
    )
    report = ai.parse_report(text, searched=["https://example.org/show/1972-08-27"])
    assert report.readable and len(report.candidates) == 1
    lead = report.candidates[0]
    assert lead.sources == ("https://www.example.org/show/1972-08-27/",)
    assert lead.dropped_sources == 3 and lead.cited
    assert lead.date == "2013-09-17" and lead.release_kind == "live" and lead.confidence == 0.85
    # A local model's answer keeps https sources without a search (they stay uncited hints).
    local = ai.parse_report(text, require_searched=False)
    assert len(local.candidates[0].sources) == 2
    # The stored document reads back the same.
    assert ai.report_from_dict(json.loads(json.dumps(report.as_dict()))) == report
    unreadable = ai.parse_report("I could not find anything useful.")
    assert not unreadable.readable and unreadable.candidates == ()
    assert ai.parse_report('{"summary": "x", "candidates": [], "not_found": true}').not_found


def test_a_cover_reading_is_bounded_and_unreadable_text_reads_nothing() -> None:
    reading = ai.parse_cover_reading(
        json.dumps(
            {
                "album_title": "Now That's What I Call Music! 37",
                "artist": "Various Artists",
                "other_text": [f"line {n}" for n in range(30)],
                "catalogue_marks": ["CDNOW37", "CDNOW37"],
                "disc_labels": ["Disc 1"],
                "is_generic_sleeve": False,
                "is_cover_art": True,
                "confidence": 0.9,
            }
        )
    )
    assert reading.album_title.startswith("Now That's") and len(reading.other_text) == 12
    assert reading.catalogue_marks == ("CDNOW37",) and reading.readable
    assert ai.cover_from_dict(reading.as_dict()) == reading
    assert ai.parse_cover_reading("a blurry picture").readable is False


def test_the_verdicts_compare_an_answer_with_a_proposal() -> None:
    lead = ReportCandidate(artist="The Grateful Dead", title="Dark Star (Live)", album="Veneta")
    assert ai.report_verdict(lead, {"title": "Dark Star", "artist": "Grateful Dead"}).supports
    differs = ai.report_verdict(lead, {"title": "Dark Star", "album": "Europe '72"})
    assert differs.supports is False and differs.differing == ("album",)
    assert ai.report_verdict(lead, {}).supports is None
    cover = CoverReading(album_title="Europe '72", artist="Grateful Dead", confidence=0.9)
    assert ai.cover_verdict(cover, {"album": "Europe '72", "artist": "Grateful Dead"}).supports
    assert ai.cover_verdict(cover, {"album": "Workingman's Dead"}).supports is False
    # A generic sleeve and a Various Artists credit say nothing.
    sleeve = CoverReading(album_title="Europe '72", is_generic_sleeve=True)
    assert ai.cover_verdict(sleeve, {"album": "Other"}).supports is None
    various = CoverReading(artist="Various Artists")
    assert ai.cover_verdict(various, {"artist": "Various Artists"}).supports is None


@pytest.mark.parametrize("value", [None, "", "  ", "\x07"])
def test_clean_text_of_nothing_is_empty(value: object) -> None:
    assert ai.clean_text(value) == ""
