"""
Failing tests that reproduce known PROXAI bugs. All are marked xfail: each
encodes the CORRECT expected behaviour, and currently fails because the real
code (which we are not fixing tonight) does something else. See
docs/architecture.md for the full writeup and line references.
"""
import math

import pandas as pd
import pytest

from tracking import column_entity_approach as cea
from tracking.tracking import ProvenanceTracker
from graph.neo4j import Neo4jQueryExecutor
from conftest import Args, make_activity


@pytest.mark.xfail(reason="reset_index after a filter severs lineage (bug 1)")
def test_reset_index_after_filter_severs_lineage(tracker):
    """
    Bug: after a filter, reset_index(drop=True) relabels surviving rows
    0..n-1. column_entitiy_vision matches cells by (value, column,
    index_label), so a survivor's new label can coincide with a *different*
    row's old label, producing a derivation that claims one value was
    derived from an unrelated value -- not "missing lineage" but actively
    wrong lineage. Expected: a value that passed through the filter
    unchanged must never appear in `derivations` as derived from a
    different, unrelated value.
    """
    df = pd.DataFrame({"x": [10, 20, 30, 5, 40, 15, 25, 8]})
    tracker.subscribe(df)
    tracker.analyze_changes(df)  # snapshot 0: baseline, skipped

    filtered = df[df["x"] > 10].reset_index(drop=True)
    tracker.analyze_changes(filtered)  # snapshot 1 -> activities[0]

    activities = [
        make_activity(
            "filter_then_reset_index", "keep x > 10, then reset_index",
            "filtered = df[df['x'] > 10].reset_index(drop=True)",
        )
    ]
    entities, _columns, _relations, _relations_col, derivations, _derivations_col, _col2ent, _keep = (
        cea.column_entitiy_vision(tracker.changes, activities, Args(3), None)
    )

    bogus_sources = {
        d["gen"] for d in derivations if d["used"] == entities[(30, "x", 2)]["id"]
    }
    entity_40_new = entities[(40, "x", 2)]
    assert entity_40_new["id"] not in bogus_sources, (
        "value 40 (unchanged by the filter) must not be recorded as derived "
        "from the unrelated value 30 that now happens to share its index label"
    )


@pytest.mark.xfail(reason="merge produces no derivations linking output rows to both inputs (bug 2)")
def test_merge_produces_no_cross_input_derivations(tracker):
    """
    Bug: the tracker only ever sees one DataFrame stream (before/after a
    single `df`), so when an activity merges in a second DataFrame, the
    right-hand side's columns are brand new to column_entitiy_vision -- there
    is no "old column" to match them against, so no derivation is ever
    created linking the merged-in columns/entities back to anything.
    Expected: merging should produce at least one derivation connecting the
    output to data that came from the right-hand frame.
    """
    left = pd.DataFrame({"key": [1, 2, 3], "a": [10, 20, 30]})
    right = pd.DataFrame({"key": [1, 2, 3], "b": [100, 200, 300]})

    tracker.subscribe(left)
    tracker.analyze_changes(left)  # snapshot 0: baseline, skipped

    merged = left.merge(right, on="key")
    tracker.analyze_changes(merged)  # snapshot 1 -> activities[0]

    activities = [make_activity("merge_right", "merge left with right on key", "merged = left.merge(right, on='key')")]
    _entities, _columns, _relations, _relations_col, derivations, _derivations_col, _col2ent, _keep = (
        cea.column_entitiy_vision(tracker.changes, activities, Args(3), None)
    )

    assert len(derivations) > 0, (
        "merging in a second DataFrame currently produces zero derivations -- "
        "the new column 'b' has no recorded provenance at all"
    )


