# PROXAI

Captures provenance of pandas preprocessing pipelines into Neo4j (Activity /
Entity / Column nodes + USED/GENERATION/INVALIDATION/derivation edges), and
links SHAP / training-data-influence results back onto that graph.

## Running it

- `.\proxai setup` — one-time: venv (`venv\Scripts\python.exe`, 3.11),
  packages, `KEY.py` stub, Neo4j image, Ollama model.
- `.\proxai status` — show venv / Neo4j / Ollama state.
- `.\proxai demo` — Census pipeline end to end, granularity 3.
- `.\proxai gui` — Streamlit app (`streamlit_app.py`) at localhost:8501.
- `.\proxai run <args>` — `prolit_run.py` with your own `--dataset`/`--pipeline`/
  `--granularity_level` etc.
- `.\proxai up` / `down` / `reset` — Neo4j (Docker) + Ollama lifecycle.
- Neo4j browser: http://localhost:7474 (`neo4j` / `adminadmin`).
- LLM backend defaults to local Ollama (`qwen2.5:7b`); Groq is opt-in via
  `PROXAI_LLM_BACKEND` in `.env`.

## Where things live

- `prolit_run.py` — the pipeline: LLM standardization → activity description →
  diffing → Neo4j writes. See `docs/architecture.md` for the full flow.
- `tracking/` — snapshot capture (`tracking.py`) and diffing
  (`column_entity_approach.py` row+column, `column_approach.py` column-only).
  `tracking.tracking.subscribe(df, source=...)` tags rows with persistent
  `_rid`/`_src` columns; call `tracking.tracking.drop_hidden_columns(df)`
  (idempotent) before building the `X` passed to `model.fit` so they never
  leak in as features.
- `graph/` — Neo4j connector/queries (`neo4j.py`) and node/edge builders
  (`structure.py`).
- `LLM/` — LLM-backed pipeline standardization and activity description.
- `influenciae/` — SHAP / influence-function scripts, run as subprocesses from
  `streamlit_app.py`.
- `pipelines/` — example pipelines (census, titanic, car, SSG-LUGIA, ...).
- `stress_test/` — a stress-test harness on this branch; see its `ISSUE.md`
  for prior bug reports.

## Tests

`pytest` from the repo root. Tests under `tests/` drive `ProvenanceTracker`
directly on small hand-built DataFrames and do not require Neo4j or an LLM
unless marked otherwise.

## Standing rules for this work (do not violate without being asked)

- Never match provenance rows by value; row identity is `_rid`-based
  (`tracking/tracking.py`).
- Never call `eval()` on LLM output; use `LLM/llm_extract.py`'s parsers.
- Do not modify upstream logic in `tracking/`, `graph/`, `LLM/`, or
  `prolit_run.py` without explicit instruction.
- Small commits on feature branches; never push without being asked.
- Do not touch or commit pre-existing uncommitted changes that aren't yours
  to stage.

## Safety rules around `prolit_run.py` / `extracted_code.py`

- Before ANY command that runs `prolit_run.py`, copy `extracted_code.py` to
  `extracted_code.py.bak-<timestamp>` and restore it afterwards. Never use
  `git stash` for this — it also stashes the untracked `proxai.ps1`/
  `proxai.cmd` scripts themselves, breaking the `.\proxai` wrapper mid-task.
- Don't touch uncommitted stress-test files: `LLM/llm_client.py`,
  `stress_test/*`, and `extracted_code.py`'s current (uncommitted) content.
- Seed any sampling (`random_state=42`) in any comparison run.
