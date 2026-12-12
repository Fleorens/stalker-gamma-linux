"""The window shell: artwork background, header, nav bar and CRT overlay.

Display widgets only — no business logic. The shell owns the chrome (the two
background layers, the header bar, the view stack, the CRT overlay); the
window decides what a navigation click does and pushes state in through
`set_shell_state` / `set_missing_prerequisites`. Colours and layout come from
the classes in `gui/theme/style.css`; no inline CSS here.

Stacking, from bottom to top: the background stack (the Overlay's main child,
so it drives the size), then the foreground box (header + view stack) as an
overlay, then the CRT box as an overlay. The two overlays are added with
`set_measure_overlay(..., False)` so they never drive the window size.
"""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")

from gi.repository import Adw, Gdk, GdkPixbuf, GLib, Gtk  # noqa: E402

from stalker_gamma_linux.gui import theme  # noqa: E402
from stalker_gamma_linux.gui.navigation import (  # noqa: E402
    Screen,
    ShellState,
    nav_dots,
    screen_info,
    status_pill,
)
from stalker_gamma_linux.gui.tones import Tone  # noqa: E402
from stalker_gamma_linux.gui.windows.widgets import Lamp, apply_tone  # noqa: E402
from stalker_gamma_linux.i18n import _  # noqa: E402

__all__ = ["TASK_PAGE", "Shell"]

# The hidden view page holding whatever the window is showing "above" the
# screens (the task progress sheet); it is not a `Screen`.
TASK_PAGE = "task"


def _view_page(screen: Screen) -> str:
    """The stack page name of `screen`."""
    return screen.name.lower()


