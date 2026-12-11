"""Main window: composes the `Shell`, owns the preferences and the task wiring.

All the logic (install/update/play/mo2) stays in `orchestrator`/`mo2.session`;
the branches towards it are described in `gui.jobs`. This module composes the
views and pushes `Job`s into `gui.worker.BackgroundTask` (off the GTK thread):

- the INSTALL view owns its install task (target card → running card);
- update/verify/backup/restore/MO2 still go through the legacy progress page
  (`progress_view`), which blocks navigation while it owns the window;
- PLAY runs through `gui.windows.play_runner.PlayRunner` (2s poll, the game
  probe on a worker thread);
- the startup probe (environment, space, mods, update, prefix) lives in
  `gui.windows.startup_probe.StartupProbe`.

Layout: the window content is an `Adw.ToastOverlay` around the `Shell`, which
draws the artwork, the header (logo, nav links, status pill) and the view
stack. This window decides what a navigation click does (`_on_navigate`) and
pushes state into the shell (`_shell_state`, `set_missing_prerequisites`).
Views not yet ported are transitional placeholders
(`gui/windows/views/placeholders.py`).
"""

from __future__ import annotations

import dataclasses
import threading
from collections.abc import Callable
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from stalker_gamma_linux.exit_codes import CANCELLED_EXIT_CODE  # noqa: E402
from stalker_gamma_linux.gui import jobs, prefs, viewmodel  # noqa: E402
from stalker_gamma_linux.gui.navigation import Screen, ShellState  # noqa: E402
from stalker_gamma_linux.gui.play_session import status_lines  # noqa: E402
from stalker_gamma_linux.gui.windows.doctor_view import DoctorPage  # noqa: E402
from stalker_gamma_linux.gui.windows.play_runner import PlayRunner  # noqa: E402
from stalker_gamma_linux.gui.windows.preferences import PreferencesDialog  # noqa: E402
from stalker_gamma_linux.gui.windows.progress_view import ProgressPage  # noqa: E402
from stalker_gamma_linux.gui.windows.shell import Shell  # noqa: E402
from stalker_gamma_linux.gui.windows.startup_probe import ProbeResult, StartupProbe  # noqa: E402
from stalker_gamma_linux.gui.windows.uninstall_flow import UninstallFlow  # noqa: E402
from stalker_gamma_linux.gui.windows.update_flow import UpdateFlow  # noqa: E402
from stalker_gamma_linux.gui.windows.views import placeholders  # noqa: E402
from stalker_gamma_linux.gui.windows.views.install import InstallView  # noqa: E402
from stalker_gamma_linux.gui.windows.views.play import PlayView  # noqa: E402
from stalker_gamma_linux.gui.worker import BackgroundTask  # noqa: E402
from stalker_gamma_linux.i18n import _  # noqa: E402
from stalker_gamma_linux.postmortem.analysis import build_postmortem  # noqa: E402
from stalker_gamma_linux.postmortem.report import format_postmortem  # noqa: E402
from stalker_gamma_linux.postmortem.result import Postmortem  # noqa: E402
from stalker_gamma_linux.report_bundle import version_line  # noqa: E402

