"""Plugins that propose: what a proposal may carry, and the reserved provider (phase 1)."""

from __future__ import annotations

from typing import Any

import pytest

from beatneat.domain.plugin_proposals import (
    PluginProposalRefused,
    check_proposal,
    proposal_from_document,
)
from beatneat.domain.plugin_provider import (
    badge_of,
    is_plugin_evidence,
    is_plugin_provider,
    plugin_id_of,
    plugin_provider,
    proposal_summary,
)

_CURRENT = {"title": "Example  Title", "artist": "An Example Band", "track": 3}


def _proposal(**changes: Any) -> dict[str, Any]:
    document: dict[str, Any] = {
        "track": "t1",
        "fields": {"title": "Example Title"},
        "reason": "The title has doubled spaces.",
        "evidence": [{"supports": True, "weight": 0.5, "summary": "Two spaces in a row."}],
    }
    document.update(changes)
    return document


def _check(document: dict[str, Any], **kwargs: Any) -> Any:
    return check_proposal(
        proposal_from_document(document),
        allowed_fields=kwargs.get("allowed", {"title"}),
        hosts=kwargs.get("hosts", {"api.example.org"}),
        current=_CURRENT,
    )


def test_a_granted_field_with_a_plain_reason_passes() -> None:
    checked = _check(_proposal())
    assert dict(checked.fields) == {"title": "Example Title"}
    assert checked.reason == "The title has doubled spaces."
    assert checked.evidence[0].weight == 0.5


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"track": "12"}, "reference"),
        ({"track": "t0"}, "reference"),
        ({"fields": {}}, "at least one field"),
        ({"fields": {"album": "Another Album"}}, "outside its grants"),
        ({"fields": {"lyrics": "la la"}}, "Review does not show"),
        ({"fields": {"title": ""}}, "between 1 and 500"),
        ({"fields": {"title": "x" * 501}}, "between 1 and 500"),
        ({"fields": {"title": "Hidden‮text"}}, "control characters"),
        ({"fields": {"title": "Example  Title"}}, "changes nothing"),
        ({"reason": ""}, "between 1 and 500"),
        ({"reason": "Fix per ruling dh."}, "internal names"),
        ({"reason": "Set by tidy_titles_v2."}, "internal names"),
        ({"evidence": [{"supports": True, "weight": 2, "summary": "x"}]}, "from 0 to 1"),
        ({"evidence": [{"supports": "yes", "weight": 1, "summary": "x"}]}, "true or false"),
        ({"evidence": [{"supports": True, "weight": 1, "summary": "x"}] * 11}, "at most 10"),
        ({"extra": True}, "does not read"),
    ],
)
def test_proposals_outside_the_rules_are_refused(change: dict[str, Any], message: str) -> None:
    with pytest.raises(PluginProposalRefused, match=message):
        _check(_proposal(**change))


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("http://api.example.org/a", "https"),
        ("https://other.example.org/a", "may not reach"),
        ("https://user@api.example.org/a", "https"),
        ("https://api.example.org:8443/a", "https"),
    ],
)
def test_evidence_links_only_name_declared_and_granted_hosts(url: str, message: str) -> None:
    evidence = [{"supports": True, "weight": 0.2, "summary": "See the catalogue.", "url": url}]
    with pytest.raises(PluginProposalRefused, match=message):
        _check(_proposal(evidence=evidence))
    good = [{**evidence[0], "url": "https://api.example.org/record/1"}]
    assert _check(_proposal(evidence=good)).evidence[0].url == "https://api.example.org/record/1"


def test_numbers_and_dates_have_their_shapes() -> None:
    assert _check(_proposal(fields={"track": 4}), allowed={"track"}).fields["track"] == 4
    with pytest.raises(PluginProposalRefused, match="whole number"):
        _check(_proposal(fields={"track": "4"}), allowed={"track"})
    with pytest.raises(PluginProposalRefused, match="year"):
        _check(_proposal(fields={"date": "1999/01/02"}), allowed={"date"})


def test_the_reserved_provider_cannot_be_dodged_by_case_or_spaces() -> None:
    assert is_plugin_provider("plugin:example-tag-tidy")
    assert is_plugin_provider(" Plugin:example-tag-tidy")
    assert not is_plugin_provider("musicbrainz-deep-research")
    assert not is_plugin_provider(None)
    assert plugin_id_of(plugin_provider("example-tag-tidy")) == "example-tag-tidy"
    assert is_plugin_evidence("plugin", "MusicBrainz helper")
    assert is_plugin_evidence("catalogue", "plugin:musicbrainz-helper")
    with pytest.raises(ValueError, match="lower case"):
        plugin_provider("MusicBrainz")


def test_the_badge_comes_from_the_host_written_summary() -> None:
    summary = proposal_summary("Example Tag Tidy", "1.2.0", "The title has doubled spaces.")
    assert summary.startswith("From a plugin · Example Tag Tidy 1.2.0")
    assert badge_of("plugin:example-tag-tidy", summary) == (
        "From a plugin · Example Tag Tidy 1.2.0"
    )
    assert badge_of("plugin:example-tag-tidy", "Some other text") == (
        "From a plugin · example-tag-tidy"
    )
    assert badge_of("musicbrainz-deep-research", summary) is None
