"""Single conversion points for OPC UA names.

Never re-implement ``node_class_name`` or ``status_name`` in a page or a CLI;
a node class that reads differently in the tree and in the inspector is a defect.
"""

from __future__ import annotations

from typing import Any

from asyncua import ua


def node_class_name(value: Any) -> str:
    """Human name of a ``ua.NodeClass`` value, tolerant of ints and None."""
    if value is None:
        return "Unspecified"
    try:
        return ua.NodeClass(int(value)).name
    except (TypeError, ValueError):
        return str(value)


def status_name(code: Any) -> str:
    """Name of a StatusCode; never raises for an unexpected object."""
    if code is None:
        return "BadNoResult"
    try:
        return str(code.name)
    except AttributeError:
        return str(code)


def value_rank_label(rank: Any) -> str:
    """Protocol-accurate ValueRank text ("-1" is a scalar, "0" is not)."""
    try:
        number = int(rank)
    except (TypeError, ValueError):
        return str(rank)
    if number == -1:
        return "-1 (scalar)"
    if number == 0:
        return "0 (one or more dimensions)"
    if number == 1:
        return "1 (one dimension)"
    if number == -2:
        return "-2 (any)"
    if number == -3:
        return "-3 (scalar or one dimension)"
    return f"{number} (dimensions)"


def qualified_name(value: Any) -> str:
    """``2:Temperature`` form of a ``ua.QualifiedName``."""
    if isinstance(value, ua.QualifiedName):
        return f"{value.NamespaceIndex}:{value.Name}" if value.NamespaceIndex else str(value.Name)
    return str(value or "")


def parse_qualified_name(text: str, default_namespace: int = 0) -> tuple[str, int]:
    """``Name`` or ``2:Name`` → ``(Name, NamespaceIndex)``; empty is refused."""
    raw = text.strip()
    if not raw:
        raise ValueError("a browse name must not be empty")
    prefix, separator, name = raw.partition(":")
    if separator and prefix.isdigit() and name.strip():
        return name.strip(), int(prefix)
    return raw, default_namespace


def localized_text(value: Any) -> str:
    if isinstance(value, ua.LocalizedText):
        return str(value.Text or "")
    return str(value or "")
