"""The main window on the shell: screens, navigation, probe, job lifecycle.

Same bootstrap as `test_gui_shell.py` / `test_gui_smoke.py`: skipped without
PyGObject or without a display, `Adw.init()` + the theme installed once for
the module. The window is driven through its own handlers; the real
environment probe is neutralised so no test thread touches the machine's disk.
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

from stalker_gamma_linux.gui import jobs, space, stats, summary, theme  # noqa: E402
from stalker_gamma_linux.gui.navigation import Screen  # noqa: E402
from stalker_gamma_linux.gui.windows import main_window as main_window_module  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def _adwaita() -> None:
    Adw.init()
    theme.install_theme()


@pytest.fixture
def app() -> Adw.Application:
    return Adw.Application(application_id="org.stalkergammalinux.TestMainWindow")


@pytest.fixture
def window(app: Adw.Application, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    # Neutralise the probe BEFORE the first construction: `__init__` already
    # refreshes the status, and the real probe reads the machine's disk.
    monkeypatch.setattr(
        main_window_module.MainWindow, "_start_environment_probe", lambda _self: None
    )
    from stalker_gamma_linux.gui.windows.main_window import MainWindow

    return MainWindow(application=app)


def _fake_job() -> jobs.Job:
    """A job that finishes immediately: its thread ends at once, nothing on disk."""
    return jobs.Job(title="t", run=lambda _events, _cancel: 0, cancellable=False)


def test_every_screen_has_a_view(window) -> None:  # type: ignore[no-untyped-def]
    for screen in Screen:
        assert window._shell.has_view(screen)


def test_window_starts_on_play(window) -> None:  # type: ignore[no-untyped-def]
    assert window._shell.current_screen is Screen.PLAY


def test_navigate_to_settings_shows_settings(window) -> None:  # type: ignore[no-untyped-def]
    window._on_navigate(Screen.SETTINGS)
    assert window._shell.current_screen is Screen.SETTINGS


def test_navigate_to_diagnostic_replaces_the_view(window, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """The DoctorPage is built fresh per visit; the placeholder box is replaced."""
    monkeypatch.setattr(main_window_module, "DoctorPage", lambda **_kwargs: Gtk.Box())
    placeholder = window._shell._views[Screen.DIAGNOSTIC]

    window._on_navigate(Screen.DIAGNOSTIC)

    page = window._shell._views[Screen.DIAGNOSTIC]
    assert isinstance(page, Gtk.Box)
    assert page is not placeholder
    assert window._shell.current_screen is Screen.DIAGNOSTIC


def test_probe_updates_the_pill_and_the_diagnostic_dot(window) -> None:  # type: ignore[no-untyped-def]
    # Expire the real probe first, as the window does when the target changes.
    window._probe_generation += 1
    window._apply_probe(
        window._probe_generation,
        summary.SystemSummary(blocking=("7z", "x")),
        space.SpaceReport(free_bytes=493 * 1024**3, verdict=space.SpaceVerdict.OK),
        stats.InstallStats(mod_count=728, active_mod_count=579, version="0.6.0"),
    )

    assert window._shell._pill_label.get_label() == "2 to fix"
    dot = window._shell._nav_dots[Screen.DIAGNOSTIC]
    assert dot.get_visible()
    assert "tone-warn" in dot.get_css_classes()


def test_push_job_shows_the_task_page(window) -> None:  # type: ignore[no-untyped-def]
    window._push_job(_fake_job())

    assert window._shell.is_task_visible
    assert window._shell.current_screen is None
    assert window._job_running


def test_install_job_shows_the_install_dot(window) -> None:  # type: ignore[no-untyped-def]
    window._push_job(_fake_job(), install=True)

    assert window._shell_state.install_running
    dot = window._shell._nav_dots[Screen.INSTALL]
    assert dot.get_visible()
    assert "tone-ok" in dot.get_css_classes()


def test_navigation_is_refused_while_a_job_runs(window) -> None:  # type: ignore[no-untyped-def]
    window._push_job(_fake_job())
    window._on_navigate(Screen.PLAY)

    assert window._shell.is_task_visible  # still on the task page
    assert window._shell.current_screen is None


def test_job_finished_returns_to_play(window) -> None:  # type: ignore[no-untyped-def]
    window._push_job(_fake_job(), install=True)
    window._on_job_finished(0)

    assert not window._job_running
    assert not window._shell_state.install_running
    assert window._shell.current_screen is Screen.PLAY
    assert not window._shell.is_task_visible


def test_job_finished_on_failure_stays_on_the_task_page(window) -> None:  # type: ignore[no-untyped-def]
    """The error banner and the console stay readable: the user leaves when ready."""
    window._push_job(_fake_job())
    window._on_job_finished(1)

    assert not window._job_running
    assert window._shell.is_task_visible
    assert window._shell.current_screen is None


def test_probe_with_an_update_raises_the_update_dot(window) -> None:  # type: ignore[no-untyped-def]
    from stalker_gamma_linux import updates

    window._probe_generation += 1
    window._apply_probe(
        window._probe_generation,
        summary.SystemSummary(blocking=()),
        space.SpaceReport(free_bytes=493 * 1024**3, verdict=space.SpaceVerdict.OK),
        stats.InstallStats(mod_count=728, active_mod_count=579, version="0.6.0"),
        updates.UpdateCheck(updates.UpdateStatus.AVAILABLE),
    )

    assert window._shell_state.update_available
    dot = window._shell._nav_dots[Screen.UPDATE]
    assert dot.get_visible()
    assert "tone-ok" in dot.get_css_classes()


def test_problematic_session_raises_the_crash_banner(window, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from stalker_gamma_linux.postmortem.result import Finding, Postmortem

    window._apply_session_postmortem(Postmortem(finding=Finding.ENGINE_CRASH, root=tmp_path))

    assert window._shell_state.crash_unread
    dot = window._shell._nav_dots[Screen.CRASH_REPORT]
    assert dot.get_visible()
    assert "tone-error" in dot.get_css_classes()
    assert window._play_view._crash_banner.get_visible()


def test_clean_session_raises_no_crash_banner(window, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from stalker_gamma_linux.postmortem.result import Finding, Postmortem

    window._apply_session_postmortem(Postmortem(finding=Finding.CLEAN_SESSION, root=tmp_path))

    assert not window._shell_state.crash_unread
    assert not window._play_view._crash_banner.get_visible()


def test_crash_banner_click_opens_the_report_and_clears_the_flag(window, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from stalker_gamma_linux.postmortem.result import Finding, Postmortem

    window._apply_session_postmortem(Postmortem(finding=Finding.ENGINE_CRASH, root=tmp_path))
    window._on_crash_banner()

    assert not window._shell_state.crash_unread
    assert not window._play_view._crash_banner.get_visible()
    assert window._shell.current_screen is Screen.CRASH_REPORT


def test_poll_play_drives_launch_running_and_session_end(window, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """The 2s poll feeds the state machine, then `game_running()` ends the session."""
    from stalker_gamma_linux.gui.play_session import PlayPhase
    from stalker_gamma_linux.gui.worker import BackgroundTask, DoneEvent, ReporterEvent

    postmortems: list[int] = []
    monkeypatch.setattr(
        main_window_module.MainWindow,
        "_start_session_postmortem",
        lambda _self: postmortems.append(1),
    )
    game_alive = [True]
    monkeypatch.setattr(main_window_module, "game_running", lambda: game_alive[0])

    # `_start_play` is bypassed (the real job would touch MO2): the task is
    # hand-built with the events a successful launch produces.
    task = BackgroundTask(lambda _events, _cancel: 0)
    task.events.put(ReporterEvent("progress", "Launching Anomaly via MO2"))
    task.events.put(DoneEvent(0))
    window._play_task = task
    window._play_session.start()

    assert window._poll_play()  # launching -> running: the poll stays armed
    assert window._play_session.phase is PlayPhase.RUNNING

    game_alive[0] = False
    assert not window._poll_play()  # session over: idle, poll disarmed
    assert window._play_session.phase is PlayPhase.IDLE
    assert window._play_task is None
    assert postmortems  # the session ended: the post-mortem thread was started


def test_failed_launch_goes_straight_back_to_idle(window, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """A non-zero exit means no session happened: no post-mortem, no banner."""
    from stalker_gamma_linux.gui.play_session import PlayPhase
    from stalker_gamma_linux.gui.worker import BackgroundTask, DoneEvent, ReporterEvent

    monkeypatch.setattr(main_window_module, "game_running", lambda: False)
    task = BackgroundTask(lambda _events, _cancel: 0)
    task.events.put(ReporterEvent("progress", "Error: MO2 refused"))
    task.events.put(DoneEvent(1))
    window._play_task = task
    window._play_session.start()

    assert not window._poll_play()
    assert window._play_session.phase is PlayPhase.IDLE
    assert window._play_task is None
    assert not window._shell_state.crash_unread
