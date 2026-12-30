# PROXAI: instructions for Claude Code

PROXAI records what a pandas preprocessing pipeline did to every row, column
and cell, stores it in Neo4j as a W3C PROV style graph, and links model
explanations (SHAP, First-Order influence, TracIn) back to that graph.

This is Gupenrakuru's fork (`kasig005/PROXAI`). Pasquale Leonardo Lazzaro
(Roma Tre) owns the original (`pasqualeleonardolazzaro/PROXAI`).

**Goal of the current work:** close the loop from a wrong prediction to the
pipeline step that caused it. Given suspicious training rows, PROXAI should name
the responsible operator or data source and explain it in plain words.

## Read first, every session

1. `PLAN.md`: the current phase, its tasks and its "done when" check. Work only
   on the current phase unless told otherwise.
2. The newest entry in `NOTES.md`: what happened last and what is still open.
3. `HANDOFF.md`: only when you need background, past results or the reason for a
   decision.
4. `docs/architecture.md`: before changing `tracking/`, `graph/`, `LLM/` or
   `prolit_run.py`. It was written before row identity (`_rid`) landed, so its
   sections 2, 6 and 8 describe the old value-based matching and the old
   `eval()` calls. Its section 4 is also wrong about granularity 2 (see below).
   Trust the code over it there.

`PLAN.md`, `HANDOFF.md` and `internship/` exist only on this machine. They are
listed in `.git/info/exclude` because they hold private meeting notes and the
fork is public. Never commit them, never `git add -f` them, and never copy
supervisor comments, hours or admin details into a tracked file, a commit
message, an issue or a PR.

## Running it (Windows, from the repo root)

| Command | What it does |
|---|---|
| `.\proxai status` | Shows venv, Neo4j and Ollama state. Run this first. |
| `.\proxai setup` | One time: venv (Python 3.11), packages, `KEY.py` stub, model, Neo4j image |
| `.\proxai up` / `down` | Start / stop Neo4j. `up` also starts Ollama. The graph is kept. |
| `.\proxai demo` | Census pipeline, 10% sample, granularity 3, pre-standardized. About 4 minutes. |
| `.\proxai demo --llm` | Same, but the LLM rewrites the pipeline first. **Currently broken** (see below). |
| `.\proxai gui` | Streamlit app at http://localhost:8501 |
| `.\proxai run <args>` | `prolit_run.py` with your own arguments |
| `.\proxai reset` | **Deletes the graph data.** Never run it without being asked. |

- Python: `venv\Scripts\python.exe`. Tests: `venv\Scripts\python.exe -m pytest`
- Neo4j browser: http://localhost:7474 (`neo4j` / `adminadmin`, local only)
- LLM: local Ollama `qwen2.5:7b` by default. Groq is opt-in through
  `PROXAI_LLM_BACKEND` in `.env`, with the key in `KEY.py`. Both files are
  git-ignored. Never print or commit their contents.

## Where things live

| Path | What it is |
|---|---|
| `prolit_run.py` | Main entry: standardize, describe activities, run, diff, write to Neo4j |
| `tracking/tracking.py` | `ProvenanceTracker`, `assign_rid`, `drop_hidden_columns` |
| `tracking/column_entity_approach.py` | Row and cell diffing (granularity 1 to 3). Levels 1 and 2 keep only one random used / generated / removed cell per step; only level 3 keeps them all |
| `tracking/column_approach.py` | Column-only diffing (granularity 4) |
| `graph/neo4j.py`, `graph/structure.py` | Neo4j writer; node and edge builders |
| `LLM/llm_extract.py` | The only place LLM output is parsed |
| `LLM/llm_client.py` | Chooses Ollama or Groq |
| `influenciae/*_global.py`, `*_local.py` | Influence, run by the GUI in a separate Python 3.9 environment (`.influenciae_env`, not created on this machine yet) |
| `run_shap2.py`, `backend_metrics.py` | SHAP and accuracy, run by the GUI in the main venv |
| `rag_system/rag_pipeline2.py` | Graph chat entry point: query router, text to Cypher, hybrid retrieval |
| `streamlit_app.py` | GUI, and the link from influence results to the graph |
| `pipelines/` | Example pipelines. Only `datasets/census.csv` ships with the repo. |
| `stress_test/` | Harness: runs a pipeline once per config and scores stage divergence |
| `tests/` | Pytest. Needs neither Neo4j nor an LLM. |
| `docs/` | Architecture map, row identity design, draft upstream issue report |

Unused or duplicate files, all from upstream. Leave them in place so that merges
from upstream stay clean: `tracking/column_approach_myTestNotToUse.py`,
`run_shap.py` (the GUI uses `run_shap2.py`), `rag_system/rag_pipeline.py` (the GUI
uses `rag_pipeline2.py`), `influenciae/run_*Global.py`, `Why+Narratives/`,
`pipelines/titanic_influence_preprocess_test copy.py`.

## How row identity works (branch `phase1-rid`)

- `tracker.subscribe(df, source="A")` adds two hidden columns: `_rid`
  (`"A:0"`, `"A:1"`, ...) and `_src` (`"A"`).
