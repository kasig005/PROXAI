# Row identity: three designs

Comparing how to give PROXAI a persistent row id, against last session's
audit of all 12 example pipelines (NOTES.md's phase1-rid entry). Not
implementing anything here -- recommendation only.

## A. In-frame `_rid`/`_src` columns (current, phase1-rid)

Two hidden columns added at `subscribe()`; survive filter/fillna/
reset_index/concat for free, as ordinary DataFrame columns.

- **Effort:** done -- `column_entity_approach.py` keys alignment on `_rid`;
  `drop_hidden_columns()` exists.
- **Survives unchanged:** 7/12 -- `car_pipeline.py`, `german_pipeline.py`,
  `mushrooms_pipeline.py`, `titanic_pipeline.py`, `census_pipeline.py`,
  `ssg_lugia_pipeline.py`, plus `titanic_influence_preprocess_test.py`
  (carries `_rid` through, but its current callers pass no tracker).
- **Breaks:** 5/12 -- `census_ml_pipeline.py`/`old_order_pipeline.py` leak
  `_rid`/`_src` into `model.fit()`/`ColumnTransformer(remainder=
  'passthrough')`; `census_preprocess.py`/`_wrong.py` crash on
  `df.columns = names` (wrong column count); `compas_pipeline.py` crashes
  when `columns.difference()` drops `_rid` before the next
  `analyze_changes()`; `orders_pipeline.py`/`old_order_pipeline.py` silently
  drop the wrong "last column" via `.iloc[:, :-1]`.
- **Upstream friendliness:** worst of the three -- every pipeline author
  must know `_rid`/`_src` exist and call `drop_hidden_columns()` (or avoid
  dtype/positional column selection) before anything feature-sensitive.
  Nothing enforces this; it's a silent trap for any unaudited pipeline.

## B. Tracker-side table, position-aligned (mlinspect-style)

No columns added to the frame. `ProvenanceTracker` keeps its own `rid`
array per snapshot, aligned by row position; wrappers around
`filter`/`reset_index`/`merge`/`concat` re-derive the new array from the
old one plus whatever row selection just happened.

- **Effort:** high. Needs a wrapper for every pandas op that can
  add/drop/reorder rows -- not just the four named, since `.loc[]`/
  `.sample()`/`.dropna()`/boolean masks all need their own re-alignment, or
  rows silently lose their id.
- **Survives unchanged:** all 12 -- nothing touches the user's frame, so
  `.columns`, `.iloc[:, :-1]`, `model.fit()`, dtype selection all see what
  they always saw.
- **Breaks:** nothing structurally, but any op without a wrapper (or any
  copy made via raw pandas instead of the tracker's API) silently falls out
  of tracking instead of crashing -- trades A's loud crashes for silent
  gaps, worse to debug when it happens, better when it doesn't.
- **Upstream friendliness:** best once built -- normal pandas, nothing new
  reaches `model.fit()`. But the only one needing pandas-version-coupled
  wrapper code maintained indefinitely (mlinspect has struggled with this).

## C. `_rid` as an extra index level, restored after `reset_index`

`subscribe()` does `df.set_index(rid, append=True)`. Index-preserving ops
(filter, `.loc[]`, concat) carry `_rid` for free, invisible to
`.columns`-based code. Only `reset_index(drop=True)` needs a wrapper, to
save and restore the `_rid` level -- it's the one op that discards index
levels outright.

- **Effort:** medium -- one wrapper, not a full op-by-op framework like B.
- **Survives:** 10/12 -- fixes A's two crash cases
  (`df.columns = names`, `columns.difference()`) and both `.iloc[:, :-1]`
  corruptions, since none touch the index. Still breaks
  `census_ml_pipeline.py` and `old_order_pipeline.py`: both call
  `.values`/`.to_numpy()` (directly, or inside `ColumnTransformer`), which
  drops the index the same way A's columns leak through `remainder=
  'passthrough'`.
- **Upstream friendliness:** good -- most row ops preserve the index with
  no wrapper needed. Same sharp edge as B: `reset_index(drop=True)` outside
  the wrapper, or any `.values`/`.to_numpy()` conversion, loses `_rid`.

## Recommendation

**C for the next session.** One targeted wrapper fixes 2 of A's 3 crashes
and both silent corruptions, for far less ongoing maintenance than B's
full operation-wrapping. It doesn't fix `census_ml_pipeline.py`/
`old_order_pipeline.py` (both leave pandas via `.values`-style conversions
before fitting) -- `drop_hidden_columns()`-equivalent guidance for
pipelines that leave pandas entirely carries over from A either way.
