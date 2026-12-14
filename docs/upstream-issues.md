Five issues found while setting up PROXAI and reproducing some of its
known bugs on a fork. Branch `phase1-rid`, commits cited below. Reported
together since they surfaced in the same pass; happy to split into
separate issues if preferred.

## 1. `eval()` on raw LLM output

File: `tracking/column_entity_approach.py`, line 59 (and
`tracking/column_approach.py`, line 39, same pattern).

```python
used_cols = eval(used_columns_giver.give_columns(df1, df2, activity_code, activity_description))
```

`give_columns()` returns whatever text the LLM produced for "which columns
did this operation use", and that text is passed straight to `eval()`.
Any LLM output that happens to be valid Python executes, not just gets
parsed. Repro: have `give_columns()` return
`"__import__('os').system('whoami')"` and call `column_entitiy_vision()`;
it runs the command instead of raising an error.

Fix on my branch (commit `44e780e`): `LLM/llm_extract.py` gained
`parse_str_list()`, which tries `json.loads` then `ast.literal_eval`
(neither executes code), checks the result is a flat list of strings, and
raises `ValueError` otherwise. Both call sites now use it.

## 2. `extracted_code.py` is overwritten with no backup

File: `LLM/LLM_formatter.py`, `standardize()`, lines 115-116 (before the
fix).

```python
filename = 'extracted_code.py'
with open(filename, 'w') as file:
    file.write(code_to_write)
```

Every run of `prolit_run.py` without `--use_manual_code` overwrites
`extracted_code.py` unconditionally, including on a run that later fails.
This destroyed an uncommitted manual version of that file in one of my own
sessions, with no way to recover it (it was never committed, so git had
nothing to restore from).

Fix on my branch (commit `162fc2a`): `backup_before_overwrite()` copies
the existing file to `extracted_code.py.bak` (overwritten each call) and
prints a warning before the write happens.

## 3. Fenced-code extraction breaks on a stray language tag

File: `LLM/LLM_formatter.py`, `standardize()`, line 101 (before the fix).

```python
extracted_text = re.search("```(.*?)```", response, re.DOTALL)
```

Against the local Ollama model (`qwen2.5:7b`), this reproducibly (3/3
tries, on `pipelines/census_pipeline.py`) captured a response whose fenced
block opened bare and then had `python` as its own first line, which this
regex includes verbatim. `extracted_code.py` then started with a bare
`python` statement, and `from extracted_code import run_pipeline` failed
with `NameError: name 'python' is not defined`.

Fix on my branch (commit `3c81100`): `extract_code_block()` strips a
language tag whether it's attached to the fence or on its own line, and
`extract_and_clean_python()` runs `ast.parse()` on the result before
anything is written, raising instead of writing invalid Python. Still
open: the same model sometimes returns syntactically valid Python that is
missing the `run_pipeline` function wrapper entirely (body code at module
scope), which `ast.parse` cannot catch since it is not a syntax error.

## 4. Three bugs in `pipelines/census_pipeline.py`

All at their pre-fix line numbers (commit `3c81100`, the parent of the fix):

- Line 64: `df['prova'] = df['prova2']` references a column that is never
  created, so the pipeline raises `KeyError` on any input.
- Line 68: `df = df.rename(columns={'hours-per-week': 'hw'}, inplace=True)`
  combines `inplace=True` (mutates and returns `None`) with reassignment,
  so `df` becomes `None` right after.
- Line 47: `df[columns].applymap(str.strip)` calls `DataFrame.applymap`,
  which was removed in pandas 3.0 (deprecated since 2.1).

Fix on my branch (commit `68a96d6`): removed the dead `prova` line, dropped
`inplace=True` from the rename, changed `applymap` to `map`. Also added
`random_state=42` to the pipeline's `df.sample()` call (line 38), which had
none, so results were not reproducible run to run.

## 5. In-frame row-identity columns break 5 of 12 example pipelines

Not a bug in this repo today, context for a design question. My fork
(`phase1-rid`, commit `44e780e`) added persistent row identity via two
hidden DataFrame columns (`_rid`/`_src`) so provenance can survive
`reset_index`/`concat`. Auditing all 12 pipelines under `pipelines/` for
whether these two columns would reach a model or encoder found 5 that
break: `census_ml_pipeline.py` and `old_order_pipeline.py` leak them into
`model.fit()`/a `ColumnTransformer(remainder='passthrough')`;
`census_preprocess.py`/`census_preprocess_wrong.py` crash on
`df.columns = names` once the column count changes; `compas_pipeline.py`
crashes because `columns.difference()` drops `_rid` before the next
tracked snapshot. Full table in `NOTES.md`'s phase1-rid entry on my fork.
`docs/rid-design.md` compares three designs for row identity and
recommends an index-level approach instead, which avoids 2 of these 3
crash cases without auditing every pipeline by hand. Raising mainly to ask
whether row identity is something upstream wants at all, and if so, which
of the three designs fits the project's direction before more effort goes
into either.
