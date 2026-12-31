"""Operator-facing safety and honesty text.

This text is safety-relevant. It is written once here so a dialog, a status line
and a CLI cannot state different consequences for the same action, and so review
can find every claim in one file.
"""

from __future__ import annotations

EQUIPMENT_WARNING = (
    "This client can change a running device. A write or method call takes effect immediately on "
    "the equipment it addresses and cannot be undone by this tool. Confirm the node, the value and "
    "the target device before you authorise an operation."
)

GUARDED_SURFACE_NOTE = (
    "This build changes a device only through the guarded Write & call page, the Sequences page and "
    "the Node management page: enable \"Allow guarded operations\" in Settings, preview or dry-run "
    "first, then confirm. Each send is one request, never retried and never rolled back. A device "
    "file is read and written through one bounded sequence of FileType method calls: a read stores "
    "nothing, a write is guarded here. An explicit restore writes back a value this client read "
    "before a write as one more confirmed write; nothing is restored automatically. The same "
    "guarded sends exist as headless commands (opcua-wb-write, opcua-wb-nodes, opcua-wb-file and "
    "opcua-wb-sequence), and each one needs --confirm and that same master enable."
)


def connection_failure_text(endpoint_url: str, detail: str) -> str:
    return (
        f"Could not connect to {endpoint_url}: {detail}. "
        "Check the URL and port (usually 4840), that the server is running, and that no firewall blocks it."
    )


def discovery_empty_text(endpoint_url: str) -> str:
    return (
        f"{endpoint_url} returned an empty endpoint list. "
        "The server is reachable but advertises no endpoint this client can select."
    )


def certificate_approval_text(endpoint_url: str, fingerprint: str) -> str:
    """What approving one server certificate does, and what it does not do."""
    return (
        f"The secure endpoint {endpoint_url} presented the server certificate below "
        f"(SHA-256 {fingerprint or 'not advertised'}). Approving it stores this fingerprint in this "
        "machine's trust store and connects with exactly these bytes; nothing is fetched or "
        "trusted automatically. An approval is for this one certificate: a different certificate "
        "is asked about again, even for the same endpoint."
    )


def certificate_unreadable_text(fingerprint: str) -> str:
    return (
        f"The server advertised a certificate (SHA-256 {fingerprint or 'not advertised'}) that this "
        "client could not read, so it cannot show you what you would approve. Refusing is the safe "
        "choice: nothing is trusted that could not be shown."
    )


def certificate_not_advertised_text(endpoint_url: str) -> str:
    return (
        f"The secure endpoint {endpoint_url} advertised no server certificate to approve, so this "
        "client cannot connect securely to it. Nothing was connected."
    )


def outcome_unknown_text(action: str) -> str:
    return (
        f"The outcome of {action} is unknown: the request was sent but no answer arrived. "
        "Do not repeat it blindly; read the node again to establish the current state."
    )


def retention_confirmation_text(names: list[str], freed_bytes: int) -> str:
    """The one text that states what removing recorded files does and cannot undo."""
    listing = ", ".join(names[:5]) + (" and more" if len(names) > 5 else "")
    return (
        f"This removes {len(names)} recording file(s) ({freed_bytes / 1_048_576:.1f} MiB): "
        f"{listing}. A recording is the only evidence of what a session saw, and deleting it cannot "
        "be undone by this tool. Only the files named in the plan are removed; nothing else on disk "
        "is touched."
    )


def retention_off_text() -> str:
    return (
        "Recording retention is off (the default). Nothing is removed automatically; enable it in "
        "Settings to let this page plan a removal, and confirm the plan before any file goes."
    )


GUARDED_SETTING_NAME = "Allow guarded operations"


def guarded_operations_disabled_text() -> str:
    """Why the send controls are off, and where the operator turns them on."""
    return (
        f"Guarded operations are off: enable \"{GUARDED_SETTING_NAME}\" in Settings to send the "
        "value, method call, metadata change or device file you preview here. Previews and a "
        "device-file read stay available and send nothing."
    )


def guarded_operation_skipped_text(operation: str) -> str:
    return (
        f"{operation} was not sent because guarded operations are off. Nothing reached the server."
    )


def sequence_guarded_disabled_text() -> str:
    """Why the run control is off on the Sequences page."""
    return (
        f"Guarded operations are off: enable \"{GUARDED_SETTING_NAME}\" in Settings to run a "
        "sequence. Loading and a dry run stay available and send nothing."
    )


def sequence_run_confirmation(name: str, steps: int, has_gate: bool) -> str:
    """State exactly what one sequence run will do, and what it cannot undo."""
    gate = (
        " Its gate is taken first and released afterwards, even after a failure or a cancellation."
        if has_gate
        else ""
    )
    return (
        f"Run sequence {name!r} ({steps} step(s))?{gate}\n\n"
        "A sequence writes values and calls methods on the equipment it addresses. Each write and "
        "call is sent once and cannot be undone or recalled; a failed step aborts the run, the "
        "remaining steps are not sent and nothing is rolled back."
    )


