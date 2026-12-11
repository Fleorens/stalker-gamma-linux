"""Main window: composes the `Shell`, owns the preferences and the task wiring.

All the logic (install/update/play/mo2) stays in `orchestrator`/`mo2.session`;
the seven branches towards it are described in `gui.jobs`. This module composes
the views (play, install dialog, progression) and pushes those `Job`s into a
`gui.worker.BackgroundTask` (off the GTK thread). The environment, free-space
and mods probe runs in a thread at startup and after every task.

Play (GUI v3, T23) no longer goes to the progress page: the play job runs in
the background and a 2s `GLib.timeout_add` poll drains its events and checks
`prefix.session.game_running()` — every decision lives in the pure
`gui/play_session.py`, and the view (`gui/windows/views/play.py`) only draws
them. A session that ends on a problem raises the crash banner: the post-mortem
runs in a thread and `Finding.is_problem` decides.

Layout: the window content is an `Adw.ToastOverlay` around the `Shell`, which
draws the artwork, the header (logo, nav links, status pill) and the view
stack. This window decides what a navigation click does (`_on_navigate`) and
pushes state into the shell (`_shell_state`, `set_missing_prerequisites`).
Views not yet ported are transitional placeholders
(`gui/windows/views/placeholders.py`).
"""

from __future__ import annotations

import dataclasses
import queue
import threading
import time
from collections.abc import Callable
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from stalker_gamma_linux import adopt, uninstall, updates  # noqa: E402
from stalker_gamma_linux.environment.report import build_report  # noqa: E402
from stalker_gamma_linux.exit_codes import CANCELLED_EXIT_CODE  # noqa: E402
from stalker_gamma_linux.gui import jobs, prefs, space, stats, summary, viewmodel  # noqa: E402
from stalker_gamma_linux.gui.navigation import Screen, ShellState  # noqa: E402
from stalker_gamma_linux.gui.play_session import (  # noqa: E402
    PlayPhase,
    PlaySession,
    cta_label,
    launch_steps,
    status_lines,
)
from stalker_gamma_linux.gui.windows.doctor_view import DoctorPage  # noqa: E402
from stalker_gamma_linux.gui.windows.install_dialog import InstallDialog  # noqa: E402
from stalker_gamma_linux.gui.windows.preferences import PreferencesDialog  # noqa: E402
from stalker_gamma_linux.gui.windows.progress_view import ProgressPage  # noqa: E402
from stalker_gamma_linux.gui.windows.shell import Shell  # noqa: E402
from stalker_gamma_linux.gui.windows.views import placeholders  # noqa: E402
from stalker_gamma_linux.gui.windows.views.play import PlayView  # noqa: E402
from stalker_gamma_linux.gui.worker import (  # noqa: E402
    BackgroundTask,
    DoneEvent,
    FailedEvent,
    ReporterEvent,
)
from stalker_gamma_linux.i18n import _  # noqa: E402
from stalker_gamma_linux.mo2.paths import Mo2Paths  # noqa: E402
from stalker_gamma_linux.postmortem.analysis import build_postmortem  # noqa: E402
from stalker_gamma_linux.postmortem.report import format_postmortem  # noqa: E402
from stalker_gamma_linux.postmortem.result import Postmortem  # noqa: E402
from stalker_gamma_linux.prefix import provision  # noqa: E402
from stalker_gamma_linux.prefix.paths import PrefixPaths  # noqa: E402
from stalker_gamma_linux.prefix.session import game_running  # noqa: E402
from stalker_gamma_linux.report_bundle import version_line  # noqa: E402

# Confortable sur l'écran Steam Deck (1280x800, souvent en fenêtré bordless
# plein écran côté Gaming Mode) tout en restant raisonnable sur un bureau.
_DEFAULT_WIDTH = 1060
_DEFAULT_HEIGHT = 720

