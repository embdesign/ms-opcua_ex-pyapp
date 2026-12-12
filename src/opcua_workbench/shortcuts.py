"""The command and shortcut registry: one place that knows every key binding.

The command palette, the menus and the shortcut checker all consume this
registry; a widget never invents a key binding of its own. Each command has a
stable id, an operator title, an optional default shortcut, and a category the
palette groups by.

Conflict policy (the honesty rule): :func:`conflicts` *reports* two commands
sharing a key — it never silently rebinds or drops one. The window shows the
report; the operator decides.

This module is Qt-free: shortcuts are plain normalized strings, so the registry
is testable without a QApplication and the GUI layer maps them to
``QKeySequence``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

CATEGORY_SESSION = "Session"
CATEGORY_PROJECT = "Project"
CATEGORY_RECORDING = "Recording"
CATEGORY_VIEW = "View"
CATEGORY_EDITOR = "Editor"
CATEGORY_LAYOUT = "Layout"
CATEGORY_WINDOW = "Window"
CATEGORIES = (
    CATEGORY_SESSION,
    CATEGORY_PROJECT,
    CATEGORY_RECORDING,
    CATEGORY_VIEW,
    CATEGORY_EDITOR,
    CATEGORY_LAYOUT,
    CATEGORY_WINDOW,
)


def normalize_key(text: str) -> str:
    """Canonical form of a shortcut for comparison: ``ctrl+shift+tab``.

    Order-insensitive on modifiers, case-insensitive, tolerant of spacing.
    Two spellings of the same chord must compare equal or the conflict report
    would lie.
    """
    parts = [part.strip().lower() for part in (text or "").split("+") if part.strip()]
    if not parts:
        return ""
    modifiers = {
        "ctrl": "ctrl",
        "control": "ctrl",
        "cmd": "ctrl",
        "super": "ctrl",
        "meta": "ctrl",
        "alt": "alt",
        "option": "alt",
        "opt": "alt",
        "shift": "shift",
        "⇧": "shift",
    }
    mods: list[str] = []
    key = ""
    for part in parts:
        canonical = modifiers.get(part)
        if canonical is not None:
            if canonical not in mods:
                mods.append(canonical)
        else:
            key = part
    ordered: list[str] = [mod for mod in ("ctrl", "alt", "shift") if mod in mods]
    if key:
        ordered.append(key)
    return "+".join(ordered)


@dataclass(frozen=True, slots=True)
class CommandSpec:
    """One command the palette and menus offer.

    ``handler`` is ``None`` in the registry: the window binds each id to its
    own callable when it builds the action, so the registry stays free of
    widget references and importable without Qt.
    """

    command_id: str
    title: str
    category: str
    shortcut: str = ""
    description: str = ""
    checkable: bool = False
    #: True when the action's checked state *is* the setting (a switch): the
    #: menu click toggles it and the window applies the new value. Radio-style
    #: checkable commands (the theme entries) leave this False and are driven by
    #: the window instead.
    toggle: bool = False


@dataclass(slots=True)
class Command:
    """A registered command: its spec plus the window's live binding."""

    spec: CommandSpec
    #: The callable the window connected to the action (None while unbound).
    #: A toggle command receives the new checked state; others take no argument.
    handler: Callable[..., None] | None = field(default=None, compare=False)
    enabled: bool = True
    checked: bool = False


class CommandRegistry:
    """The commands the window offers, addressable by id."""

    def __init__(self, specs: list[CommandSpec] | None = None) -> None:
        self._commands: dict[str, Command] = {}
        for spec in specs or []:
            self.register(spec)

    def register(self, spec: CommandSpec) -> Command:
        """Add (or replace, by id) one command. Re-registering keeps no stale binding."""
        command = Command(spec=spec)
        self._commands[spec.command_id] = command
        return command

    def bind(self, command_id: str, handler: Callable[[], None]) -> None:
        command = self._commands.get(command_id)
        if command is None:
            raise KeyError(f"unknown command '{command_id}'")
        command.handler = handler

    def get(self, command_id: str) -> Command | None:
        return self._commands.get(command_id)

    def commands(self, category: str | None = None) -> list[Command]:
        items = list(self._commands.values())
        if category is not None:
            items = [command for command in items if command.spec.category == category]
        return sorted(items, key=lambda command: (command.spec.category, command.spec.title))

    def set_enabled(self, command_id: str, enabled: bool) -> None:
        command = self._commands.get(command_id)
        if command is not None:
            command.enabled = bool(enabled)

    def set_checked(self, command_id: str, checked: bool) -> None:
        command = self._commands.get(command_id)
        if command is not None:
            command.checked = bool(checked)

    def trigger(self, command_id: str) -> bool:
        """Run one command; False when it is unknown, unbound or disabled.

        A toggle command flips its checked state and receives it, so a palette
        activation of a switch behaves like clicking the menu item.
        """
        command = self._commands.get(command_id)
        if command is None or command.handler is None or not command.enabled:
            return False
        if command.spec.toggle:
            command.checked = not command.checked
            command.handler(command.checked)
        else:
            command.handler()
        return True

    # -- conflicts ---------------------------------------------------------
    def conflicts(self) -> list[tuple[str, list[str]]]:
        """Every normalized chord used by more than one command.

        Returns ``(chord, [command ids...])`` sorted by chord. An empty list is
        the only acceptable state for the shipped keymap; a non-empty list is
        shown to the operator, never resolved silently.
        """
        by_key: dict[str, list[str]] = {}
        for command in self._commands.values():
            chord = normalize_key(command.spec.shortcut)
            if not chord:
                continue
            by_key.setdefault(chord, []).append(command.spec.command_id)
        return sorted((chord, ids) for chord, ids in by_key.items() if len(ids) > 1)

    def find(self, query: str) -> list[Command]:
        """Commands whose id, title, category or description matches every word.

        The palette's filter: all words must appear somewhere (case-insensitive),
        so ``"split right"`` finds *Split editor right* and ``"theme dark"``
        finds *Appearance: Dark*.
        """
        words = [word.lower() for word in (query or "").split() if word.strip()]
        if not words:
            return self.commands()
        result: list[Command] = []
        for command in self.commands():
            haystack = " ".join(
                (
                    command.spec.command_id,
                    command.spec.title,
                    command.spec.category,
                    command.spec.description,
                    command.spec.shortcut,
                )
            ).lower()
            if all(word in haystack for word in words):
                result.append(command)
        return result


