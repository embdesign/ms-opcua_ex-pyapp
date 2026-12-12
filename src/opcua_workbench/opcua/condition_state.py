"""Condition state read on demand.

This is a read, never a tracker: the reader browses the standard condition
components once, reads their ``Id`` properties (and ``Retain``) once, and returns
what the server answered. It never infers a state from an event, never caches it
and never writes.

Verified component layout (OPC UA Part 9): ``AckedState``/``ConfirmedState``/
``EnabledState`` are ``TwoStateVariableType`` components whose Boolean ``Id``
property carries the state, and ``Retain`` is a Boolean property of the condition
itself. A component the node does not expose is reported as *not exposed*, never
as ``False``.
"""

from __future__ import annotations

from typing import Any

from ..errors import BrowseError
from ..models import (
    CONDITION_RETAIN_PROPERTY,
    CONDITION_STATE_COMPONENTS,
    ConditionState,
)
from . import node_reader

_ID_PROPERTY = "Id"


def _short_name(text: str) -> str:
    """``2:AckedState`` → ``AckedState``: the name is what identifies a component."""
    return text.rsplit(":", 1)[-1]


async def _children_by_name(session: Any, node_id: str) -> dict[str, Any]:
    children = await node_reader.browse_children(session, node_id)
    return {_short_name(child.browse_name): child for child in children if child.browse_name}


async def _read_one(session: Any, node_id: str, browse_name: str) -> ConditionState:
    problems: list[str] = []
    children = await _children_by_name(session, node_id)

    id_nodes: dict[str, str] = {}
    for component in CONDITION_STATE_COMPONENTS:
        child = children.get(component)
        if child is None:
            problems.append(f"{component} is not exposed by this node.")
            continue
        state_children = await _children_by_name(session, child.node_id)
        id_child = state_children.get(_ID_PROPERTY)
        if id_child is None:
            problems.append(f"{component}/{_ID_PROPERTY} is not exposed by this node.")
            continue
        id_nodes[component] = id_child.node_id

    retain_child = children.get(CONDITION_RETAIN_PROPERTY)
    if retain_child is None:
        problems.append(f"{CONDITION_RETAIN_PROPERTY} is not exposed by this node.")

    targets = list(id_nodes.values())
    if retain_child is not None:
        targets.append(retain_child.node_id)
    payloads = await node_reader.read_value_payloads(session, targets) if targets else {}

    values: dict[str, bool | None] = {}
    for component, target in id_nodes.items():
        payload, status = payloads.get(target, (None, "not read"))
        if status != "Good":
            problems.append(f"{component}/{_ID_PROPERTY} could not be read ({status}).")
            values[component] = None
        elif isinstance(payload, bool):
            values[component] = payload
        else:
            problems.append(
                f"{component}/{_ID_PROPERTY} is not a Boolean "
                f"({node_reader.format_value(payload)})."
            )
            values[component] = None

    retain: bool | None = None
    if retain_child is not None:
        payload, status = payloads.get(retain_child.node_id, (None, "not read"))
        if status != "Good":
            problems.append(f"{CONDITION_RETAIN_PROPERTY} could not be read ({status}).")
        elif isinstance(payload, bool):
            retain = payload
        else:
            problems.append(
                f"{CONDITION_RETAIN_PROPERTY} is not a Boolean "
                f"({node_reader.format_value(payload)})."
            )

    return ConditionState(
        node_id=node_id,
        browse_name=browse_name,
        acked=values.get("AckedState"),
        confirmed=values.get("ConfirmedState"),
        enabled=values.get("EnabledState"),
        retain=retain,
        problems=tuple(problems),
    )


async def read_condition_states(session: Any, node_ids: list[str]) -> list[ConditionState]:
    """Read the state of each node once; one unreadable node never hides another."""
    normalised = [node_reader.parse_node_id(item).to_string() for item in node_ids]
    try:
        names = await node_reader.read_browse_names(session, normalised)
    except BrowseError:
        names = {}
    states: list[ConditionState] = []
    for node_id in normalised:
        states.append(await _read_one(session, node_id, names.get(node_id, "")))
    if not states:
        raise ValueError("At least one node is needed to read a condition state.")
    return states


async def read_condition_state(session: Any, node_id: str) -> ConditionState:
    """Convenience wrapper for one node."""
    return (await read_condition_states(session, [node_id]))[0]


__all__ = ["read_condition_state", "read_condition_states"]
