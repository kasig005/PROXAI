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


def extract_block(response: str, open_ch: str = "{", close_ch: str = "}") -> str:
    if not response:
        return ""
    m = _FENCE_RE.search(response)
    body = m.group(1) if m else response
    i, j = body.find(open_ch), body.rfind(close_ch)
    if i != -1 and j != -1 and j >= i:
        return body[i:j + 1].strip()
    return body.strip()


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
