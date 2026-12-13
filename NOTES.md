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
