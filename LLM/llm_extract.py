"""
Tolerant extraction of a code / data block from an LLM response.

The LLM_* helpers originally did `re.search(r"```(.*?)```", response)` and
returned `None` when the model did not wrap its answer in a fenced block. That
`None` then blew up downstream (`prolit_run.py` line 66
`activities_description.replace(...)`, `eval(None)` in column_entity_approach).
Some models (e.g. openai/gpt-oss-120b) frequently return a bare dict/list with
no fence, which made whole stress-test runs fail.

This falls back through: fenced block -> first `open_ch` .. last `close_ch` ->
the stripped response, so the caller's parser (`ast.literal_eval` / `eval`)
always gets something and raises a clear error if it is genuinely unparseable.
"""

import ast
import json
import re

_FENCE_RE = re.compile(r"```[a-zA-Z0-9_.+-]*\s*\n?(.*?)```", re.DOTALL)
_LANGUAGE_TAG_RE = re.compile(r"^(python3?|py)$", re.IGNORECASE)


def extract_block(response: str, open_ch: str = "{", close_ch: str = "}") -> str:
    if not response:
        return ""
    m = _FENCE_RE.search(response)
    body = m.group(1) if m else response
    i, j = body.find(open_ch), body.rfind(close_ch)
    if i != -1 and j != -1 and j >= i:
        return body[i:j + 1].strip()
    return body.strip()


def extract_code_block(response: str) -> str:
    """
    Extract a Python source block from an LLM response, for
    LLM_formatter.standardize(). Same tolerant fence-stripping as
    extract_block(): fenced-with-attached-tag ("```python\\n...") -> bare
    fence ("```\\n...") -> the raw response if there's no fence at all.

    _FENCE_RE only strips a language tag that's attached to the opening
    fence itself. qwen2.5:7b reproducibly also emits one as its own line
    right after a *bare* opening fence (` ```\\npython\\n<code>\\n``` `),
    which _FENCE_RE's capture group includes verbatim -- that extra line
    then became extracted_code.py's first line and crashed
    `from extracted_code import run_pipeline` with
    `NameError: name 'python' is not defined`. So after fence-stripping,
    also drop a stray bare language-tag line if it is the first non-empty
    line of what's left.
    """
    if not response:
        return ""
    m = _FENCE_RE.search(response)
    body = m.group(1) if m else response
    lines = body.splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    if lines and _LANGUAGE_TAG_RE.match(lines[0].strip()):
        lines.pop(0)
    return "\n".join(lines).strip()


def extract_and_clean_python(response: str) -> str:
    """
    Extract a Python source block from an LLM response and validate it is
    actually parseable, for LLM_formatter.standardize(). Combines
    extract_code_block() with the indentation-normalization standardize()
    always did, plus an ast.parse() check. Raises ValueError -- never writes
    anything, that is the caller's job -- if there is no extractable code or
    what came out is not valid Python (e.g. truncated mid-statement),
    instead of silently handing back something that will blow up whoever
    imports it.
    """
    code = extract_code_block(response)
    lines = code.splitlines()
    cleaned_lines = [
        line.lstrip() if line.lstrip().startswith(("import", "def", "class")) else line
        for line in lines
    ]
    code = "\n".join(cleaned_lines).strip()

    if not code:
        raise ValueError("extract_and_clean_python: no extractable code in the LLM response")

    try:
        ast.parse(code)
    except SyntaxError as e:
        raise ValueError(f"extract_and_clean_python: LLM output is not valid Python ({e})") from e

    return code


def parse_str_list(text: str) -> list:
    """
    Safely parse an LLM-provided "list of column names" string -- replaces
    the bare eval() previously used at tracking/column_entity_approach.py:59
    and tracking/column_approach.py:39. Never executes code: tries
    json.loads, falls back to ast.literal_eval (both data-only parsers),
    then checks the result is actually a flat list of strings. Raises
    ValueError on anything else (unparseable text, or a parseable-but-wrong
    shape like a dict or a list containing non-strings) instead of silently
    running whatever the LLM produced.
    """
    if text is None:
        raise ValueError("parse_str_list: got None, expected a string")

    parsed = _UNSET = object()
    for parser in (json.loads, ast.literal_eval):
        try:
            parsed = parser(text)
            break
        except Exception:
            continue

    if parsed is _UNSET:
        raise ValueError(f"parse_str_list: could not parse as JSON or a Python literal: {text!r}")

    if not isinstance(parsed, list) or not all(isinstance(x, str) for x in parsed):
        raise ValueError(f"parse_str_list: expected a flat list of strings, got: {parsed!r}")

    return parsed
