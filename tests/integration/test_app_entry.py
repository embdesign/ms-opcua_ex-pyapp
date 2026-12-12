"""The installed entry points start and exit the way the README promises."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

VERSION_CODE = "from opcua_workbench.app import main; raise SystemExit(main(['opcua-workbench', '--version']))"
SELF_CHECK_CODE = "from opcua_workbench.app import main; raise SystemExit(main(['opcua-workbench', '--self-check']))"


def _run(code: str) -> subprocess.CompletedProcess[str]:
    environment = dict(os.environ)
    environment["QT_QPA_PLATFORM"] = "offscreen"
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        env=environment,
        check=False,
    )


def test_version_flag_prints_the_version_without_a_window() -> None:
    result = _run(VERSION_CODE)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip()
    assert result.stdout.strip()[0].isdigit()


def test_self_check_starts_and_exits_through_the_shutdown_path() -> None:
    result = _run(SELF_CHECK_CODE)
    assert result.returncode == 0, result.stderr
