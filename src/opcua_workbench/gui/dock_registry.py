"""Stable dock identities.

Layout persistence and Reset layout work on these ids only: geometry outlives a
renamed title, but never outlives a deleted dock (unknown ids are dropped on
load).
"""

from __future__ import annotations

from dataclasses import dataclass

INSPECTOR_DOCK_ID = "inspector"
LOG_DOCK_ID = "log"


@dataclass(frozen=True, slots=True)
class DockSpec:
    id: str
    title: str
    area: str  # "right" | "bottom"
    object_name: str


DOCK_SPECS: tuple[DockSpec, ...] = (
    DockSpec(INSPECTOR_DOCK_ID, "Inspector", "right", "inspectorDock"),
    DockSpec(LOG_DOCK_ID, "Log", "bottom", "logDock"),
)

DOCK_IDS: tuple[str, ...] = tuple(spec.id for spec in DOCK_SPECS)


def dock_spec(dock_id: str) -> DockSpec | None:
    for spec in DOCK_SPECS:
        if spec.id == dock_id:
            return spec
    return None
