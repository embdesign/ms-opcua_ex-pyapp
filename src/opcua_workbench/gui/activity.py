"""Activities of the workbench navigation.

The list is the contract for the activity bar: id, title, the one-letter label and
whether the activity hosts editors. Every activity listed here has a real page;
no activity carries a delivery-phase name, because an operator sees these titles.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ActivitySpec:
    id: str
    title: str
    short: str
    supports_editors: bool = False


ACTIVITIES: tuple[ActivitySpec, ...] = (
    ActivitySpec("sessions", "Sessions", "S"),
    ActivitySpec("address_space", "Address space", "A", supports_editors=True),
    ActivitySpec("write", "Write & call", "W"),
    ActivitySpec("nodes", "Node management", "N"),
    ActivitySpec("recordings", "Recordings", "R", supports_editors=True),
    ActivitySpec("sequences", "Sequences", "Q", supports_editors=True),
    ActivitySpec("compare", "Compare", "C", supports_editors=True),
    ActivitySpec("settings", "Settings", "G"),
)

DEFAULT_ACTIVITY = "sessions"


def activity_spec(activity_id: str) -> ActivitySpec:
    for spec in ACTIVITIES:
        if spec.id == activity_id:
            return spec
    raise KeyError(f"Unknown activity {activity_id!r}")
