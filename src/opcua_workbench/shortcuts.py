"""One command registry: menus, the command palette and the shortcut report.

Every window command is described once here (id, title, category, key). The menus
bind their ``QAction`` to the same id, the palette lists the same registry and the
conflict report reads the same tuple, so a widget never invents a key binding and
the palette can reach every command the menus offer.

``conflicts()`` only *reports* two commands that share a chord; it never rebinds
or drops one.
"""

from __future__ import annotations

from dataclasses import dataclass

from .errors import ConfigurationError

#: Commands that only navigate; the shell maps them to an activity id.
GOTO_PREFIX = "view.goto."


@dataclass(frozen=True, slots=True)
class CommandSpec:
    """One user-invokable command."""

    id: str
    title: str
    category: str
    key: str = ""

    def matches(self, text: str) -> bool:
        needle = text.strip().lower()
        if not needle:
            return True
        return needle in f"{self.id} {self.title} {self.category}".lower()


class CommandRegistry:
    """An ordered, immutable set of commands."""

    def __init__(self, commands: tuple[CommandSpec, ...]) -> None:
        duplicates = {spec.id for spec in commands if [item.id for item in commands].count(spec.id) > 1}
        if duplicates:
            raise ConfigurationError(f"Duplicate command id(s): {', '.join(sorted(duplicates))}.")
        self._commands = commands

    def commands(self) -> tuple[CommandSpec, ...]:
        return self._commands

    def ids(self) -> tuple[str, ...]:
        return tuple(spec.id for spec in self._commands)

    def command(self, command_id: str) -> CommandSpec:
        for spec in self._commands:
            if spec.id == command_id:
                return spec
        raise ConfigurationError(f"{command_id!r} is not a command of this application.")

    def search(self, text: str) -> tuple[CommandSpec, ...]:
        return tuple(spec for spec in self._commands if spec.matches(text))

    def by_key(self) -> dict[str, tuple[CommandSpec, ...]]:
        """Every chord, with the commands that claim it (more than one = a conflict)."""
        grouped: dict[str, list[CommandSpec]] = {}
        for spec in self._commands:
            if spec.key:
                grouped.setdefault(spec.key, []).append(spec)
        return {key: tuple(specs) for key, specs in grouped.items()}

    def conflicts(self) -> tuple[tuple[str, str, str], ...]:
        """``(key, first_id, second_id)`` for every chord claimed twice."""
        found: list[tuple[str, str, str]] = []
        for key, specs in self.by_key().items():
            for index, first in enumerate(specs):
                for second in specs[index + 1 :]:
                    found.append((key, first.id, second.id))
        return tuple(found)

    def key_map(self) -> dict[str, str]:
        """Command id → chord (the first claim wins; ``conflicts()`` names the rest)."""
        mapping: dict[str, str] = {}
        for spec in self._commands:
            if spec.key:
                mapping[spec.id] = spec.key
        return mapping


def standard_registry() -> CommandRegistry:
    """The commands this build ships, with a conflict-free keymap."""
    return CommandRegistry(
        (
            CommandSpec("help.command_palette", "Show all commands…", "Help", "Ctrl+Shift+P"),
            CommandSpec("file.new_session", "New session", "File", "Ctrl+N"),
            CommandSpec("file.open_project", "Open a project…", "File", "Ctrl+O"),
            CommandSpec("file.save_project", "Save the project", "File", "Ctrl+S"),
            CommandSpec("file.save_project_as", "Save the project as…", "File"),
            CommandSpec("file.quit", "Quit", "File", "Ctrl+Q"),
            CommandSpec("view.save_layout", "Save the current layout…", "View"),
            CommandSpec("view.reset_layout", "Reset to the default layout", "View"),
            CommandSpec("view.toggle_inspector", "Toggle the Inspector dock", "View"),
            CommandSpec("view.toggle_log", "Toggle the Log dock", "View"),
            CommandSpec("view.focus_cycle", "Move focus to the next region", "View", "F6"),
            CommandSpec("view.focus_cycle_back", "Move focus to the previous region", "View", "Shift+F6"),
            CommandSpec("view.next_session", "Switch to the next session", "View"),
            CommandSpec("view.previous_session", "Switch to the previous session", "View"),
            CommandSpec(f"{GOTO_PREFIX}sessions", "Go to Sessions", "Go", "Alt+1"),
            CommandSpec(f"{GOTO_PREFIX}address_space", "Go to Address space", "Go", "Alt+2"),
            CommandSpec(f"{GOTO_PREFIX}write", "Go to Write & call", "Go", "Alt+7"),
            CommandSpec(f"{GOTO_PREFIX}nodes", "Go to Node management", "Go", "Alt+8"),
            CommandSpec(f"{GOTO_PREFIX}compare", "Go to Compare", "Go", "Alt+3"),
            CommandSpec(f"{GOTO_PREFIX}recordings", "Go to Recordings", "Go", "Alt+4"),
            CommandSpec(f"{GOTO_PREFIX}sequences", "Go to Sequences", "Go", "Alt+5"),
            CommandSpec(f"{GOTO_PREFIX}settings", "Go to Settings", "Go", "Alt+6"),
            CommandSpec("help.about", "About this build", "Help"),
        )
    )


__all__ = [
    "GOTO_PREFIX",
    "CommandRegistry",
    "CommandSpec",
    "standard_registry",
]
