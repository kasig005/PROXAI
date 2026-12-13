# PROXAI architecture map (phase0)

Read-only notes for bug reproduction. No upstream logic was changed to produce
this document. Line numbers are against the current `phase0-setup` branch
(based on `ssg-lugia-stress-test`).

## 1. Capture flow: `prolit_run.py`

1. `LLM_formatter.standardize()` (`LLM/LLM_formatter.py:95`) sends the raw
   pipeline file to the LLM, extracts the fenced code block, writes it to
   `extracted_code.py`, and returns its path (`prolit_run.py:55`).
2. `from extracted_code import run_pipeline` (`prolit_run.py:59`) imports that
   generated module.
3. `LLM_activities_descriptor.descript()` (`prolit_run.py:62`,
   `LLM/LLM_activities_descriptor.py:72`) asks the LLM for a
   `{activity_name: (description, code)}` map covering the blocks that call
   `tracker.analyze_changes(df)`.
4. `prolit_run.py:66-82` strips markdown fencing from that string and runs
   `ast.literal_eval` on it to get `activities_description_dict`.
5. Neo4j is initialized, `neo4j.delete_all()` is called, and
   `tracker = ProvenanceTracker(save_on_neo4j=True)` is created
   (`prolit_run.py:87-90`).
6. `wrapper_run_pipeline()` runs `run_pipeline()`, which calls
   `tracker.subscribe(df)` once and `tracker.analyze_changes(df)` after each
   tracked block — this is what populates `tracker.changes`.
7. For each activity name, `create_activity()` builds an Activity node dict
   (`prolit_run.py:117`).
8. `column_entitiy_vision()` (granularity 1-3) or `column_vision()`
   (granularity 4) diffs `tracker.changes` against the activities and returns
   the entities/columns/relations/derivations to write (`prolit_run.py:121-123`).
9. `neo4j.create_constraint`, `add_activities`, `add_entities`, `add_columns`,
   `add_derivations`, `add_relations`, `add_relations_columns`,
   `add_derivations_columns`, `add_relation_entities_to_column`, and
   `add_next_operations` (`prolit_run.py:126-153`) write everything. None of
   these calls check a return value.

### Where LLM output gets parsed (every site on the capture path)

| Site | What the LLM produced | Parser used |
|---|---|---|
| `prolit_run.py:82` | activities dict (names → description/code) | `ast.literal_eval` |
| `tracking/column_entity_approach.py:59` | list of used column names | **`eval()`** |
| `tracking/column_approach.py:39` (granularity 4 only) | list of used column names | **`eval()`** |
| `tracking/column_approach_myTestNotToUse.py:32` | list of used column names | **`eval()`** (dead file, not imported by `prolit_run.py`) |
| `LLM/llm_extract.extract_block()` | raw chat response, any shape | regex fence-strip only — hands its output to one of the parsers above, does not itself execute anything |

So `descript()`'s output (the activity map) goes through the safer
`ast.literal_eval`, but `LLM_activities_used_columns.give_columns()`'s output
(the used-columns list, called from inside the diffing step itself) goes
through a bare **`eval()`** at `tracking/column_entity_approach.py:59` — this
is the literal case the "never call `eval()` on LLM output" rule is about,
and it is upstream logic (`tracking/`) that tonight's rules say not to touch.

`streamlit_app.py` and `influenciae/*.py` also call `json.loads` several
times, but on the stdout of local subprocess scripts, not on raw LLM text —
different trust boundary, not listed above.

## 2. Diffing and what rows are matched on

`tracking/tracking.py`:
- `subscribe(df)` (`:12`) stores `self.df_before = df.copy()`.
- `analyze_changes(df_after)` (`:22`) stores
  `{"before": df_before, "after": df_after}` under
  `self.operation_counter`, then rolls `df_after` forward into `df_before` and
  increments the counter. No row identity is involved here — it is just two
  full DataFrame snapshots per call, keyed by call order.

`tracking/column_entity_approach.py` (`column_entitiy_vision`, the granularity
1-3 path) is where matching happens, and it is **entirely value-based**:
- A Column node is keyed by `(str(df[col].tolist()), str(df.index.tolist()), col)`
  — the whole column's values and index, stringified (`:68-77`, `:94-100`,
  `:125-129`, `:152-157`, `:166-170`, etc.).
- An Entity node (one cell) is keyed by `(value, column_name, index_label)`
  (`:83-87`, `:109`, `:150`, `:162`, `:178-182`). Two cells with the same
  value in the same column at the same index label collapse to the same
  entity; the same value at a *different* index label is a different entity.
- Added/removed rows are found with plain index-label set difference:
  `unique_rows_in_df1 = set(df1.index) - set(df2.index)` (`:191`), and the
  per-cell `old_value != new_value` diff for surviving rows looks up
  `df1.at[idx, col]` / `df2.at[idx, col]` by that same index label (`:137-144`).