class Shell(Gtk.Overlay):
    """The chrome every screen lives in: background, header, view stack, CRT.

    `on_navigate` is called with the `Screen` when the user clicks a nav link,
    the logo or the status pill. The click does NOT switch the view stack by
    itself — the window decides (it will call `show_screen(screen)`). Exception:
    when `on_navigate` is None the click switches directly.
    """

    def __init__(self, *, on_navigate: Callable[[Screen], None] | None = None) -> None:
        super().__init__()
        self.on_navigate = on_navigate

        self._views: dict[Screen, Gtk.Widget] = {}
        self._nav_buttons: dict[Screen, Gtk.Button] = {}
        self._nav_dots: dict[Screen, Gtk.Box] = {}
        self._task_widget: Gtk.Widget | None = None
        self._current: Screen | None = None

        # Background: the main child, so it is the only layer that drives size.
        self._background = Gtk.Stack(
            transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=500
        )
        self._background.set_hexpand(True)
        self._background.set_vexpand(True)
        self._background.add_named(self._backdrop_page("window-artwork-sharp", "veil-home"), "home")
        self._background.add_named(
            self._backdrop_page("window-artwork-blur", "veil-content"), "content"
        )
        self.set_child(self._background)

        # Foreground: header bar + view stack, added as an overlay so the
        # background keeps showing through between its widgets.
        foreground = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        foreground.set_hexpand(True)
        foreground.set_vexpand(True)
        header = Adw.HeaderBar()
        header.add_css_class("shell-header")
        self._view_stack = Gtk.Stack(
            transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=500
        )
        self._view_stack.set_hexpand(True)
        self._view_stack.set_vexpand(True)
        self._build_header(header)
        foreground.append(header)
        foreground.append(self._view_stack)
        self.add_overlay(foreground)
        self.set_measure_overlay(foreground, False)

        # CRT overlay: last add_overlay = topmost layer. Not targetable and
        # not focusable: pure decoration over everything.
        self._crt = Gtk.Box(hexpand=True, vexpand=True)
        self._crt.add_css_class("crt")
        self._crt.set_can_target(False)
        self._crt.set_can_focus(False)
        self.add_overlay(self._crt)
        self.set_measure_overlay(self._crt, False)

    def _backdrop_page(self, artwork_class: str, veil_class: str) -> Gtk.Overlay:
        """One background page: the CSS-drawn artwork under a non-interactive veil."""
        page = Gtk.Overlay()
        artwork = Gtk.Box(hexpand=True, vexpand=True)
        artwork.add_css_class("window-artwork")
        artwork.add_css_class(artwork_class)
        veil = Gtk.Box(hexpand=True, vexpand=True)
        veil.add_css_class(veil_class)
        veil.set_can_target(False)
        page.set_child(artwork)
        page.add_overlay(veil)
        return page

    def _header_logo(self) -> Gtk.Widget | None:
        """The header logo, or None when the asset is missing.

        Decoded straight at the 63x30 display size: a picture's natural size
        follows the texture's intrinsic size (size_request only sets the
        minimum), so a larger decode — say 2x for HiDPI — grows the header
        with the logo instead of leaving it at its 56px minimum. Measured: a
        60px-tall decode reports a 126x60 natural size and an 83px header.
        """
        try:
            pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(
                str(theme.asset("logo.png")), 63, 30, True
            )
        except GLib.Error:
            return None
        if pixbuf is None:
            return None
        picture = Gtk.Picture.new_for_paintable(Gdk.Texture.new_for_pixbuf(pixbuf))
        picture.set_content_fit(Gtk.ContentFit.CONTAIN)
        picture.set_can_shrink(True)
        picture.set_size_request(63, 30)
        # Centered and non-expanding: the button must not stretch the artwork
        # with the window width, which would grow the header past its 56px.
        picture.set_halign(Gtk.Align.CENTER)
        picture.set_valign(Gtk.Align.CENTER)
        picture.set_hexpand(False)
        picture.set_vexpand(False)
        return picture

    def _build_header(self, header: Adw.HeaderBar) -> None:
        """Logo on the left, nav links as title widget, status pill on the right."""
        logo = self._header_logo()
        if logo is None:  # incomplete package: fall back to a wordmark
            logo = Gtk.Label(label="GAMMA")
        logo_button = Gtk.Button(child=logo)
        logo_button.add_css_class("flat")
        logo_button.set_tooltip_text(_("Play"))
        # Keep the logo button at its natural size: stretched to the header
        # height it would grow the header with the window instead of 56px.
        logo_button.set_valign(Gtk.Align.CENTER)
        logo_button.set_hexpand(False)
        logo_button.set_vexpand(False)
        logo_button.connect("clicked", lambda _b: self._navigate(Screen.PLAY))
        header.pack_start(logo_button)
        self._logo_button = logo_button

        nav_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        nav_box.set_valign(Gtk.Align.CENTER)
        for index, screen in enumerate(Screen):
            if index > 0:
                sep = Gtk.Label(label="|")
                sep.add_css_class("nav-sep")
                nav_box.append(sep)
            button = Gtk.Button()
            button.add_css_class("flat")
            button.add_css_class("nav-link")
            # Centred at the 32px link height: stretched to the header height,
            # the focus ring would box the whole header instead of the label.
            button.set_valign(Gtk.Align.CENTER)
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
            row.append(Gtk.Label(label=screen_info(screen).nav_label))
            dot = Gtk.Box()
            dot.add_css_class("nav-dot")
            dot.set_valign(Gtk.Align.CENTER)
            dot.set_margin_start(6)
            dot.set_visible(False)
            row.append(dot)
            button.set_child(row)
            button.connect("clicked", lambda _b, s=screen: self._navigate(s))
            self._nav_buttons[screen] = button
            self._nav_dots[screen] = dot
            nav_box.append(button)
        header.set_title_widget(nav_box)

        pill_body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._pill_lamp = Lamp()
        self._pill_label = Gtk.Label()
        pill_body.append(self._pill_lamp)
        pill_body.append(self._pill_label)
        pill = Gtk.Button(child=pill_body)
        pill.add_css_class("status-pill")
        pill.set_valign(Gtk.Align.CENTER)
        pill.set_tooltip_text(_("Click to open the diagnostic."))
        pill.connect("clicked", lambda _b: self._navigate(Screen.DIAGNOSTIC))
        text, tone = status_pill(None)
        self._pill_label.set_label(text)
        self._pill_lamp.set_tone(tone)
        header.pack_end(pill)
        self._pill = pill

    def _navigate(self, screen: Screen) -> None:
        """A chrome click: hand the screen to the window, or switch by ourselves."""
        if self.on_navigate is not None:
            self.on_navigate(screen)
        else:
            self.show_screen(screen)

    def add_view(self, screen: Screen, widget: Gtk.Widget) -> None:
        """Put `widget` in the view stack under `screen`."""
        page = _view_page(screen)
        previous = self._views.get(screen)
        if previous is not None:
            self._view_stack.remove(previous)
        self._views[screen] = widget
        self._view_stack.add_named(widget, page)

    def has_view(self, screen: Screen) -> bool:
        """Whether a view was added for `screen`."""
        return screen in self._views

    # NOT named `show`: that would override `Gtk.Widget.show()` (no argument),
    # which every plain widget inside the shell needs. The navigation API owns
    # this name instead.
    def show_screen(self, screen: Screen) -> None:
        """Switch to `screen`: its view, the matching background, the active nav link."""
        if screen not in self._views:
            raise KeyError(f"no view added for screen {screen.name}")
        self._view_stack.set_visible_child_name(_view_page(screen))
        self._background.set_visible_child_name("home" if screen is Screen.PLAY else "content")
        for other, button in self._nav_buttons.items():
            if other is screen:
                button.add_css_class("active")
            else:
                button.remove_css_class("active")
        self._current = screen

    @property
    def current_screen(self) -> Screen | None:
        """The visible screen; `None` while the task page is visible."""
        return self._current

    def show_task(self, widget: Gtk.Widget) -> None:
        """Show `widget` as the hidden task page (progress sheet over the chrome)."""
        if self._task_widget is not None:
            self._view_stack.remove(self._task_widget)
        self._task_widget = widget
        self._view_stack.add_named(widget, TASK_PAGE)
        self._view_stack.set_visible_child_name(TASK_PAGE)
        self._background.set_visible_child_name("content")
        for button in self._nav_buttons.values():
            button.remove_css_class("active")
        self._current = None

    def clear_task(self) -> None:
        """Remove the task page from the stack.

        Call it only while the task page is NOT visible (after switching back
        to a screen): removing the visible child would blank the view stack.
        """
        if self._task_widget is not None:
            self._view_stack.remove(self._task_widget)
            self._task_widget = None

    @property
    def is_task_visible(self) -> bool:
        """Whether the task page is the visible one."""
        return self._view_stack.get_visible_child_name() == TASK_PAGE

    def set_shell_state(self, state: ShellState) -> None:
        """Apply the state dots: visible with their tone, hidden otherwise."""
        dots = nav_dots(state)
        for screen, dot in self._nav_dots.items():
            tone = dots.get(screen)
            if tone is None:
                dot.set_visible(False)
                apply_tone(dot, Tone.NONE)
            else:
                dot.set_visible(True)
                apply_tone(dot, tone)

    def set_missing_prerequisites(self, missing: int | None) -> None:
        """Update the status pill label and lamp from the prerequisites probe."""
        text, tone = status_pill(missing)
        self._pill_label.set_label(text)
        self._pill_lamp.set_tone(tone)
