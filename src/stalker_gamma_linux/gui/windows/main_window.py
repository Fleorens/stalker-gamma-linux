"""Main window: composes the `Shell`, owns the preferences and the task wiring.

All the logic (install/update/play/mo2) stays in `orchestrator`/`mo2.session`;
the branches towards it are described in `gui.jobs`. This module composes the
views and pushes `Job`s into `gui.worker.BackgroundTask` (off the GTK thread):

- the INSTALL view owns its install task (target card → running card);
- the MODS and BACKUPS views own their own tasks (check/repair, backup/restore);
- the UPDATE view owns its update task; the CRASH REPORT view reads the
  post-mortem on a thread each time it is shown;
- MO2 still goes through the legacy progress page
  (`progress_view`), which blocks navigation while it owns the window;
- PLAY runs through `gui.windows.play_runner.PlayRunner` (2s poll, the game
  probe on a worker thread);
- the startup probe (environment, space, mods, update, prefix) lives in
  `gui.windows.startup_probe.StartupProbe`.

Layout: the window content is an `Adw.ToastOverlay` around the `Shell`, which
draws the artwork, the header (logo, nav links, status pill) and the view
stack. This window decides what a navigation click does (`_on_navigate`) and
pushes state into the shell (`_shell_state`, `set_missing_prerequisites`).
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk  # noqa: E402

from stalker_gamma_linux.exit_codes import CANCELLED_EXIT_CODE  # noqa: E402
from stalker_gamma_linux.gui import jobs, prefs, viewmodel  # noqa: E402
from stalker_gamma_linux.gui.navigation import Screen, ShellState  # noqa: E402
from stalker_gamma_linux.gui.play_session import status_lines  # noqa: E402
from stalker_gamma_linux.gui.windows.play_runner import PlayRunner  # noqa: E402
from stalker_gamma_linux.gui.windows.progress_view import ProgressPage  # noqa: E402
from stalker_gamma_linux.gui.windows.shell import Shell  # noqa: E402
from stalker_gamma_linux.gui.windows.startup_probe import ProbeResult, StartupProbe  # noqa: E402
from stalker_gamma_linux.gui.windows.uninstall_flow import UninstallFlow  # noqa: E402
from stalker_gamma_linux.gui.windows.views.backups import BackupsView  # noqa: E402
from stalker_gamma_linux.gui.windows.views.crash_report import CrashReportView  # noqa: E402
from stalker_gamma_linux.gui.windows.views.diagnostic import DiagnosticView  # noqa: E402
from stalker_gamma_linux.gui.windows.views.install import InstallView  # noqa: E402
from stalker_gamma_linux.gui.windows.views.mods import ModsView  # noqa: E402
from stalker_gamma_linux.gui.windows.views.play import PlayView  # noqa: E402
from stalker_gamma_linux.gui.windows.views.settings import SettingsView  # noqa: E402
from stalker_gamma_linux.gui.windows.views.update import UpdateView  # noqa: E402
from stalker_gamma_linux.gui.worker import BackgroundTask  # noqa: E402
from stalker_gamma_linux.i18n import _  # noqa: E402
from stalker_gamma_linux.report_bundle import version_line  # noqa: E402

# Comfortable on a Steam Deck screen (1280x800, often borderless fullscreen in
# Gaming Mode) while staying reasonable on a desktop.
_DEFAULT_WIDTH = 1280
_DEFAULT_HEIGHT = 800


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, *, application: Adw.Application) -> None:
        super().__init__(
            application=application,
            title=_("GAMMA Linux Launcher"),
            default_width=_DEFAULT_WIDTH,
            default_height=_DEFAULT_HEIGHT,
        )
        self.set_size_request(960, 640)
        self._preferences = prefs.load_preferences()
        self._current_state: viewmodel.MainWindowState | None = None
        self._job_running = False
        self._install_active = False
        self._shell_state = ShellState()

        self._probe = StartupProbe(on_result=self._apply_probe)
        self._uninstall_flow = UninstallFlow(
            parent=lambda: self,
            get_target=lambda: self._preferences.install_path,
            show_toast=self._show_toast,
        )

        self._shell = Shell(on_navigate=self._on_navigate)
        self._toast_overlay = Adw.ToastOverlay()
        self._toast_overlay.set_child(self._shell)
        self.set_content(self._toast_overlay)

        self._build_views()
        self._play_runner = PlayRunner(
            view=self._play_view,
            shell=self._shell,
            get_target=lambda: self._preferences.install_path,
            get_installed=lambda: (
                self._current_state is not None and self._current_state.is_installed
            ),
            show_toast=self._show_toast,
            set_crash_unread=self._set_crash_unread,
        )
        self._shell.show_screen(Screen.PLAY)
        # The window can die while the play poll is still armed: drop the
        # source so the timeout never fires on destroyed widgets.
        self.connect("destroy", lambda *_: self._play_runner.stop())
        self._refresh_status()
        # GTK assigns initial focus when the window is mapped, after __init__
        # has run: the CTA's grab_focus in `_refresh_status` happens before the
        # window is mapped, so re-assert it once mapped (the ring lands on the
        # PLAY button, not on whatever widget GTK focuses first).
        self.connect("map", self._on_window_mapped)

    def _on_window_mapped(self, *_args: object) -> None:
        """Re-assert the initial focus on the PLAY button at map time."""
        self._play_view.cta.grab_focus()

    # -- construction ---------------------------------------------------------

    def _build_views(self) -> None:
        """One view per `Screen`.

        DIAGNOSTIC starts as an empty box: `_shell.show_screen` raises without
        a view, and the real `DiagnosticView` is rebuilt at every visit
        (`_show_diagnostic`).
        """
        self._shell.add_view(Screen.PLAY, self._build_play_view())
        self._shell.add_view(Screen.INSTALL, self._build_install_view())
        self._shell.add_view(Screen.DIAGNOSTIC, Gtk.Box())
        self._shell.add_view(Screen.MODS, ModsView(target=self._preferences.install_path))
        self._shell.add_view(Screen.BACKUPS, BackupsView(target=self._preferences.install_path))
        self._shell.add_view(
            Screen.CRASH_REPORT, CrashReportView(target=self._preferences.install_path)
        )
        self._update_view = UpdateView(
            target=self._preferences.install_path,
            on_task_finished=self._on_task_finished,
        )
        self._shell.add_view(Screen.UPDATE, self._update_view)
        self._settings_view = SettingsView(
            preferences=self._preferences,
            on_saved=self._on_settings_saved,
            on_uninstall=self._uninstall_flow.confirm,
            on_about=self._on_show_about,
            show_toast=self._show_toast,
        )
        self._shell.add_view(Screen.SETTINGS, self._settings_view)

    def _build_play_view(self) -> PlayView:
        """The v3 PLAY view: `PlayView` draws, the window owns the callbacks."""
        view = PlayView(
            on_play=self._on_play_cta,
            on_mo2=self._start_mo2,
            on_update=lambda: self._on_navigate(Screen.UPDATE),
            # Same guard as the nav links: no view change while a task owns
            # the window.
            on_settings=lambda: self._on_navigate(Screen.SETTINGS),
            on_crash=lambda: self._play_runner.on_crash_banner(),
        )
        self._play_view = view
        return view

    def _build_install_view(self) -> InstallView:
        """The v3 INSTALL view: it owns its task; the window owns the shell state."""
        view = InstallView(
            on_start=self._on_install_started,
            on_path_chosen=self._on_install_path_chosen,
            on_adopted=self._on_install_adopted,
            on_play=lambda: self._on_navigate(Screen.PLAY),
            on_task_finished=self._on_install_task_finished,
        )
        self._install_view = view
        return view

    # -- state ------------------------------------------------------------------

    def _on_navigate(self, screen: Screen) -> None:
        """A chrome click: change view, unless a task owns the window.

        An install does NOT own the window (the nav dots keep pulsing and the
        running card stays reachable); the legacy progress page does.
        """
        if self._job_running:
            self._show_toast(_("A task is running — wait for it to finish or cancel it."))
            return
        if screen is Screen.DIAGNOSTIC:
            self._show_diagnostic()
            return
        self._shell.show_screen(screen)
        if screen is Screen.CRASH_REPORT and self._shell_state.crash_unread:
            # The nav link lands here; the play view's crash banner clears the
            # dot itself (`play_runner.on_crash_banner`).
            self._set_crash_unread(False)
        if screen is Screen.INSTALL:
            self._install_view.ensure_prerequisites_probe()
            if not self._install_active:
                self._install_view.show_target_page()

    def _refresh_status(self) -> None:
        result = viewmodel.load_main_window_state(self._preferences.install_path)
        self._current_state = result

        self._play_runner.render()
        self._play_view.set_links_installed(result.is_installed)
        self._install_view.show_state(self._preferences, result.install)
        self._settings_view.show_state(self._preferences)

        self.set_default_widget(self._play_view.cta)
        self._play_view.cta.grab_focus()
        self._start_environment_probe()

    def _start_environment_probe(self) -> None:
        """Environment, space, mods, update and prefix, off the GTK thread."""
        self._probe.start(self._preferences.install_path)

    def _apply_probe(self, result: ProbeResult) -> None:
        """Push one probe result into the shell state and the PLAY view."""
        if self._current_state is None:
            return
        missing = len(result.env_summary.blocking)
        shell_state = dataclasses.replace(self._shell_state, missing_prerequisites=missing)
        if result.update_check is not None:
            # Legacy callers without an update check leave it untouched.
            shell_state = dataclasses.replace(
                shell_state, update_available=result.update_check.is_available
            )
            self._update_view.set_update_check(result.update_check)
        self._shell_state = shell_state
        self._shell.set_shell_state(self._shell_state)
        self._shell.set_missing_prerequisites(missing)
        self._play_view.show_status_lines(
            status_lines(
                result.install_stats,
                result.space_report,
                prefix_ready=result.prefix_ready,
                update=result.update_check,
            )
        )

    def _set_crash_unread(self, unread: bool) -> None:
        self._shell_state = dataclasses.replace(self._shell_state, crash_unread=unread)
        self._shell.set_shell_state(self._shell_state)

    def _show_toast(self, text: str) -> None:
        self._toast_overlay.add_toast(Adw.Toast.new(text))

    # -- actions -----------------------------------------------------------------

    def _on_play_cta(self) -> None:
        """PLAY when the install is there, the INSTALL view otherwise."""
        if self._current_state is not None and self._current_state.is_installed:
            self._start_play()
        else:
            self._on_navigate(Screen.INSTALL)

    def _alert(self, heading: str, body: str) -> None:
        dialog = Adw.AlertDialog(heading=heading, body=body)
        dialog.add_response("ok", _("OK"))
        dialog.present(self)

    def _show_diagnostic(self) -> None:
        """(Re)build the DIAGNOSTIC view and show it, fresh at every visit so
        the collection starts from what is on disk now."""
        view = DiagnosticView(target=self._preferences.install_path, show_toast=self._show_toast)
        self._shell.add_view(Screen.DIAGNOSTIC, view)
        self._shell.show_screen(Screen.DIAGNOSTIC)

    def _on_settings_saved(self, updated: prefs.Preferences) -> None:
        """A settings change: keep the copy, re-probe only if the target moved.

        The performance toggles and the Steam write happen often and change
        nothing the other views draw until the next launch; re-probing the
        environment on every one of them would be wasted work. The install
        path is the one settings value the views react to.
        """
        path_changed = updated.install_path != self._preferences.install_path
        self._preferences = updated
        if path_changed:
            self._refresh_status()

    def _on_show_about(self) -> None:
        about = Adw.AboutDialog(
            application_name=_("GAMMA Linux Launcher"),
            # Without it, a user opening an issue cannot say which version they
            # run: the GUI is their only point of contact.
            version=version_line(),
            developer_name=_("Community project, not affiliated with GSC Game World"),
            comments=_(
                "Installs and launches Grokitach's S.T.A.L.K.E.R. G.A.M.M.A. "
                "modpack on Linux: Anomaly, Mod Organizer 2 under Proton, "
                "shared prefix, and incremental updates."
            ),
            website="https://github.com/Fleorens/stalker-gamma-linux",
            issue_url="https://github.com/Fleorens/stalker-gamma-linux/issues",
            license_type=Gtk.License.GPL_3_0,
        )
        about.present(self)

    # -- install (the view owns its task) ------------------------------------------

    def _on_install_started(self, updated: prefs.Preferences) -> None:
        # The shortcut and Steam options are set in Settings, and the INSTALL
        # view's copy of the preferences is only refreshed on a re-probe: take
        # them from the window's copy, which every Settings save updates.
        updated = updated.with_create_direct_shortcut(
            self._preferences.create_direct_shortcut
        ).with_add_to_steam(self._preferences.add_to_steam)
        self._preferences = updated
        self._start_install_job(
            jobs.install(
                updated.install_path,
                shortcut=updated.create_direct_shortcut,
                steam=updated.add_to_steam,
                proton_release=updated.proton_release,
            )
        )

    def _start_install_job(self, job: jobs.Job) -> None:
        """Run an install inside the INSTALL view; navigation stays allowed."""
        self._install_active = True
        task = BackgroundTask(job.run)
        # The INSTALL nav dot pulses while the install runs.
        self._shell_state = dataclasses.replace(self._shell_state, install_running=True)
        self._shell.set_shell_state(self._shell_state)
        self._install_view.start_install(task, job.phase_labels or ())

    def _on_install_task_finished(self, exit_code: int) -> None:
        self._install_active = False
        self._shell_state = dataclasses.replace(self._shell_state, install_running=False)
        self._shell.set_shell_state(self._shell_state)
        self._on_task_finished(exit_code)

    def _on_install_path_chosen(self, path: Path) -> None:
        self._preferences = self._preferences.with_install_path(path)
        self._refresh_status()

    def _on_install_adopted(self, root: Path) -> None:
        """The adopted install becomes the target: the main button then chains
        onto what is really missing, skipping the downloads the adoption just
        marked done."""
        self._preferences = self._preferences.with_install_path(root)
        prefs.save_preferences(self._preferences)
        self._refresh_status()
        self._show_toast(_("Install adopted — press the main button to finish the setup."))

    # -- long tasks (off the GTK thread) --------------------------------------------

    def _start_mo2(self) -> None:
        self._push_job(jobs.mod_organizer(self._preferences.install_path))

    def _start_play(self) -> None:
        """Launch the game in the background: no progress page, the view follows."""
        job = jobs.play(self._preferences.install_path, performance=self._preferences.performance)
        self._play_runner.start(job)

    def _push_job(self, job: jobs.Job) -> None:
        """Legacy progress page for MO2 (later slices)."""
        page = ProgressPage(
            title=job.title,
            task=BackgroundTask(job.run),
            cancellable=job.cancellable,
            on_finished=self._on_job_finished,
            phase_labels=job.phase_labels,
        )
        self._job_running = True
        self._shell.show_task(page)

    def _on_job_finished(self, exit_code: int) -> None:
        """Release the window after a legacy task: back to PLAY, unless failed.

        On any other exit code the task page STAYS visible so the user reads
        the error banner and the console; the nav links are re-enabled, it is
        up to them to leave. The task widget is not cleaned: the next
        `show_task` replaces it.
        """
        self._job_running = False
        if exit_code == 0 or exit_code == CANCELLED_EXIT_CODE:
            self._shell.show_screen(Screen.PLAY)
        self._on_task_finished(exit_code)

    def _on_task_finished(self, exit_code: int) -> None:
        self._refresh_status()
        if exit_code == 0:
            self._show_toast(_("Done."))
        elif exit_code == CANCELLED_EXIT_CODE:
            self._show_toast(_("Cancelled — resuming will continue where it left off."))
        else:
            self._show_toast(_("Failed — see the console and the log."))
