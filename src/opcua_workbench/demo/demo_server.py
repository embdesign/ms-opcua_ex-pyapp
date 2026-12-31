"""Demo server used by the tests and by the operator's five-minute walkthrough.

It is a normal ``asyncua`` server with a small deterministic model: a Line1 object
with a few variables, a writable-looking configuration object and an optional
value updater. It is not a product feature and is never bundled.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from asyncua import Server, ua
from asyncua.server.history import HistoryDict
from asyncua.server.user_managers import User, UserManager, UserRole

_logger = logging.getLogger(__name__)

DEMO_NAMESPACE = "urn:opcua-workbench:demo"
DEMO_USERNAME = "demo"
DEMO_PASSWORD = "demo-pass"

DEMO_FILE_CONTENT = b"device=demo\nline=Line1\nspeed=1500\n"


class DemoHistoryStorage(HistoryDict):
    """In-memory history that the demo seeds itself.

    asyncua's history manager stores through a 10 ms publish subscription, so a
    burst of seeded writes would be coalesced and the stored series would depend on
    timing. This storage registers the historized node once, takes the demo's seed
    values while ``seeded`` is still false, and then ignores subscription writes, so
    the series a test reads is exactly the one the demo wrote.
    """

    def __init__(self) -> None:
        super().__init__()
        self.seeded = False

    async def new_historized_node(
        self, node_id: ua.NodeId, period: timedelta | None, count: int = 0
    ) -> None:
        self._datachanges.setdefault(node_id, [])
        self._datachanges_period[node_id] = (period, count)

    async def save_node_value(self, node_id: ua.NodeId, datavalue: ua.DataValue) -> None:
        if self.seeded:
            return
        await super().save_node_value(node_id, datavalue)


class DemoUserManager(UserManager):
    """Anonymous plus one username: the authenticated demo user is Admin, anonymous is User.

    asyncua's NodeManagementService requires ``UserRole.Admin``, so the demo
    username exists to exercise node management; anonymous stays a plain user.
    """

    def __init__(self, allow_username: bool = True) -> None:
        super().__init__()
        self.allow_username = allow_username

    def get_user(self, iserver, username=None, password=None, certificate=None):  # noqa: ANN001, ARG002
        if username == DEMO_USERNAME and self.allow_username:
            if password == DEMO_PASSWORD:
                return User(role=UserRole.Admin)
            return None
        if not username:
            return User(role=UserRole.User)
        return None


@dataclass(slots=True)
class DemoModel:
    """The objects a test needs to address the demo server."""

    server: Server
    endpoint: str
    objects: Any
    line1: Any
    temperature: Any
    speed: Any
    pressure: Any
    samples: Any
    device_config: Any
    alarm: Any = None
    history_value: Any = None
    setpoint: Any = None
    device_file: Any = None
    device_file_node: Any = None
    update_task: asyncio.Task[Any] | None = None
    event_generator: Any = None
    event_task: asyncio.Task[Any] | None = None


class DemoDeviceFile:
    """An in-memory ``FileType``-shaped object: four methods over one byte buffer.

    asyncua ships no helper that instantiates ``BaseFileType``, and the client resolves
    ``Open``/``Read``/``Write``/``Close`` from the object's own Method children by browse
    name, so a plain object with those four methods exercises the whole transfer path.
    """

    def __init__(self, content: bytes = DEMO_FILE_CONTENT) -> None:
        self.data = bytes(content)
        self.position = 0
        self.next_handle = 0
        self.open_count = 0

    async def open(self, _parent, mode):  # noqa: ANN001, ANN202 - asyncua callback shape
        value = int(getattr(mode, "Value", mode))
        if value & int(ua.OpenFileMode.Write.value):
            # Write | EraseExisting: a shorter file must not leave the old tail behind.
            self.data = b""
        elif not value & int(ua.OpenFileMode.Append.value):
            # Read mode: the position starts at the beginning of the file.
            pass
        self.position = 0
        self.next_handle += 1
        self.open_count += 1
        return [ua.Variant(self.next_handle, ua.VariantType.UInt32)]

    async def read(self, _parent, handle, size):  # noqa: ANN001, ANN202 - callback shape
        wanted = max(0, int(getattr(size, "Value", size)))
        chunk = self.data[self.position : self.position + wanted]
        self.position += len(chunk)
        return [ua.Variant(chunk, ua.VariantType.ByteString)]

    async def write(self, _parent, handle, data):  # noqa: ANN001, ANN202 - callback shape
        payload = getattr(data, "Value", data)
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        self.data += bytes(payload)
        self.position = len(self.data)
        return []

    async def close(self, _parent, handle):  # noqa: ANN001, ANN202 - callback shape
        return []


def find_free_port(host: str = "127.0.0.1") -> int:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


async def build_demo_server(
    endpoint: str,
    *,
    allow_username: bool = True,
    certificate: str | None = None,
    private_key: str | None = None,
) -> DemoModel:
    server = Server(user_manager=DemoUserManager(allow_username))
    await server.init()
    server.set_endpoint(endpoint)
    server.set_server_name("OPC UA Workbench demo server")
    if bool(certificate) != bool(private_key):
        raise ValueError(
            "The demo server needs both a certificate and its private key to serve the secure "
            "policies; without them it serves SecurityPolicy None only."
        )
    if certificate and private_key:
        await server.load_certificate(certificate)
        await server.load_private_key(private_key)
    index = await server.register_namespace(DEMO_NAMESPACE)

    objects = server.nodes.objects
    line1 = await objects.add_object(ua.NodeId("Line1", index), "Line1")
    temperature = await line1.add_variable(ua.NodeId("Temperature", index), "Temperature", 21.5)
    speed = await line1.add_variable(ua.NodeId("Speed", index), "Speed", 1500.0)
    pressure = await line1.add_variable(ua.NodeId("Pressure", index), "Pressure", 1.2)
    samples = await line1.add_variable(
        ua.NodeId("Samples", index), "Samples", [1.0, 2.0, 3.0], varianttype=ua.VariantType.Double
    )
    # ValueRank 0 is what asyncua's add_variable leaves on an array; it means
    # "one or more dimensions", NOT scalar. Recorded in docs/api-verification.md.
    device_config = await objects.add_object(ua.NodeId("DeviceConfig", index), "DeviceConfig")
    await device_config.add_property(
        ua.NodeId("Size", index), "Size", 21, varianttype=ua.VariantType.UInt64
    )
    await device_config.add_property(
        ua.NodeId("OpenCount", index), "OpenCount", 0, varianttype=ua.VariantType.UInt16
    )
    await device_config.add_property(ua.NodeId("Name", index), "Name", "demo-device")

    # A structural stand-in for a condition: the standard component names with
    # Boolean Id properties, so a condition-state read has something to observe.
    alarm = await objects.add_object(ua.NodeId("DemoAlarm", index), "DemoAlarm")
    enabled_state = await alarm.add_variable(
        ua.NodeId("EnabledState", index), "EnabledState", True, varianttype=ua.VariantType.Boolean
    )
    await enabled_state.add_property(
        ua.NodeId("EnabledStateId", index), "Id", True, varianttype=ua.VariantType.Boolean
    )
    acked_state = await alarm.add_variable(
        ua.NodeId("AckedState", index), "AckedState", False, varianttype=ua.VariantType.Boolean
    )
    await acked_state.add_property(
        ua.NodeId("AckedStateId", index), "Id", False, varianttype=ua.VariantType.Boolean
    )
    await alarm.add_property(
        ua.NodeId("Retain", index), "Retain", False, varianttype=ua.VariantType.Boolean
    )

    # A historized variable with a fixed series, so a history read is deterministic
    # and Temperature keeps the value the walkthrough documents.
    history_value = await line1.add_variable(
        ua.NodeId("HistoryValue", index), "HistoryValue", 1.0, varianttype=ua.VariantType.Double
    )

    # The only nodes a client may change: a writable setpoint and one method that
    # has a visible effect on it, so the guarded write path has something honest to
    # exercise. Everything else in this model stays read-only on purpose.
    setpoint = await line1.add_variable(
        ua.NodeId("Setpoint", index), "Setpoint", 10.0, varianttype=ua.VariantType.Double
    )
    # The access level is set through the server's own address space: a client-style
    # write to AccessLevel is refused by the server's access rules even on its own
    # nodes (see docs/api-verification.md).
    # `ua.AccessLevel` is an enum of bit *indices* (CurrentRead = 0, CurrentWrite = 1),
    # not of masks, so the mask is built by shifting (see docs/api-verification.md).
    writable = (1 << ua.AccessLevel.CurrentRead) | (1 << ua.AccessLevel.CurrentWrite)
    for attribute in (ua.AttributeIds.AccessLevel, ua.AttributeIds.UserAccessLevel):
        await server.iserver.aspace.write_attribute_value(
            setpoint.nodeid, attribute, ua.DataValue(ua.Variant(writable, ua.VariantType.Byte))
        )

    async def _add_to_setpoint(_parent, value):  # noqa: ANN001, ANN202 - asyncua callback shape
        # The callback receives the request's InputArguments, which are ua.Variant
        # objects, so the payload is unwrapped before it is used as a number.
        amount = float(getattr(value, "Value", value))
        current = await setpoint.read_value()
        updated = float(current) + amount
        await setpoint.write_value(updated)
        return [ua.Variant(updated, ua.VariantType.Double)]

    await line1.add_method(
        ua.NodeId("AddToSetpoint", index),
        "AddToSetpoint",
        _add_to_setpoint,
        [ua.VariantType.Double],
        [ua.VariantType.Double],
    )

    # A FileType-shaped device file under DeviceConfig, so the bounded device-file
    # transfer has an honest target. Its methods publish their own InputArguments, which
    # is what the client types each argument from (no standard FileType NodeId is used).
    device_file = DemoDeviceFile()
    device_file_node = await device_config.add_object(
        ua.NodeId("DeviceFile", index), "DeviceFile"
    )
    await device_file_node.add_method(
        ua.NodeId("Open", index),
        "Open",
        device_file.open,
        [ua.VariantType.Byte],
        [ua.VariantType.UInt32],
    )
    await device_file_node.add_method(
        ua.NodeId("Read", index),
        "Read",
        device_file.read,
        [ua.VariantType.UInt32, ua.VariantType.Int32],
        [ua.VariantType.ByteString],
    )
    await device_file_node.add_method(
        ua.NodeId("Write", index),
        "Write",
        device_file.write,
        [ua.VariantType.UInt32, ua.VariantType.ByteString],
        [],
    )
    await device_file_node.add_method(
        ua.NodeId("Close", index),
        "Close",
        device_file.close,
        [ua.VariantType.UInt32],
        [],
    )

    return DemoModel(
        server=server,
        endpoint=endpoint,
        objects=objects,
        line1=line1,
        temperature=temperature,
        speed=speed,
        pressure=pressure,
        samples=samples,
        device_config=device_config,
        alarm=alarm,
        history_value=history_value,
        setpoint=setpoint,
        device_file=device_file,
        device_file_node=device_file_node,
    )


async def _update_values(model: DemoModel, interval: float = 1.0) -> None:
    """A slow, deterministic ramp so a monitor test sees changes without noise."""
    step = 0
    while True:
        await asyncio.sleep(interval)
        step += 1
        try:
            await model.temperature.write_value(21.5 + 0.5 * math.sin(step / 4))
            await model.speed.write_value(1500.0 + 10.0 * (step % 10))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover - a deleted node must not kill the task
            _logger.debug("Demo value update failed: %s", exc)


async def _emit_events(model: DemoModel, generator: Any, interval: float = 1.0) -> None:
    """A slow, deterministic event stream so an event test sees notifications."""
    step = 0
    while True:
        await asyncio.sleep(interval)
        step += 1
        try:
            generator.event.Severity = 100 + (step % 3) * 100
            await generator.trigger(message=f"Demo event {step}")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover - a stopped server must not kill the task
            _logger.debug("Demo event emission failed: %s", exc)


async def start_demo_server(
    *,
    host: str = "127.0.0.1",
    port: int | None = None,
    allow_username: bool = True,
    certificate: str | None = None,
    private_key: str | None = None,
    update_values: bool = True,
) -> DemoModel:
    chosen = find_free_port(host) if port in (None, 0) else int(port)
    endpoint = f"opc.tcp://{host}:{chosen}"
    model = await build_demo_server(
        endpoint,
        allow_username=allow_username,
        certificate=certificate,
        private_key=private_key,
    )
    await model.server.start()
    # Seed the dedicated history node's storage directly: the subscription-backed
    # storage coalesces writes inside one publish interval, which would make the
    # seeded series depend on timing.
    storage = DemoHistoryStorage()
    await storage.init()
    model.server.iserver.history_manager.set_storage(storage)
    await storage.new_historized_node(model.history_value.nodeid, None)
    now = datetime.now(UTC)
    for minutes_ago, value in ((3, 1.0), (2, 2.0), (1, 3.0)):
        await storage.save_node_value(
            model.history_value.nodeid,
            ua.DataValue(
                ua.Variant(value, ua.VariantType.Double),
                SourceTimestamp=now - timedelta(minutes=minutes_ago),
            ),
        )
    storage.seeded = True
    await model.server.historize_node_data_change(model.history_value)
    if update_values:
        # The event generator sets SubscribeToEvents on the Server object, which a
        # client needs before its event MonitoredItem can be accepted.
        model.event_generator = await model.server.get_event_generator()
        model.update_task = asyncio.create_task(_update_values(model))
        model.event_task = asyncio.create_task(_emit_events(model, model.event_generator))
    _logger.info("Demo server listening on %s", endpoint)
    return model


async def stop_demo_server(model: DemoModel) -> None:
    for task in (model.update_task, model.event_task):
        if task is None:
            continue
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
    model.update_task = None
    model.event_task = None
    await model.server.stop()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="OPC UA Workbench demo server")
    parser.add_argument("--host", default="127.0.0.1", help="bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=4840, help="TCP port (0 = pick a free port)")
    parser.add_argument(
        "--no-username",
        action="store_true",
        help="disable the demo username/password identity (anonymous only)",
    )
    parser.add_argument(
        "--no-updates",
        action="store_true",
        help="do not change the demo values over time (deterministic runs)",
    )
    parser.add_argument(
        "--certificate",
        default=None,
        metavar="FILE",
        help="serve the secure endpoint policies with this certificate (DER or .pem)",
    )
    parser.add_argument(
        "--private-key",
        default=None,
        metavar="FILE",
        help="private key for --certificate (.pem; asyncua picks PEM by the file suffix)",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="log at INFO (very noisy: asyncua logs every standard node it loads)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    # WARNING by default: asyncua's standard address-space load logs thousands of
    # INFO lines, which is noise here and fills a caller's pipe.
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
    )

    async def run() -> None:
        model = await start_demo_server(
            host=args.host,
            port=args.port,
            allow_username=not args.no_username,
            certificate=args.certificate,
            private_key=args.private_key,
            update_values=not args.no_updates,
        )
        print(f"Demo server listening on {model.endpoint}", flush=True)
        try:
            await asyncio.Event().wait()
        finally:
            await stop_demo_server(model)

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        print("Demo server stopped.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
