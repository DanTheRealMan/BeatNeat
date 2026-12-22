"""Use the exact same typed evidence for one recording and a Library page."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import event
from tests.unit.providers.test_musicbrainz_performance_roles import _conductor, cache_performance

from beatneat.application.release_fill import usable_conductor_recordings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import ProviderCacheRepository


def test_batch_distinct_recordings_and_accept_complete_negative_answers(tmp_path):
    engine = create_database(tmp_path / "inventory.sqlite3")
    sessions = create_session_factory(engine)
    now = datetime.now(UTC)
    ready, unknown, conflict, expired, absent = (str(uuid4()) for _ in range(5))
    with sessions.begin() as session:
        cache = ProviderCacheRepository(session)
        cache_performance(cache, ready, now=now)
        cache_performance(cache, unknown, now=now, relations=[])
        cache_performance(cache, conflict, now=now, relations=[_conductor(attributes=["guest"])])
        cache_performance(cache, expired, now=now - timedelta(days=3650))
    queries = []

    def capture(connection, cursor, statement, *args):
        queries.append(statement)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        with sessions() as session:
            ids = [ready, unknown, conflict, expired, absent, "invalid"] * 300
            found = usable_conductor_recordings(session, ids, now=now)
            assert found == {ready, unknown, conflict}
            assert len(queries) == 1
            queries.clear()
            ids.extend(str(uuid4()) for _ in range(260))
            assert usable_conductor_recordings(session, iter(ids), now=now) == found
            assert len(queries) == 2
    finally:
        event.remove(engine, "before_cursor_execute", capture)
        engine.dispose()