def _spec(command_id: str, title: str, category: str, shortcut: str = "", **kwargs: Any) -> CommandSpec:
    return CommandSpec(command_id=command_id, title=title, category=category, shortcut=shortcut, **kwargs)


#: The shipped keymap. Ids are stable (the palette and tests address them);
#: the window binds each to its handler. Keep in sync with MainWindow's menu
#: build — the integration test asserts every entry here has a live action.
STANDARD_COMMANDS: tuple[CommandSpec, ...] = (
    _spec("session.new", "New session", CATEGORY_SESSION, "Ctrl+T"),
    _spec("session.close", "Close session", CATEGORY_SESSION),
    _spec("session.next", "Next session", CATEGORY_SESSION, "Ctrl+Tab"),
    _spec("session.previous", "Previous session", CATEGORY_SESSION, "Ctrl+Shift+Tab"),
    _spec(
        "project.open",
        "Open project\u2026",
        CATEGORY_PROJECT,
        "Ctrl+O",
        description="Restore the sessions of a project file. Nothing is connected, subscribed or run.",
    ),
    _spec(
        "project.save",
        "Save project\u2026",
        CATEGORY_PROJECT,
        "Ctrl+S",
        description="Write every session's configuration and editor state. No password is ever stored.",
    ),
    _spec(
        "recording.start",
        "Start recording\u2026",
        CATEGORY_RECORDING,
        description="Record the active session's values, events, connection changes and audits to a file.",
    ),
    _spec(
        "recording.stop",
        "Stop recording",
        CATEGORY_RECORDING,
        description="Flush and close the active session's recording; the status names every drop it recorded.",
    ),
    _spec(
        "recording.open",
        "Open recordings\u2026",
        CATEGORY_RECORDING,
        description="Show the Recordings page. Opening a recording reads the file offline; no device is contacted.",
    ),
    _spec("view.page.next", "Next page", CATEGORY_VIEW, "Ctrl+PgDown"),
    _spec("view.page.previous", "Previous page", CATEGORY_VIEW, "Ctrl+PgUp"),
    _spec(
        "view.focus.cycle",
        "Focus next area",
        CATEGORY_VIEW,
        "F6",
        description="Move the keyboard between the activity bar, the editors and the docks.",
    ),
    _spec("view.descriptions", "Show page descriptions", CATEGORY_VIEW, checkable=True, toggle=True),
    _spec("editor.split", "Split editor right", CATEGORY_EDITOR, "Ctrl+\\"),
    _spec("editor.orientation", "Toggle split orientation", CATEGORY_EDITOR, "Ctrl+|"),
    _spec("editor.focus.next", "Focus next pane", CATEGORY_EDITOR, "Ctrl+6"),
    _spec("editor.close", "Close editor", CATEGORY_EDITOR, "Ctrl+W"),
    _spec("layout.save", "Save current layout\u2026", CATEGORY_LAYOUT),
    _spec("layout.reset", "Reset to default layout", CATEGORY_LAYOUT),
    _spec("window.theme.light", "Appearance: Light", CATEGORY_WINDOW, checkable=True),
    _spec("window.theme.dark", "Appearance: Dark", CATEGORY_WINDOW, checkable=True),
    _spec("window.theme.system", "Appearance: System", CATEGORY_WINDOW, checkable=True),
    _spec("window.settings", "Open settings\u2026", CATEGORY_WINDOW),
    _spec("window.palette", "Show command palette", CATEGORY_WINDOW, "Ctrl+Shift+P"),
    _spec("window.about", "About OPC UA Workbench", CATEGORY_WINDOW),
    _spec("window.exit", "Exit", CATEGORY_WINDOW, "Ctrl+Q"),
)


def standard_registry() -> CommandRegistry:
    """A registry holding the shipped keymap, unbound."""
    return CommandRegistry(list(STANDARD_COMMANDS))


#: How many pages the Alt+1..9 jump covers (the number keys, not the whole bar).
MAX_PAGE_JUMP_KEYS = 9


def page_jump_specs(page_ids: Sequence[tuple[str, str]]) -> list[CommandSpec]:
    """The ``Alt+1`` … ``Alt+9`` page-jump commands for one page list.

    The page list lives in the GUI (activity-bar order), so the window builds
    these and registers them into its own registry — the conflict report and the
    palette then see the same keys the bar offers. Only the first
    :data:`MAX_PAGE_JUMP_KEYS` pages get a number key; the rest stay reachable
    through the bar, the View menu and ``Ctrl+PgUp/PgDn``. Each command carries
    the page name in its title so the palette reads *Go to page 3: Address space*.
    """
    specs: list[CommandSpec] = []
    for index, (page_id, name) in enumerate(page_ids[:MAX_PAGE_JUMP_KEYS]):
        specs.append(
            _spec(
                f"view.page.jump.{page_id}",
                f"Go to page {index + 1}: {name}",
                CATEGORY_VIEW,
                f"Alt+{index + 1}",
                description=f"Show the {name} page.",
            )
        )
    return specs
