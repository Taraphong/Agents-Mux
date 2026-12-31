"""Regression tests for the Termux cryptography install path.

Termux cannot build cryptography 50.0.0 from source without a Rust toolchain
for the Android target, so the installers must use the packaged
python-cryptography and keep pip from processing the sdist. Other packages
such as audioop-lts and markupsafe are compiled on some Termux architectures,
so the installers also ensure build-essential is available.

Because pip skips the cryptography requirement on Termux, the installers
themselves patch pyvenv.cfg, import cryptography, and enforce the same minimum
version as requirements.txt.
"""

import os
import re
import shlex
import shutil
import subprocess
import sys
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
    "discord.py==2.7.1\n"
    "davey==0.1.7\n"
    "  Davey == 0.1.7 \n"
    "davey-extra==1\n"
    "davey_extra==2\n"
    'PyNaCl==1.5.0; platform_system != "Android"\n'
    "  pynacl == 1.5.0 \n"
    "PyNaCl-extra==1\n"
    "pynacl_extra==2\n"
)
EXPECTED = (
    "Flask==3.1.3\n"
    "cryptography-extra==1\n"
    "cryptography_extra==2\n"
    "# cryptography comment\n"
    "discord.py==2.7.1\n"
    "davey-extra==1\n"
    "davey_extra==2\n"
    "PyNaCl-extra==1\n"
    "pynacl_extra==2\n"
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


def _extract_function(script: Path, name: str) -> str:
    text = script.read_text()
    start = text.index(f"{name}() {{")
    end = text.index("\n}", start) + 2
    return text[start:end]


def _script_constant(script: Path, name: str) -> str:
    match = re.search(rf'^{name}="([^"]*)"$', script.read_text(), re.M)
    assert match, f"{name} not found in {script.name}"
    return match.group(1)


def _termux_env(
    root: Path,
    crypto_version: str = "50.0.2",
    fernet: bool = True,
    nacl: bool = True,
) -> dict[str, str]:
    prefix = root / "prefix"
    (prefix / "bin").mkdir(parents=True)
    pkg = prefix / "bin" / "pkg"
    pkg.write_text(
        "#!/bin/sh\n"
        'if [ "${1:-}" = "list-installed" ]; then\n'
        "  printf '%s\\n' 'python-cryptography/stable 50.0.2 aarch64'\n"
        "  printf '%s\\n' 'python-pynacl/stable 1.6.2 aarch64'\n"
        "fi\n"
        "exit 0\n"
    )
    pkg.chmod(0o755)

    site = root / "site"
    crypto = site / "cryptography"
    crypto.mkdir(parents=True)
    (crypto / "__init__.py").write_text(f'__version__ = "{crypto_version}"\n')
    if fernet:
        (crypto / "fernet.py").write_text("class Fernet:\n    pass\n")
    nacl_dir = site / "nacl"
    nacl_dir.mkdir(parents=True)
    (nacl_dir / "__init__.py").write_text("")
    if nacl:
        (nacl_dir / "secret.py").write_text("class SecretBox:\n    pass\n")

    env = os.environ.copy()
    env["PREFIX"] = str(prefix)
    env["PATH"] = f"{prefix / 'bin'}{os.pathsep}{env.get('PATH', '')}"
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(site) if not existing else f"{site}{os.pathsep}{existing}"
    return env


def _run_functions(
    script: Path,
    functions: list[str],
    body: str,
    env: dict[str, str],
    cwd: Path,
) -> subprocess.CompletedProcess[str]:
    parts = [
        "set -eu",
        'die() { printf "%s\\n" "$1" >&2; exit 1; }',
        *(_extract_function(script, name) for name in functions),
        body,
    ]
    return subprocess.run(
        [shutil.which("bash") or "/bin/bash", "-c", "\n".join(parts)],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
    )


def test_requirements_marks_cryptography_android_only():
    requirements = REQUIREMENTS.read_text()
    assert "cryptography==50.0.0" in requirements
    assert 'platform_system != "Android"' in requirements


def test_requirements_include_pynacl_for_pip_hosts():
    requirements = REQUIREMENTS.read_text()
    assert re.search(
        r"^PyNaCl==[0-9][^;\s]*\s*$",
        requirements,
        re.M,
    )
    assert 'PyNaCl==1.5.0; platform_system != "Android"' not in requirements


def test_requirements_include_dave_for_discord_voice():
    requirements = REQUIREMENTS.read_text()
    assert "discord.py==2.7.1" in requirements
    match = re.search(r"^davey==([0-9][^;\s]*)$", requirements, re.M)
    assert match, "davey pin not found in requirements.txt"
    version = tuple(int(part) for part in match.group(1).split(".")[:2])
    assert version < (0, 2), "discord.py 2.7.1 needs davey 0.1.x"


def test_termux_maturin_shim_exposes_the_pep517_hooks():
    shim = (
        PROJECT_ROOT / "scripts" / "termux" / "maturin_shim" / "maturin" / "__init__.py"
    )
    text = shim.read_text()
    for hook in (
        "build_wheel",
        "prepare_metadata_for_build_wheel",
        "get_requires_for_build_wheel",
        "build_sdist",
    ):
        assert f"def {hook}(" in text


def test_termux_cryptography_minimum_matches_requirements():
    requirements = REQUIREMENTS.read_text()
    match = re.search(
        r'^cryptography==([0-9][^;\s]*)\s*;\s*platform_system != "Android"\s*$',
        requirements,
        re.M,
    )
    assert match, "cryptography Android marker not found in requirements.txt"
    minimum = match.group(1)
    for script in (INSTALL, UPDATE):
        assert _script_constant(script, "TERMUX_CRYPTO_MIN") == minimum


@pytest.mark.parametrize("script", [INSTALL, UPDATE])
def test_termux_installers_filter_cryptography_before_pip(script: Path, tmp_path: Path):
    assert _filter(script, SAMPLE, tmp_path) == EXPECTED


@pytest.mark.parametrize("script", [INSTALL, UPDATE])
def test_termux_installers_use_termux_packages(script: Path):
    text = script.read_text()
    assert "pkg install -y python-cryptography" in text
    assert "pkg install -y python-pynacl" in text
    assert "pkg install -y rust maturin" in text
    assert "pkg install -y build-essential" in text
    assert "ensure_termux_build_tools" in text
    assert "ensure_termux_crypto" in text
    assert "ensure_termux_pynacl" in text
    assert "ensure_termux_davey_tools" in text
    assert "maturin_shim" in text
    assert "include-system-site-packages" in text


@pytest.mark.parametrize("script", [INSTALL, UPDATE])
def test_ensure_termux_pynacl_accepts_importable_package(script: Path, tmp_path: Path):
    app_dir = tmp_path / "app"
    cfg = app_dir / ".venv" / "pyvenv.cfg"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        "home = /usr/bin\ninclude-system-site-packages = false\nversion = 3.12.0\n"
    )
    env = _termux_env(tmp_path / "termux")
    env["APP_DIR"] = str(app_dir)
    env["VENV_PY"] = sys.executable
    env["PYTHON"] = sys.executable

    result = _run_functions(
        script,
        ["is_termux", "ensure_termux_pynacl"],
        "ensure_termux_pynacl",
        env,
        tmp_path,
    )

    assert result.returncode == 0, result.stderr
    assert "include-system-site-packages = true" in cfg.read_text()


