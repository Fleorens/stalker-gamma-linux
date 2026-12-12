"""Pure decisions of the SETTINGS view: the toggle rows, the play command line.

No `gi` import and no GTK: the view in `gui/windows/views/settings.py` lays
out the rows and pastes the command line the console block shows. Keeping the
strings and the assembly here means they are tested without a display
(tests/test_gui_settings.py), and the command line stays honest: it is built
from exactly the flags `cli.py` exposes for `play`.

The MangoHud preset has no row in the design (design_handoff README §8); the
saved preset simply rides along untouched (`Settings.with_*` is replace-based).
"""

from __future__ import annotations

from dataclasses import dataclass

from stalker_gamma_linux.i18n import _

__all__ = ["TOGGLE_ROWS", "ToggleRow", "play_command_line", "unavailable_hint"]


@dataclass(frozen=True, slots=True)
class ToggleRow:
    """One switch row: a stable key, a title, and what the switch does."""

    key: str
    title: str
    description: str


# The four rows of the design, in order. "steam" is not a tool: its row never
# gets an install hint (see `_row_description` in the GTK view).
TOGGLE_ROWS: tuple[ToggleRow, ...] = (
    ToggleRow(
        key="gamemode",
        title=_("GameMode"),
        description=_("Requests performance mode while you play."),
    ),
    ToggleRow(
        key="mangohud",
        title=_("MangoHud"),
        description=_("FPS and frametime overlay."),
    ),
    ToggleRow(
        key="vkbasalt",
        title=_("vkBasalt"),
        description=_("Sharpening and colour grading, ReShade-like."),
    ),
    ToggleRow(
        key="steam",
        title=_("Steam library"),
        description=_("Launch from Gaming Mode on Steam Deck."),
    ),
)


def play_command_line(*, gamemode: bool, mangohud: bool, vkbasalt: bool) -> str:
    """The console line the three performance switches stand for.

    Same assembly as the prototype: base, `--no-gamemode` when GameMode is
    off (the escape hatch — it is on by default), `--mangohud` and `--vkbasalt`
    when on. The flags are exactly `cli.py`'s `play` ones; the preset flag is
    left out because the design has no row for it.
    """
    flags = ["play"]
    if not gamemode:
        flags.append("--no-gamemode")
    if mangohud:
        flags.append("--mangohud")
    if vkbasalt:
        flags.append("--vkbasalt")
    return "$ stalker-gamma-linux " + " ".join(flags)


def unavailable_hint(*, description: str, install_command: str | None) -> str:
    """What a missing tool says: what it does, then how to install it.

    The switch stays actionable either way — the preference is persisted and
    applies as soon as the package is there. Same wording as the old
    performance group, so nobody reads two different sentences for one tool.
    """
    missing = _("{description} Not installed yet.").format(description=description)
    return f"{missing} {install_command}" if install_command else missing
