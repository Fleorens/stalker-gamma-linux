"""Transitional placeholder views for the GUI v3 redesign (task T23).

Every screen the navigation offers must have a view, but slices 3-10 replace
these placeholders one by one with the real views. They only keep the existing
features reachable: the window owns the callbacks, these functions lay out the
buttons. No business logic here.

MODS and BACKUPS have their own views (`gui/windows/views/mods.py` and
`gui/windows/views/backups.py`, slice 6); what is left here is the crash
report, update and settings screens.
"""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from stalker_gamma_linux.gui.navigation import Screen  # noqa: E402
from stalker_gamma_linux.gui.windows.widgets import ContentPage  # noqa: E402
from stalker_gamma_linux.i18n import _  # noqa: E402

__all__ = [
    "build_crash_view",
    "build_settings_view",
    "build_update_view",
]


def _button_column() -> Gtk.Box:
    """The vertical button column every placeholder view ends with."""
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, halign=Gtk.Align.START)


def _button(
    label: str,
    handler: Callable[[], None],
    *,
    primary: bool = False,
    danger: bool = False,
) -> Gtk.Button:
    button = Gtk.Button(label=label)
    # Classes already in `gui/theme/style.css`: no inline CSS, no new class.
    if primary:
        button.add_css_class("btn-primary")
    else:
        button.add_css_class("btn-outline")
        if danger:
            button.add_css_class("btn-danger-hover")
    button.connect("clicked", lambda *_: handler())
    return button


def build_crash_view(*, on_analyze: Callable[[], None]) -> ContentPage:
    """Crash report: runs the existing postmortem analysis until slice 8."""
    page = ContentPage(Screen.CRASH_REPORT)
    column = _button_column()
    column.append(_button(_("Analyze the last session"), on_analyze))
    page.append(column)
    return page


def build_update_view(
    *, on_check: Callable[[], None], on_update: Callable[[], None]
) -> ContentPage:
    """Update screen: the existing check and the existing confirm-update flow."""
    page = ContentPage(Screen.UPDATE)
    column = _button_column()
    column.append(_button(_("Check for updates"), on_check))
    column.append(_button(_("Update"), on_update))
    page.append(column)
    return page


def build_settings_view(
    *,
    on_preferences: Callable[[], None],
    on_uninstall: Callable[[], None],
    on_about: Callable[[], None],
) -> ContentPage:
    """Settings screen: the dialogs the header menu used to carry."""
    page = ContentPage(Screen.SETTINGS)
    column = _button_column()
    column.append(_button(_("Preferences"), on_preferences))
    column.append(_button(_("Uninstall…"), on_uninstall))
    column.append(_button(_("About"), on_about))
    page.append(column)
    return page