@pytest.mark.parametrize("script", [INSTALL, UPDATE])
def test_ensure_termux_pynacl_rejects_an_incomplete_package(
    script: Path, tmp_path: Path
):
    app_dir = tmp_path / "app"
    cfg = app_dir / ".venv" / "pyvenv.cfg"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("include-system-site-packages = true\n")
    env = _termux_env(tmp_path / "termux", nacl=False)
    env["APP_DIR"] = str(app_dir)
    env["VENV_PY"] = sys.executable
    env["PYTHON"] = sys.executable

    result = _run_functions(
        script,
        ["is_termux", "ensure_termux_pynacl"],
        "ensure_termux_pynacl",
        env,
        tmp_path,
    )

    assert result.returncode != 0
    assert "not importable" in result.stderr


def test_install_creates_a_venv_that_sees_termux_system_packages():
    assert "--system-site-packages" in INSTALL.read_text()


@pytest.mark.parametrize("termux", [False, True])
def test_install_creates_venv_with_the_right_flags(tmp_path: Path, termux: bool):
    args_file = tmp_path / "args.txt"
    python = tmp_path / "python"
    python.write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$@" > {shlex.quote(str(args_file))}\n'
    )
    python.chmod(0o755)

    if termux:
        env = _termux_env(tmp_path / "termux")
    else:
        env = os.environ.copy()
        env.pop("PREFIX", None)
        # Keep pkg off PATH so the non-Termux branch is selected even on a
        # machine that happens to have a pkg command installed.
        empty_bin = tmp_path / "empty-bin"
        empty_bin.mkdir()
        env["PATH"] = str(empty_bin)
    env["PYTHON_BIN"] = str(python)

    result = _run_functions(
        INSTALL, ["is_termux", "create_venv"], "create_venv", env, tmp_path
    )

    assert result.returncode == 0, result.stderr
    args = args_file.read_text().splitlines()
    if termux:
        assert args == ["-m", "venv", "--system-site-packages", ".venv"]
    else:
        assert args == ["-m", "venv", ".venv"]


