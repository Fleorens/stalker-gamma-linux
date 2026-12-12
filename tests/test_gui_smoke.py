"""Fumée GTK : chaque écran de la GUI se construit-il réellement ?

Les 1360 lignes de `gui/windows/`, `gui/app` et `gui/theme` n'étaient couvertes
par **aucun** test et n'étaient même jamais importées en CI (le job conteneur
tourne délibérément sans GTK). Une faute de frappe dans un nom de signal, une
icône disparue d'une version de libadwaita ou une classe CSS renommée ne se
voyaient qu'en lançant l'application à la main.

Ce fichier ne teste pas l'apparence — il vérifie que chaque écran s'instancie
sans exploser, ce qui attrape précisément cette classe de régressions. Il est
ignoré sans affichage ; la CI le fait tourner sous `xvfb-run`, et il passe aussi
sur une session de bureau normale (construire un widget ne l'affiche pas :
aucune fenêtre n'apparaît tant que `present()` n'est pas appelé).

S'y ajoutent les tests de la console de progression : c'est le seul endroit du
dépôt où un vrai `Gtk.TextBuffer` existe, et le comportement testé (budget par
tick, plafond du tampon) n'a de sens que face au vrai widget.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

pytest.importorskip("gi", reason="PyGObject absent")

# Renderer logiciel avant toute initialisation : les runners CI n'ont pas de GPU,
# et `gui/launch.py` fait déjà ce choix par défaut pour la même raison.
os.environ.setdefault("GSK_RENDERER", "cairo")

# Deux gardes, dans cet ordre, et les deux sont nécessaires.
#
# 1. La variable d'environnement : sur un runner CI sans serveur X du tout,
#    `Gtk.init_check()` ne renvoie pas False — il **segfault** (constaté sur les
#    quatre jobs `test` de la matrice). Il faut donc ne jamais l'appeler là-bas.
# 2. `init_check` ensuite : la présence d'une variable ne garantit pas que
#    l'affichage réponde, et c'est le seul test valable pour tous les backends
#    (X11, Wayland, broadway).
if not any(os.environ.get(name) for name in ("DISPLAY", "WAYLAND_DISPLAY", "BROADWAY_DISPLAY")):
    pytest.skip("aucun affichage disponible", allow_module_level=True)

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk  # noqa: E402

if not Gtk.init_check():
    pytest.skip("affichage présent mais GTK ne s'initialise pas", allow_module_level=True)

from stalker_gamma_linux.gui import prefs, theme  # noqa: E402
from stalker_gamma_linux.gui.worker import BackgroundTask, DoneEvent, ReporterEvent  # noqa: E402


def _blocked_task() -> BackgroundTask:
    """Tâche qui ne se termine pas d'elle-même : le test pilote la queue.

    `ProgressPage` démarre le thread dès sa construction ; sans ce blocage, un
    `DoneEvent` tomberait au milieu de la rafale que le test veut observer.
    """

    def job(_events, cancel):  # type: ignore[no-untyped-def]
        cancel.wait(timeout=10)
        return 0

    return BackgroundTask(job)


def _progress_page(task: BackgroundTask):  # type: ignore[no-untyped-def]
    from stalker_gamma_linux.gui.windows.progress_view import ProgressPage

    return ProgressPage(
        title="Installation",
        task=task,
        cancellable=True,
        on_finished=lambda _code: None,
        phase_labels=("Anomaly", "Modpack"),
    )


def _task_panel(task: BackgroundTask, **kwargs):  # type: ignore[no-untyped-def]
    from stalker_gamma_linux.gui.windows.task_panel import TaskPanel

    return TaskPanel(task=task, **kwargs)


def _burst(task: BackgroundTask, count: int) -> None:
    for i in range(count):
        task.events.put(ReporterEvent("progress", f"ligne {i}"))


@pytest.fixture(scope="module", autouse=True)
def _adwaita() -> None:
    Adw.init()
    theme.install_theme()


@pytest.fixture
def app() -> Adw.Application:
    return Adw.Application(application_id="org.stalkergammalinux.Test")


@pytest.fixture
def window(app: Adw.Application):  # type: ignore[no-untyped-def]
    from stalker_gamma_linux.gui.windows.main_window import MainWindow

    return MainWindow(application=app)


def test_le_theme_sinstalle() -> None:
    theme.install_theme()  # idempotent, ne lève pas


def test_la_feuille_de_style_est_valide() -> None:
    """GTK ignore silencieusement une déclaration CSS fautive.

    Sans cette vérification, une propriété mal orthographiée ou retirée d'une
    version de GTK ne se voyait qu'à l'œil, sur l'écran qu'on n'avait pas
    rouvert — c'est-à-dire jamais.
    """
    assert theme.parse_errors() == ()


def test_lartwork_nest_decode_quune_fois() -> None:
    """Chaque page posée sur l'artwork en chargeait sa propre copie (plusieurs Mio)."""
    assert theme.texture(theme.BACKGROUND) is theme.texture(theme.BACKGROUND)


