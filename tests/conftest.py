"""Shared fixtures for the memory-engine tests.

The engine reads its storage paths from the environment at import time, so each
test points the AI_WEB_MEMORY_* variables at its own temporary folder and then
reloads the modules of ``core.memory``. That keeps every test's vault, database
and history folder separate without touching the real memory files.
"""

import importlib
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Dependency order: a module that imports a name from another one must be
# reloaded after it, so the fresh paths reach every binding.
MEMORY_MODULES = (
    "config",
    "text",
    "runtime",
    "index",
    "llm",
    "light",
    "rem",
    "deep",
    "retrieval",
    "scheduler",
)


@pytest.fixture()
def engine(tmp_path, monkeypatch):
    """Return a freshly loaded core.memory package with empty temporary storage."""
    monkeypatch.setenv("AI_WEB_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("AI_WEB_MEMORY_FILE", str(tmp_path / "MEMORY.md"))
    monkeypatch.setenv("AI_WEB_DREAMS_FILE", str(tmp_path / "DREAMS.md"))
    monkeypatch.setenv("AI_WEB_MEMORY_DB", str(tmp_path / "memory.db"))
    monkeypatch.setenv("AI_WEB_HISTORY_DIR", str(tmp_path / "history"))
    # Never depend on a vec0 build that happens to be installed on this machine.
    monkeypatch.setenv("AI_WEB_MEMORY_VEC_EXT", str(tmp_path / "missing-vec0.so"))
    # app.py starts its scheduler loops at import when this is truthy, and those
    # loops use the real scheduled-jobs file and provider settings.
    monkeypatch.setenv("AI_WEB_ENABLE_SCHEDULER", "0")
    # app.py calls load_dotenv() at import, which would restore API keys from a
    # checkout .env after the deletions below and break the keyless tests.
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    for name in (
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "ANTHROPIC_API_KEY",
        "HF_API_KEY",
        "OPENROUTER_API_KEY",
        "GROQ_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)

    from core import memory

    for name in MEMORY_MODULES:
        importlib.reload(importlib.import_module(f"core.memory.{name}"))
    module = importlib.reload(memory)
    module.ensure_storage()
    yield module
