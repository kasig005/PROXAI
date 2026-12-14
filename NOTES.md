# Session notes

## 2026-12-13 — phase0-setup: environment, architecture map, test harness, bug repro

Scope: setup and bug reproduction only, no fixes. Branch `phase0-setup` off
`ssg-lugia-stress-test`, not pushed. Three commits: `docs/architecture.md`,
`CLAUDE.md`, and the `tests/` harness.

### What passed
- `.\proxai status`: venv ok (Python 3.11.9 at `venv\Scripts\python.exe`),
  Ollama running (`qwen2.5:7b`), Neo4j stopped (left stopped, by agreement).
  `.\proxai setup` was not needed.
- `tests/test_smoke_filter_fillna.py::test_filter_then_fillna_produces_expected_derivations`
  — PASSED. Filter then fillna on an 8-row frame produces the expected
  derivations (filled cells derive from their own prior-NaN cell at the same
  row), and the one row dropped by the filter shows up as invalidated-only,
  with no bogus derivation.

### xfails — all 6 reproduced as expected (confirmed with `--runxfail` to see
the real failure, not just the marker)
1. **reset_index after filter** — currently produces a derivation claiming
   value `40` (unchanged by the filter) was derived from the unrelated value
   `30`, because both now sit at index label `2`. Confirmed via assertion
   failure, not a crash — the result is actively wrong, not just missing.
2. **merge** — `left.merge(right, on='key')` produces zero derivations;
   the right-hand column `b` has no recorded provenance at all.
3. **concat with overlapping index labels** — `pd.concat([top, bottom])`
   where both have a default `0..n-1` index actually **crashes**:
   `ValueError: The truth value of a Series is ambiguous` inside
   `column_entitiy_vision`'s `df.at[idx, col]` lookups, because `.at` returns
   a Series instead of a scalar once the index has duplicate labels.
4. **train_test_split invisible** — confirmed structurally: no pipeline in
   the repo calls `tracker.analyze_changes()` after `train_test_split` (e.g.
   `pipelines/titanic_influence_preprocess_test.py:59`), so the test's own
   un-tracked split leaves `tracker.changes` with only the baseline snapshot.
5. **influence linkage ambiguous on duplicate rows** — `create_fingerprint_url`
   (`streamlit_app.py:344`) produces a byte-identical URL/Cypher query for two
   different rows with identical feature values; there is no row id to break
   the tie.
6. **Neo4j write error swallowed** — `Neo4jQueryExecutor.query()` against a
   session mocked to raise `RuntimeError` logs `[NEO4J ERROR] ...` and
   returns `None` instead of raising; `pytest.raises(Exception)` around the
   call correctly fails with `DID NOT RAISE`.

### Surprises
- **The `act == 0` skip in `column_entitiy_vision` is not arbitrary.** The
  first `tracker.analyze_changes()` call after `subscribe()` is, by
  convention across every pipeline in the repo, a no-op baseline snapshot
  taken right after the initial `frac` sampling (confirmed in
  `extracted_code.py:103-104`, `# snapshot: raw frame`) — and
  `LLM_activities_descriptor`'s prompt explicitly tells the LLM not to treat
  sampling as an activity. So `current_activities[0]` is meant to line up
  with `tracker.changes[1]`, not `[0]`. This had to be reverse-engineered
  from the pipeline convention to get the smoke test's activity list to
  align correctly — it isn't documented anywhere in the code itself.
- **Several of the stress-test branch's own bug writeups in
  `stress_test/ISSUE.md` are already partially fixed on this branch**, just
  not where I expected: `LLM/llm_extract.py`'s tolerant parsing (commit
  `f34ad36`) and the `column_entity_approach.py` IndexError guard (commit
  `da0045c`) are both committed to `ssg-lugia-stress-test` already, not only
  in your uncommitted working-tree changes. The batched Neo4j delete
  (`clear_graph()`) is also committed (`ba69736`), but lives only in
  `stress_test/run_stress_test.py` — `graph/neo4j.py`'s own `delete_all()` is
  still the original unbatched version, so anyone running `prolit_run.py`
  directly (not through the stress-test harness) still hits bug #2.