def test_artwork_manquant_ne_casse_pas_lecran() -> None:
    """Paquet incomplet : les vues retombent sur le fond uni, sans exception."""
    assert theme.texture("il-ny-a-pas-cet-asset.jpg") is None


def test_play_view_draws_status_cta_steps_and_banner() -> None:
    """The v3 home view draws what the window pushes (T23 slice 3)."""
    from stalker_gamma_linux.gui import space, stats
    from stalker_gamma_linux.gui.play_session import (
        LaunchStep,
        PlayPhase,
        launch_steps,
        status_lines,
    )
    from stalker_gamma_linux.gui.windows.views.play import PlayView

    view = PlayView(
        on_play=lambda: None,
        on_mo2=lambda: None,
        on_update=lambda: None,
        on_settings=lambda: None,
        on_crash=lambda: None,
    )
    view.show_status_lines(
        status_lines(
            stats.InstallStats(mod_count=728, active_mod_count=579, version="0.7.0"),
            space.SpaceReport(free_bytes=493 * 1024**3, verdict=space.SpaceVerdict.OK),
            prefix_ready=True,
            update=None,
        )
    )
    view.show_cta("PLAY GAMMA", phase=PlayPhase.IDLE)
    view.show_launch_steps(launch_steps(LaunchStep.PROTON))
    view.set_crash_banner(True)
    view.set_links_installed(True)

    assert view.cta.get_label() == "PLAY GAMMA"
    assert view.cta.get_sensitive()
    assert view._status_box.get_first_child() is not None
    assert view._steps_box.get_visible()
    assert view._crash_banner.get_visible()


def test_fenetre_principale(window) -> None:  # type: ignore[no-untyped-def]
    assert window.get_title()


def test_vue_installation(window) -> None:  # type: ignore[no-untyped-def]
    view = window._install_view

    # Le sondage des prérequis n'a pas encore rendu : on ne doit surtout pas
    # pouvoir lancer 146 Gio de téléchargement dans cet état.
    assert not view._start_button.get_sensitive()


