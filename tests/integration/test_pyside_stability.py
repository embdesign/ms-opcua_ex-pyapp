"""Guard the Qt pin: model/view churn must survive in a subprocess.

PySide6 6.12.0 aborted the process after a few thousand ``QTreeWidgetItem``
operations. This project uses a ``QAbstractItemModel`` on purpose, but the pin is
only meaningful if something reproduces the load; an abort here fails the test
instead of taking the whole pytest process down.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

SCRIPT = """
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication
from opcua_workbench.gui.browser_model import NodeTreeModel
from opcua_workbench.models import ChildEntry

app = QApplication([])
for round_number in range(300):
    model = NodeTreeModel()
    model.set_root("i=85")
    entries = [
        ChildEntry(f"ns=2;s=N{round_number}-{index}", f"N{index}", f"N{index}", "Variable")
        for index in range(50)
    ]
    assert model.add_children("i=85", entries)
    root = model.index(0, 0)
    for row in range(50):
        index = model.index(row, 0, root)
        assert index.isValid()
        index.data()
    model.clear()
print("churn ok")
"""


def test_model_churn_does_not_abort_the_process() -> None:
    environment = dict(os.environ)
    environment["QT_QPA_PLATFORM"] = "offscreen"
    result = subprocess.run(
        [sys.executable, "-c", SCRIPT],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=180,
        env=environment,
        check=False,
    )
    assert result.returncode == 0, f"exit {result.returncode}\n{result.stdout}\n{result.stderr}"
    assert "churn ok" in result.stdout
