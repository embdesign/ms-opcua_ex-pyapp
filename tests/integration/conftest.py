"""Integration setup: headless Qt first, then demo-server and service fixtures."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from opcua_workbench.config import TrustStore  # noqa: E402
from opcua_workbench.demo.demo_server import start_demo_server, stop_demo_server  # noqa: E402
from opcua_workbench.opcua import WorkbenchService  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    """One offscreen QApplication per module, destroyed before the next module."""
    app = QApplication.instance() or QApplication([])
    yield app
    for widget in list(app.topLevelWidgets()):
        widget.close()
        widget.deleteLater()
    app.processEvents()


@pytest_asyncio.fixture
async def demo_model():
    model = await start_demo_server(port=0, update_values=False)
    try:
        yield model
    finally:
        await stop_demo_server(model)


@pytest_asyncio.fixture
async def updating_demo():
    """A demo server that changes Temperature/Speed once per second."""
    model = await start_demo_server(port=0, update_values=True)
    try:
        yield model
    finally:
        await stop_demo_server(model)


@pytest_asyncio.fixture
async def service(demo_model, tmp_path):
    """Depends on ``demo_model`` so the session closes before the server stops."""
    del demo_model
    instance = WorkbenchService(trust_store=TrustStore(tmp_path / "trust.json"))
    try:
        yield instance
    finally:
        await instance.shutdown()
