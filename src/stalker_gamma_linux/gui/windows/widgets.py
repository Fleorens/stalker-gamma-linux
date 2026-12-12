"""Shared widgets for the GUI v3 redesign.

Lamp, NumberBadge, ViewHeader and ContentPage: the pieces every view reuses,
kept in one place so the redesign stays consistent. Display widgets only —
no business logic, no threads: the window pushes state into them. Colours,
sizes and animations come from the classes in `gui/theme/style.css`; no
inline CSS here.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk  # noqa: E402

from stalker_gamma_linux.gui.navigation import Screen, screen_info  # noqa: E402
from stalker_gamma_linux.gui.tones import Tone  # noqa: E402

__all__ = ["BadgeState", "ContentPage", "Lamp", "NumberBadge", "ViewHeader", "apply_tone"]

BadgeState = Literal["pending", "running", "done"]

_BADGE_STATES: tuple[str, ...] = ("pending", "running", "done")


def apply_tone(widget: Gtk.Widget, tone: Tone) -> None:
    """Swap the tone class of `widget`: drop the old `tone-*` ones, add the new one.

    `Tone.NONE` leaves the widget undecorated. Every indicator goes through
    this so a stale tone class can never survive a state change.
    """
    for old in widget.get_css_classes():
        if old.startswith("tone-"):
            widget.remove_css_class(old)
    if tone.css_class is not None:
        widget.add_css_class(tone.css_class)


class Lamp(Gtk.Box):
    """The 7x7 state square of the design: tone colour, optional blink."""

    def __init__(self, tone: Tone = Tone.MUTED) -> None:
        super().__init__(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.add_css_class("lamp")
        self._tone = tone
        apply_tone(self, tone)

    @property
    def tone(self) -> Tone:
        """The tone currently applied to the lamp."""
        return self._tone

    def set_tone(self, tone: Tone) -> None:
        """Recolour the lamp."""
        self._tone = tone
        apply_tone(self, tone)

    def set_blinking(self, blinking: bool) -> None:
        """Pulse the lamp (the running states) or keep it steady."""
        if blinking:
            self.add_css_class("blink")
        else:
            self.remove_css_class("blink")


class NumberBadge(Gtk.Label):
    """The numbered step circle of the design: pending outline, running lime, done ✓."""

    def __init__(self, *, tinted: bool = False) -> None:
        super().__init__(xalign=0.5, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.add_css_class("number-badge")
        if tinted:
            # The fresh-install steps put their pending number on the lime tint
            # instead of the neutral outline (design §2); the class is kept
            # across state changes, running/done override it in the stylesheet.
            self.add_css_class("badge-tint")

    def set_state(self, state: BadgeState, number: int) -> None:
        """Move the badge to a step state; done shows ✓ instead of the number."""
        if state not in _BADGE_STATES:
            raise ValueError(f"unknown badge state: {state!r}")
        for old in _BADGE_STATES:
            self.remove_css_class(old)
        self.add_css_class(state)
        self.set_label("✓" if state == "done" else str(number))


class ViewHeader(Gtk.Box):
    """The top of a view: "0N /" number, big title, subtitle, and its primary action."""

    def __init__(
        self,
        screen: Screen,
        *,
        action_label: str | None = None,
        on_action: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=24)
        self.add_css_class("view-header")

        info = screen_info(screen)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        texts.set_hexpand(True)
        self._number = Gtk.Label(label=info.number, xalign=0)
        self._number.add_css_class("view-number")
        self._title = Gtk.Label(label=info.title, xalign=0)
        self._title.add_css_class("view-title")
        self._subtitle = Gtk.Label(label=info.subtitle, xalign=0, wrap=True)
        self._subtitle.add_css_class("view-subtitle")
        self._subtitle.set_visible(bool(info.subtitle))
        for label in (self._number, self._title, self._subtitle):
            texts.append(label)
        self.append(texts)

        self._action: Gtk.Button | None = None
        if action_label is not None:
            self._action = Gtk.Button(label=action_label)
            self._action.add_css_class("btn-primary")
            self._action.set_size_request(-1, 46)
            self._action.set_valign(Gtk.Align.CENTER)
            if on_action is not None:
                self._action.connect("clicked", lambda *_: on_action())
            self.append(self._action)

    @property
    def action_button(self) -> Gtk.Button | None:
        """The primary action button, `None` when the view has no action."""
        return self._action

    def set_subtitle(self, text: str) -> None:
        """Replace the subtitle line; the label hides itself while the text is empty."""
        self._subtitle.set_label(text)
        self._subtitle.set_visible(bool(text))


class ContentPage(Gtk.ScrolledWindow):
    """The scrolling column of a view: a centred clamp with the header on top."""

    def __init__(
        self,
        screen: Screen,
        *,
        action_label: str | None = None,
        on_action: Callable[[], None] | None = None,
    ) -> None:
        super().__init__()
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.set_hexpand(True)
        self.set_vexpand(True)

        self.header = ViewHeader(screen, action_label=action_label, on_action=on_action)
        self._body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=28)
        self._body.append(self.header)

        # The threshold equals the maximum so the column is simply
        # min(available, 1040): with the default threshold Adw.Clamp eases the
        # width by the child's minimum size, and each view's header started at a
        # different x.
        clamp = Adw.Clamp(maximum_size=1040, tightening_threshold=1040)
        clamp.add_css_class("view-column")
        clamp.set_child(self._body)
        self.set_child(clamp)

    @property
    def body(self) -> Gtk.Box:
        """The vertical box under the header; `append` adds to it."""
        return self._body

    def append(self, widget: Gtk.Widget) -> None:
        """Add a body widget below the header."""
        self._body.append(widget)
