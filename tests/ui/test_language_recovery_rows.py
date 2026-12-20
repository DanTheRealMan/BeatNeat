"""Activity displays the same facts in a draft and retains the English search document."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat.application import activity_feed as feed
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.trim_runs import TrimmedSong, TrimRun
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.activity_labels import entry_words

NOW = datetime(2026, 12, 1, tzinfo=UTC)


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_trim_and_picture_counts_do_not_change_the_search_or_undo(
    monkeypatch: pytest.MonkeyPatch, lang: str
) -> None:
    trim = feed._trim_run_entry(
        TrimRun("run", NOW, 100),
        [
            TrimmedSong(str(i), f"M:/album/{i}.mp3", "UNDONE" if i < 3 else "COMMITTED", NOW)
            for i in range(250)
        ],
    )
    monkeypatch.setattr(
        feed.AlbumCoverPlan,
        "deserialize",
        lambda _text: SimpleNamespace(album="Name", target="folder.jpg", device="Kodi"),
    )
    pictures = feed._picture_selection(
        "group",
        [
            SimpleNamespace(phase="COMMITTED", operation_id=str(i), plan_document="", occurred_at=1)
            for i in range(3)
        ],
    )
    assert trim.title == "Trimmed 247 of 250 songs · 3 undone"
    assert pictures.title == "Saved 3 of 3 pictures"
    with using_catalog(load_catalog(lang)):
        title, detail = entry_words(trim)
        assert all(count in title for count in ("247", "250", "3"))
        assert "Trimmed" not in title and "undone" not in title
        assert detail == trim.detail and trim.matches("trimmed")
        assert trim.undo_operation_id == "run"
        assert "Saved" not in entry_words(pictures)[0]
        assert entry_words(pictures)[0].count("3") == 2
        assert pictures.undo_operation_id == "group"
    assert entry_words(trim) == (trim.title, trim.detail)


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_review_and_cleanup_titles_keep_recorded_reasons(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lang: str
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "test.sqlite3"))
    monkeypatch.setattr(
        feed.ActivityRepository,
        "interrupted_review",
        lambda *a, **kw: [
            SimpleNamespace(
                operation="review.apply.execute",
                before_write=before,
                lost_writer=True,
                run_id=str(before),
                submitted_at=NOW,
                finished_at=NOW,
            )
            for before in (True, False)
        ],
    )
    workflows, _, _ = feed._workflow_entries(session_factory)
    repairs = feed._tool_entries(
        session_factory,
        [
            {
                "path": "M:/A.mp3",
                "operation_id": "repair",
                "created_at": NOW,
                "projection_pending": True,
            }
        ],
    )
    assert len(workflows) == 2 and len(repairs) == 1
    with using_catalog(load_catalog(lang)):
        for entry in [*workflows, *repairs]:
            title, detail = entry_words(entry)
            assert title != entry.title
            assert detail == entry.detail
        assert entry_words(workflows[0]) != entry_words(workflows[1])
        assert "A.mp3" in entry_words(repairs[0])[1]