- A second table must be tagged before it is combined with the first:
  `assign_rid(df_b, source="B")`. The `_rid` prefix then says which source each
  row came from.
- Diffs align on `_rid`, never on the pandas index or on cell values.
- `drop_hidden_columns(df)` must run before anything becomes a feature matrix,
  and before `df.columns = [...]`, `.iloc[:, :-1]`, `.values` or
  `ColumnTransformer(remainder="passthrough")`.

| Operation | Tracked correctly today? |
|---|---|
| filter, dropna, fillna, cell edits, `reset_index` | Yes |
| `concat` of tagged sources | Yes |
| `merge` | **No derivations recorded** (xfail bug 2) |
| `train_test_split` | **Invisible** (xfail bug 4) |
| `groupby().agg()` | Not tested. Assume no. |

Whether identity should stay as columns (A), move to a side table (B) or become
an index level (C) is **not decided**. `docs/rid-design.md` recommends C, but
that recommendation is disputed: `merge`, `groupby` and `ignore_index=True` also
throw the index away. Don't build on C until the comparison in `PLAN.md` is done.

## Known problems

- `.\proxai demo --llm`: the model returns valid Python with no `run_pipeline`
  function. Fix: after `ast.parse`, require `def run_pipeline(args, tracker)`.
- Neo4j write errors are swallowed (xfail bug 6). A run can report success after
  writing nothing, so always count nodes after a run.
- `delete_all()` is one unbatched delete, and every run wipes the previous graph.
- Activities are matched to snapshots by position. If the LLM returns too few,
  later steps are skipped or mislabelled.
- The influence path calls `run_pipeline(args)` with no tracker, so `_rid` never
  reaches real influence results yet.
- A step that drops rows *and* changes the columns records the removed cells under
  the wrong column names (`df1.columns[df2.columns.get_loc(col)]`). Until fixed,
  give a filter its own `analyze_changes()` call.
- Renaming a column loses the history of any cell whose value is 0, empty or False
  (truthiness check on `df1r.at[rid, old_col]`).
- The influence code matches rows by value too: `train_lookup` in
  `base_analyzer_global.py`. Duplicate training rows share one score.
- A crash inside the user's pipeline is caught and the run continues with a partial
  graph (`wrapper_run_pipeline`). Check the output for "Captured Exception".
- `census_ml_pipeline.py` and `old_order_pipeline.py` leak `_rid`/`_src` into the
  model. Call `drop_hidden_columns()` before building features.
- `external/SSG-LUGIA` is an empty folder until the submodule is fetched, so the
  `ssg_lugia` profile can't run.

## Rules

**Provenance and data**
- Never match rows by value. Use `_rid`.
- Never call `eval()` on LLM output. Use the parsers in `LLM/llm_extract.py`.
- The LLM may name and describe a step. It must never decide the structure of the
  graph or which operator is to blame. That comes from code and statistics.
- Set `random_state=42` on any sampling or split.
- The model must never see `_rid` or `_src`. Keep a test that proves it.

**Files**
- Before any command that runs `prolit_run.py`, copy `extracted_code.py` to
  `extracted_code.py.bak-<timestamp>` and restore it afterwards. `.\proxai demo`
  already does this; `.\proxai run` does not.
- Never use `git stash`. It has already hidden the run scripts in the middle of a
  task.
- Uncommitted work that is not yours to touch or commit: `LLM/llm_client.py`,
  `extracted_code.py`, `stress_test/compare.py`, `stress_test/run_stress_test.py`,
  `stress_test/noise_floor.py`, `stress_test/weight_sensitivity.py`.
- `stress_test/results/` is git-ignored and is the only copy of those results.
  Don't delete or overwrite it. Copy it first if a run would write there.

**Git**
- One branch per phase. Small commits that say what changed and why.
- Never push, open a PR or post an issue without being asked.
- Changes to upstream logic (`tracking/`, `graph/`, `LLM/`, `prolit_run.py`) need
  a clear go-ahead, because Pasquale and Paolo must be told about them.

## How to work

1. **Plan first.** For anything beyond a small fix, list the files to change and
   the tests to add, then wait for approval.
2. **Failing test, then fix.** Remove an `xfail` marker only when the original
   assertion passes unchanged.
3. **Report what happened,** including failures and odd results. Never tune a
   setup until it gives the wanted answer without saying so.
4. **End each session** with a `NOTES.md` entry: date, what was done, what was
   decided, numbers with the command that produced them, open questions. Leave
   hours for Gupenrakuru to fill in.
5. **Explain in plain words.** He has to defend this work in meetings.
6. **Writing for Paolo or Pasquale:** no em dashes, concise, signed
   "Gupenrakuru". Draft only; he sends it.

## Claims that must not appear in code comments, docs or drafts

- "Explains the model's reasoning." PROXAI explains in terms of training data and
  pipeline steps.
- "Finds the root cause." Say "ranks candidate operators", unless a fix and
  re-run confirmed it.
- "First to combine provenance and explainability."
- "Works on any pandas pipeline", or "supports joins", before that is tested.
- Any result that relied on value matching or on an unseeded split.