# Cadence du sondage de la partie en cours : `game_running()` est un `pgrep`
# (quelques millisecondes), la file d'événements se draine sans blocage — 2s
# est le rythme demandé par le design, assez fin pour le minuteur, assez lent
# pour ne pas réveiller la machine pour rien.
_PLAY_POLL_MS = 2000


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
        self._probe_generation = 0
        self._job_running = False
        self._shell_state = ShellState()

        # Play runs in the background: the job is a `BackgroundTask` whose
        # events are drained every 2s by a GLib timeout (never from the job's
        # thread), and `game_running()` tells whether the session is alive.
        # All the decisions live in the pure `gui/play_session.py`.
        self._play_session = PlaySession()
        self._play_task: BackgroundTask | None = None
        self._play_poll_id = 0
        self._play_last_message: str | None = None

        self._shell = Shell(on_navigate=self._on_navigate)
        self._toast_overlay = Adw.ToastOverlay()
        self._toast_overlay.set_child(self._shell)
        self.set_content(self._toast_overlay)

        self._update_action = self._add_action("check-update", self._on_check_update)
        self._add_action("import-install", self._on_import_install)
        self._add_action("show-doctor", self._on_show_doctor)
        self._add_action("show-preferences", self._on_show_preferences)
        self._add_action("show-about", self._on_show_about)
        self._add_action("uninstall", self._on_uninstall)

        self._build_views()
        self._shell.show_screen(Screen.PLAY)
        # The window can die while the play poll is still armed: drop the
        # source so the timeout never fires on destroyed widgets.
        self.connect("destroy", lambda *_: self._stop_play_poll())
        self._refresh_status()

    # -- construction ----------------------------------------------------

    def _add_action(self, name: str, handler: Callable[[], None]) -> Gio.SimpleAction:
        action = Gio.SimpleAction.new(name, None)
        # Le signal remet (action, paramètre) ; les handlers et les boutons des
        # vues parlent tous en callables sans argument — l'adaptateur vit ici.
        action.connect("activate", lambda _action, _param: handler())
        self.add_action(action)
        return action

    def _build_views(self) -> None:
        """Une vue par `Screen` ; seule Play est portée, les autres sont des placeholders.

        DIAGNOSTIC commence par une boîte vide : `_shell.show_screen` lève sans
        vue, et le vrai `DoctorPage` est reconstruit à chaque visite
        (`_show_diagnostic`).
        """
        self._shell.add_view(Screen.PLAY, self._build_play_view())
        self._shell.add_view(
            Screen.INSTALL,
            placeholders.build_install_view(
                on_install=self._open_install_dialog,
                on_import=self._on_import_install,
            ),
        )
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
                on_check=self._on_check_update, on_update=self._confirm_update
            ),
        )
        self._shell.add_view(
            Screen.SETTINGS,
            placeholders.build_settings_view(
                on_preferences=self._on_show_preferences,
                on_uninstall=self._on_uninstall,
                on_about=self._on_show_about,
            ),
        )

    def _build_play_view(self) -> PlayView:
        """La vue Play v3 : `PlayView` dessine, la fenêtre possède les callbacks."""
        view = PlayView(
            on_play=self._on_play_cta,
            on_mo2=self._start_mo2,
            on_update=self._confirm_update,
            # Même garde que les liens de navigation : pas de changement de vue
            # pendant qu'une tâche possède la fenêtre.
            on_settings=lambda: self._on_navigate(Screen.SETTINGS),
            on_crash=self._on_crash_banner,
        )
        self._play_view = view
        return view

    # -- état --------------------------------------------------------------

    def _on_navigate(self, screen: Screen) -> None:
        """Un clic du chrome : changer de vue, sauf si une tâche possède la fenêtre."""
        if self._job_running:
            self._show_toast(_("A task is running — wait for it to finish or cancel it."))
            return
        if screen is Screen.DIAGNOSTIC:
            self._show_diagnostic()
        else:
            self._shell.show_screen(screen)

    def _refresh_status(self) -> None:
        result = viewmodel.load_main_window_state(self._preferences.install_path)
        self._current_state = result

        self._render_play()
        self._play_view.set_links_installed(result.is_installed)
        self._update_action.set_enabled(result.is_installed)

        self.set_default_widget(self._play_view.cta)
        self._play_view.cta.grab_focus()
        self._start_environment_probe()

    def _start_environment_probe(self) -> None:
        """Environnement, espace disque, mods, mise à jour et préfixe, hors du fil GTK.

        Une seule passe pour tout : l'analyse d'environnement lance des
        sous-process (`which`, `ldconfig`, `vulkaninfo`), le décompte des mods
        touche le disque — aucun des deux n'a sa place sur le fil qui doit
        repeindre la fenêtre. La vérification de mise à jour coûte quelques
        dizaines de Ko en lecture (aucune écriture) et retombe sur UNKNOWN sans
        réseau si le modpack n'est pas installé.
        """
        self._probe_generation += 1
        generation = self._probe_generation
        target = self._preferences.install_path

        def worker() -> None:
            env_summary = summary.summarize(build_report(target))
            space_report = space.assess(target)
            install_stats = stats.collect(target)
            update_check = updates.check_for_updates(Mo2Paths.under(target).instance)
            prefix_ready = provision.is_initialized(PrefixPaths.under(target))
            GLib.idle_add(
                self._apply_probe,
                generation,
                env_summary,
                space_report,
                install_stats,
                update_check,
                prefix_ready,
            )

        threading.Thread(target=worker, daemon=True).start()

    def _apply_probe(
        self,
        generation: int,
        env_summary: summary.SystemSummary,
        space_report: space.SpaceReport,
        install_stats: stats.InstallStats,
        update_check: updates.UpdateCheck | None = None,
        prefix_ready: bool = False,
    ) -> bool:
        # `update_check`/`prefix_ready` sont optionnels : les appels historiques
        # (tests, script de captures) passent les quatre premiers arguments et
        # laissent l'état d'update tel quel.
        if generation != self._probe_generation or self._current_state is None:
            return False  # une analyse plus récente est en route, ne pas écraser
        missing = len(env_summary.blocking)
        if update_check is not None:
            self._shell_state = dataclasses.replace(
                self._shell_state,
                missing_prerequisites=missing,
                update_available=update_check.is_available,
            )
        else:
            self._shell_state = dataclasses.replace(
                self._shell_state, missing_prerequisites=missing
            )
        self._shell.set_shell_state(self._shell_state)
        self._shell.set_missing_prerequisites(missing)
        self._play_view.show_status_lines(
            status_lines(
                install_stats, space_report, prefix_ready=prefix_ready, update=update_check
            )
        )
        return False

    def _show_toast(self, text: str) -> None:
        self._toast_overlay.add_toast(Adw.Toast.new(text))

    # -- actions -------------------------------------------------------

    def _on_play_cta(self) -> None:
        """PLAY quand l'installation est là, la vue Install sinon."""
        if self._current_state is not None and self._current_state.is_installed:
            self._start_play()
        else:
            self._on_navigate(Screen.INSTALL)

    def _open_install_dialog(self) -> None:
        InstallDialog(
            parent_window=self,
            preferences=self._preferences,
            on_confirmed=self._on_install_confirmed,
            on_show_diagnostic=self._show_diagnostic,
        ).present(self)

    def _on_install_confirmed(self, updated: prefs.Preferences) -> None:
        self._preferences = updated
        self._start_install()

    def _on_check_update(self) -> None:
        """Vérifie, et **seulement** ça.

        Cette entrée lançait `run_update` — donc un `full-install` complet, qui
        réécrit la liste de mods MO2. Un bouton qui annonce une vérification ne
        doit rien installer : on compare les définitions du modpack à l'amont
        (quelques dizaines de Ko, aucune écriture), puis on propose la vraie
        mise à jour si elle a lieu d'être.
        """
        self._show_toast(_("Checking for updates…"))
        gamma_dir = Mo2Paths.under(self._preferences.install_path).instance

        def worker() -> None:
            result = updates.check_for_updates(gamma_dir)
            GLib.idle_add(self._present_update_check, result)

        threading.Thread(target=worker, daemon=True).start()

    def _present_update_check(self, result: updates.UpdateCheck) -> bool:
        dialog = Adw.AlertDialog(heading=_("Check for updates"), body=result.message)
        dialog.add_response("close", _("Close"))
        if result.is_available:
            dialog.add_response("update", _("Update now"))
            dialog.set_response_appearance("update", Adw.ResponseAppearance.SUGGESTED)
            dialog.connect(
                "response",
                lambda _d, response: self._confirm_update() if response == "update" else None,
            )
        dialog.present(self)
        return False

    def _confirm_update(self) -> None:
        """Prévient de ce que la mise à jour va réellement faire, puis lance.

        `full-install` remplace `profiles/G.A.M.M.A/modlist.txt` par la liste
        amont. Depuis T17 on rejoue les écarts du joueur par-dessus, et on met
        de côté profils **et** parties avant de commencer — mais la fusion peut
        s'abstenir (voir `mo2.modlist_merge`), donc la promesse annoncée reste
        celle du filet, pas celle du miracle.
        """
        dialog = Adw.AlertDialog(
            heading=_("Update the modpack?"),
            body=_(
                "Only what changed upstream is re-downloaded. Your saves and your "
                "in-game settings are preserved.\n\n"
                "The update rewrites your MO2 mod list with the upstream one, then "
                "your own changes (enabled/disabled mods, load order, mods you added) "
                "are reapplied on top. Your profiles and saved games are backed up to "
                "<target>/backups/ before anything starts — restore them from the "
                "Diagnostic view if the result is not what you expected."
            ),
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("update", _("Update"))
        dialog.set_response_appearance("update", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect(
            "response", lambda _d, response: self._start_update() if response == "update" else None
        )
        dialog.present(self)

    def _on_import_install(self) -> None:
        dialog = Gtk.FileDialog(title=_("Choose the folder holding your GAMMA install"))
        dialog.select_folder(self, None, self._on_import_folder_selected)

    def _on_import_folder_selected(
        self, dialog: Gtk.FileDialog, result: Gio.AsyncResult, *_args: object
    ) -> None:
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error:
            return  # annulé par l'utilisateur : rien à signaler
        if folder is None or folder.get_path() is None:
            return
        self._preview_adoption(Path(str(folder.get_path())))

    def _preview_adoption(self, source: Path) -> None:
        """Montre ce qui a été trouvé et demande confirmation avant d'écrire."""
        try:
            adoption = adopt.plan(adopt.discover(source))
        except adopt.AdoptionError as error:
            self._alert(_("Nothing to import"), str(error))
            return

        confirm = Adw.AlertDialog(
            heading=_("Import this install?"),
            body=adopt.format_plan(adoption),
        )
        confirm.add_response("cancel", _("Cancel"))
        confirm.add_response("import", _("Import"))
        confirm.set_response_appearance("import", Adw.ResponseAppearance.SUGGESTED)
        confirm.set_default_response("import")
        confirm.connect("response", self._on_import_confirmed, adoption)
        confirm.present(self)

    def _on_import_confirmed(
        self, _dialog: Adw.AlertDialog, response: str, adoption: adopt.AdoptionPlan
    ) -> None:
        if response != "import":
            return
        try:
            adopt.apply(adoption, on_progress=lambda _line: None)
        except OSError as error:
            self._alert(_("Import failed"), str(error))
            return

        # La cible devient l'installation adoptée : le bouton principal enchaîne
        # alors sur ce qui manque vraiment (ReShade, préfixe, instance MO2), en
        # sautant les téléchargements que l'adoption vient de marquer faits.
        self._preferences = self._preferences.with_install_path(adoption.root)
        prefs.save_preferences(self._preferences)
        self._refresh_status()
        self._show_toast(_("Install adopted — press the main button to finish the setup."))

    def _alert(self, heading: str, body: str) -> None:
        dialog = Adw.AlertDialog(heading=heading, body=body)
        dialog.add_response("ok", _("OK"))
        dialog.present(self)

    def _on_show_doctor(self) -> None:
        self._show_diagnostic()

    def _show_diagnostic(self) -> None:
        """(Re)construit la vue Diagnostic et l'affiche.

        Reconstruite à chaque visite pour que la collecte démarre fraîche ;
        `add_view` remplace la vue précédente (la boîte vide jusqu'à la
        première visite).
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
            # Sans ça, un utilisateur qui ouvre une issue ne peut pas dire quelle
            # version il fait tourner : la GUI est son seul point de contact.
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

    def _on_uninstall(self) -> None:
        """Confirme avant de retirer, en montrant le plan exact.

        Réutilise la séparation plan/application de `uninstall` : on affiche
        littéralement ce qui va disparaître plutôt qu'un « êtes-vous sûr ? »
        aveugle. Les données de jeu ne sont jamais concernées ici — c'est
        `stalker-gamma-linux uninstall --game-data`, et il faut le demander.
        """
        plan = uninstall.build_plan(self._preferences.install_path)
        if plan.is_empty:
            self._show_toast(_("Nothing to remove — already clean."))
            return

        dialog = Adw.AlertDialog(
            heading=_("Remove GAMMA Linux Launcher?"),
            body=uninstall.format_plan(plan)
            + "\n\n"
            + _("Your game install is NOT affected: {root}").format(
                root=self._preferences.install_path
            ),
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("remove", _("Remove"))
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", self._on_uninstall_response, plan)
        dialog.present(self)

    def _on_uninstall_response(
        self, _dialog: Adw.AlertDialog, response: str, plan: uninstall.UninstallPlan
    ) -> None:
        if response != "remove":
            return
        removed = uninstall.apply_plan(plan)
        self._show_toast(
            _("{count} item(s) removed. Close the window to finish.").format(count=len(removed))
        )

    # -- tâches longues (hors fil GTK) ----------------------------------

    def _start_install(self) -> None:
        self._push_job(
            jobs.install(
                self._preferences.install_path,
                shortcut=self._preferences.create_direct_shortcut,
                steam=self._preferences.add_to_steam,
                proton_release=self._preferences.proton_release,
            ),
            install=True,
        )

    def _start_update(self) -> None:
        self._push_job(jobs.update(self._preferences.install_path))

    def _start_verify(self, repair: bool) -> None:
        self._push_job(jobs.verify(self._preferences.install_path, repair=repair))

    def _start_backup(self) -> None:
        self._push_job(jobs.backup(self._preferences.install_path))

    def _start_restore(self, identifier: str) -> None:
        self._push_job(jobs.restore(identifier, self._preferences.install_path))

    def _start_play(self) -> None:
        """Launch the game in the background: no progress page, the view follows.

        `jobs.play` returns as soon as MO2 spawned Anomaly detached — the game
        is still running when the job ends. A 2s GLib timeout drains the job's
        events and polls `game_running()` instead of holding the window; every
        decision (phase, step, labels) comes from `gui/play_session.py`.
        """
        job = jobs.play(self._preferences.install_path, performance=self._preferences.performance)
        task = BackgroundTask(job.run)
        self._play_task = task
        self._play_last_message = None
        self._play_session.start()
        self._render_play()
        task.start()
        self._play_poll_id = GLib.timeout_add(_PLAY_POLL_MS, self._poll_play)

    def _poll_play(self) -> bool:
        """Drain the play job's events and poll the game process; every 2s.

        On the GTK thread: `game_running()` is a single `pgrep` (a few ms) and
        the event queue is drained without blocking. Returns False once the
        session is over so GLib drops the source.
        """
        task = self._play_task
        if task is None:
            return False
        self._drain_play_events(task)
        self._play_session.observe_game(game_running(), time.monotonic())
        self._render_play()
        if self._play_session.postmortem_due:
            self._play_session.postmortem_due = False
            self._start_session_postmortem()
        if self._play_session.phase is PlayPhase.IDLE:
            self._play_task = None
            return False
        return True

    def _drain_play_events(self, task: BackgroundTask) -> None:
        """Move every queued worker event into the state machine (non-blocking)."""
        while True:
            try:
                event = task.events.get_nowait()
            except queue.Empty:
                return
            if isinstance(event, ReporterEvent):
                # « Error: … » arrive comme message de progression sur le chemin
                # d'échec de `run_play` : la dernière trace sert de texte au toast.
                self._play_last_message = event.message
                if event.kind == "progress":
                    self._play_session.note_progress(event.message)
            elif isinstance(event, DoneEvent):
                self._play_session.job_finished(event.exit_code, time.monotonic())
                if event.exit_code != 0:
                    self._show_toast(self._play_last_message or _("Failed to launch the game."))
            elif isinstance(event, FailedEvent):
                self._play_session.job_finished(1, time.monotonic())
                self._show_toast(str(event.error) or _("Failed to launch the game."))

    def _render_play(self) -> None:
        """Draw the PLAY view from the state machine's decisions (pure module)."""
        installed = self._current_state is not None and self._current_state.is_installed
        phase = self._play_session.phase
        elapsed = (
            self._play_session.elapsed(time.monotonic()) if phase is PlayPhase.RUNNING else None
        )
        label = cta_label(phase, installed=installed, elapsed=elapsed)
        self._play_view.show_cta(label, phase=phase)
        self._play_view.show_launch_steps(
            launch_steps(self._play_session.step) if phase is PlayPhase.LAUNCHING else ()
        )

    def _stop_play_poll(self) -> None:
        """Disarm the 2s poll (window destroyed or session over)."""
        if self._play_poll_id:
            GLib.source_remove(self._play_poll_id)
            self._play_poll_id = 0

    def _start_session_postmortem(self) -> None:
        """Analyse de fin de session, hors du fil GTK : le bandeau de crash
        n'apparaît que si le post-mortem trouve un problème (`is_problem`)."""
        target = self._preferences.install_path

        def worker() -> None:
            result = build_postmortem(target)
            GLib.idle_add(self._apply_session_postmortem, result)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_session_postmortem(self, postmortem: Postmortem) -> bool:
        """Raise the crash banner (and the CRASH_REPORT nav dot) on a problem;
        a clean session raises nothing. The flag stays until the banner is read."""
        if not postmortem.finding.is_problem:
            return False
        self._shell_state = dataclasses.replace(self._shell_state, crash_unread=True)
        self._shell.set_shell_state(self._shell_state)
        self._play_view.set_crash_banner(True)
        return False

    def _on_crash_banner(self) -> None:
        """The banner opens the Crash report and clears the unread flag."""
        self._shell_state = dataclasses.replace(self._shell_state, crash_unread=False)
        self._shell.set_shell_state(self._shell_state)
        self._play_view.set_crash_banner(False)
        self._shell.show_screen(Screen.CRASH_REPORT)

    def _start_mo2(self) -> None:
        self._push_job(jobs.mod_organizer(self._preferences.install_path))

    def _start_postmortem(self) -> None:
        """Analyse la dernière session, hors du fil GTK, et présente le verdict.

        Rien n'est décidé ici : `postmortem.build_postmortem` est exactement ce
        que fait `stalker-gamma-linux postmortem`. La lecture est bornée (deux
        extrémités du journal, quelques `stat` sur `mods/`), mais elle touche le
        disque — donc un thread, comme l'analyse d'environnement.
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
        # La trace fait des lignes très longues : on défile plutôt que de les
        # replier, une trace recoupée n'étant plus recopiable dans une issue.
        scroller = Gtk.ScrolledWindow(min_content_height=320, min_content_width=520)
        scroller.set_child(details)
        scroller.add_css_class("console")

        dialog = Adw.AlertDialog(heading=_("Last game session"))
        dialog.set_extra_child(scroller)
        dialog.add_response("close", _("Close"))
        dialog.present(self)
        return False

    def _push_job(self, job: jobs.Job, *, install: bool = False) -> None:
        page = ProgressPage(
            title=job.title,
            task=BackgroundTask(job.run),
            cancellable=job.cancellable,
            on_finished=self._on_job_finished,
            phase_labels=job.phase_labels,
        )
        self._job_running = True
        if install:
            # Le point INSTALL du chrome pulse tant que l'installation tourne.
            self._shell_state = dataclasses.replace(self._shell_state, install_running=True)
            self._shell.set_shell_state(self._shell_state)
        self._shell.show_task(page)

    def _on_job_finished(self, exit_code: int) -> None:
        """Relâche la fenêtre après une tâche : retour à Play, sauf en cas d'échec.

        Sur tout autre code de sortie, la page de tâche RESTE visible pour que
        l'utilisateur lise le bandeau d'erreur et la console ; les liens de
        navigation sont réactivés, à lui de partir. Le widget de tâche n'est
        pas nettoyé : le prochain `show_task` le remplace.
        """
        self._job_running = False
        self._shell_state = dataclasses.replace(self._shell_state, install_running=False)
        self._shell.set_shell_state(self._shell_state)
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
