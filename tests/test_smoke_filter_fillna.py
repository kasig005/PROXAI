"""
Smoke test: a filter followed by a fillna produces the derivations we expect.

Mirrors the real pipeline convention (see extracted_code.py:103-104): the
first tracker.analyze_changes() call right after subscribe() is a no-op
baseline snapshot that column_entitiy_vision always skips (`if act == 0:
continue`, tracking/column_entity_approach.py:43-44), so real activities
start at snapshot 1 and line up 1:1 with current_activities.
"""
import math

import pandas as pd

from tracking import column_entity_approach as cea
from conftest import Args, make_activity, rid


def test_filter_then_fillna_produces_expected_derivations(tracker):
    df = pd.DataFrame(
        {
            "age": [25, 40, None, 33, None, 51, 19, 47],
            "score": [10, 20, 30, 40, 50, 60, 70, 80],
        }
    )

    df = tracker.subscribe(df)  # now required: subscribe() returns the _rid-tagged copy
    tracker.analyze_changes(df)  # snapshot 0: no-op baseline, skipped

    filtered = df[df["score"] > 15].copy()  # drops index 0 only; keeps labels
    tracker.analyze_changes(filtered)  # snapshot 1 -> activities[0]

    filled = filtered.copy()
    filled["age"] = filled["age"].fillna(filled["age"].mean())
    tracker.analyze_changes(filled)  # snapshot 2 -> activities[1]

    activities = [
        make_activity(
            "filter_low_score", "keep rows with score > 15",
            "filtered = df[df['score'] > 15].copy()",
        ),
        make_activity(
            "fillna_age", "fill missing age with the column mean",
            "filled['age'] = filled['age'].fillna(filled['age'].mean())",
        ),
    ]

    entities, _columns, _relations, _relations_col, derivations, _derivations_col, _col2ent, _keep = (
        cea.column_entitiy_vision(tracker.changes, activities, Args(3), None)
    )

    # The dropped row (score == 10, originally row 0) must show up as
    # invalidated only -- nothing was generated from it, so it must not
    # appear in derivations.
    dropped_entity = entities[(10, "score", rid("default", 0))]
    assert not any(d["used"] == dropped_entity["id"] for d in derivations)

    # Every previously-missing age that got filled must be a derivation from
    # its own NaN entity at the same (unchanged) row.
    fill_value = filtered["age"].mean()
    derivation_pairs = {(d["gen"], d["used"]) for d in derivations}
    for idx in (2, 4):
        row_rid = rid("default", idx)
        nan_entity = next(
            (
                e
                for (value, col, r), e in entities.items()
                if col == "age" and r == row_rid and isinstance(value, float) and math.isnan(value)
            ),
            None,
        )
        filled_entity = entities.get((fill_value, "age", row_rid))

        assert nan_entity is not None, f"expected a NaN 'age' entity at row {idx}"
        assert filled_entity is not None, f"expected a filled-value 'age' entity at row {idx}"
        assert (filled_entity["id"], nan_entity["id"]) in derivation_pairs
