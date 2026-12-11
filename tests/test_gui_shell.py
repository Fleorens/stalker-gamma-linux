"""The window shell: background switching, nav state, task page, chrome clicks.

Same bootstrap as `test_gui_smoke.py`: skipped without PyGObject or without a
display, `Adw.init()` + the theme installed once for the module. The shell is
tested as a widget tree — no window, no real views: placeholder labels stand
in for the screens.
"""

from __future__ import annotations

import os

import pytest

pytest.importorskip("gi", reason="PyGObject absent")

# Software renderer before any init: CI runners have no GPU.
os.environ.setdefault("GSK_RENDERER", "cairo")

# Two guards, in this order, both needed (see test_gui_smoke.py for why).
if not any(os.environ.get(name) for name in ("DISPLAY", "WAYLAND_DISPLAY", "BROADWAY_DISPLAY")):
    pytest.skip("no display available", allow_module_level=True)

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk  # noqa: E402

if not Gtk.init_check():
    pytest.skip("display present but GTK does not initialise", allow_module_level=True)

from stalker_gamma_linux.gui import theme  # noqa: E402
from stalker_gamma_linux.gui.navigation import Screen, ShellState, status_pill  # noqa: E402
from stalker_gamma_linux.gui.windows.shell import Shell  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def _adwaita() -> None:
    Adw.init()
    theme.install_theme()


def _shell_with_all_views(on_navigate=None) -> Shell:
    """A shell with a placeholder label view for every screen."""
    shell = Shell(on_navigate=on_navigate)
    for screen in Screen:
        shell.add_view(screen, Gtk.Label(label=screen.name))
    return shell


def _active_nav_screens(shell: Shell) -> list[Screen]:
    return [s for s, b in shell._nav_buttons.items() if "active" in b.get_css_classes()]


def test_shell_builds_and_switches_background() -> None:
    shell = _shell_with_all_views()
    install = shell._views[Screen.INSTALL]
    shell.show_screen(Screen.INSTALL)
    assert shell._view_stack.get_visible_child() is install
    assert shell._background.get_visible_child_name() == "content"
    assert _active_nav_screens(shell) == [Screen.INSTALL]
    shell.show_screen(Screen.PLAY)
    assert shell._background.get_visible_child_name() == "home"
    assert _active_nav_screens(shell) == [Screen.PLAY]


def test_show_screen_without_a_view_raises() -> None:
    shell = Shell()
    with pytest.raises(KeyError):
        shell.show_screen(Screen.INSTALL)


def test_shell_state_drives_the_nav_dots() -> None:
    shell = _shell_with_all_views()
    shell.set_shell_state(ShellState(missing_prerequisites=2, update_available=True))
    diagnostic = shell._nav_dots[Screen.DIAGNOSTIC]
    update = shell._nav_dots[Screen.UPDATE]
    assert diagnostic.get_visible() and "tone-warn" in diagnostic.get_css_classes()
    assert update.get_visible() and "tone-ok" in update.get_css_classes()
    for screen, dot in shell._nav_dots.items():
        if screen not in (Screen.DIAGNOSTIC, Screen.UPDATE):
            assert not dot.get_visible()
    shell.set_shell_state(ShellState())
    for dot in shell._nav_dots.values():
        assert not dot.get_visible()
        assert not any(c.startswith("tone-") for c in dot.get_css_classes())


def test_status_pill_follows_the_missing_count() -> None:
    shell = _shell_with_all_views()
    shell.set_missing_prerequisites(None)
    assert shell._pill_label.get_label() == status_pill(None)[0]
    shell.set_missing_prerequisites(0)
    assert shell._pill_label.get_label() == status_pill(0)[0]
    shell.set_missing_prerequisites(3)
    assert shell._pill_label.get_label() == status_pill(3)[0]
    assert "tone-warn" in shell._pill_lamp.get_css_classes()


def test_task_page_hides_the_chrome_navigation() -> None:
    shell = _shell_with_all_views()
    shell.show_screen(Screen.INSTALL)
    shell.show_task(Gtk.Label(label="task"))
    assert shell.is_task_visible
    assert shell.current_screen is None
    assert _active_nav_screens(shell) == []
    assert shell._background.get_visible_child_name() == "content"
    shell.show_screen(Screen.PLAY)
    assert shell.current_screen is Screen.PLAY
    assert not shell.is_task_visible
    shell.clear_task()
    assert shell._view_stack.get_visible_child_name() == "play"


def test_chrome_clicks_go_through_on_navigate_without_switching() -> None:
    calls: list[Screen] = []
    shell = _shell_with_all_views(on_navigate=calls.append)
    shell._nav_buttons[Screen.INSTALL].emit("clicked")
    shell._logo_button.emit("clicked")
    shell._pill.emit("clicked")
    assert calls == [Screen.INSTALL, Screen.PLAY, Screen.DIAGNOSTIC]
    assert shell.current_screen is None  # the stack did not move by itself


def test_chrome_clicks_switch_without_on_navigate() -> None:
    shell = _shell_with_all_views()
    shell._nav_buttons[Screen.INSTALL].emit("clicked")
    assert shell.current_screen is Screen.INSTALL
    shell._logo_button.emit("clicked")
    assert shell.current_screen is Screen.PLAY
    shell._pill.emit("clicked")
    assert shell.current_screen is Screen.DIAGNOSTIC


def test_crt_overlay_is_never_a_target() -> None:
    shell = _shell_with_all_views()
    assert shell.get_child() is not shell._crt  # an overlay, not the main child
    assert not shell._crt.get_can_target()
    assert not shell._crt.get_can_focus()
    assert "crt" in shell._crt.get_css_classes()
