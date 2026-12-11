"""Transitional placeholder views for the GUI v3 redesign (task T23).

Every screen the navigation offers must have a view, but slices 3-10 replace
these placeholders one by one with the real views. They only keep the existing
features reachable: the window owns the callbacks, these functions lay out the
buttons. No business logic here.
"""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Gtk  # noqa: E402

from stalker_gamma_linux.gui.navigation import Screen  # noqa: E402
from stalker_gamma_linux.gui.windows.widgets import ContentPage  # noqa: E402
from stalker_gamma_linux.i18n import _  # noqa: E402

__all__ = [
    "build_crash_view",
    "build_install_view",
    "build_redirect_view",
    "build_settings_view",
    "build_update_view",
]


def _button_column() -> Gtk.Box:
    """The vertical button column every placeholder view ends with."""
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, halign=Gtk.Align.START)


def _button(label: str, handler: Callable[[], None], *, primary: bool = False) -> Gtk.Button:
    button = Gtk.Button(label=label)
    # Classes already in `gui/theme/style.css`: no inline CSS, no new class.
    button.add_css_class("btn-primary" if primary else "btn-outline")
    button.connect("clicked", lambda *_: handler())
    return button


def build_install_view(
    *, on_install: Callable[[], None], on_import: Callable[[], None]
) -> ContentPage:
    """Install screen: open the install dialog, or import a folder already on disk."""
    page = ContentPage(Screen.INSTALL)
    column = _button_column()
    column.append(_button(_("Open the install dialog"), on_install, primary=True))
    column.append(_button(_("Import an existing install…"), on_import))
    page.append(column)
    return page


def build_redirect_view(screen: Screen, *, on_open_diagnostic: Callable[[], None]) -> ContentPage:
    """Mods and Backups: their real views come in slices 6 and 7."""
    page = ContentPage(screen)
    note = Gtk.Label(
        label=_("This tool lives in the Diagnostic view for now."), xalign=0, wrap=True
    )
    page.append(note)
    column = _button_column()
    column.append(_button(_("Open Diagnostic"), on_open_diagnostic))
    page.append(column)
    return page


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
