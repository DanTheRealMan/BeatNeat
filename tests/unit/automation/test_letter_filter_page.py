"""All transports page the same Review facet and show its count."""

from types import SimpleNamespace

import pytest
from tests.unit.automation.test_review_letters import researched as researched


@pytest.mark.parametrize("filtered", [False, True])
def test_letter_counts_respect_the_index_build_pause(researched, monkeypatch, filtered):
    from beatneat.automation.browser_review import projection

    service, _, _ = researched
    service.update_settings({"review_garbled_letters": True})
    model = service.review_read_model(settings=service._settings)
    now = [100.0]
    monkeypatch.setattr(model, "_clock", lambda: now[0])
    model.build_now()
    builds = []

    def start(thread):
        if thread.name == "browser-review-index":
            builds.append(thread.name)

    monkeypatch.setattr(projection.threading.Thread, "start", start)
    service.update_settings({"field_policy_title": "never_change"})
    query = {"include_counts": True, "facets": ["issue:letters"] if filtered else []}
    now[0] += 119
    result = service.invoke("review.queue.page", query)
    assert result["counts"]["loading"] is filtered
    assert builds == []
    now[0] += 1
    service.invoke("review.queue.page", query)
    assert builds == (["browser-review-index"] if filtered else [])


@pytest.mark.parametrize("researched", ["", "missing"], indirect=True)
def test_shared_review_page_filters_and_counts_only_proven_rows(researched, request):
    service, path, selected = researched
    service.update_settings({"review_garbled_letters": True})
    model = service.review_read_model(settings=service._settings)
    model.build_now()
    reply = service.invoke(
        "review.queue.page", {"facets": ["issue:letters"], "include_counts": True}
    )
    expected = 0 if request.node.callspec.params["researched"] else 1
    assert reply["count"] == expected
    assert reply["counts"]["counts"]["issue:letters"] == expected
    if expected:
        assert reply["rows"][0]["candidate_id"] == selected["candidate_id"]
        assert reply["rows"][0]["inventory_id"] == selected["inventory_id"]
        assert reply["rows"][0]["path"] == str(path)
        assert "inventory_id" not in service.invoke("review.queue.page", {})["rows"][0]
    service.update_settings({"review_garbled_letters": False})
    with pytest.raises(ValueError, match="Garbled letters"):
        service.invoke("review.queue.page", {"facets": ["issue:letters"]})


def test_kept_rows_never_appear_in_the_letters_filter(researched, monkeypatch):
    from beatneat.automation.browser_review import projection

    service, path, selected = researched
    service.update_settings({"review_garbled_letters": True})
    model = service.review_read_model(settings=service._settings)
    model.build_now()
    kept = SimpleNamespace(
        path=str(path),
        inventory_record_id=selected["inventory_id"],
        title="Kept",
        artist="",
        album="",
        reason="",
        kept_at=None,
    )
    monkeypatch.setattr(projection, "kept_track_ids", lambda *_: (kept.inventory_record_id,))
    monkeypatch.setattr(projection, "read_kept_tracks", lambda *_, **_ids: [kept])
    monkeypatch.setattr(projection, "count_kept_tracks", lambda *_: 1)
    only = service.invoke(
        "review.queue.page",
        {
            "facets": ["issue:letters"],
            "state": "kept",
            "include_counts": True,
        },
    )
    assert only["rows"] == []
    assert only["counts"]["counts"]["state:kept"] == 0
    assert service.invoke("review.queue.page", {"state": "kept"})["count"] == 1


def test_automation_never_serves_a_proof_from_before_a_policy_or_research_change(
    researched, monkeypatch
):
    from sqlalchemy import update

    from beatneat.db.models import ProviderResultModel

    service, _, _ = researched
    service.update_settings({"review_garbled_letters": True})
    model = service.review_read_model()
    model.build_now()
    query = {"facets": ["issue:letters"], "include_counts": True}
    assert service.invoke("review.queue.page", query)["count"] == 1
    # Hold the next background rebuild so the previous index stays in memory.
    builds = []
    monkeypatch.setattr(model, "ensure_index", lambda **kwargs: builds.append(kwargs))
    service.update_settings(
        {f"field_policy_{key}": "never_change" for key in ("title", "artist", "album")}
    )
    stale = service.invoke("review.queue.page", query)
    assert builds and stale["loading"] and not stale["rows"] and stale["counts"]["loading"]
    model.build_now()
    assert service.invoke("review.queue.page", query)["counts"]["counts"]["issue:letters"] == 0
    service.update_settings(
        {f"field_policy_{key}": "propose" for key in ("title", "artist", "album")}
    )
    assert service.invoke("review.queue.page", query)["loading"]
    model.build_now()
    assert service.invoke("review.queue.page", query)["count"] == 1
    with service.session_factory.begin() as session:
        session.execute(update(ProviderResultModel).values(payload="{}"))
    stale = service.invoke("review.queue.page", query)
    assert stale["loading"] and not stale["rows"] and stale["counts"]["loading"]
    service.update_settings({"review_garbled_letters": False})
    with pytest.raises(ValueError, match="Garbled letters"):
        service.invoke("review.queue.page", query)
