"""Regression tests for the Termux cryptography install path.

Termux cannot build cryptography 50.0.0 from source without a Rust toolchain
for the Android target, so the installers must use the packaged
python-cryptography and keep pip from processing the sdist. Other packages
such as audioop-lts and markupsafe are compiled on some Termux architectures,
so the installers also ensure build-essential is available.
"""

import subprocess
from pathlib import Path

import pytest

from core.config import PROJECT_ROOT

REQUIREMENTS = PROJECT_ROOT / "requirements.txt"
INSTALL = PROJECT_ROOT / "install.sh"
UPDATE = PROJECT_ROOT / "update.sh"

SAMPLE = (
    "Flask==3.1.3\n"
    "cryptography==50.0.0\n"
    "  cryptography == 50.0.0 \n"
    "cryptography\n"
    "cryptography @ https://example.invalid/x.whl\n"
    "cryptography-extra==1\n"
    "cryptography_extra==2\n"
    "# cryptography comment\n"
    "discord.py==2.4.0\n"
)
EXPECTED = (
    "Flask==3.1.3\n"
    "cryptography-extra==1\n"
    "cryptography_extra==2\n"
    "# cryptography comment\n"
    "discord.py==2.4.0\n"
)


def _filter_program(script: str) -> str:
    start = script.index("awk '") + len("awk '")
    end = script.index('\' "$requirements"', start)
    return script[start:end]


def _filter(script: Path, sample: str, tmp_path: Path) -> str:
    (tmp_path / "filter.awk").write_text(_filter_program(script.read_text()))
    (tmp_path / "requirements.txt").write_text(sample)
    result = subprocess.run(
        [
            "awk",
            "-f",
            str(tmp_path / "filter.awk"),
            str(tmp_path / "requirements.txt"),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout


def test_requirements_marks_cryptography_android_only():
    requirements = REQUIREMENTS.read_text()
    assert "cryptography==50.0.0" in requirements
    assert 'platform_system != "Android"' in requirements


@pytest.mark.parametrize("script", [INSTALL, UPDATE])
def test_termux_installers_filter_cryptography_before_pip(script: Path, tmp_path: Path):
    assert _filter(script, SAMPLE, tmp_path) == EXPECTED


@pytest.mark.parametrize("script", [INSTALL, UPDATE])
def test_termux_installers_use_termux_packages(script: Path):
    text = script.read_text()
    assert "pkg install -y python-cryptography" in text
    assert "pkg install -y build-essential" in text
    assert "ensure_termux_build_tools" in text
    assert "ensure_termux_crypto" in text
    assert "include-system-site-packages" in text


def test_install_creates_a_venv_that_sees_termux_system_packages():
    assert "--system-site-packages" in INSTALL.read_text()


def test_cleanup_tmp_requirements_succeeds_without_a_temp_file():
    script = INSTALL.read_text()
    start = script.index("cleanup_tmp_requirements() {")
    end = script.index("\n}", start) + 2
    function = script[start:end]
    result = subprocess.run(
        [
            "bash",
            "-c",
            f"TMP_REQUIREMENTS=''\n{function}\ncleanup_tmp_requirements\nstatus=$?\nexit $status",
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
