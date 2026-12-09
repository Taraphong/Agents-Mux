"""Tests for rotate_log() in start_web.sh.

The server output log is appended for as long as the server runs, so it is
capped by size instead of deleted by age. Each case below pins one behaviour
the rotation has to keep: the size trigger, the backup count, the off switch,
and the fallback for a value that is not a number.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT_ROOT / "start_web.sh"

ON_WINDOWS = sys.platform == "win32"


def rotate(tmp_path: Path, content: bytes, **env: str) -> Path:
    """Write content to a temporary server log and run rotate_log() on it."""
    log = tmp_path / "ai-web.log"
    log.write_bytes(content)
    # Sourcing the script runs its argument handling; --help only prints usage.
    result = subprocess.run(
        ["bash", "-c", 'source "$0" --help >/dev/null 2>&1; rotate_log', str(SCRIPT)],
        env={**os.environ, "AI_WEB_LOG": str(log), **env},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    return log


@pytest.mark.skipif(ON_WINDOWS, reason="Requires bash and start_web.sh")
def test_rotates_a_log_that_reached_the_size_limit(tmp_path):
    log = rotate(
        tmp_path, b"a" * 150, AI_WEB_LOG_MAX_BYTES="100", AI_WEB_LOG_BACKUPS="2"
    )

    assert not log.exists()
    assert (tmp_path / "ai-web.log.1").read_bytes() == b"a" * 150


@pytest.mark.skipif(ON_WINDOWS, reason="Requires bash and start_web.sh")
def test_keeps_only_the_configured_number_of_backups(tmp_path):
    for marker in (b"one", b"two", b"three"):
        rotate(
            tmp_path,
            marker.ljust(150, b"."),
            AI_WEB_LOG_MAX_BYTES="100",
            AI_WEB_LOG_BACKUPS="2",
        )

    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "ai-web.log.1",
        "ai-web.log.2",
    ]
    assert (tmp_path / "ai-web.log.1").read_bytes().startswith(b"three")
    assert (tmp_path / "ai-web.log.2").read_bytes().startswith(b"two")


@pytest.mark.skipif(ON_WINDOWS, reason="Requires bash and start_web.sh")
def test_zero_backups_disables_rotation(tmp_path):
    log = rotate(
        tmp_path, b"a" * 150, AI_WEB_LOG_MAX_BYTES="100", AI_WEB_LOG_BACKUPS="0"
    )

    assert log.read_bytes() == b"a" * 150
    assert sorted(path.name for path in tmp_path.iterdir()) == ["ai-web.log"]


@pytest.mark.skipif(ON_WINDOWS, reason="Requires bash and start_web.sh")
def test_non_numeric_values_fall_back_to_the_defaults(tmp_path):
    # 150 bytes is far below the 5 MB default, so nothing rotates.
    log = rotate(
        tmp_path, b"a" * 150, AI_WEB_LOG_MAX_BYTES="abc", AI_WEB_LOG_BACKUPS="xx"
    )

    assert log.read_bytes() == b"a" * 150
    assert sorted(path.name for path in tmp_path.iterdir()) == ["ai-web.log"]