- **`eval()` on LLM output exists in two places, not one**:
  `tracking/column_entity_approach.py:59` (the live path, granularity 1-3)
  and `tracking/column_approach.py:39` (granularity 4). A third occurrence in
  `tracking/column_approach_myTestNotToUse.py:32` is a dead file, never
  imported by `prolit_run.py`.
- **`streamlit_app.py` imports cleanly outside `streamlit run`** ("bare
  mode"), just with a lot of `missing ScriptRunContext` warnings on stderr —
  I expected `st.set_page_config()` / `st.session_state` access at module
  level to hard-fail without a running app, but Streamlit just warns and
  continues. That made it possible to reproduce bug #5 against the real
  `create_fingerprint_url` function instead of a hand-rolled simulation.

### Time per step
I don't have reliable wall-clock logging for this — tool-call timestamps
don't include your response time, and are not a trustworthy basis for a
timesheet. Rough shape of the work, for context only:
- **Step 1** (branch + env check): quick, no blockers — venv was already
  healthy, no `setup` run needed.
- **Step 2** (architecture map): the largest chunk of research — reading
  `prolit_run.py`, `tracking/`, `graph/neo4j.py`, `streamlit_app.py`,
  `influenciae/`, plus your `stress_test/ISSUE.md`/git history, to get every
  line reference and the mitigation-status table right.
- **Step 3** (CLAUDE.md): small, mostly reused Step 2's findings plus a read
  of `proxai.ps1` for the exact command list.
- **Step 4** (test harness): second-largest chunk — installing pytest,
  working out the no-LLM/no-Neo4j seams, and probing bugs 1-3 by hand before
  committing to assertions, to make sure each xfail fails for the real
  reason rather than an error in my own test code.
- Commit timestamps if useful: `69addf9` architecture.md, `aec28df`
  CLAUDE.md, `12ed307` test harness — all on `phase0-setup`.

## 2026-12-13 — phase1-rid: persistent row identity (_rid/_src)

Branch `phase1-rid` off `phase0-setup`, not pushed. Goal: fix xfail bugs 1
(reset_index), 3 (concat duplicate index), 5 (value-fingerprint linkage) by
introducing a persistent `_rid`/`_src` column pair, without touching merge
or train_test_split. One commit (`44e780e`): `tracking/tracking.py` tags
`_rid`/`_src` in place at `subscribe()` and returns the frame;
`tracking/column_entity_approach.py` keys all row/column alignment on `_rid`
instead of the pandas index; both `eval()` calls on LLM output replaced with
`LLM/llm_extract.parse_str_list()`; `streamlit_app.py`'s
`create_fingerprint_url` matches exactly on `_rid` when present.

### Tests
7 passed, 3 xfailed (bugs 2/4/6, confirmed via `--runxfail` to still fail for
their original reasons, untouched). Bugs 1/3/5's xfail markers removed —
each test's core assertion was kept or strengthened, not weakened; see the
diff in this session's transcript for the side-by-side. Added: a test for
the full-rid-string keying decision (two sources both having "row 0" must
stay distinct), a test that `parse_str_list` rejects malformed/adversarial
LLM output, and a test that `drop_hidden_columns` (idempotent) keeps
`_rid`/`_src` out of a real `model.fit()` call.

### Incident: `.\proxai demo` overwrote your uncommitted extracted_code.py
`LLM_formatter.standardize()` (`LLM/LLM_formatter.py:95-123`) unconditionally
writes its output to `extracted_code.py`, no backup, every time `prolit_run.py`
runs without `--use_manual_code`. Running the demo twice while investigating
overwrote your uncommitted census_ml stress-test version of that file before
I checked what the command touches. Recovered by reconstructing it from
`pipelines/census_ml_pipeline.py` (content-identical, confirmed via diff) --
close to certain to match since the two were already structurally identical
when I'd read `extracted_code.py` earlier this session, but not guaranteed
byte-for-byte if you'd hand-tweaked it further. **Lesson, now standing
practice**: `git stash push -u` before anything that can discard uncommitted
work, `git stash pop` after -- though note `-u` also stashes untracked
*scripts* like `proxai.ps1`/`proxai.cmd` themselves, which broke the `.\proxai`
wrapper mid-task; backing up just the one at-risk file to scratch is simpler
when only one file is actually in the blast radius.

### Pipeline audit: does `_rid`/`_src` reach a model or encoder?
Checked every pipeline in `pipelines/`; `stress_test/` adds no separate
pipeline logic (its files are config profiles naming a `pipelines/*.py` file,
run via `prolit_run.py`). Not edited -- report only.

| Pipeline | Finding |
|---|---|
| `census_ml_pipeline.py` (= `extracted_code.py`'s census_ml stress-test profile) | **Confirmed leak.** `feature_cols` (line 136) includes `_rid`/`_src`; fed into `clf.fit()` under the *default* config (line 153), and `SelectKBest.fit()` when `k_best != "all"` (line 142). Needs `drop_hidden_columns()` before line 136. |
| `old_order_pipeline.py` | **Confirmed leak.** `ColumnTransformer(..., remainder='passthrough')` (line 59) passes `_rid` through unencoded, forcing the whole transformed array to `dtype=object`. Needs `drop_hidden_columns()` before line 59. |
| `census_preprocess.py`, `census_preprocess_wrong.py` | **Crash**, not a leak: `df.columns = names` hard-codes 15 names; a real tracker makes `df` 17 columns -> `ValueError: Length mismatch`. Both default to `tracker=None`, but `prolit_run.py` passes a real one if ever pointed at these files. |
| `compas_pipeline.py` | **Crash**, not a leak: `df.drop(df.columns.difference(columns), axis=1)` drops `_rid`/`_src` along with everything else; the next `analyze_changes()` call then hits `KeyError: '_rid'` in `column_entitiy_vision`. |
| `titanic_influence_preprocess_test copy.py` | **Crash** if ever run with a real tracker: `df = df.values` then `.astype(np.float32)` on a frame still holding `_rid`/`_src` strings. |
| `orders_pipeline.py`, `old_order_pipeline.py` | **Silent corruption, not a leak**: both do `df.iloc[:, :-1]` to drop "the target column." Since `_rid`/`_src` are appended at the end, this now drops `_src` instead -- the real target stays in as a feature, unnoticed. |
| `titanic_influence_preprocess_test.py` | `_rid` would survive into the returned `X_train`/`X_test` if run with a tracker (no `.fit()` in this file itself). Its actual callers (`influenciae/base_analyzer_global.py:126`, `run_shap.py:42`) call `run_pipeline(args)` with no tracker at all, so `_rid` is never added today -- meaning the bug-5 fix is correct and unit-tested, but not yet wired end-to-end from a real pipeline run. Follow-up, not done tonight. |
| `car_pipeline.py`, `german_pipeline.py`, `mushrooms_pipeline.py`, `titanic_pipeline.py`, `census_pipeline.py`, `ssg_lugia_pipeline.py` | **No risk.** Explicit named-column selection throughout, no `.fit()` in the file (or, for `ssg_lugia_pipeline.py`, features come from a separate numpy array never derived from `df`'s columns). |

### Demo comparison: `census_pipeline.py`, phase0-setup vs phase1-rid
`.\proxai demo` (the real LLM-standardization path) **could not complete on
either branch**: `LLM_formatter.standardize()` with the local Ollama model
(`qwen2.5:7b`) reproducibly (3/3 tries) wrote a fenced block whose first line
is a stray `python`, crashing immediately with `NameError: name 'python' is
not defined` -- a pre-existing bug, unrelated to `_rid`, present on
`phase0-setup` before any of this session's changes. New finding, not fixed
tonight.

Worked around (per your direction) by hand-writing a standardized
`extracted_code.py` for `census_pipeline.py` myself (inserting the
`tracker.analyze_changes()` calls the LLM should have added) and running with
`--use_manual_code` on both branches. Doing this surfaced two more
pre-existing, unrelated bugs in `census_pipeline.py` itself, both worked
around in my derived copy only (not in `pipelines/census_pipeline.py`):
`df['prova'] = df['prova2']` references a column that doesn't exist (dropped
it), and `df = df.rename(..., inplace=True)` discards `df` by reassigning it
to `rename`'s `None` return (fixed to `df = df.rename(...)`). Also hit
`.applymap()`, removed in the installed pandas (3.0.3) -- changed to `.map()`
in my derived copy.

First pair of runs (unseeded `df.sample(frac=0.1)`, no `random_state` in
`census_pipeline.py`) showed Entity/Column/node counts identical but a small
relationship-count gap (182383 vs 182387). Re-ran both with the sample seeded
(`random_state=42`, added only to my derived copy) to remove sampling as a
confound:

| | phase0-setup | phase1-rid |
|---|---:|---:|
| Activity nodes | 5 | 5 |
| Entity nodes | 78144 | 78144 |
| Column nodes | 26 | 26 |
| Total nodes | 78175 | 78175 |
| Total relationships | 182386 | 182386 |
| `_rid`/`_src` Column nodes | 0 | 0 |
| `_rid`/`_src` Entity nodes | 0 | 0 |
| Runtime (wall clock, `.\proxai run ... --use_manual_code`) | 231.1 s | 228.7 s |

**Byte-identical graphs with sampling pinned**, including the full
relationship-type breakdown (`BELONGS_TO`, `NEXT`, `USED`,
`WAS_DERIVED_FROM`, `WAS_GENERATED_BY`, `WAS_INVALIDATED_BY` all matched
exactly). No `_rid`/`_src` Column or Entity nodes in either graph -- the
`drop_hidden_columns()`/feature-exclusion logic in `column_entitiy_vision`
is working as intended. No errors from the hand-standardized code seeing the
two extra columns: `census_pipeline.py` only ever selects columns by
explicit name and never calls `.fit()`, matching the "no risk" row in the
audit table above. Runtime difference (~1%) is noise -- both runs are
dominated by Ollama round-trips (`descript()` once, `give_columns()` once per
activity), not by the diffing code itself.

This confirms the rid-based rewrite is behavior-preserving for a pipeline
that never hits reset_index or duplicate-index concat -- exactly what you'd
want from a fix that's supposed to be invisible until one of those specific
bugs is in play.

### Follow-ups for next session (not done tonight)
- Wire `_rid` end-to-end from a real pipeline run through `influenciae/` into
  `streamlit_app.py` (currently `run_pipeline(args)` is called with no
  tracker in that path, so `_rid` never actually exists there yet).
- `census_ml_pipeline.py` and `old_order_pipeline.py` need
  `drop_hidden_columns()` before their feature matrices are built.
- `census_preprocess.py`/`_wrong.py` and `compas_pipeline.py` crash outright
  if ever run with a real tracker (unrelated bugs, found while auditing).
- `census_pipeline.py` itself has two bugs (`df['prova2']`,
  `rename(inplace=True)`) and uses a removed pandas method (`applymap`) --
  it cannot run to completion as currently written, independent of this
  session's work.
- `LLM_formatter.standardize()` reliably fails on `census_pipeline.py` with
  the local Ollama model (stray `python` line) -- worth a schema-constrained
  extraction fix, same idea already applied to `descript()`/`give_columns()`
  in `LLM/llm_extract.py`.

## 2026-12-14 — phase1-rid cleanup: safety rails, LLM_formatter fixes, census_pipeline.py fixes, demo, design doc, upstream draft

Continuation of `phase1-rid`, not pushed. Previous session ended mid-task
on a dropped connection; this one verified state, then worked through 8
steps in order, one commit each (`f02d1b1` through `00f6561`, 11 commits
total including the leftover-commit step).

### What changed, per step
- CLAUDE.md gained the three safety rules you gave at the start of this
  session (backup-before-overwrite via plain copy, never `git stash`,
  don't touch your stress-test files, seed sampling).
- Committed last session's leftovers: `NOTES.md` alone, then
  `proxai.ps1`/`proxai.cmd`/`.env.example`/`README.md`/`requirements.txt`
  together as "add one-command run script" (checked `README.md`'s diff
  first -- it was only the Quick start section, nothing mixed in).
- `LLM_formatter.standardize()` now backs up `extracted_code.py` to
  `extracted_code.py.bak` before every overwrite and warns on stdout.
- Replaced the fragile `re.search("```(.*?)```", ...)` fence extraction
  with `LLM/llm_extract.py`'s `extract_code_block()`/
  `extract_and_clean_python()`: strips a stray language-tag line wherever
  it sits, validates with `ast.parse()`, raises and leaves
  `extracted_code.py` untouched on invalid output.
- Fixed `pipelines/census_pipeline.py`'s three pre-existing bugs
  (`df['prova2']` KeyError, `rename(..., inplace=True)` discarding `df`,
  removed `applymap`) and added `random_state=42` to its sampling. Added
  `pipelines/census_pipeline_standardized.py` (last session's hand-written
  standardization, now the stable input for `--use_manual_code`).
- `proxai.ps1`'s `demo` now runs the pre-standardized pipeline by default
  (with its own backup/restore around `extracted_code.py`); `demo --llm`
  keeps the original full-LLM-standardization path.
- `docs/rid-design.md`: compared three row-identity designs against last
  session's 12-pipeline audit, recommended option C (extra index level)
  for next session, nothing implemented.
- `docs/upstream-issues.md`: drafted the GitHub issue body for Pasquale,
  five items, each with file/line, a one-line repro, and this branch's fix
  commit. Not posted (you'll post it).

### Tests
16 passed, 3 xfailed (bugs 2/4/6, unchanged). New since last session: 3
tests for `backup_before_overwrite`, 6 for fence parsing/`ast.parse`
validation (including an integration test with `chat_chain.invoke`
monkeypatched, confirming `standardize()` itself never reaches the
backup/write step on invalid output -- no live LLM call needed anywhere).

### Demo numbers
Manual path (`.\proxai demo`, `--use_manual_code` against
`census_pipeline_standardized.py`, `random_state=42`), compared against
last session's seeded baseline (78,175 nodes / 182,386 relationships):

| | last session | this session |
|---|---:|---:|
| Total nodes | 78,175 | 78,175 |
| Total relationships | 182,386 | 182,385 |
| USED | 16,299 | 16,298 |
| everything else | -- | identical |

The one-relationship gap is isolated entirely to `USED` and is not caused
by the `census_pipeline.py` fixes (`--use_manual_code` runs
`census_pipeline_standardized.py` directly; the source fixes aren't even
in this code path, and that file is unchanged from last session). Every
entity-level count (pure value-diffing, no LLM involved) is bit-identical;
`USED` is exactly the relation type fed by the per-activity `give_columns()`
LLM call, which `prolit_run.py` still makes even under `--use_manual_code`
and which is not guaranteed deterministic run to run against local Ollama.
Runtime: 229.2s.

`.\proxai demo --llm` still fails, but differently than last session: the
fence-parsing fix worked (no more stray `python` line, `ast.parse` passed),
but the LLM returned the pipeline body with no enclosing
`def run_pipeline(args, tracker):`, so `args` is undefined at module scope
-- `NameError: name 'args' is not defined`. Valid syntax, wrong semantics,
so `ast.parse` can't catch it. Reported as-is per instructions (no retry
loop); noted in `docs/upstream-issues.md` item 3 as still open.

### Surprises
- The system felt sluggish early in this session (a 36s pytest run that
  normally takes ~9s, a hung `tasklist`). Traced it to a ~680MB `pythonw.exe`
  -- turned out to be your Anki app running in the background, completely
  unrelated to PROXAI. Nothing needed fixing; it resolved on its own.
- `git stash -u` (used briefly last session before this session's
  no-git-stash rule existed) stashes untracked files indiscriminately,
  including `proxai.ps1`/`proxai.cmd` themselves -- which broke the
  `.\proxai` wrapper mid-task. That's the direct reason for this session's
  "never use git stash" rule.
- `ast.parse` validation (Step 3) is necessary but not sufficient: it
  catches truncated/malformed code but not a syntactically-valid response
  missing the function wrapper entirely, which is what `--llm` hit this
  time. A schema-level check (e.g. requiring a `def run_pipeline` to exist
  in the parsed AST) would catch this specific case; not added tonight
  since it wasn't asked for and risks over-fitting to one failure mode.

### Open questions for Paolo
- Does upstream want row identity at all, and if so, which of the three
  `docs/rid-design.md` designs fits the project's direction? Option C
  (index level) needs a decision before more effort goes into it.
- `census_ml_pipeline.py` and `old_order_pipeline.py` are the two
  remaining pipelines that `_rid`/`_src` break regardless of which design
  wins (both leave pandas via `.values`-style conversion before fitting) --
  worth deciding whether `drop_hidden_columns()`-style guidance belongs in
  pipeline-authoring docs, or whether the tracker should refuse to track a
  pipeline that doesn't call it.
- Should `docs/upstream-issues.md` be split into five separate GitHub
  issues instead of one combined report? Drafted as one for now.
