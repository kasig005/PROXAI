from typing import Dict
import pandas as pd
from .dataframe_converter import convert_to_dataframe

RID_COL = "_rid"
SRC_COL = "_src"
HIDDEN_COLUMNS = (RID_COL, SRC_COL)


def assign_rid(df, source="default", copy=True):
    """
    Tag df with persistent row identity: _rid (f"{source}:{row_number}",
    row_number being the row's 0-based position in df at the time this is
    called) and _src (the source name alone).

    copy=True (the default): tag and return a copy, leaving the caller's
    DataFrame untouched. Use this to tag a second frame before
    merging/concatenating it in, so every physical row keeps a globally
    unique _rid across sources, without mutating a frame you still need
    untagged elsewhere.

    copy=False: tag df in place and return the same object. subscribe() uses
    this, so pipelines that call tracker.subscribe(df) without capturing the
    return value still end up with a tagged frame -- subscribe()'s return
    value changed from "the same object, untagged" to "a tagged frame", and
    an in-place pipeline that didn't notice (every pipeline in this repo does
    capture it, but a future one might not) must not silently lose tracking.
    """
    if copy:
        df = df.copy()
    df[RID_COL] = [f"{source}:{i}" for i in range(len(df))]
    df[SRC_COL] = source
    return df


def drop_hidden_columns(df):
    """
    Return a copy of df with _rid/_src removed, if present. Pipelines must
    call this before building the X passed to model.fit -- _rid/_src are
    tracking metadata, not features. Safe to call on a frame that doesn't
    have them (e.g. calling it twice), or on one that never had _rid at all.
    """
    return df.drop(columns=[c for c in HIDDEN_COLUMNS if c in df.columns])


class ProvenanceTracker:
    def __init__(self, save_on_neo4j=False):
        self.save_on_neo4j = save_on_neo4j
        self.tracking_enabled = False
        self.changes: dict[int, dict[str, pd.DataFrame]] = {}
        self.operation_counter = 0

    def subscribe(self, df, source="default"):
        self.df_before = assign_rid(df, source=source, copy=False)
        self.tracking_enabled = True
        return self.df_before

    '''
    function that analyze changes before and after the operation
    the result will be a dictionary of dictionaries {operation_number:{"before":df_input, "after":df_output}}
    where operation number is the number of the operation/activity in chronological order of execution
    '''
    def analyze_changes(self, df_after):
        if not self.tracking_enabled:
            return
        self.df_after = df_after.copy()
        self.changes[self.operation_counter] = {
            "before": self.df_before,
            "after": self.df_after
        }
        self.df_before = self.df_after.copy()
        self.operation_counter += 1

    def get_changes(self):
        return self.changes