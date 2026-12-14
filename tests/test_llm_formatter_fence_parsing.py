"""
LLM_formatter.standardize() used to do `re.search("```(.*?)```", response)`.
Against the local Ollama model (qwen2.5:7b) that reproducibly (3/3 tries in a
previous session, on pipelines/census_pipeline.py) returned a bare opening
fence followed by a stray "python" line of its own, this captured "python" as
part of the code, which then crashed `from extracted_code import
run_pipeline` with `NameError: name 'python' is not defined`. These tests
use realistic LLM-response strings (not a live LLM call) to pin down the
fix: LLM/llm_extract.py's extract_code_block() / extract_and_clean_python().
"""
import pytest

from LLM.llm_extract import extract_code_block, extract_and_clean_python


FENCED_WITH_ATTACHED_TAG = """Here is the standardized pipeline:

```python
import pandas as pd

def run_pipeline(args, tracker):
    df = pd.read_csv(args.dataset)
    df = tracker.subscribe(df)
    tracker.analyze_changes(df)
```
"""

UNFENCED = """import pandas as pd

def run_pipeline(args, tracker):
    df = pd.read_csv(args.dataset)
    df = tracker.subscribe(df)
    tracker.analyze_changes(df)
"""

# The actual bug: a bare opening fence, then "python" on its own line --
# not attached to the fence, so a naive ```(.*?)``` capture includes it.
STRAY_LANGUAGE_LINE = """```
python
import pandas as pd

def run_pipeline(args, tracker):
    df = pd.read_csv(args.dataset)
    df = tracker.subscribe(df)
    tracker.analyze_changes(df)
```
"""

# Cut off mid-statement -- an unterminated function call.
TRUNCATED = """```python
import pandas as pd

def run_pipeline(args, tracker):
    df = pd.read_csv(args.dataset
    df = tracker.subscribe(df)
```
"""


def test_extract_code_block_strips_attached_language_tag():
    code = extract_code_block(FENCED_WITH_ATTACHED_TAG)
    assert code.startswith("import pandas as pd")
    assert "python" not in code.splitlines()[0]


def test_extract_code_block_handles_unfenced_response():
    code = extract_code_block(UNFENCED)
    assert code.startswith("import pandas as pd")


def test_extract_code_block_strips_stray_language_line():
    code = extract_code_block(STRAY_LANGUAGE_LINE)
    lines = code.splitlines()
    assert lines[0] == "import pandas as pd"
    assert "python" not in lines  # must not survive as its own line


def test_extract_and_clean_python_raises_on_truncated_code():
    with pytest.raises(ValueError):
        extract_and_clean_python(TRUNCATED)


def test_extract_and_clean_python_succeeds_on_well_formed_responses():
    for response in (FENCED_WITH_ATTACHED_TAG, UNFENCED, STRAY_LANGUAGE_LINE):
        code = extract_and_clean_python(response)
        assert "def run_pipeline" in code
        assert "python" not in code.splitlines()[0]


def test_standardize_leaves_extracted_code_untouched_on_truncated_output(monkeypatch):
    """
    standardize() itself (not just extract_and_clean_python) must never
    reach the backup/write step when the LLM output doesn't parse.
    chat_chain.invoke is monkeypatched to return TRUNCATED so this needs no
    real LLM call; any existing pipeline file works as the constructor's
    input since its content is never actually sent anywhere here.
    """
    import LLM.LLM_formatter as llm_formatter_module
    from KEY import MY_KEY

    backup_calls = []
    monkeypatch.setattr(llm_formatter_module, "backup_before_overwrite", backup_calls.append)

    formatter = llm_formatter_module.LLM_formatter("pipelines/car_pipeline.py", api_key=MY_KEY)
    monkeypatch.setattr(formatter, "chat_chain", type("Fake", (), {"invoke": staticmethod(lambda *a, **k: TRUNCATED)})())

    with pytest.raises(ValueError):
        formatter.standardize()

    assert backup_calls == []  # backup_before_overwrite (and the write after it) never ran