This is the exact mechanism the "never match rows by value" rule is warning
about, and it is also why reset_index after a filter (Step 5, bug 1) breaks
lineage: if `df2.index` is freshly `0..n-1`, the set-difference and the
`idx in df1.index` checks compare against the *old* labels, so survivors
whose new label happens to coincide with an old label get diffed against an
unrelated row's old value, and the rest show up as pure deletions + pure
insertions with no derivation edge between them.

## 3. LLM activity ↔ snapshot alignment

Alignment is **positional**, not name- or content-based:
`activity = current_activities[act - 1]` (`tracking/column_entity_approach.py:53`;
the identical unguarded line exists at `tracking/column_approach.py:33`). The
assumption is that `descript()`'s dict has exactly one entry per
`tracker.analyze_changes()` call, in the same order. A guard against a short
activities list already exists (`:49-52`, see §4 below) but only prevents a
crash — it does not re-establish correct attribution, so snapshot *n* can
silently get labelled with activity *n-1*'s description once one activity is
missing. The same positional assumption appears again in
`prolit_run.py:150-153`, where `NEXT` edges between activities are built from
list order (`current_activities[i]` → `current_activities[i+1]`), independent
of this.

## 4. Granularity levels (`--granularity_level`)

- **1** — full `column_entitiy_vision()` diff, but `prolit_run.py:131` filters
  the entities actually written to Neo4j down to a small random sample
  (`entities_to_keep`) per activity — a lightweight/demo graph.
- **2** — same diff and the same random-sampling computation runs inside
  `column_entitiy_vision` (`:232`), but `prolit_run.py:134` writes *all*
  entities anyway, so the sampling result is computed and then ignored; the
  written graph is identical to level 3.
- **3** (default) — full diff, no sampling computed, all entities/columns
  written. This is the "complete" row+column-level graph.
- **4** — skips `column_entitiy_vision()` entirely and calls `column_vision()`
  (`tracking/column_approach.py`) instead: Column nodes and column-level
  `GENERATION`/`USED`/`INVALIDATION`/derivation edges only — no Entity
  (cell/row) nodes or relations at all.

## 5. `train_test_split` and influence ordering

The split itself happens inside each pipeline file, e.g.
`pipelines/titanic_influence_preprocess_test.py:59`:
`X_train, X_test, y_train, y_test = train_test_split(df, y, test_size=0.2, random_state=42)`
— called with no `tracker.analyze_changes(df)` after it, so it is structurally
invisible to the tracker (Step 5, bug 4). `random_state` is fixed in every
pipeline checked (`42`, or a module-level `RANDOM_STATE`), so the split is
reproducible run-to-run given the same library versions, but reproducibility
is not provenance: nothing in `tracker.changes` records which original row
went to train vs. test.

On the influence side, `influenciae/base_analyzer_global.py:58-78`
(`extract_point_data`, mirrored in `run_firstOrder.py` and
`base_analyzer_local.py`) reads a row purely **positionally** out of the
already-split training array: `X_data.iloc[idx]`, where `idx` is the position
the influence calculator assigned inside `X_train`/`X_test` — a position that
exists only after `train_test_split` ran and has no stored link back to the
original DataFrame's index labels. `_format_points` then packages
`{"training_index": idx, "features": features_dict, ...}` (`:92-104`) and
that JSON is what reaches `streamlit_app.py`.

