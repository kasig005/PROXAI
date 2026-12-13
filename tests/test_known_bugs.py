"""
Failing tests that reproduce known PROXAI bugs. Tests 2, 4, 6 are marked
xfail: each encodes the CORRECT expected behaviour, and currently fails
because the real code (which we are not fixing this session) does something
else. Tests 1, 3, 5 were fixed this session by introducing persistent row
identity (_rid) -- see docs/architecture.md and NOTES.md's phase1-rid entry.
"""
import math

import pandas as pd
import pytest

from tracking import column_entity_approach as cea
from tracking.tracking import ProvenanceTracker, RID_COL, SRC_COL, assign_rid, drop_hidden_columns
from graph.neo4j import Neo4jQueryExecutor
from conftest import Args, make_activity, rid


def test_reset_index_after_filter_severs_lineage(tracker):
    """
    Bug (fixed): after a filter, reset_index(drop=True) relabels surviving
    rows 0..n-1. The old code matched cells by (value, column, pandas index
    label), so a survivor's new label could coincide with a *different*
    row's old label, producing a derivation that claimed one value was
    derived from an unrelated value. Fixed by keying on the persistent _rid
    column instead of the pandas index -- reset_index only changes labels,
    never _rid, so a value that passed through unchanged now correctly gets
    no derivation at all (not just "not a wrong one").
    """
    df = pd.DataFrame({"x": [10, 20, 30, 5, 40, 15, 25, 8]})
    df = tracker.subscribe(df)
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

    # Nothing actually changed value-wise here -- reset_index only relabels
    # rows. The old (buggy, index-label-keyed) code produced 5 derivations,
    # each claiming one survivor's value was derived from a different,
    # unrelated survivor's value that happened to land on the same new
    # label (e.g. "40 derived from 30"). Fixed: zero bogus derivations.
    assert derivations == [], (
        f"reset_index must not fabricate derivations between unrelated "
        f"values that happen to share a new pandas label; got {derivations}"
    )

    # The three rows the filter actually dropped are still recorded, each
    # under its own correct, persistent identity.
    for value, row_number in ((10, 0), (5, 3), (8, 7)):
        assert entities[(value, "x", rid("default", row_number))] is not None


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

    left = tracker.subscribe(left)  # must capture this: subscribe() returns the _rid-tagged copy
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


def test_concat_with_overlapping_index_labels(tracker):
    """
    Bug (fixed): pd.concat() of two frames that both use the default
    RangeIndex produces duplicate pandas index labels (e.g. [0,1,2,0,1,2]).
    The old code diffed by that label via df.at[idx, col], which is undefined
    for duplicate labels and crashed with "ValueError: The truth value of a
    Series is ambiguous". Fixed by keying on _rid (built via set_index on the
    _rid column, never on the dataframe's own possibly-duplicate index)
    instead of the pandas index, so duplicate labels never reach the lookup
    at all, and the two sources' rows aren't merged into each other either.
    """
    top_raw = pd.DataFrame({"x": [1, 2, 3]}, index=[0, 1, 2])
    bottom = assign_rid(pd.DataFrame({"x": [4, 5, 6]}, index=[0, 1, 2]), source="bottom")

    top = tracker.subscribe(top_raw, source="top")
    tracker.analyze_changes(top)  # snapshot 0: baseline, skipped

    combined = pd.concat([top, bottom])  # pandas index is now [0,1,2,0,1,2]
    tracker.analyze_changes(combined)  # snapshot 1 -> activities[0]

    activities = [make_activity("concat_overlapping", "concat top and bottom", "combined = pd.concat([top, bottom])")]
    entities, *_rest = cea.column_entitiy_vision(tracker.changes, activities, Args(3), None)

    # bottom's rows are brand new to the tracker -- each must get its own
    # entity, keyed by bottom's own _rid, not top's.
    for i, value in enumerate((4, 5, 6)):
        assert entities[(value, "x", rid("bottom", i))] is not None
    # top's rows are unchanged by the concat, so they must not have been
    # wrongly matched against bottom's rows that now share a pandas label.
    assert (1, "x", rid("bottom", 0)) not in entities
    assert (4, "x", rid("top", 0)) not in entities


