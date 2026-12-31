"""Current Review counts with 300,000 songs and a mixture of current and past writes."""

from statistics import median
from time import perf_counter

import pytest
from tests.integration.test_rv5_verify_single_row_cost import _library

from beatneat.db.engine import create_session_factory
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.ui.review_queue_index import _counts

pytestmark = pytest.mark.performance


def test_current_applied_and_decided_counts(tmp_path):
    total = 300_000
    # The fixture adds its template to the requested copies.
    engine, path = _library(tmp_path, total - 1)
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "UPDATE identification_candidates SET status = 'applied' "
                "WHERE inventory_record_id % 10 = 0"
            )
            connection.exec_driver_sql(
                "UPDATE inventory_records SET review_state = 'not_ready', "
                "current_identification_run_id = CASE WHEN id % 20 = 0 "
                "THEN current_identification_run_id END WHERE id % 10 = 0"
            )
        factory = create_session_factory(engine)
        with factory() as session:
            review = IdentificationReviewRepository(session)
            # Half the applied songs have lost their research run. All still count.
            # Include the first count, before any repeated query can hide its cost.
            sample = review.get_queue_item(path)
            assert sample is not None
            current = total // 10
            pending = total - current
            rows = [sample] * (pending + current)
            applied = [False] * pending + [True] * current
            decide = [not value for value in applied]
            approved = [False] * len(rows)
            times = []
            for _ in range(5):
                start = perf_counter()
                count = review.count_applied()
                counts = _counts(rows, applied, decide, approved, {}, ())
                times.append(perf_counter() - start)
                assert count == counts["applied"] == counts["all"] - counts["decide"] == current
            print(f"300000 songs, first count {times[0]:.3f}s, median {median(times):.3f}s")
            assert max(times[0], median(times)) < 0.25
    finally:
        engine.dispose()