Critically, `streamlit_app.py` never uses `training_index` to look anything
up in Neo4j — only `features_dict` (the row's values) is passed to
`create_fingerprint_url` (§6). So the one piece of information that *could*
have been a stable link (the split position) is discarded, and the value
fingerprint is the only thing standing in for it — which is exactly the
mechanism that breaks under duplicate rows.

## 6. Influence/SHAP ↔ graph linkage (`streamlit_app.py`)

`format_influence_df()` (`:310`) takes each influence result's `features`
dict and calls `create_fingerprint_url(features)` (`:344-382`), which builds:

```cypher
MATCH (n:Entity)
WHERE (n.feature_name = 'Age' AND n.value = 28.0) OR (n.feature_name = 'Fare' AND n.value = 7.25) OR ...
WITH n.index as idx, collect(n) as row_nodes, count(n) as match_count
ORDER BY match_count DESC
LIMIT 1
RETURN row_nodes
```

i.e. one `OR` condition per feature-value pair, grouped by `n.index`, highest
match count wins. This is a value fingerprint over the *whole feature
vector*, with no row id involved.

**Concrete failure:** a titanic pipeline fills missing `Age` with the median
(e.g. `28.0`) for many passengers. Suppose the model finds training position
37 influential and that passenger's row is
`{Age: 28.0, Fare: 7.25, Sex: 0, Embarked: 1}`. If any *other* passenger in
the graph happens to have the same imputed `Age` and also matches on the
other columns (plausible once imputation collapses variance, or simply by
coincidence on a small categorical feature set), both rows' `n.index` groups
satisfy every `OR` clause and tie on `match_count`. `ORDER BY ... LIMIT 1`
then returns whichever one Neo4j happens to return first — not necessarily
training position 37's actual row. The returned "Graph Link" can point at
the wrong passenger's provenance with no error or warning (Step 5, bug 5).

## 7. Neo4j error handling (`graph/neo4j.py`)

`Neo4jQueryExecutor.query()` (`:62-83`) wraps `session.run(...).data()` in a
bare `try/except Exception`, logs via `CustomLogger.error` and
`print(f'[NEO4J ERROR] ...')`, and returns `None` either way — it never
re-raises. Every `Neo4jQueries` method (`add_activities`, `add_entities`,
`delete_all`, ...) calls `query()`/`insert_data_batched()` and ignores the
return value, and `prolit_run.py` never checks `neo4j.add_activities(...)`'s
result either. A write that fails for any reason (bad data, constraint
violation, connection drop) leaves the run looking identical to a successful
one — `prolit_run.py` still exits normally (Step 5, bug 6).

`delete_all()` (`:144-158`) is a single unbatched
`MATCH (n) DETACH DELETE n` — on a large graph this can exceed Neo4j's
transaction memory limit, fail, and — via the swallowed-error behaviour above
— let the run continue writing on top of whatever was left from the previous
run.

## 8. Known weaknesses

| # | Weakness | Where | Mitigation status |
|---|---|---|---|
| 1 | Neo4j write errors are swallowed; caller never checks the result | `graph/neo4j.py:62-83` (`query()`) | **Not mitigated.** Still returns `None` on any exception; no committed or uncommitted fix found. |
| 2 | `delete_all()` is a single unbatched `DETACH DELETE`, can OOM and silently fail | `graph/neo4j.py:144-158` | **Core unchanged.** A batched `clear_graph()` workaround exists, but only in `stress_test/run_stress_test.py` (committed at `ba69736`) — it calls the driver directly in a `LIMIT 10000` loop and never touches `graph/neo4j.py`. Anyone running `prolit_run.py` directly still hits the unbatched version. |
| 3 | Activity ↔ snapshot alignment is positional (`current_activities[act-1]`) and silently mis-attributes once counts diverge | `tracking/column_entity_approach.py:53`; same pattern unguarded at `tracking/column_approach.py:33` | **Partially mitigated** for the entity-level path only: a bounds guard against `IndexError` was committed at `da0045c` (`column_entity_approach.py:49-52`). It only prevents the crash — attribution is still wrong once one snapshot is skipped. The granularity-4 path (`column_approach.py`) has no guard at all. |
| 4 | Row/column identity is entirely value-based: `(value, column, index_label)` for entities, whole-column value+index string for columns | `tracking/column_entity_approach.py:62-227` and `tracking/column_approach.py` (same pattern) | **Not mitigated.** This is core diffing logic; no `_rid`-style persistent id exists anywhere in `tracking/`. |
| 5 | `eval()` on LLM-produced text | `tracking/column_entity_approach.py:59`, `tracking/column_approach.py:39` | **Not mitigated.** `LLM/llm_extract.py`'s tolerant parsing (committed at `f34ad36`) changed how the *string* is extracted from the LLM response, not how it's parsed — the caller still runs `eval()` on whatever comes back. |
| 6 | Influence/SHAP results are linked back to the graph by a value fingerprint over all features, ties resolved arbitrarily | `streamlit_app.py:344-382` (`create_fingerprint_url`) | **Not mitigated.** `training_index` from `influenciae/` (a split-relative position) is computed but discarded before this step; nothing resolves ties or flags ambiguity. |
| 7 | `train_test_split` is untracked: no `tracker.analyze_changes` call follows it in any pipeline checked | `pipelines/titanic_influence_preprocess_test.py:59`, `pipelines/census_preprocess.py:74`, etc. | **Not mitigated / not core's problem to fix alone** — it's a pipeline-authoring gap the docs don't call out (related to the `tracker.subscribe()`-ordering caveat already written up in `stress_test/ISSUE.md` item 5). |

Mitigation provenance for the record: `git log` on this branch shows
`da0045c` (IndexError guard) and `f34ad36` (tolerant LLM-output extraction)
as committed fixes already on `ssg-lugia-stress-test`/`phase0-setup`; the
batched `clear_graph()` was committed at `ba69736` but lives only in
`stress_test/`, not in `graph/neo4j.py`. No other listed weakness has any
fix, committed or uncommitted, anywhere in the repo as of tonight.