@pytest.mark.xfail(reason="concat with overlapping index labels crashes (bug 3)")
def test_concat_with_overlapping_index_labels(tracker):
    """
    Bug: pd.concat() of two frames that both use the default RangeIndex
    produces duplicate index labels (e.g. [0,1,2,0,1,2]). column_entitiy_vision
    diffs by index label via df.at[idx, col], which is undefined for
    duplicate labels -- this currently raises instead of either handling it
    or clearly reporting that index labels aren't unique. Expected: it
    should not raise, and should not silently merge the two different rows
    that share a label.
    """
    top = pd.DataFrame({"x": [1, 2, 3]}, index=[0, 1, 2])
    bottom = pd.DataFrame({"x": [4, 5, 6]}, index=[0, 1, 2])

    tracker.subscribe(top)
    tracker.analyze_changes(top)  # snapshot 0: baseline, skipped

    combined = pd.concat([top, bottom])
    tracker.analyze_changes(combined)  # snapshot 1 -> activities[0]

    activities = [make_activity("concat_overlapping", "concat top and bottom", "combined = pd.concat([top, bottom])")]
    entities, *_rest = cea.column_entitiy_vision(tracker.changes, activities, Args(3), None)

    assert len(entities) == 6, "expected one distinct entity per physical row, not a crash"


@pytest.mark.xfail(reason="train_test_split is invisible to the tracker (bug 4)")
def test_train_test_split_is_untracked(tracker):
    """
    Bug: no pipeline in this repo calls tracker.analyze_changes() after
    train_test_split (see pipelines/titanic_influence_preprocess_test.py:59),
    so tracker.changes never gains a snapshot recording which rows went to
    train vs. test. Expected: splitting should leave some trace in
    tracker.changes.
    """
    from sklearn.model_selection import train_test_split

    df = pd.DataFrame({"x": range(10), "y": range(10, 20)})
    tracker.subscribe(df)
    tracker.analyze_changes(df)  # snapshot 0: baseline

    train, test = train_test_split(df, test_size=0.3, random_state=0)
    # No tracker.analyze_changes() call here -- matches every pipeline in
    # this repo that calls train_test_split.

    assert len(tracker.changes) >= 2, (
        "train_test_split produced no snapshot at all -- tracker.changes "
        "has no record of the train/test membership of any row"
    )


@pytest.mark.xfail(reason="influence linkage by value is ambiguous for duplicate rows (bug 5)")
def test_influence_value_fingerprint_ambiguous_on_duplicate_rows():
    """
    Bug: streamlit_app.create_fingerprint_url links an influence result back
    to a graph node purely by matching every (feature_name, value) pair, with
    no row id involved. Two different rows with identical feature values
    (e.g. after an imputed value happens to equal a real value, or two
    genuinely duplicate rows) produce the exact same query/URL, so there is
    no way to tell which of the two the influential one actually is.
    Expected: two distinct rows with identical features should not resolve
    to an identical, confident-looking lookup.
    """
    import streamlit_app  # noqa: WPS433 (imported lazily -- has import-time side effects)

    row_a_features = {"Age": 28.0, "Fare": 7.25, "Sex": 0}
    row_b_features = {"Age": 28.0, "Fare": 7.25, "Sex": 0}  # a different passenger, same values

    url_a = streamlit_app.create_fingerprint_url(row_a_features)
    url_b = streamlit_app.create_fingerprint_url(row_b_features)

    assert url_a != url_b, (
        "create_fingerprint_url has no way to distinguish two rows with "
        "identical features -- both training points produce an identical "
        "lookup, so Neo4j's ORDER BY ... LIMIT 1 picks one arbitrarily"
    )


@pytest.mark.xfail(reason="a Neo4j write error is swallowed (bug 6)")
def test_neo4j_write_error_is_not_swallowed():
    """
    Bug: Neo4jQueryExecutor.query() (graph/neo4j.py:62-83) catches every
    exception, logs it, and returns None -- callers never check the return
    value, so a failed write looks identical to a successful one. Expected:
    a write failure should be observable by the caller (e.g. by raising).
    """

    class RaisingSession:
        def run(self, *_args, **_kwargs):
            raise RuntimeError("simulated Neo4j write failure")

        def close(self):
            pass

    class FakeConnector:
        def create_session(self, db=None):
            return RaisingSession()

    executor = Neo4jQueryExecutor(FakeConnector())

    with pytest.raises(Exception):
        executor.query("CREATE (n:Test) RETURN n")
