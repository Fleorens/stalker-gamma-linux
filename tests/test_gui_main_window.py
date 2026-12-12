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
    """The DiagnosticView is built fresh per visit; the placeholder box is replaced."""
    monkeypatch.setattr(main_window_module, "DiagnosticView", lambda **_kwargs: Gtk.Box())
    placeholder = window._shell._views[Screen.DIAGNOSTIC]

    window._on_navigate(Screen.DIAGNOSTIC)

    page = window._shell._views[Screen.DIAGNOSTIC]
    assert isinstance(page, Gtk.Box)
    assert page is not placeholder
    assert window._shell.current_screen is Screen.DIAGNOSTIC


def test_probe_updates_the_pill_and_the_diagnostic_dot(window) -> None:  # type: ignore[no-untyped-def]
    from stalker_gamma_linux.gui.windows.startup_probe import ProbeResult

    window._apply_probe(
        ProbeResult(
            env_summary=summary.SystemSummary(blocking=("7z", "x")),
            space_report=space.SpaceReport(free_bytes=493 * 1024**3, verdict=space.SpaceVerdict.OK),
            install_stats=stats.InstallStats(mod_count=728, active_mod_count=579, version="0.6.0"),
        )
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
    window._start_install_job(_fake_job())

    assert window._shell_state.install_running
    dot = window._shell._nav_dots[Screen.INSTALL]
    assert dot.get_visible()
    assert "tone-ok" in dot.get_css_classes()


def test_install_does_not_block_navigation(window) -> None:  # type: ignore[no-untyped-def]
    """An install runs beside the navigation: away and back, the dot keeps pulsing."""
    window._start_install_job(_fake_job())

    window._on_navigate(Screen.PLAY)
    assert window._shell.current_screen is Screen.PLAY

    window._on_install_task_finished(0)
    assert not window._shell_state.install_running
    assert not window._install_active


def test_navigation_is_refused_while_a_job_runs(window) -> None:  # type: ignore[no-untyped-def]
    window._push_job(_fake_job())
    window._on_navigate(Screen.PLAY)

    assert window._shell.is_task_visible  # still on the task page
    assert window._shell.current_screen is None


def test_job_finished_returns_to_play(window) -> None:  # type: ignore[no-untyped-def]
    window._push_job(_fake_job())
    window._on_job_finished(0)

    assert not window._job_running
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
    from stalker_gamma_linux.gui.windows.startup_probe import ProbeResult

    window._apply_probe(
        ProbeResult(
            env_summary=summary.SystemSummary(blocking=()),
            space_report=space.SpaceReport(free_bytes=493 * 1024**3, verdict=space.SpaceVerdict.OK),
            install_stats=stats.InstallStats(mod_count=728, active_mod_count=579, version="0.6.0"),
            update_check=updates.UpdateCheck(updates.UpdateStatus.AVAILABLE),
        )
    )

    assert window._shell_state.update_available
    dot = window._shell._nav_dots[Screen.UPDATE]
    assert dot.get_visible()
    assert "tone-ok" in dot.get_css_classes()


def test_problematic_session_raises_the_crash_banner(window, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from stalker_gamma_linux.postmortem.result import Finding, Postmortem

    window._play_runner.apply_session_postmortem(
        Postmortem(finding=Finding.ENGINE_CRASH, root=tmp_path)
    )

    assert window._shell_state.crash_unread
    dot = window._shell._nav_dots[Screen.CRASH_REPORT]
    assert dot.get_visible()
    assert "tone-error" in dot.get_css_classes()
    assert window._play_view._crash_banner.get_visible()


def test_clean_session_raises_no_crash_banner(window, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from stalker_gamma_linux.postmortem.result import Finding, Postmortem

    window._play_runner.apply_session_postmortem(
        Postmortem(finding=Finding.CLEAN_SESSION, root=tmp_path)
    )

    assert not window._shell_state.crash_unread
    assert not window._play_view._crash_banner.get_visible()


def test_crash_banner_click_opens_the_report_and_clears_the_flag(window, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from stalker_gamma_linux.postmortem.result import Finding, Postmortem

    window._play_runner.apply_session_postmortem(
        Postmortem(finding=Finding.ENGINE_CRASH, root=tmp_path)
    )
    window._play_runner.on_crash_banner()

    assert not window._shell_state.crash_unread
    assert not window._play_view._crash_banner.get_visible()
    assert window._shell.current_screen is Screen.CRASH_REPORT


def test_poll_play_drives_launch_running_and_session_end(window, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """The 2s poll feeds the state machine, then the game probe ends the session."""
    from stalker_gamma_linux.gui.play_session import PlayPhase
    from stalker_gamma_linux.gui.windows import play_runner as play_runner_module
    from stalker_gamma_linux.gui.worker import BackgroundTask, DoneEvent, ReporterEvent

    postmortems: list[int] = []
    monkeypatch.setattr(
        play_runner_module.PlayRunner,
        "_start_session_postmortem",
        lambda _self: postmortems.append(1),
    )
    # The game probe runs on a worker thread; the test feeds its answer directly.
    monkeypatch.setattr(play_runner_module.PlayRunner, "_probe_game", lambda _self: None)

    # `_start_play` is bypassed (the real job would touch MO2): the task is
    # hand-built with the events a successful launch produces.
    task = BackgroundTask(lambda _events, _cancel: 0)
    task.events.put(ReporterEvent("progress", "Launching Anomaly via MO2"))
    task.events.put(DoneEvent(0))
    runner = window._play_runner
    runner.task = task
    runner.session.start()

    assert runner.poll()  # draining left the session launching: the poll stays armed
    runner._apply_game_alive(True)  # the game appeared: running
    assert runner.session.phase is PlayPhase.RUNNING

    runner._apply_game_alive(False)  # the game ended: session over, poll disarmed
    assert runner.session.phase is PlayPhase.IDLE
    assert runner.task is None
    assert postmortems  # the session ended: the post-mortem thread was started


def test_failed_launch_goes_straight_back_to_idle(window, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """A non-zero exit means no session happened: no post-mortem, no banner."""
    from stalker_gamma_linux.gui.play_session import PlayPhase
    from stalker_gamma_linux.gui.windows import play_runner as play_runner_module
    from stalker_gamma_linux.gui.worker import BackgroundTask, DoneEvent, ReporterEvent

    monkeypatch.setattr(play_runner_module.PlayRunner, "_probe_game", lambda _self: None)
    task = BackgroundTask(lambda _events, _cancel: 0)
    task.events.put(ReporterEvent("progress", "Error: MO2 refused"))
    task.events.put(DoneEvent(1))
    runner = window._play_runner
    runner.task = task
    runner.session.start()

    assert not runner.poll()
    assert runner.session.phase is PlayPhase.IDLE
    assert runner.task is None
    assert not window._shell_state.crash_unread


def test_install_takes_the_shortcut_and_steam_options_from_settings(window, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    # The INSTALL view's copy of the preferences is stale after a Settings
    # change (it is only refreshed on a re-probe): the install must still use
    # what Settings saved.
    calls: list[dict[str, object]] = []

    def fake_install(_path: object, **kwargs: object) -> jobs.Job:
        calls.append(kwargs)
        return _fake_job()

    monkeypatch.setattr(main_window_module.jobs, "install", fake_install)
    monkeypatch.setattr(window, "_start_install_job", lambda _job: None)
    stale = window._preferences.with_add_to_steam(False).with_create_direct_shortcut(False)
    window._on_settings_saved(stale.with_add_to_steam(True).with_create_direct_shortcut(True))

    window._on_install_started(stale)

    assert calls[0]["steam"] is True
    assert calls[0]["shortcut"] is True
