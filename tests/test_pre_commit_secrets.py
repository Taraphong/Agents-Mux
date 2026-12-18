import os
import subprocess
import sys
import pytest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
HOOK = PROJECT_ROOT / "scripts" / "hooks" / "pre_commit_secrets.sh"
# ``git commit`` runs hooks with these exported, and GIT_INDEX_FILE is then the
# outer repository's index lock. A temporary repository must use its own, or it
# stages and diffs files in the repository this test is running from.
GIT_REPO_VARIABLES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX")

ON_WINDOWS = sys.platform == "win32"


def clean_git_env() -> dict[str, str]:
    """Return this process's environment without the inherited repository."""
    return {
        key: value for key, value in os.environ.items() if key not in GIT_REPO_VARIABLES
    }


@pytest.mark.skipif(ON_WINDOWS, reason="pre-commit hook requires bash")
def test_pre_commit_hook_blocks_quoted_unicode_env_filename(tmp_path):
    env = clean_git_env()
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, env=env)
    secret = tmp_path / ".env.生产"
    secret.write_text("placeholder", encoding="utf-8")
    subprocess.run(["git", "add", "--", secret.name], cwd=tmp_path, check=True, env=env)

    result = subprocess.run(
        ["bash", str(HOOK)], cwd=tmp_path, text=True, capture_output=True, env=env
    )

    assert result.returncode != 0
    assert "secret or runtime data paths" in result.stderr


@pytest.mark.skipif(ON_WINDOWS, reason="pre-commit hook requires bash")
def test_pre_commit_hook_allows_regular_project_file(tmp_path):
    env = clean_git_env()
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, env=env)
    source = tmp_path / "module.py"
    source.write_text("pass\n", encoding="utf-8")
    subprocess.run(["git", "add", "--", source.name], cwd=tmp_path, check=True, env=env)

    result = subprocess.run(
        ["bash", str(HOOK)], cwd=tmp_path, text=True, capture_output=True, env=env
    )

    assert result.returncode == 0


@pytest.mark.skipif(ON_WINDOWS, reason="pre-commit hook requires bash")
def test_pre_commit_hook_allows_env_example_template(tmp_path):
    env = clean_git_env()
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, env=env)
    template = tmp_path / ".env.example"
    template.write_text("PLACEHOLDER=\n", encoding="utf-8")
    subprocess.run(
        ["git", "add", "--", template.name], cwd=tmp_path, check=True, env=env
    )

    result = subprocess.run(
        ["bash", str(HOOK)], cwd=tmp_path, text=True, capture_output=True, env=env
    )

    assert result.returncode == 0
