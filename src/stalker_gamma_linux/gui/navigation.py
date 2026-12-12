"""The navigation shell: screens, their header texts, and the state dots.

Pure module (no `import gi`): the window lays out widgets and asks these
functions for labels and tones. `screen_info` builds its strings at call
time, never at import time: `_()` must see the language active when the
window is drawn, not the one active when the module was imported.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum, auto

from stalker_gamma_linux.gui.tones import Tone
from stalker_gamma_linux.i18n import _

__all__ = ["Screen", "ScreenInfo", "ShellState", "nav_dots", "screen_info", "status_pill"]


class Screen(Enum):
    """The eight views, declared in navigation order — the nav bar reads them
    in this order."""

    PLAY = auto()
    INSTALL = auto()
    DIAGNOSTIC = auto()
    MODS = auto()
    BACKUPS = auto()
    CRASH_REPORT = auto()
    UPDATE = auto()
    SETTINGS = auto()


@dataclass(frozen=True)
class ScreenInfo:
    """What the header shows for one screen.

    Labels and titles are stored already UPPERCASE: GTK CSS has no
    `text-transform`, so the data carries the casing. Empty strings mean
    "nothing here" (Play has no view header at all).
    """

    nav_label: str
    number: str
    title: str
    subtitle: str


@dataclass(frozen=True)
class ShellState:
    """What the startup probe and the running jobs tell the shell."""

    missing_prerequisites: int = 0
    crash_unread: bool = False
    update_available: bool = False
    install_running: bool = False


def screen_info(screen: Screen) -> ScreenInfo:
    """Nav label, number, title and default subtitle of `screen`.

    Every non-empty string goes through `_()`; empty ones never do —
    `gettext("")` returns the `.po` header, not an empty string. The dict
    literal is built per call for that reason, and it doubles as the
    exhaustiveness check: a new `Screen` without an entry raises `KeyError`.
    """
    return {
        Screen.PLAY: ScreenInfo(nav_label=_("PLAY"), number="", title="", subtitle=""),
        Screen.INSTALL: ScreenInfo(
            nav_label=_("INSTALL"),
            number="02 /",
            title=_("INSTALL"),
            subtitle=_(
                "Anomaly, the GAMMA modpack, a Proton prefix and Mod Organizer 2. Resumable."
            ),
        ),
        Screen.DIAGNOSTIC: ScreenInfo(
            nav_label=_("DIAGNOSTIC"), number="03 /", title=_("DIAGNOSTIC"), subtitle=""
        ),
        Screen.MODS: ScreenInfo(
            nav_label=_("MODS"),
            number="04 /",
            title=_("MODS"),
            subtitle=_("Compares the files on disk to their reference fingerprint."),
        ),
        Screen.BACKUPS: ScreenInfo(
            nav_label=_("BACKUPS"),
            number="05 /",
            title=_("BACKUPS"),
            subtitle=_("Profiles, saved games and overwrite. Your own backups are never rotated."),
        ),
        Screen.CRASH_REPORT: ScreenInfo(
            nav_label=_("CRASH REPORT"),
            number="06 /",
            title=_("CRASH REPORT"),
            subtitle=_("How the last session ended, read from the engine log."),
        ),
        Screen.UPDATE: ScreenInfo(
            nav_label=_("UPDATE"), number="07 /", title=_("UPDATE"), subtitle=""
        ),
        Screen.SETTINGS: ScreenInfo(
            nav_label=_("SETTINGS"),
            number="08 /",
            title=_("SETTINGS"),
            subtitle=_("Applied on the next launch."),
        ),
    }[screen]


def nav_dots(state: ShellState) -> Mapping[Screen, Tone]:
    """Which screens carry a dot, and with which tone.

    A screen without a dot is absent from the mapping — the window draws no
    marker for it, so callers iterate what is there and nothing else.
    """
    dots: dict[Screen, Tone] = {}
    if state.missing_prerequisites > 0:
        dots[Screen.DIAGNOSTIC] = Tone.WARN
    if state.crash_unread:
        dots[Screen.CRASH_REPORT] = Tone.ERROR
    if state.update_available:
        dots[Screen.UPDATE] = Tone.OK
    if state.install_running:
        dots[Screen.INSTALL] = Tone.OK
    return dots


def status_pill(missing: int | None) -> tuple[str, Tone]:
    """Text and tone of the header status pill.

    `None` means the prerequisites probe has not finished: the pill stays
    muted ("…") rather than guess a verdict. The design wording is the same
    in singular and plural, so `_()` with `.format` — not `ngettext`.
    """
    if missing is None:
        return ("…", Tone.MUTED)
    if missing == 0:
        return (_("Ready"), Tone.OK)
    return (_("{count} to fix").format(count=missing), Tone.WARN)
