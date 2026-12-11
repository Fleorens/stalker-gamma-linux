"""The navigation shell (`gui.navigation`): order, header texts, dots, status pill."""

from __future__ import annotations

from stalker_gamma_linux.gui.navigation import (
    Screen,
    ScreenInfo,
    ShellState,
    nav_dots,
    screen_info,
    status_pill,
)
from stalker_gamma_linux.gui.tones import Tone

NAV_ORDER = [
    "PLAY",
    "INSTALL",
    "DIAGNOSTIC",
    "MODS",
    "BACKUPS",
    "CRASH_REPORT",
    "UPDATE",
    "SETTINGS",
]


class TestScreenOrder:
    def test_screens_are_declared_in_nav_order(self) -> None:
        assert [screen.name for screen in Screen] == NAV_ORDER


class TestScreenInfo:
    def test_every_screen_has_an_info(self) -> None:
        for screen in Screen:
            assert isinstance(screen_info(screen), ScreenInfo)

    def test_nav_labels_and_titles_are_uppercase(self) -> None:
        """GTK CSS has no text-transform: the casing is baked into the data."""
        for screen in Screen:
            info = screen_info(screen)
            assert info.nav_label == info.nav_label.upper()
            if info.title:  # PLAY has no header at all
                assert info.title == info.title.upper()

    def test_play_has_an_empty_number(self) -> None:
        assert screen_info(Screen.PLAY).number == ""

    def test_other_screens_are_numbered_from_02_to_08(self) -> None:
        numbers = [screen_info(screen).number for screen in list(Screen)[1:]]
        assert numbers == ["02 /", "03 /", "04 /", "05 /", "06 /", "07 /", "08 /"]


class TestNavDots:
    def test_no_dot_by_default(self) -> None:
        assert nav_dots(ShellState()) == {}

    def test_missing_prerequisites_dot_diagnostic(self) -> None:
        assert nav_dots(ShellState(missing_prerequisites=2)) == {Screen.DIAGNOSTIC: Tone.WARN}

    def test_crash_unread_dot_crash_report(self) -> None:
        assert nav_dots(ShellState(crash_unread=True)) == {Screen.CRASH_REPORT: Tone.ERROR}

    def test_update_available_dot_update(self) -> None:
        assert nav_dots(ShellState(update_available=True)) == {Screen.UPDATE: Tone.OK}

    def test_install_running_dot_install(self) -> None:
        assert nav_dots(ShellState(install_running=True)) == {Screen.INSTALL: Tone.OK}

    def test_all_flags_together(self) -> None:
        state = ShellState(
            missing_prerequisites=3,
            crash_unread=True,
            update_available=True,
            install_running=True,
        )
        assert nav_dots(state) == {
            Screen.DIAGNOSTIC: Tone.WARN,
            Screen.CRASH_REPORT: Tone.ERROR,
            Screen.UPDATE: Tone.OK,
            Screen.INSTALL: Tone.OK,
        }


class TestStatusPill:
    def test_probe_not_finished_stays_muted(self) -> None:
        assert status_pill(None) == ("…", Tone.MUTED)

    def test_nothing_missing_is_ready(self) -> None:
        assert status_pill(0) == ("Ready", Tone.OK)

    def test_one_to_fix(self) -> None:
        assert status_pill(1) == ("1 to fix", Tone.WARN)

    def test_three_to_fix(self) -> None:
        assert status_pill(3) == ("3 to fix", Tone.WARN)
