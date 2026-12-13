"""
Shared fixtures for PROXAI's provenance tracker/diffing tests.

None of this needs a running Neo4j instance or LLM backend:
- ProvenanceTracker (tracking/tracking.py) never touches either -- it just
  copies and stores pandas DataFrames.
- column_entitiy_vision (tracking/column_entity_approach.py) never opens a
  Neo4j connection by itself (that only happens in prolit_run.py), but it
  does make one LLM call per activity via
  LLM_activities_used_columns.give_columns() (used to tag which columns an
  activity "used"). That call is stubbed by stub_used_columns below so the
  real `eval()` at column_entity_approach.py:59 runs on a value *we* control
  instead of real LLM output.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tracking.tracking import ProvenanceTracker
from tracking import column_entity_approach as cea
from graph.structure import create_activity


class Args:
    """Minimal stand-in for argparse.Namespace: column_entitiy_vision only reads .granularity_level."""

    def __init__(self, granularity_level=3):
        self.granularity_level = granularity_level


def make_activity(name, context, code):
    return create_activity(
        function_name=name, context=context, code=code, exception_text="no exceptions occurred"
    )


@pytest.fixture
def tracker():
    return ProvenanceTracker()


@pytest.fixture
def stub_used_columns(monkeypatch):
    """Factory fixture: call stub_used_columns(['col1', 'col2']) to control what
    give_columns() reports as "used" for every activity in the current test."""

    def _apply(columns=None):
        cols = columns or []

        def fake_give_columns(self, df_before, df_after, code, description):
            return repr(cols)

        monkeypatch.setattr(cea.LLM_activities_used_columns, "give_columns", fake_give_columns)

    return _apply


@pytest.fixture(autouse=True)
def _no_llm_by_default(stub_used_columns):
    """Every test gets the no-LLM stub (reporting no used columns) unless it
    calls stub_used_columns(...) itself with a different list."""
    stub_used_columns()