def test_concat_of_different_sources_with_overlapping_row_numbers_stays_distinct(tracker):
    """
    Validates the full-_rid-string design decision directly: two different
    sources can both have a "row 0" (row 1, row 2, ...). If current_entities
    were keyed on a bare row_number instead of the full "source:row_number"
    string, concatenating them would collide source A's row 0 with source
    B's row 0 into one entity -- reintroducing the exact bug _rid fixes.
    Uses non-overlapping pandas index labels (unlike
    test_concat_with_overlapping_index_labels) to isolate this from the
    separate pandas-label collision bug, and the same value at row 0 in both
    sources, so a collision would be a silent wrong-value bug, not a crash.
    """
    top_raw = pd.DataFrame({"x": [1, 2, 3]}, index=[0, 1, 2])
    bottom = assign_rid(pd.DataFrame({"x": [1, 2, 3]}, index=[10, 11, 12]), source="bottom")

    top = tracker.subscribe(top_raw, source="top")
    tracker.analyze_changes(top)  # snapshot 0: baseline, skipped

    combined = pd.concat([top, bottom])
    tracker.analyze_changes(combined)  # snapshot 1 -> activities[0]

    activities = [make_activity("concat_two_sources", "concat top and bottom", "combined = pd.concat([top, bottom])")]
    entities, *_rest = cea.column_entitiy_vision(tracker.changes, activities, Args(3), None)

    # If entities were keyed on a bare row_number, this lookup would be
    # entities[(1, "x", 0)] instead and this line would raise KeyError.
    bottom_row0 = entities[(1, "x", rid("bottom", 0))]
    assert bottom_row0 is not None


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


def test_influence_value_fingerprint_ambiguous_on_duplicate_rows():
    """
    Bug (fixed): streamlit_app.create_fingerprint_url used to link an
    influence result back to a graph node purely by matching every
    (feature_name, value) pair, with no row id -- two different rows with
    identical feature values produced the exact same query/URL. Fixed by
    matching on _rid directly when it's present in the features dict (it's
    unique per physical row by construction), so two rows with identical
    other features but different _rid now produce different, exact lookups.
    """
    import streamlit_app  # has import-time side effects (Streamlit "bare mode")

    row_a_features = {"Age": 28.0, "Fare": 7.25, "Sex": 0, "_rid": "titanic:12"}
    row_b_features = {"Age": 28.0, "Fare": 7.25, "Sex": 0, "_rid": "titanic:47"}

    url_a = streamlit_app.create_fingerprint_url(row_a_features)
    url_b = streamlit_app.create_fingerprint_url(row_b_features)

    assert url_a != url_b, (
        "two rows with identical features but different _rid must not "
        "resolve to the same lookup"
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


def test_parse_str_list_rejects_malformed_llm_output():
    """
    parse_str_list (LLM/llm_extract.py) replaces the bare eval() previously
    at tracking/column_entity_approach.py:59 and tracking/column_approach.py:39.
    Malformed or adversarial LLM output must raise, never be executed.
    """
    from LLM.llm_extract import parse_str_list

    with pytest.raises(ValueError):
        parse_str_list("__import__('os').system('echo pwned')")

    with pytest.raises(ValueError):
        parse_str_list("not a list at all")

    with pytest.raises(ValueError):
        parse_str_list("{'a': 1}")  # parseable, but the wrong shape (a dict)

    with pytest.raises(ValueError):
        parse_str_list("[1, 2, 3]")  # a list, but not of strings

    assert parse_str_list("['col_a', 'col_b']") == ["col_a", "col_b"]
    assert parse_str_list('["col_a", "col_b"]') == ["col_a", "col_b"]


def test_drop_hidden_columns_keeps_rid_src_out_of_model_fit(tracker):
    """
    _rid/_src are tracking metadata, not pipeline features. Runs a
    filter -> fillna -> drop_hidden_columns -> model.fit flow and asserts
    neither hidden column reaches the feature matrix a model is actually fit
    on. drop_hidden_columns must also be safe to call twice.
    """
    from sklearn.linear_model import LogisticRegression

    df = pd.DataFrame({
        "a": [1.0, 2.0, None, 4.0, 5.0, 6.0],
        "b": [0.1, 0.2, 0.3, 0.4, 0.5, 0.6],
        "label": [0, 1, 0, 1, 0, 1],
    })
    df = tracker.subscribe(df, source="toy")
    assert RID_COL in df.columns and SRC_COL in df.columns

    filtered = df[df["b"] > 0.0].copy()
    filled = filtered.copy()
    filled["a"] = filled["a"].fillna(filled["a"].mean())

    cleaned = drop_hidden_columns(filled)
    cleaned_again = drop_hidden_columns(cleaned)  # must be safe to call twice
    assert RID_COL not in cleaned.columns and SRC_COL not in cleaned.columns
    assert cleaned.equals(cleaned_again)

    X = cleaned[["a", "b"]]
    y = cleaned["label"]
    model = LogisticRegression().fit(X, y)

    assert RID_COL not in X.columns and SRC_COL not in X.columns
    assert list(model.feature_names_in_) == ["a", "b"]
