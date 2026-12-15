"""Activities of the workbench navigation.

The list is the contract for the activity bar. An activity whose phase has not
landed still appears (navigation stays complete) but its page states exactly what
is missing.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ActivitySpec:
    id: str
    title: str
    short: str
    phase: str
    supports_editors: bool = False


ACTIVITIES: tuple[ActivitySpec, ...] = (
    ActivitySpec("sessions", "Sessions", "S", "Phase 1"),
    ActivitySpec("address_space", "Address space", "A", "Phase 1", supports_editors=True),
    ActivitySpec("write", "Write & call", "W", "Phase 5"),
    ActivitySpec("nodes", "Node management", "N", "Phase 5"),
    ActivitySpec("recordings", "Recordings", "R", "Phase 4", supports_editors=True),
    ActivitySpec("sequences", "Sequences", "Q", "Phase 5", supports_editors=True),
    ActivitySpec("compare", "Compare", "C", "Phase 2", supports_editors=True),
    ActivitySpec("settings", "Settings", "G", "Phase 1"),
)

DEFAULT_ACTIVITY = "sessions"


def activity_spec(activity_id: str) -> ActivitySpec:
    for spec in ACTIVITIES:
        if spec.id == activity_id:
            return spec
    raise KeyError(f"Unknown activity {activity_id!r}")
