"""The Play (home) view of the GUI v3 redesign (task T23).

Display only: every decision — CTA label, status tones, launch-step states —
comes from the pure `gui/play_session.py`, and the window owns the callbacks.
Layout follows `design_handoff_gamma_launcher_v3/README.md` §1: a left column
(max 640px, vertically centred) over the shell artwork, holding the logo, the
status list, the crash banner, the PLAY CTA, the launching steps and the text
links. Colours live in `gui/theme/style.css` — no inline CSS here.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk  # noqa: E402

from stalker_gamma_linux.gui import theme  # noqa: E402
from stalker_gamma_linux.gui.play_session import (  # noqa: E402
    LaunchStepInfo,
    PlayPhase,
    StatusLine,
)
from stalker_gamma_linux.gui.tones import Tone  # noqa: E402
from stalker_gamma_linux.gui.windows.widgets import Lamp  # noqa: E402
from stalker_gamma_linux.i18n import _  # noqa: E402

__all__ = ["PlayView"]

# The design caps the logo at 420px wide (min(420px, 100%)); the PNG is
# 720x341, so without the clamp it swallows the window (same reason as the
# old hero clamp).
_LOGO_MAX_WIDTH = 420


def _clear(box: Gtk.Box) -> None:
    """Remove every child of `box` (Gtk.Box has no `clear`)."""
    child = box.get_first_child()
    while child is not None:
        following = child.get_next_sibling()
        box.remove(child)
        child = following


class PlayView(Gtk.Box):
    """The home screen. The window pushes state in; this view only draws it."""

    def __init__(
        self,
        *,
        on_play: Callable[[], None],
        on_mo2: Callable[[], None],
        on_update: Callable[[], None],
        on_settings: Callable[[], None],
        on_crash: Callable[[], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, hexpand=True, vexpand=True)

        # Vertically centred left column. A plain Gtk.Box parks a non-vexpand
        # child at the top, so the column goes into an overlay instead: the
        # empty vexpanding main child fills the view area and the clamp, centred
        # by valign, floats in the middle. The clamp keeps the 640px cap and
        # stays at the left (halign START).
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=22)
        column.add_css_class("play-column")
        clamp = Adw.Clamp(child=column, maximum_size=640)
        clamp.set_halign(Gtk.Align.START)
        clamp.set_valign(Gtk.Align.CENTER)
        overlay = Gtk.Overlay(hexpand=True, vexpand=True)
        overlay.set_child(Gtk.Box(hexpand=True, vexpand=True))
        overlay.add_overlay(clamp)
        self.append(overlay)

        self._append_logo(column)
        self._status_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._status_box.add_css_class("status-list")
        column.append(self._status_box)
        self._append_crash_banner(column, on_crash)
        self._append_cta(column, on_play)
        self._steps_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        self._steps_box.add_css_class("launch-steps")
        self._steps_box.set_visible(False)
        column.append(self._steps_box)
        self._append_links(column, on_mo2, on_update, on_settings)

    # -- construction ------------------------------------------------------

    def _append_logo(self, column: Gtk.Box) -> None:
        texture = theme.texture("logo.png")
        if texture is None:
            return  # incomplete package: the column stands on the artwork alone
        logo = Gtk.Picture.new_for_paintable(texture)
        logo.set_content_fit(Gtk.ContentFit.CONTAIN)
        logo.set_can_shrink(True)
        logo.add_css_class("play-logo")
        logo_clamp = Adw.Clamp(child=logo, maximum_size=_LOGO_MAX_WIDTH)
        logo_clamp.set_halign(Gtk.Align.START)
        column.append(logo_clamp)

    def _append_crash_banner(self, column: Gtk.Box, on_crash: Callable[[], None]) -> None:
        """The banner a crashed session raises until it is read (hidden by default)."""
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        dot = Lamp(Tone.ERROR)
        dot.set_blinking(True)
        text = Gtk.Label(label=_("Last session crashed. See which mods to suspect →"))
        text.set_xalign(0.0)
        row.append(dot)
        row.append(text)
        self._crash_banner = Gtk.Button(child=row)
        self._crash_banner.add_css_class("crash-banner")
        self._crash_banner.add_css_class("flat")
        self._crash_banner.set_halign(Gtk.Align.START)
        self._crash_banner.set_visible(False)
        self._crash_banner.connect("clicked", lambda _button: on_crash())
        column.append(self._crash_banner)

    def _append_cta(self, column: Gtk.Box, on_play: Callable[[], None]) -> None:
        self._cta = Gtk.Button()
        self._cta.add_css_class("btn-play")
        self._cta.set_halign(Gtk.Align.START)
        self._cta.connect("clicked", lambda _button: on_play())
        column.append(self._cta)

    def _append_links(
        self,
        column: Gtk.Box,
        on_mo2: Callable[[], None],
        on_update: Callable[[], None],
        on_settings: Callable[[], None],
    ) -> None:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self._mo2_link = self._text_link(_("MOD ORGANIZER 2"), on_mo2)
        self._sep_before_update = self._separator()
        self._update_link = self._text_link(_("UPDATE"), on_update)
        self._sep_before_settings = self._separator()
        self._settings_link = self._text_link(_("SETTINGS"), on_settings)
        row.append(self._mo2_link)
        row.append(self._sep_before_update)
        row.append(self._update_link)
        row.append(self._sep_before_settings)
        row.append(self._settings_link)
        column.append(row)

    @staticmethod
    def _text_link(label: str, handler: Callable[[], None]) -> Gtk.Button:
        button = Gtk.Button(label=label)
        # Classes already in `gui/theme/style.css` (`.flat` + `.text-link`).
        button.add_css_class("flat")
        button.add_css_class("text-link")
        button.connect("clicked", lambda _button: handler())
        return button

    @staticmethod
    def _separator() -> Gtk.Label:
        sep = Gtk.Label(label="|")
        sep.add_css_class("nav-sep")
        return sep

    # -- what the window pushes ---------------------------------------------

    @property
    def cta(self) -> Gtk.Button:
        """The PLAY button, so the window can make it the default widget."""
        return self._cta

    def show_status_lines(self, lines: Sequence[StatusLine]) -> None:
        """Rebuild the status list: one bullet (7px square) + text per line."""
        _clear(self._status_box)
        for line in lines:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            row.add_css_class("status-row")
            lamp = Lamp(line.tone)
            label = Gtk.Label(label=line.text)
            label.add_css_class("status-text")
            label.set_xalign(0.0)
            label.set_wrap(True)
            label.set_hexpand(True)
            row.append(lamp)
            row.append(label)
            self._status_box.append(row)

    def set_crash_banner(self, visible: bool) -> None:
        """Show or hide the « Last session crashed » banner."""
        self._crash_banner.set_visible(visible)

    def show_cta(self, label: str, *, phase: PlayPhase) -> None:
        """Set the PLAY button label and its state; only idle is clickable."""
        self._cta.set_label(label)
        self._cta.remove_css_class("launching")
        self._cta.remove_css_class("running")
        if phase is PlayPhase.LAUNCHING:
            self._cta.add_css_class("launching")
        elif phase is PlayPhase.RUNNING:
            self._cta.add_css_class("running")
        self._cta.set_sensitive(phase is PlayPhase.IDLE)

    def show_launch_steps(self, steps: Sequence[LaunchStepInfo]) -> None:
        """Show the three launching steps, or hide the line when there are none."""
        _clear(self._steps_box)
        if not steps:
            self._steps_box.set_visible(False)
            return
        for info in steps:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            lamp = Lamp(info.tone)
            if info.blink:
                lamp.set_blinking(True)
            label = Gtk.Label(label=info.label)
            row.append(lamp)
            row.append(label)
            self._steps_box.append(row)
        self._steps_box.set_visible(True)

    def set_links_installed(self, installed: bool) -> None:
        """MO2 and Update only make sense on an install; hide them otherwise."""
        self._mo2_link.set_visible(installed)
        self._sep_before_update.set_visible(installed)
        self._update_link.set_visible(installed)
        self._sep_before_settings.set_visible(installed)