# Comfortable on a Steam Deck screen (1280x800, often borderless fullscreen in
# Gaming Mode) while staying reasonable on a desktop.
_DEFAULT_WIDTH = 1060
_DEFAULT_HEIGHT = 720


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, *, application: Adw.Application) -> None:
        super().__init__(
            application=application,
            title=_("GAMMA Linux Launcher"),
            default_width=_DEFAULT_WIDTH,
            default_height=_DEFAULT_HEIGHT,
        )
        self.set_size_request(760, 560)
        self._preferences = prefs.load_preferences()
        self._current_state: viewmodel.MainWindowState | None = None
        self._job_running = False
        self._install_active = False
        self._shell_state = ShellState()

        self._probe = StartupProbe(on_result=self._apply_probe)
        self._update_flow = UpdateFlow(
            parent=lambda: self,
            get_target=lambda: self._preferences.install_path,
            start_update=self._start_update,
            show_toast=self._show_toast,
        )
        self._uninstall_flow = UninstallFlow(
            parent=lambda: self,
            get_target=lambda: self._preferences.install_path,
            show_toast=self._show_toast,
        )

        self._shell = Shell(on_navigate=self._on_navigate)
        self._toast_overlay = Adw.ToastOverlay()
        self._toast_overlay.set_child(self._shell)
        self.set_content(self._toast_overlay)

        self._update_action = self._add_action("check-update", self._update_flow.check)
        self._add_action("show-doctor", self._on_show_doctor)
        self._add_action("show-preferences", self._on_show_preferences)
        self._add_action("show-about", self._on_show_about)
        self._add_action("uninstall", self._uninstall_flow.confirm)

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

    # -- construction ---------------------------------------------------------

    def _add_action(self, name: str, handler: Callable[[], None]) -> Gio.SimpleAction:
        action = Gio.SimpleAction.new(name, None)
        # The signal passes (action, parameter); handlers and view buttons all
        # speak in argument-less callables — the adapter lives here.
        action.connect("activate", lambda _action, _param: handler())
        self.add_action(action)
        return action

    def _build_views(self) -> None:
        """One view per `Screen`; the unported ones are placeholders.

        DIAGNOSTIC starts as an empty box: `_shell.show_screen` raises without
        a view, and the real `DoctorPage` is rebuilt at every visit
        (`_show_diagnostic`).
        """
        self._shell.add_view(Screen.PLAY, self._build_play_view())
        self._shell.add_view(Screen.INSTALL, self._build_install_view())
        self._shell.add_view(Screen.DIAGNOSTIC, Gtk.Box())
        for screen in (Screen.MODS, Screen.BACKUPS):
            self._shell.add_view(
                screen,
                placeholders.build_redirect_view(screen, on_open_diagnostic=self._show_diagnostic),
            )
        self._shell.add_view(
            Screen.CRASH_REPORT, placeholders.build_crash_view(on_analyze=self._start_postmortem)
        )
        self._shell.add_view(
            Screen.UPDATE,
            placeholders.build_update_view(
                on_check=self._update_flow.check, on_update=self._update_flow.confirm_update
            ),
        )
        self._shell.add_view(
            Screen.SETTINGS,
            placeholders.build_settings_view(
                on_preferences=self._on_show_preferences,
                on_uninstall=self._uninstall_flow.confirm,
                on_about=self._on_show_about,
            ),
        )

    def _build_play_view(self) -> PlayView:
        """The v3 PLAY view: `PlayView` draws, the window owns the callbacks."""
        view = PlayView(
            on_play=self._on_play_cta,
            on_mo2=self._start_mo2,
            on_update=self._update_flow.confirm_update,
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
            on_show_diagnostic=self._show_diagnostic,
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
        if screen is Screen.INSTALL:
            self._install_view.ensure_prerequisites_probe()
            if not self._install_active:
                self._install_view.show_target_page()

    def _refresh_status(self) -> None:
        result = viewmodel.load_main_window_state(self._preferences.install_path)
        self._current_state = result

        self._play_runner.render()
        self._play_view.set_links_installed(result.is_installed)
        self._update_action.set_enabled(result.is_installed)
        self._install_view.show_state(self._preferences, result.install)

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

    def _on_show_doctor(self) -> None:
        self._show_diagnostic()

    def _show_diagnostic(self) -> None:
        """(Re)build the DIAGNOSTIC view and show it.

        Rebuilt at every visit so the collection starts fresh; `add_view`
        replaces the previous view (the empty box until the first visit).
        """
        page = DoctorPage(
            target=self._preferences.install_path,
            show_toast=self._show_toast,
            on_verify=self._start_verify,
            on_backup=self._start_backup,
            on_restore=self._start_restore,
        )
        self._shell.add_view(Screen.DIAGNOSTIC, page)
        self._shell.show_screen(Screen.DIAGNOSTIC)

    def _on_show_preferences(self) -> None:
        PreferencesDialog(
            parent_window=self,
            preferences=self._preferences,
            on_saved=self._on_preferences_saved,
        ).present(self)

    def _on_preferences_saved(self, updated: prefs.Preferences) -> None:
        self._preferences = updated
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

    def _start_update(self) -> None:
        self._push_job(jobs.update(self._preferences.install_path))

    def _start_verify(self, repair: bool) -> None:
        self._push_job(jobs.verify(self._preferences.install_path, repair=repair))

    def _start_backup(self) -> None:
        self._push_job(jobs.backup(self._preferences.install_path))

    def _start_restore(self, identifier: str) -> None:
        self._push_job(jobs.restore(identifier, self._preferences.install_path))

    def _start_mo2(self) -> None:
        self._push_job(jobs.mod_organizer(self._preferences.install_path))

    def _start_play(self) -> None:
        """Launch the game in the background: no progress page, the view follows."""
        job = jobs.play(self._preferences.install_path, performance=self._preferences.performance)
        self._play_runner.start(job)

    def _start_postmortem(self) -> None:
        """Analyse the last session, off the GTK thread, and present the verdict.

        Nothing is decided here: `postmortem.build_postmortem` is exactly what
        `stalker-gamma-linux postmortem` does. The read is bounded (two ends of
        the journal, a few `stat` on `mods/`) but it touches the disk — so a
        thread, like the environment probe.
        """
        target = self._preferences.install_path

        def worker() -> None:
            result = build_postmortem(target)
            GLib.idle_add(self._present_postmortem, result)

        self._show_toast(_("Reading the last session…"))
        threading.Thread(target=worker, daemon=True).start()

    def _present_postmortem(self, postmortem: Postmortem) -> bool:
        details = Gtk.TextView(editable=False, cursor_visible=False, monospace=True)
        details.get_buffer().set_text(format_postmortem(postmortem))
        # The trace has very long lines: scroll instead of wrapping, a wrapped
        # trace is no longer copy-pasteable in an issue.
        scroller = Gtk.ScrolledWindow(min_content_height=320, min_content_width=520)
        scroller.set_child(details)
        scroller.add_css_class("console")

        dialog = Adw.AlertDialog(heading=_("Last game session"))
        dialog.set_extra_child(scroller)
        dialog.add_response("close", _("Close"))
        dialog.present(self)
        return False

    def _push_job(self, job: jobs.Job) -> None:
        """Legacy progress page for update/verify/backup/restore/MO2 (later slices)."""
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