def test_la_jauge_de_la_vue_porte_le_verdict(window, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """« 143 Gio libres » et « 160 Gio requis » obligeaient à faire la soustraction."""
    from stalker_gamma_linux import state
    from stalker_gamma_linux.gui import space
    from stalker_gamma_linux.gui.windows.views import install as module

    monkeypatch.setattr(
        module.space,
        "assess",
        lambda _target: space.SpaceReport(
            free_bytes=10 * 1024**3, verdict=space.SpaceVerdict.INSUFFICIENT
        ),
    )
    view = window._install_view
    view.show_state(prefs.Preferences(), state.InstallState())

    assert "tone-error" in view._gauge.get_css_classes()
    assert view._gauge.get_fraction() < 0.1
    assert view._start_button.get_label() == "NOT ENOUGH SPACE"
    assert not view._start_button.get_sensitive()


def test_install_running_card_folds_events_into_the_timeline(window) -> None:  # type: ignore[no-untyped-def]
    """The running card drives the phase timeline from the engine events.

    Regression guard: `Timeline` is immutable — dropping the timeline `apply`
    returns (instead of re-binding it) leaves the card stuck at 0%.
    """
    import queue
    import threading

    from stalker_gamma_linux.gui import jobs
    from stalker_gamma_linux.gui.worker import WorkerEvent

    def blocked(_events: queue.Queue[WorkerEvent], cancel: threading.Event) -> int:
        cancel.wait(timeout=10)
        return 0

    view = window._install_view
    job = jobs.Job(
        title="Installation",
        run=blocked,
        cancellable=True,
        phase_labels=jobs.install_phase_labels(shortcut=False, steam=False),
    )
    window._start_install_job(job)
    task, panel = view._task, view._panel
    assert task is not None and panel is not None

    task.events.put(ReporterEvent("skip", "Anomaly (base game)", index="1/5"))
    task.events.put(ReporterEvent("step", "G.A.M.M.A modpack", index="2/5"))
    task.events.put(ReporterEvent("progress", "downloading ModDB archives 37/340"))
    panel._on_poll()

    # One settled phase plus half credit for the running one, over five phases.
    assert view._percent_label.get_label() == "30%"
    badge, detail, _status, number = view._phase_widgets[1]
    assert "running" in badge.get_css_classes()
    assert number == 2
    assert detail.get_label() == "downloading ModDB archives 37/340"
    task.cancel()


def test_settings_view_builds(window) -> None:  # type: ignore[no-untyped-def]
    """The SETTINGS screen: four toggle rows, the live command line, kept settings."""
    labels = _collect_labels(window._settings_view)
    for title in ("GameMode", "MangoHud", "vkBasalt", "Steam library"):
        assert title in labels
    for kept in ("Install directory", "Proton-GE version", "Desktop shortcut"):
        assert kept in labels
    # Default preferences: GameMode on (no flag), the two Vulkan layers off.
    assert window._settings_view._cmd_label.get_label() == "$ stalker-gamma-linux play"


def _children(container) -> list:
    """The direct children of a container, in order (the tests count rows)."""
    children = []
    child = container.get_first_child()
    while child is not None:
        children.append(child)
        child = child.get_next_sibling()
    return children


def _collect_labels(container) -> list[str]:
    """Every label text in the subtree of `container` (the tests search for them)."""
    from gi.repository import Gtk

    labels: list[str] = []
    stack = [container]
    while stack:
        current = stack.pop()
        if isinstance(current, Gtk.Label):
            labels.append(current.get_label())
        child = current.get_first_child()
        while child is not None:
            stack.append(child)
            child = child.get_next_sibling()
    return labels


def _find_button(page, label: str):
    """The first button with this label in the widget tree, or `None`."""
    from gi.repository import Gtk

    stack = [page]
    while stack:
        current = stack.pop()
        if isinstance(current, Gtk.Button) and current.get_label() == label:
            return current
        child = current.get_first_child()
        while child is not None:
            stack.append(child)
            child = child.get_next_sibling()
    return None


def test_vue_diagnostic() -> None:
    from stalker_gamma_linux.gui.windows.views.diagnostic import DiagnosticView

    DiagnosticView(target=None, show_toast=lambda _t: None)


def test_vue_diagnostic_rend_rows_and_subtitle(tmp_path: Path) -> None:
    """Sans boucle GTK, le `GLib.idle_add` du thread de collecte ne se déclenche
    jamais : `_apply_report` est appelé directement, avec la génération courante."""
    from stalker_gamma_linux import doctor
    from stalker_gamma_linux.gui.windows.views.diagnostic import DiagnosticView

    view = DiagnosticView(target=tmp_path, show_toast=lambda _t: None)
    report = doctor.build_full_report(tmp_path)

    assert view._apply_report(view._generation, report, 0) is False

    assert len(_children(view._accordion)) == len(report.environment.requirements)
    assert view.header._subtitle.get_label() != ""


def _demo_integrity_report(tmp_path: Path):
    """A report with one of each finding, for the MODS view tests."""
    from stalker_gamma_linux.integrity.report import IntegrityReport

    return IntegrityReport(
        mods_dir=tmp_path / "gamma" / "mods",
        changed=("312- Gunslinger/gamedata/scripts/grok_bo.lua",),
        removed=("312- Gunslinger/gamedata/textures/old.dds",),
        added=("my-mod/readme.txt",),
        scanned_files=84210,
    )


def test_mods_view_draws_counters_rows_and_repair_card(tmp_path: Path) -> None:
    """The v3 MODS view (T23 slice 6): four counters, finding rows and the
    repair card. `_apply_report` is the callback `run_verify` feeds from its
    `on_report`; called directly here, without the worker thread."""
    from stalker_gamma_linux.gui import mods_check
    from stalker_gamma_linux.gui.windows.views.mods import ModsView

    view = ModsView(target=tmp_path)
    assert view.header.action_button is not None
    assert view.header.action_button.get_label() == "CHECK"
    # Four "—" before the first check.
    assert [label.get_label() for label in view._counter_values] == ["—"] * 4

    view._apply_report(_demo_integrity_report(tmp_path), 2)

    assert [label.get_label() for label in view._counter_values] == ["84,210", "1", "1", "1"]
    # One row per differing file: modified, missing, added.
    assert len(_children(view._findings_box)) == 3
    assert view._repair_card.get_visible()
    assert view._repair_text.get_label() == mods_check.repair_idle_text(2)

    # The repair button steps into the inline confirmation, then back out.
    repair = _find_button(view, mods_check.repair_button_label(2))
    assert repair is not None
    repair.emit("clicked")
    assert "card-confirm" in view._repair_card.get_css_classes()
    assert view._repair_text.get_label() == mods_check.repair_confirm_text(2)
    assert _find_button(view, "Confirm") is not None
    cancel = _find_button(view, "Cancel")
    assert cancel is not None
    cancel.emit("clicked")
    assert "card-confirm" not in view._repair_card.get_css_classes()
    assert view._repair_text.get_label() == mods_check.repair_idle_text(2)


def test_mods_check_button_runs_verify_off_the_thread(tmp_path: Path, monkeypatch) -> None:
    """The header button drives one `run_verify` pass: CHECKING… while the
    worker runs, CHECK AGAIN after, and the full-rehash checkbox reaches the
    call as `full_scan` (T23 slice 6)."""
    import threading

    from stalker_gamma_linux.gui.windows.views import mods as module
    from stalker_gamma_linux.gui.windows.views.mods import ModsView

    calls: list[dict] = []
    release = threading.Event()

    def fake_run_verify(_target: Path, **kwargs: object) -> int:
        calls.append(kwargs)
        release.wait(timeout=10)
        return 0

    monkeypatch.setattr(module.integrity, "run_verify", fake_run_verify)
    view = ModsView(target=tmp_path)
    button = view.header.action_button
    assert button is not None

    view._full_rehash.set_active(True)
    button.emit("clicked")
    assert button.get_label() == "CHECKING…"
    assert not button.get_sensitive()
    release.set()
    assert view._task is not None
    view._task.join(timeout=5)
    assert view._panel is not None
    view._panel._on_poll()
    assert button.get_label() == "CHECK AGAIN"
    assert button.get_sensitive()
    assert calls[-1]["full_scan"] is True
    assert calls[-1]["repair_damaged"] is False


def test_mods_first_check_says_the_reference_was_recorded(tmp_path: Path, monkeypatch) -> None:
    """The very first pass only records the reference: no report reaches the
    view, so the counters stay "—" and the verdict line must say why."""
    from stalker_gamma_linux.gui.windows.views import mods as module
    from stalker_gamma_linux.gui.windows.views.mods import ModsView

    def fake_run_verify(_target: Path, **kwargs: object) -> int:
        reporter = kwargs["reporter"]
        reporter.success("Reference recorded: 84210 files. Run the check again.")  # type: ignore[attr-defined]
        return 0

    monkeypatch.setattr(module.integrity, "run_verify", fake_run_verify)
    view = ModsView(target=tmp_path)
    button = view.header.action_button
    assert button is not None
    button.emit("clicked")
    assert view._task is not None
    view._task.join(timeout=5)
    assert view._panel is not None
    view._panel._on_poll()

    assert [label.get_label() for label in view._counter_values] == ["—"] * 4
    assert view._verdict_label.get_visible()
    assert "Reference recorded" in view._verdict_label.get_label()


def test_mods_repair_card_runs_verify_with_repair(tmp_path: Path, monkeypatch) -> None:
    """Confirming the repair card runs `run_verify(repair_damaged=True)`; the
    card ends in the done state (T23 slice 6)."""
    from stalker_gamma_linux.gui import mods_check
    from stalker_gamma_linux.gui.windows.views import mods as module
    from stalker_gamma_linux.gui.windows.views.mods import ModsView

    calls: list[dict] = []

    def fake_run_verify(_target: Path, **kwargs: object) -> int:
        calls.append(kwargs)
        return 0

    monkeypatch.setattr(module.integrity, "run_verify", fake_run_verify)
    view = ModsView(target=tmp_path)
    view._apply_report(_demo_integrity_report(tmp_path), 2)

    repair = _find_button(view, mods_check.repair_button_label(2))
    assert repair is not None
    repair.emit("clicked")
    confirm = _find_button(view, "Confirm")
    assert confirm is not None
    confirm.emit("clicked")

    assert calls[-1]["repair_damaged"] is True
    assert view._task is not None
    view._task.join(timeout=5)
    assert view._panel is not None
    view._panel._on_poll()
    assert "card-done" in view._repair_card.get_css_classes()
    assert view._repair_text.get_label() == mods_check.repair_done_text()


def test_crash_banner_starts_hidden(window) -> None:  # type: ignore[no-untyped-def]
    """The banner waits for a session whose post-mortem finds a problem:
    before any play, nothing crash-related may be on screen."""
    assert not window._play_view._crash_banner.get_visible()


def test_crash_report_view_draws_verdict_trace_and_suspects(tmp_path: Path) -> None:
    """The v3 CRASH REPORT view (T23 slice 8): `_apply` is what the analysis
    thread hands back; called directly here, without the worker thread."""
    from stalker_gamma_linux.gui import crash
    from stalker_gamma_linux.gui.windows.views.crash_report import CrashReportView
    from stalker_gamma_linux.postmortem.attribution import Attribution, Suspect
    from stalker_gamma_linux.postmortem.outcome import SessionEnd, SessionOutcome
    from stalker_gamma_linux.postmortem.result import Finding, Postmortem

    suspects = (
        Suspect(
            mod="Ballistics overhaul",
            relative="Ballistics overhaul/gamedata/scripts/grok_bo.script",
            reference="grok_bo.script",
        ),
        Suspect(
            mod="Weapon tweaks patch",
            relative="Weapon tweaks patch/gamedata/scripts/grok_bo.script",
            reference="grok_bo.script",
        ),
    )
    postmortem = Postmortem(
        finding=Finding.ENGINE_CRASH,
        root=tmp_path,
        session=SessionEnd(
            outcome=SessionOutcome.ENGINE_CRASH,
            excerpt=("FATAL ERROR", "stack trace:"),
        ),
        attribution=Attribution(suspects=suspects),
    )

    view = CrashReportView(target=tmp_path)
    view._apply(0, postmortem)

    assert not view._status.get_visible()
    assert view._results.get_visible()
    verdict_card, section = _children(view._results)
    # The card carries the verdict tone (ENGINE_CRASH → error) and its title.
    assert "verdict-card" in verdict_card.get_css_classes()
    assert "tone-error" in verdict_card.get_css_classes()
    card = crash.verdict(postmortem)
    title, _sentence, *_rest = _children(verdict_card)
    assert title.get_label() == card.title
    # The section: trace scroller first, suspects column second — one circle
    # per suspect, the first one coloured (the mod to disable first), then the
    # footnote.
    trace_scroller, suspects_column = _children(section)
    assert "console" in trace_scroller.get_css_classes()
    rows = _children(suspects_column)
    assert len(rows) == len(suspects) + 1  # circles + footnote
    circles = [child for child in _children(rows[0]) if "suspect-circle" in child.get_css_classes()]
    assert circles and "suspect-circle-first" in circles[0].get_css_classes()


def test_update_view_runs_off_the_thread_and_reports_the_merge(tmp_path: Path, monkeypatch) -> None:
    """The v3 UPDATE view (T23 slice 8): the header button drives one
    `run_update` pass — UPDATING… while the worker runs, UP TO DATE after,
    and the merge report rows come from the outcome `on_merge` hands back."""
    from stalker_gamma_linux import orchestrator
    from stalker_gamma_linux.gui import update_view
    from stalker_gamma_linux.gui.windows.views.update import UpdateView
    from stalker_gamma_linux.mo2.modlist_merge import MergeOutcome
    from stalker_gamma_linux.updates import UpdateCheck, UpdateStatus

    outcome = MergeOutcome(merged=True, reactivated=2, reinserted=1, removed_upstream=3)
    labels = orchestrator.update_phase_labels(merge_modlist=True)

    def fake_run_update(
        _target: Path,
        *,
        reporter: object,
        cancel_event: object,
        merge_modlist: bool,
        on_merge: object,
    ) -> int:
        for position, label in enumerate(labels, start=1):
            reporter.step(f"{position}/{len(labels)}", label)  # type: ignore[attr-defined]
        on_merge(outcome)  # type: ignore[operator]
        return 0

    monkeypatch.setattr(orchestrator, "run_update", fake_run_update)

    view = UpdateView(target=tmp_path)
    view.set_update_check(
        UpdateCheck(
            status=UpdateStatus.AVAILABLE,
            detail="",
            local_version="920",
            upstream_version="921",
        )
    )
    button = view.header.action_button
    assert button is not None
    assert button.get_label() == "UPDATE NOW"
    assert button.get_sensitive()
    assert view._keep_changes.get_active()

    button.emit("clicked")
    assert button.get_label() == "UPDATING…"
    assert not button.get_sensitive()
    assert not view._keep_changes.get_sensitive()

    assert view._task is not None
    view._task.join(timeout=10)
    # The worker handed the merge outcome back through `GLib.idle_add`: the
    # test owns the main loop here, so drain it the way GTK would.
    from gi.repository import GLib

    context = GLib.MainContext.default()
    while context.pending():
        context.iteration(False)
    assert view._panel is not None
    view._panel._on_poll()

    assert button.get_label() == "UP TO DATE"
    assert not button.get_sensitive()
    assert view._keep_changes.get_sensitive()
    assert view._merge_box.get_visible()
    assert len(_children(view._merge_box)) == len(update_view.merge_report_rows(outcome))


def _stored_backup(tmp_path: Path, *, explicit: bool) -> None:
    """A real backup under `tmp_path`, so the view reads real manifests."""
    from stalker_gamma_linux.backups import create

    profile = tmp_path / "gamma" / "profiles" / "G.A.M.M.A"
    profile.mkdir(parents=True, exist_ok=True)
    (profile / "modlist.txt").write_text("+MonMod\n", encoding="utf-8")
    create.create_backup(tmp_path, explicit=explicit)


def test_backups_view_lists_rows_with_kind_and_restore(tmp_path: Path) -> None:
    """The v3 BACKUPS view (T23 slice 6): one row per manifest, kind from the
    manifest ("Yours" lime, "Automatic" faint), and the Restore outline button."""
    from stalker_gamma_linux.gui.windows.views.backups import BackupsView

    _stored_backup(tmp_path, explicit=True)
    _stored_backup(tmp_path, explicit=False)

    view = BackupsView(target=tmp_path)
    assert view.header.action_button is not None
    assert view.header.action_button.get_label() == "BACK UP NOW"

    rows = _children(view._list_box)
    assert len(rows) == 2
    assert _find_button(view, "Restore") is not None


def test_backups_view_restore_expands_the_dry_run_confirmation(tmp_path: Path) -> None:
    """Restore opens the inline confirmation built from the plan, with the
    Cancel / Confirm restore pair; Cancel closes it again (T23 slice 6)."""
    from stalker_gamma_linux.gui.windows.views.backups import BackupsView

    _stored_backup(tmp_path, explicit=True)

    view = BackupsView(target=tmp_path)
    restore = _find_button(view, "Restore")
    assert restore is not None
    restore.emit("clicked")

    text = _collect_labels(view._list_box)
    assert any("Replaces profiles" in label and "saved first" in label for label in text)
    assert _find_button(view, "Confirm restore") is not None

    cancel = _find_button(view, "Cancel")
    assert cancel is not None
    cancel.emit("clicked")
    assert _find_button(view, "Confirm restore") is None


def test_backups_view_refuses_restore_while_the_prefix_is_held(tmp_path: Path, monkeypatch) -> None:
    """A held prefix draws the blood-border box with no confirm button — the
    guard `run_restore` would apply, drawn before the click (T23 slice 6)."""
    from stalker_gamma_linux.gui.windows.views import backups as module
    from stalker_gamma_linux.gui.windows.views.backups import BackupsView
    from stalker_gamma_linux.prefix.session import ProcessHold

    _stored_backup(tmp_path, explicit=True)
    monkeypatch.setattr(
        module,
        "prefix_in_use",
        lambda _paths: ProcessHold(pid=123, name="x.x86_64", what_to_close="the game"),
    )

    view = BackupsView(target=tmp_path)
    restore = _find_button(view, "Restore")
    assert restore is not None
    restore.emit("clicked")

    assert _find_button(view, "Confirm restore") is None
    assert any("Close the game first" in label for label in _collect_labels(view._list_box))


def test_backups_view_writes_the_backup_off_the_thread(tmp_path: Path, monkeypatch) -> None:
    """The header button drives one `run_backup`: Writing… while the worker
    runs, BACK UP NOW after, and the lime strip names the folder (T23 slice 6)."""
    from stalker_gamma_linux.gui.windows.views import backups as module
    from stalker_gamma_linux.gui.windows.views.backups import BackupsView

    calls: list[dict] = []

    def fake_run_backup(_target: Path, **kwargs: object) -> int:
        calls.append(kwargs)
        return 0

    monkeypatch.setattr(module.backups, "run_backup", fake_run_backup)
    view = BackupsView(target=tmp_path)
    button = view.header.action_button
    assert button is not None

    button.emit("clicked")
    assert button.get_label() == "Writing…"
    assert not button.get_sensitive()
    assert view._task is not None
    view._task.join(timeout=5)
    assert view._panel is not None
    view._panel._on_poll()

    assert calls[-1]["reporter"] is not None
    assert button.get_label() == "BACK UP NOW"
    assert button.get_sensitive()
    # The strip is visible and names the folder the backup landed in.
    assert view._toast_strip.get_visible()
    assert "backups" in view._toast_label.get_label()


def test_vue_progression_pipeline() -> None:
    from stalker_gamma_linux.gui.windows.progress_view import ProgressPage

    page = ProgressPage(
        title="Installation",
        task=BackgroundTask(lambda _events, _cancel: 0),
        cancellable=True,
        on_finished=lambda _code: None,
        phase_labels=("Anomaly", "Modpack"),
    )

    assert not page._panel.banner.get_visible()


def test_vue_progression_affiche_le_bandeau_derreur() -> None:
    """Le remède doit sortir de la console, c'est tout l'objet du bandeau."""
    from stalker_gamma_linux.gui.windows.progress_view import ProgressPage

    page = ProgressPage(
        title="Installation",
        task=BackgroundTask(lambda _events, _cancel: 1),
        cancellable=True,
        on_finished=lambda _code: None,
        phase_labels=("Anomaly",),
    )

    page._panel._show_error("libunrar manquant", "sudo dnf install unrar")

    assert page._panel.banner.get_visible()
    assert "libunrar" in page._panel._error_title.get_label()
    assert "dnf" in page._panel._error_hint.get_label()
    # Pas d'URL dans ce remède : le bouton « Ouvrir la page » reste caché.
    assert not page._panel._error_open.get_visible()


def test_vue_progression_propose_douvrir_lurl_du_remede() -> None:
    """Mur ModDB : le remède commence par « ouvre cette page » — un clic, pas une recopie."""
    from stalker_gamma_linux.gui.windows.progress_view import ProgressPage

    page = ProgressPage(
        title="Installation",
        task=BackgroundTask(lambda _events, _cancel: 1),
        cancellable=True,
        on_finished=lambda _code: None,
    )

    page._panel._show_error(
        "gamma-launcher full-install a échoué",
        "ouvre https://www.moddb.com/mods/stalker-anomaly/addons/boomsticks puis dépose le fichier",
    )

    assert page._panel._error_open.get_visible()
    assert page._panel._error_url == "https://www.moddb.com/mods/stalker-anomaly/addons/boomsticks"


def test_vue_progression_session_sans_timeline() -> None:
    """Mode « jouer / MO2 » : pas de labels, donc barre en pulsation."""
    from stalker_gamma_linux.gui.windows.progress_view import ProgressPage

    page = ProgressPage(
        title="Lancement",
        task=BackgroundTask(lambda _events, _cancel: 0),
        cancellable=False,
        on_finished=lambda _code: None,
    )

    assert page._timeline is None


def test_settings_carries_uninstall_and_about(window) -> None:  # type: ignore[no-untyped-def]
    """Uninstall and About left the window actions: the SETTINGS view carries them."""
    assert window.lookup_action("uninstall") is None
    assert window.lookup_action("show-about") is None
    assert window.lookup_action("show-preferences") is None
    labels = _collect_labels(window._settings_view)
    assert "Uninstall…" in labels
    assert "About" in labels


def test_lancer_le_jeu_est_annulable() -> None:
    """`play` était `cancellable=False` : MO2 qui ne rend pas la main = fenêtre à tuer."""
    import inspect

    from stalker_gamma_linux.mo2 import session

    for name in ("run_play", "run_mo2"):
        assert "cancel_event" in inspect.signature(getattr(session, name)).parameters


def test_import_adopte_une_install_et_bascule_la_cible(window, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """L'import doit être atteignable sans terminal — c'est tout son intérêt."""
    from stalker_gamma_linux import adopt, state

    source = tmp_path / "gog" / "STALKER GAMMA"
    for name, marker in (("Anomaly", adopt.ANOMALY_MARKER), ("GAMMA", adopt.MO2_MARKER)):
        (source / name).mkdir(parents=True)
        (source / name / marker).write_text("", encoding="utf-8")
    target = tmp_path / "adopted"

    adoption = adopt.plan(adopt.discover(source), target)
    window._install_view._on_import_confirmed(None, "import", adoption)

    assert window._preferences.install_path == target
    assert state.load_state(target).gamma
    assert (target / "anomaly").is_symlink()


def test_import_annule_ne_touche_a_rien(window, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from stalker_gamma_linux import adopt, state

    source = tmp_path / "src"
    for name, marker in (("Anomaly", adopt.ANOMALY_MARKER), ("GAMMA", adopt.MO2_MARKER)):
        (source / name).mkdir(parents=True)
        (source / name / marker).write_text("", encoding="utf-8")
    target = tmp_path / "adopted"

    adoption = adopt.plan(adopt.discover(source), target)
    window._install_view._on_import_confirmed(None, "cancel", adoption)

    assert not target.exists()
    assert not state.load_state(target).gamma


# -- console : réactivité pendant les rafales, mémoire bornée ----------------
#
# Ces tests gardent le mécanisme réutilisable (`gui.windows.task_panel`) :
# budget par tick, plafond du tampon, suivi du bas — utilisé par la page
# progression héritée ET par la vue d'installation v3.


def test_console_does_not_wrap_lines() -> None:
    """Engine lines are long; mid-token wrapping made them unreadable and
    uncopyable. The scroller scrolls horizontally instead (design §2)."""
    panel = _task_panel(_blocked_task())

    assert panel._log_view.get_wrap_mode() == Gtk.WrapMode.NONE


def test_console_ne_defile_quune_fois_par_tick() -> None:
    """Le `scroll_to_mark` par ligne forçait GTK à revalider la géométrie à chaque insertion."""
    panel = _task_panel(_blocked_task())

    panel._append_log("une ligne")
    # Défilement seulement demandé : c'est `_on_poll` qui le consomme, après le drainage.
    assert panel._scroll_pending

    panel._on_poll()

    assert not panel._scroll_pending


def test_console_recale_la_vue_sur_le_bas() -> None:
    """GTK révise la hauteur du tampon après coup : sans recalage, la console décroche.

    Mesuré sur une fenêtre réelle : le seul `scroll_to_mark` laissait la console
    des dizaines de lignes au-dessus de la dernière, `upper` continuant de
    grandir après le défilement.
    """
    panel = _task_panel(_blocked_task())
    adjustment = Gtk.Adjustment(value=0, lower=0, upper=1000, page_size=100)

    panel._pin_console_to_bottom(adjustment)

    assert adjustment.get_value() == 900


def test_console_ne_defile_pas_quand_tout_tient_dans_la_vue() -> None:
    """Le cas dégénéré qui vidait la console à l'écran alors que le tampon était plein.

    Quand le journal est plus court que la fenêtre, il n'y a rien à faire
    défiler : `upper == page_size`. Forcer une valeur laissait la *vue* décalée
    sous son propre contenu (ajustement à 0, vue affichée à partir de 96 px),
    et la console paraissait vide.
    """
    panel = _task_panel(_blocked_task())
    adjustment = Gtk.Adjustment(value=0, lower=0, upper=200, page_size=200)

    panel._pin_console_to_bottom(adjustment)

    assert adjustment.get_value() == 0


def test_console_respecte_le_budget_par_tick() -> None:
    """Une rafale ne doit pas monopoliser la boucle principale : le clic « Annuler » doit passer."""
    from stalker_gamma_linux.gui.windows import task_panel

    task = _blocked_task()
    panel = _task_panel(task)
    _burst(task, 10_000)

    panel._on_poll()

    # Toute la queue est sortie (c'est gratuit), mais un seul budget est rendu.
    assert task.events.empty()
    assert len(panel._backlog) == 10_000 - task_panel._POLL_EVENT_BUDGET


def test_console_encaisse_dix_mille_evenements_sans_rien_perdre() -> None:
    """10 000 événements : tampon sous le plafond, et pas un événement perdu en route."""
    from stalker_gamma_linux.gui.windows import task_panel

    task = _blocked_task()
    panel = _task_panel(task)

    rendered: list[str] = []
    append = panel._append_log

    def spy(message: str) -> None:
        rendered.append(message)
        append(message)

    panel._append_log = spy  # type: ignore[method-assign]

    _burst(task, 10_000)
    ticks = 0
    while panel._backlog or not task.events.empty():
        panel._on_poll()
        ticks += 1
        assert ticks <= 10_000, "le drainage n'avance pas"

    assert len(rendered) == 10_000
    assert rendered[0] == "ligne 0"
    assert rendered[-1] == "ligne 9999"
    # Étalé sur plusieurs tours de boucle, pas rendu d'un bloc.
    assert ticks == 10_000 // task_panel._POLL_EVENT_BUDGET
    assert (
        panel._log_buffer.get_line_count()
        <= task_panel._LOG_MAX_LINES + task_panel._LOG_TRIM_CHUNK + 1
    )
    # La console suit toujours la fin : la dernière ligne est bien dans le tampon.
    start, end = panel._log_buffer.get_bounds()
    assert "ligne 9999" in panel._log_buffer.get_text(start, end, False)


def test_fin_de_tache_pas_coincee_derriere_une_rafale() -> None:
    """`DoneEvent` derrière 10 000 lignes : traité au tick où il arrive, pas 50 ticks plus tard."""
    from stalker_gamma_linux.gui.windows import task_panel

    codes: list[int] = []
    task = _blocked_task()
    panel = _task_panel(task, on_finished=codes.append)
    lines = 0
    append = panel._append_log

    def spy(message: str) -> None:
        nonlocal lines
        lines += 1
        append(message)

    panel._append_log = spy  # type: ignore[method-assign]

    _burst(task, 10_000)
    task.events.put(DoneEvent(0))

    assert panel._on_poll() is False
    assert panel.finished
    assert codes == [0]
    assert not panel._backlog
    # Soldé sans réinsérer les 10 000 lignes : seules celles qui survivent au
    # plafond sont écrites, les autres seraient supprimées dans la foulée.
    assert lines <= task_panel._LOG_MAX_LINES
    start, end = panel._log_buffer.get_bounds()
    text = panel._log_buffer.get_text(start, end, False)
    assert "ligne 9999" in text
    assert "ligne 0\n" not in text


def test_le_remede_survit_a_une_rafale_qui_le_precede() -> None:
    """L'`error` enfouie sous la rafale porte le remède : son état doit être replié, pas sauté."""
    task = _blocked_task()
    panel = _task_panel(task)
    task.events.put(ReporterEvent("error", "libunrar manquant", hint="sudo dnf install unrar"))
    _burst(task, 10_000)
    task.events.put(DoneEvent(1))

    panel._on_poll()

    assert panel.banner.get_visible()
    assert "libunrar" in panel._error_title.get_label()
