"""Shared test setup: isolate the per-user profile for every test."""

from __future__ import annotations

import os

import pytest


@pytest.fixture(scope="session", autouse=True)
def isolated_user_profile(tmp_path_factory: pytest.TempPathFactory) -> None:
    """Point every settings/layout/trust write at a throw-away directory.

    ``config.config_dir()`` reads the environment on every call, so setting it
    once for the session is enough and no test can touch the real profile.
    """
    base = tmp_path_factory.mktemp("profile")
    os.environ["XDG_CONFIG_HOME"] = str(base / "xdg")
    os.environ["APPDATA"] = str(base / "appdata")
