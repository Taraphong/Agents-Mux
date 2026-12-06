import subprocess
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
HOOK = PROJECT_ROOT / "scripts" / "pre_commit_secrets.sh"


def test_pre_commit_hook_blocks_quoted_unicode_env_filename(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    secret = tmp_path / ".env.生产"
    secret.write_text("placeholder", encoding="utf-8")
    subprocess.run(["git", "add", "--", secret.name], cwd=tmp_path, check=True)

    result = subprocess.run(
        ["bash", str(HOOK)], cwd=tmp_path, text=True, capture_output=True
    )

    assert result.returncode != 0
    assert "secret or runtime data paths" in result.stderr


def test_pre_commit_hook_allows_regular_project_file(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    source = tmp_path / "module.py"
    source.write_text("pass\n", encoding="utf-8")
    subprocess.run(["git", "add", "--", source.name], cwd=tmp_path, check=True)

    result = subprocess.run(
        ["bash", str(HOOK)], cwd=tmp_path, text=True, capture_output=True
    )

    assert result.returncode == 0


def test_pre_commit_hook_allows_env_example_template(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    template = tmp_path / ".env.example"
    template.write_text("PLACEHOLDER=\n", encoding="utf-8")
    subprocess.run(["git", "add", "--", template.name], cwd=tmp_path, check=True)

    result = subprocess.run(
        ["bash", str(HOOK)], cwd=tmp_path, text=True, capture_output=True
    )

    assert result.returncode == 0
