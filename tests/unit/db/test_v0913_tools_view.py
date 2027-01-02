"""Only view choices belong in the Tools preference."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from beatneat.db.models import AppSettingModel
from beatneat.db.ui_state_repository import ToolsView, ToolsViewRepository


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    AppSettingModel.__table__.create(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


@pytest.mark.parametrize("value", ["{", "[]", "null", '{"open":"false","folded":1}'])
def test_a_broken_view_opens_all_groups_and_no_findings(session, value):
    session.add(AppSettingModel(key="ui-tools-view-v1", value=value, updated_at=datetime.now(UTC)))
    session.commit()
    assert ToolsViewRepository(session).load() == ToolsView(False, ())


def test_only_the_card_and_folded_keys_survive_reopening(session):
    repo = ToolsViewRepository(session)
    assert repo.load() == ToolsView(False, ())
    repo.save(ToolsView(True, ("covers", "audio", "covers", "bad key", "x" * 65)))
    session.commit()
    assert repo.load() == ToolsView(True, ("covers", "audio"))
    repo.save(ToolsView(False, ("review",)))
    session.commit()
    assert repo.load() == ToolsView(False, ("review",))
    assert session.get(AppSettingModel, "ui-tools-view-v1")
