# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Lufox Digital GmbH
"""
Packaging test: the built wheel provides a working `cli-audit` command.

Builds the sdist and, from it, the wheel (as `python -m build` does in CI and
in the release workflow), installs the wheel into a fresh virtual environment
and runs the installed console script from an empty directory, so nothing from
the source checkout can stand in for what the wheel is missing.

Needs network access: the isolated build fetches setuptools, and pip installs
the runtime dependencies (packaging, PyYAML) into the fresh environment.
"""

import subprocess
import sys
import venv
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
# Build and install fetch from the network; the probes only start the CLI.
NETWORK_TIMEOUT = 180
PROBE_TIMEOUT = 30
CATALOG_COUNT = len(list((PROJECT_ROOT / "catalog").glob("*.json")))

pytest.importorskip("build", reason="the 'build' package is needed to build the wheel")


def _bin(env_dir: Path, name: str) -> Path:
    if sys.platform == "win32":
        return env_dir / "Scripts" / f"{name}.exe"
    return env_dir / "bin" / name


@pytest.fixture(scope="module")
def installed_wheel(tmp_path_factory):
    """Build sdist + wheel, install the wheel into a fresh venv; return the venv dir."""
    base = tmp_path_factory.mktemp("wheel")
    dist = base / "dist"
    subprocess.run(
        [sys.executable, "-m", "build", "--outdir", str(dist), str(PROJECT_ROOT)],
        check=True,
        capture_output=True,
        text=True,
        timeout=NETWORK_TIMEOUT,
    )
    wheels = list(dist.glob("*.whl"))
    assert len(wheels) == 1, wheels

    env_dir = base / "venv"
    venv.EnvBuilder(with_pip=True).create(env_dir)
    subprocess.run(
        [str(_bin(env_dir, "python")), "-m", "pip", "install", "--quiet", str(wheels[0])],
        check=True,
        capture_output=True,
        text=True,
        timeout=NETWORK_TIMEOUT,
    )
    return env_dir


def test_console_script_runs_help(installed_wheel, tmp_path):
    result = subprocess.run(
        [str(_bin(installed_wheel, "cli-audit")), "--help"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=PROBE_TIMEOUT,
    )
    assert result.returncode == 0, result.stderr
    assert "usage:" in result.stdout
    assert "--reconcile" in result.stdout


def test_wheel_ships_the_catalog(installed_wheel, tmp_path):
    code = (
        "import cli_audit.catalog as c; cat = c.ToolCatalog(); "
        "print(len(cat._entries)); print(cat.catalog_dir); print(c.resolve_apt_package_name('fd'))"
    )
    result = subprocess.run(
        [str(_bin(installed_wheel, "python")), "-c", code],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=PROBE_TIMEOUT,
    )
    assert result.returncode == 0, result.stderr
    count, catalog_dir, apt_name = result.stdout.splitlines()
    assert int(count) == CATALOG_COUNT
    assert Path(catalog_dir).is_relative_to(installed_wheel)
    assert apt_name == "fd-find"  # from catalog/fd.json, not the "fd" fallback
    assert "Catalog directory not found" not in result.stderr
