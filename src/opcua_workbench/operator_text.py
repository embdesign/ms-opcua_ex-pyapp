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

NO_WRITE_SURFACE_YET = (
    "No page, dialog or command of this build writes to a device or calls a method on one: every "
    "operator surface is read-only. The one internal write path (typed preview, single send, "
    "read-back evidence) exists but is not wired to an operator control yet."
)

NOT_BUILT_PREFIX = "Not built in this version"


def not_built_notice(activity_title: str, phase: str) -> str:
    """Honest placeholder text for an activity whose phase has not landed."""
    return (
        f"{NOT_BUILT_PREFIX}: {activity_title} arrives with {phase}. "
        "The activity is shown so the navigation is complete, but it has no working controls yet."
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
