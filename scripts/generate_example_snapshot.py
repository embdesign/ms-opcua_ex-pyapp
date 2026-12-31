"""Generate the sample snapshot in ``examples/`` from the local demo server.

    uv run python scripts/generate_example_snapshot.py

The file exists so that the bundled ``opcua-wb-compare`` can be smoke-tested
offline — the same saved snapshot compared with itself must report no
difference. Values are excluded (the default), so the samples contain structure
only. The demo server is started on 4840 when that port is free so the
``endpoint_url`` recorded in the document is the one documented in the README.
"""

from __future__ import annotations

import asyncio
import socket
import sys
import tempfile
from pathlib import Path

from opcua_workbench.config import ConnectionSettings, TrustStore
from opcua_workbench.demo.demo_server import start_demo_server, stop_demo_server
from opcua_workbench.exporters.address_space import write_address_space
from opcua_workbench.exporters.nodeset2 import write_nodeset2
from opcua_workbench.models import TraversalConfig
from opcua_workbench.opcua import WorkbenchService

MAX_NODES = 200
MAX_DEPTH = 3
EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples"


def _port_is_free(port: int) -> bool:
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


async def generate() -> int:
    port = 4840 if _port_is_free(4840) else 0
    model = await start_demo_server(port=port, update_values=False)
    with tempfile.TemporaryDirectory() as folder:
        service = WorkbenchService(trust_store=TrustStore(Path(folder) / "trust.json"))
        try:
            await service.connect(ConnectionSettings(endpoint_url=model.endpoint))
            space = await service.download(
                TraversalConfig(start_node_ids=["i=85"], max_nodes=MAX_NODES, max_depth=MAX_DEPTH)
            )
            EXAMPLES_DIR.mkdir(parents=True, exist_ok=True)
            json_path = write_address_space(EXAMPLES_DIR / "demo-address-space.json", space)
            nodeset_path = write_nodeset2(EXAMPLES_DIR / "demo-nodeset2.xml", space)

            print(f"endpoint   : {model.endpoint}")
            print(f"nodes      : {space.node_count}")
            print(f"references : {space.edge_count}")
            print(f"complete   : {space.complete} (limits hit: {'yes' if space.limits_hit else 'no'})")
            print(f"JSON       : {json_path}")
            print(f"NodeSet2   : {nodeset_path}")
            return 0
        finally:
            await service.shutdown()
            await stop_demo_server(model)


def main() -> int:
    return asyncio.run(generate())


if __name__ == "__main__":
    sys.exit(main())
