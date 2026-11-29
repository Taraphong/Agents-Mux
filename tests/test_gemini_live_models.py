"""The Live model picker drops a saved model the catalog no longer lists.

A stale ``gemini_live_model`` (saved when an older catalog offered it) used to
be re-added to the picker, so starting a voice session sent a model the Live
API no longer accepts. The real page functions are run by
``tests/gemini_live_models_harness.js`` against a DOM stub.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "tests" / "gemini_live_models_harness.js"
NODE = shutil.which("node")


@pytest.fixture(scope="module")
def summary():
    if NODE is None:
        pytest.skip("node runs the page script")
    result = subprocess.run(
        [NODE, str(HARNESS)],
        capture_output=True,
        text=True,
        timeout=90,
        cwd=str(ROOT),
        env={**os.environ},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_live_model_picker_drops_a_model_the_catalog_no_longer_lists(summary):
    assert summary["ok"] is True, summary
    assert summary["cases"] == 4