def sequence_cancelled_text() -> str:
    """What a cancelled sequence run did and did not do."""
    return (
        "The sequence run was cancelled. This client attempted to release the gate, but it did not "
        "roll back any write or call that already ran; read the nodes or the equipment before "
        "retrying."
    )


def node_management_disabled_text() -> str:
    """Why the add and delete controls are off on the Node management page."""
    return (
        f"Guarded operations are off: enable \"{GUARDED_SETTING_NAME}\" in Settings to add or "
        "delete a node. Previews stay available and send nothing."
    )


def node_add_confirmation(
    node_class: str, browse_name: str, parent_id: str, requested_id: str
) -> str:
    """State exactly which node one AddNodes request creates, and that it cannot be undone."""
    target = requested_id or "a NodeId the server assigns"
    return (
        f"Add the {node_class} {browse_name!r} under {parent_id} with {target}?\n\n"
        "Adding a node changes the server's address space immediately. This client sends it once "
        "and cannot undo it or delete it automatically; removing it later is a separate confirmed "
        "operation, and a lost answer does not mean the node was not added."
    )


def node_delete_confirmation(node_id: str, child_count: int) -> str:
    """State exactly which node one DeleteNodes request removes and what it leaves behind."""
    children = (
        f" The node has {child_count} child node(s): they are not deleted and may be left without "
        "a parent."
        if child_count
        else " The node has no child nodes."
    )
    return (
        f"Delete the node {node_id}?{children}\n\n"
        "Deleting a node removes it and the references from other nodes to it, and cannot be undone "
        "by this client. This client sends the request once; a lost answer does not mean the node "
        "was not deleted."
    )


def write_value_confirmation(node_id: str, current_text: str, new_text: str) -> str:
    """State exactly what one value write will do, and what it cannot undo."""
    current = current_text if current_text else "a value this client did not read"
    return (
        f"Write {new_text} to {node_id} (currently {current})?\n\n"
        "A write takes effect immediately on the equipment it addresses. This client sends it once, "
        "reads the value back as evidence and cannot undo it; a read-back is evidence, not proof "
        "that the device keeps the value."
    )


def restore_confirmation(
    node_id: str, previous_text: str, current_text: str, read_at: str
) -> str:
    """State exactly which value one explicit restore writes back, and its limits."""
    current = current_text if current_text else "a value this client did not read"
    when = f" read at {read_at}" if read_at else " read before the write"
    return (
        f"Write the value {previous_text!r} back to {node_id} (currently {current})?\n\n"
        f"That is the value this client{when}; this restore is an ordinary write of it, sent "
        "once, and it cannot be undone either. Nothing is restored automatically: if you do not "
        "confirm it, the node keeps the value it holds now, and a read-back is evidence, not "
        "proof that the device keeps the restored value."
    )


def metadata_write_confirmation(
    node_id: str, attribute: str, current_text: str, new_text: str
) -> str:
    """State exactly which metadata attribute changes, and that it cannot be undone."""
    current = current_text if current_text else "empty"
    return (
        f"Write {attribute} {new_text!r} on {node_id} (currently {current!r})?\n\n"
        "Changing a node's metadata changes what every client sees for that node. This client "
        "sends it once, reads the attribute back as evidence and cannot undo it; a read-back is "
        "evidence, not proof that the server keeps it."
    )


def method_call_confirmation(object_id: str, method_id: str, arguments: str) -> str:
    """State exactly which method one call invokes, and that it cannot be recalled."""
    given = arguments if arguments else "no arguments"
    return (
        f"Call the method {method_id} on {object_id} with {given}?\n\n"
        "A method call can start, stop or reset equipment. This client sends it once and cannot "
        "undo or recall it; a lost answer does not mean the method did not run."
    )


def file_write_confirmation(
    node_id: str, size: int, sha256: str, read_back_bytes: int
) -> str:
    """State exactly what one device-file write replaces, and what it cannot undo."""
    back = (
        f" Afterwards this client reads at most {read_back_bytes} byte(s) back and compares them."
        if read_back_bytes
        else " The write cannot be read back, so nothing is claimed about what the device kept."
    )
    return (
        f"Write {size} byte(s) to the device file {node_id} (sha256 {sha256[:16]}…)?\n\n"
        "Writing a device file replaces its content: this client opens it with Write and "
        "EraseExisting, so an older, longer file cannot leave its tail behind. The content is sent "
        "once, chunk by chunk, and cannot be undone; a device that refuses a chunk leaves the file "
        f"in a state this client reports as unknown.{back} A read-back is evidence, not proof that "
        "the device keeps the file."
    )
