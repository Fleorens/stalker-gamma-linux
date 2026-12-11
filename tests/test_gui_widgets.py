"""Tests for the shared GUI v3 widgets: lamp, badge, view header, content page.

Same bootstrap as `test_gui_smoke.py`: skipped without a display (CI runs it
under `xvfb-run`), software renderer first because the CI runners have no GPU.
The tests assert CSS classes and labels, never appearance.
"""

from __future__ import annotations

import os

import pytest

pytest.importorskip("gi", reason="PyGObject absent")

os.environ.setdefault("GSK_RENDERER", "cairo")

if not any(os.environ.get(name) for name in ("DISPLAY", "WAYLAND_DISPLAY", "BROADWAY_DISPLAY")):
    pytest.skip("no display available", allow_module_level=True)

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk  # noqa: E402

if not Gtk.init_check():
    pytest.skip("display present but GTK does not initialise", allow_module_level=True)

from stalker_gamma_linux.gui import theme  # noqa: E402
from stalker_gamma_linux.gui.navigation import Screen  # noqa: E402
from stalker_gamma_linux.gui.tones import Tone  # noqa: E402
from stalker_gamma_linux.gui.windows.widgets import (  # noqa: E402
    ContentPage,
    Lamp,
    NumberBadge,
    ViewHeader,
    apply_tone,
)


@pytest.fixture(scope="module", autouse=True)
def _adwaita() -> None:
    Adw.init()
    theme.install_theme()


def test_apply_tone_replaces_the_previous_tone_class() -> None:
    widget = Gtk.Box()
    widget.add_css_class("custom")
    widget.add_css_class("tone-ok")

    apply_tone(widget, Tone.ERROR)

    classes = widget.get_css_classes()
    assert "tone-error" in classes
    assert "tone-ok" not in classes
    assert "custom" in classes


def test_apply_tone_none_removes_every_tone_class() -> None:
    widget = Gtk.Label()
    widget.add_css_class("tone-warn")
    widget.add_css_class("tone-muted")

    apply_tone(widget, Tone.NONE)

    assert not any(name.startswith("tone-") for name in widget.get_css_classes())


def test_lamp_set_tone_swaps_the_classes() -> None:
    lamp = Lamp(Tone.MUTED)

    assert "lamp" in lamp.get_css_classes()
    assert lamp.tone is Tone.MUTED

    lamp.set_tone(Tone.OK)

    classes = lamp.get_css_classes()
    assert lamp.tone is Tone.OK
    assert "tone-ok" in classes
    assert "tone-muted" not in classes


def test_lamp_blinking_toggles_the_class() -> None:
    lamp = Lamp()

    lamp.set_blinking(True)
    assert "blink" in lamp.get_css_classes()

    lamp.set_blinking(False)
    assert "blink" not in lamp.get_css_classes()


def test_number_badge_sets_the_state_class_and_label() -> None:
    badge = NumberBadge()

    assert "number-badge" in badge.get_css_classes()

    badge.set_state("pending", 1)
    assert "pending" in badge.get_css_classes()
    assert badge.get_label() == "1"

    badge.set_state("running", 2)
    classes = badge.get_css_classes()
    assert "running" in classes
    assert "pending" not in classes
    assert badge.get_label() == "2"

    badge.set_state("done", 3)
    classes = badge.get_css_classes()
    assert "done" in classes
    assert "running" not in classes
    assert badge.get_label() == "✓"


def test_number_badge_tinted_carries_the_tint_class() -> None:
    """The fresh-install step circles sit on the lime tint (design §2); the
    neutral ones (import card) carry no tint class."""
    tinted = NumberBadge(tinted=True)
    tinted.set_state("pending", 1)

    assert "badge-tint" in tinted.get_css_classes()
    assert "pending" in tinted.get_css_classes()

    neutral = NumberBadge()
    neutral.set_state("pending", 1)

    assert "badge-tint" not in neutral.get_css_classes()


def test_number_badge_rejects_an_unknown_state() -> None:
    badge = NumberBadge()

    with pytest.raises(ValueError):
        badge.set_state("skipped", 1)  # type: ignore[arg-type]


def test_view_header_shows_the_number_and_the_title() -> None:
    header = ViewHeader(Screen.INSTALL)

    assert "view-header" in header.get_css_classes()
    assert header._number.get_label() == "02 /"
    assert header._title.get_label() == "INSTALL"


def test_view_header_subtitle_hides_when_empty() -> None:
    header = ViewHeader(Screen.INSTALL)
    assert header._subtitle.get_visible()

    header.set_subtitle("")
    assert not header._subtitle.get_visible()

    header.set_subtitle("Something else.")
    assert header._subtitle.get_visible()
    assert header._subtitle.get_label() == "Something else."


def test_view_header_action_button_exists_only_with_a_label() -> None:
    assert ViewHeader(Screen.INSTALL).action_button is None

    header = ViewHeader(Screen.INSTALL, action_label="Install")
    button = header.action_button
    assert button is not None
    assert "btn-primary" in button.get_css_classes()

    button.set_sensitive(False)
    assert not button.get_sensitive()
    button.set_label("Retry")
    assert button.get_label() == "Retry"


def test_view_header_action_button_calls_on_action() -> None:
    calls: list[int] = []
    header = ViewHeader(Screen.INSTALL, action_label="Install", on_action=lambda: calls.append(1))

    button = header.action_button
    assert button is not None
    button.emit("clicked")

    assert calls == [1]


def test_content_page_appends_after_the_header() -> None:
    page = ContentPage(Screen.MODS)
    assert isinstance(page.header, ViewHeader)

    card = Gtk.Box()
    page.append(card)

    body = page.body
    assert body.get_first_child() is page.header
    assert body.get_last_child() is card
    assert body.get_last_child().get_next_sibling() is None


def test_content_page_clamp_caps_the_width() -> None:
    page = ContentPage(Screen.DIAGNOSTIC)

    # GTK4 wraps a child that does not scroll itself in a Gtk.Viewport, so
    # `get_child()` returns the wrapper, not the clamp we set.
    child = page.get_child()
    clamp = child.get_child() if isinstance(child, Gtk.Viewport) else child

    assert isinstance(clamp, Adw.Clamp)
    assert clamp.get_maximum_size() == 1040
    assert "view-column" in clamp.get_css_classes()
