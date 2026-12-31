"""Minimal PEP 517 backend that forwards to the Termux maturin binary.

Termux packages only install the maturin executable, while pip imports a
``maturin`` Python package as the build backend for Rust extensions such as
``davey``. This shim forwards the two PEP 517 calls pip needs to the packaged
executable, so a fresh Termux install can build davey without compiling the
maturin frontend itself.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Mapping


def _maturin() -> str:
    return shutil.which("maturin") or "maturin"


def _run(command: list[str], env: dict[str, str] | None = None) -> str:
    with tempfile.TemporaryDirectory() as tmpdir:
        result_path = os.path.join(tmpdir, "result.json")
        run_env = dict(os.environ if env is None else env)
        run_env["MATURIN_PEP517_RESULT_FILE"] = result_path
        result = subprocess.run(command, stdout=subprocess.PIPE, env=run_env)
        if result.stdout:
            sys.stdout.buffer.write(result.stdout)
            sys.stdout.flush()
        if result.returncode != 0:
            sys.exit(result.returncode)
        if os.path.isfile(result_path):
            with open(result_path, encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, dict):
                artifact = data.get("artifact")
                if isinstance(artifact, str) and artifact:
                    return artifact
        lines = result.stdout.decode(errors="replace").strip().splitlines()
        if not lines:
            sys.exit(1)
        return lines[-1]


def get_requires_for_build_wheel(
    config_settings: Mapping[str, Any] | None = None,
) -> list[str]:
    return []


def get_requires_for_build_sdist(
    config_settings: Mapping[str, Any] | None = None,
) -> list[str]:
    return []


def prepare_metadata_for_build_wheel(
    metadata_directory: str, config_settings: Mapping[str, Any] | None = None
) -> str:
    command = [
        _maturin(),
        "pep517",
        "write-dist-info",
        "--metadata-directory",
        metadata_directory,
        "--interpreter",
        sys.executable,
    ]
    return _run(command)


def build_wheel(
    wheel_directory: str,
    config_settings: Mapping[str, Any] | None = None,
    metadata_directory: str | None = None,
) -> str:
    command = [
        _maturin(),
        "pep517",
        "build-wheel",
        "-i",
        sys.executable,
        "--compatibility",
        "off",
        "--out",
        wheel_directory,
    ]
    env = dict(os.environ)
    if metadata_directory:
        env["MATURIN_PEP517_METADATA_DIR"] = metadata_directory
    artifact = _run(command, env)
    filename = os.path.basename(artifact)
    destination = os.path.join(wheel_directory, filename)
    if not (os.path.exists(destination) and os.path.samefile(artifact, destination)):
        shutil.copy2(artifact, destination)
    return filename


def build_sdist(
    sdist_directory: str, config_settings: Mapping[str, Any] | None = None
) -> str:
    command = [
        _maturin(),
        "pep517",
        "write-sdist",
        "--sdist-directory",
        sdist_directory,
    ]
    return _run(command)