@pytest.mark.parametrize("script", [INSTALL, UPDATE])
def test_ensure_termux_crypto_patches_pyvenv_cfg(script: Path, tmp_path: Path):
    app_dir = tmp_path / "app"
    cfg = app_dir / ".venv" / "pyvenv.cfg"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        "home = /usr/bin\ninclude-system-site-packages = false\nversion = 3.12.0\n"
    )
    env = _termux_env(tmp_path / "termux")
    env["APP_DIR"] = str(app_dir)
    env["VENV_PY"] = sys.executable
    env["PYTHON"] = sys.executable
    env["TERMUX_CRYPTO_MIN"] = _script_constant(script, "TERMUX_CRYPTO_MIN")

    result = _run_functions(
        script,
        ["is_termux", "crypto_version_ok", "ensure_termux_crypto"],
        "ensure_termux_crypto",
        env,
        tmp_path,
    )

    assert result.returncode == 0, result.stderr
    assert "include-system-site-packages = true" in cfg.read_text()


@pytest.mark.parametrize("script", [INSTALL, UPDATE])
def test_ensure_termux_crypto_rejects_an_old_system_package(
    script: Path, tmp_path: Path
):
    app_dir = tmp_path / "app"
    cfg = app_dir / ".venv" / "pyvenv.cfg"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("include-system-site-packages = true\n")
    minimum = _script_constant(script, "TERMUX_CRYPTO_MIN")
    env = _termux_env(tmp_path / "termux", crypto_version="49.0.1")
    env["APP_DIR"] = str(app_dir)
    env["VENV_PY"] = sys.executable
    env["PYTHON"] = sys.executable
    env["TERMUX_CRYPTO_MIN"] = minimum

    result = _run_functions(
        script,
        ["is_termux", "crypto_version_ok", "ensure_termux_crypto"],
        "ensure_termux_crypto",
        env,
        tmp_path,
    )

    assert result.returncode != 0
    assert f"older than {minimum}" in result.stderr


@pytest.mark.parametrize("script", [INSTALL, UPDATE])
def test_ensure_termux_crypto_rejects_an_incomplete_build(script: Path, tmp_path: Path):
    app_dir = tmp_path / "app"
    cfg = app_dir / ".venv" / "pyvenv.cfg"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("include-system-site-packages = true\n")
    env = _termux_env(tmp_path / "termux", fernet=False)
    env["APP_DIR"] = str(app_dir)
    env["VENV_PY"] = sys.executable
    env["PYTHON"] = sys.executable
    env["TERMUX_CRYPTO_MIN"] = _script_constant(script, "TERMUX_CRYPTO_MIN")

    result = _run_functions(
        script,
        ["is_termux", "crypto_version_ok", "ensure_termux_crypto"],
        "ensure_termux_crypto",
        env,
        tmp_path,
    )

    assert result.returncode != 0
    assert "not importable" in result.stderr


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
