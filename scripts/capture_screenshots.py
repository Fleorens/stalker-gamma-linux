#!/usr/bin/env python3
"""Regenerate the screenshots in `docs/screenshots/`.

Why a script: these images are the first thing someone discovers the
repository by, and they go stale at the first interface change. Redoing them
by hand means cropping several captures, with a personal install path printed
in clear inside.

What the script does instead:

- it installs a disposable **demo environment** (XDG redirected to a
  temporary folder, a fictitious install under `/home/stalker/Games/GAMMA`),
  so no capture publishes a real path;
- it builds each screen for real, then renders it **offscreen** via
  `Gtk.WidgetPaintable` + `Gsk.CairoRenderer` — no system capture tool, so
  the result is the same under KDE, GNOME or on a CI runner.

The window still has to be *presented* for the duration of the render: GTK
does not allocate or draw anything until a widget is mapped. So it appears
for a fraction of a second per capture, without decorations.

Two capture sets:

- French (default): nine captures with French names, the INSTALL view shown
  twice (fresh state and running state).
- English (`--language en`): one capture per view, named after the view
  (`play.png`, `install.png`, `diagnostic.png`, ...).

Usage: python scripts/capture_screenshots.py [output] [--language fr|en] [--size WIDTHxHEIGHT]
"""

from __future__ import annotations

import argparse
import os
import tempfile
import time
from pathlib import Path

# Avant tout import de `gi` : mêmes choix que `gui/launch.py` (rendu logiciel)
# et que les tests (isolation XDG). Sans ça, le script écrirait dans la vraie
# configuration de l'utilisateur et afficherait sa vraie install.
os.environ.setdefault("GSK_RENDERER", "cairo")
_SANDBOX = tempfile.mkdtemp(prefix="sgl-screenshots-")
for _variable in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME"):
    os.environ[_variable] = str(Path(_SANDBOX) / _variable.lower())

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gsk", "4.0")

from gi.repository import Adw, GLib, Gsk, Gtk  # noqa: E402

DEMO_ROOT = Path("/home/stalker/Games/GAMMA")
DEMO_MODS = 728
DEMO_ACTIVE_MODS = 579
# Capture size; overridden by --size (WIDTHxHEIGHT) on the command line.
SIZE = (1280, 800)
_MAP_TIMEOUT_SECONDS = 5.0
_SETTLE_ITERATIONS = 400
# A mapped window can still snapshot empty under offscreen rendering; retrying
# with more pumping settles it (observed: ~50% of runs needed a retry).
_SNAPSHOT_ATTEMPTS = 5


def _pump(iterations: int) -> None:
    """Laisse GTK avancer : mise en page, style, dessin."""
    context = GLib.MainContext.default()
    for _ in range(iterations):
        context.iteration(False)
        time.sleep(0.002)


def _capture(window: Gtk.Window, destination: Path) -> None:
    """Présente la fenêtre, attend qu'elle soit dessinée, en écrit le rendu."""
    window.set_default_size(*SIZE)
    window.set_decorated(False)
    window.present()

    deadline = time.monotonic() + _MAP_TIMEOUT_SECONDS
    while time.monotonic() < deadline and not window.get_mapped():
        _pump(1)

    # The window reports as mapped before its draw tree is fully ready: the
    # snapshot can come back empty. Pump and re-snapshot until something is
    # drawn, then render.
    node = None
    for _attempt in range(_SNAPSHOT_ATTEMPTS):
        _pump(_SETTLE_ITERATIONS)
        paintable = Gtk.WidgetPaintable.new(window)
        snapshot = Gtk.Snapshot()
        paintable.snapshot(snapshot, *SIZE)
        node = snapshot.to_node()
        if node is not None:
            break
    if node is None:
        raise RuntimeError(f"rien à rendre pour {destination.name}")

    renderer = Gsk.CairoRenderer.new()
    renderer.realize(None)
    texture = renderer.render_texture(node, None)
    texture.save_to_png(str(destination))
    renderer.unrealize()
    window.destroy()
    _pump(30)
    print(f"écrit : {destination}")


def _install_demo_state() -> None:
    """Une install fictive, complète et crédible — jamais celle de la machine."""
    from stalker_gamma_linux import state
    from stalker_gamma_linux.gui import prefs

    for step in state.STEPS:
        state.mark_done(DEMO_ROOT, step)
    prefs.save_preferences(prefs.Preferences(install_path=DEMO_ROOT))


def _application() -> Adw.Application:
    from stalker_gamma_linux.gui import theme

    Adw.init()
    theme.install_theme()
    application = Adw.Application(application_id="org.stalkergammalinux.Screenshots")
    # `register` émet `startup` : sans lui, chaque fenêtre créée ici déclenche
    # un Gtk-CRITICAL (« windows must be added after startup »).
    application.register(None)
    return application


def _demo_window(app: Adw.Application):  # type: ignore[no-untyped-def]
    """Main window whose probe shows the demonstration install."""
    from stalker_gamma_linux import updates
    from stalker_gamma_linux.gui import space, stats, summary
    from stalker_gamma_linux.gui.windows.main_window import MainWindow
    from stalker_gamma_linux.gui.windows.startup_probe import ProbeResult

    window = MainWindow(application=app)
    # The real probe runs on a thread and would read this machine's disk.
    # Invalidate it (the same guard the window uses when the user changes the
    # disk mid-probe), then push what the demonstration install would have
    # produced: prefix ready, modpack up to date — the complete status list.
    window._probe.invalidate()
    window._apply_probe(
        ProbeResult(
            env_summary=summary.SystemSummary(blocking=()),
            space_report=space.SpaceReport(free_bytes=493 * 1024**3, verdict=space.SpaceVerdict.OK),
            install_stats=stats.InstallStats(
                mod_count=DEMO_MODS, active_mod_count=DEMO_ACTIVE_MODS, version="0.7.0"
            ),
            update_check=updates.UpdateCheck(updates.UpdateStatus.UP_TO_DATE),
            prefix_ready=True,
        )
    )
    return window


def _demo_space_patches() -> None:
    """Serve the install view a properly sized machine and a plausible volume list.

    The demonstration target does not exist on this machine, and the real
    `/proc/mounts` of the machine running the script says nothing about the
    user's disks: both are patched at module level, which is what the view
    reads at refresh time.
    """
    from stalker_gamma_linux.gui import space

    space.assess = lambda _target: space.SpaceReport(  # type: ignore[assignment]
        free_bytes=493 * 1024**3, verdict=space.SpaceVerdict.OK
    )
    space.candidate_volumes = lambda **_kwargs: (  # type: ignore[assignment]
        space.Volume(mount=Path("/"), free_bytes=493 * 1024**3, verdict=space.SpaceVerdict.OK),
        space.Volume(
            mount=Path("/mnt/games"), free_bytes=931 * 1024**3, verdict=space.SpaceVerdict.OK
        ),
    )


def _home(app: Adw.Application, destination: Path) -> None:
    _capture(_demo_window(app), destination)


def _pre_install(app: Adw.Application, destination: Path) -> None:
    """Target state of the INSTALL view: the two cards, fresh install."""
    from stalker_gamma_linux import state
    from stalker_gamma_linux.gui import prefs
    from stalker_gamma_linux.gui.navigation import Screen

    _demo_space_patches()
    window = _demo_window(app)
    view = window._install_view
    # A fresh install: nothing done yet, both options off — the capture shows
    # the card as a first-time user meets it.
    view.show_state(prefs.Preferences(install_path=DEMO_ROOT), state.InstallState())
    # The prerequisites probe runs on a thread (and would read this machine);
    # its result is discarded by the generation guard, so apply the
    # "all present" outcome directly instead.
    view._probe_generation += 1
    view._apply_prerequisites(view._probe_generation, ())
    # Plain `show_screen`, not `_on_navigate`: navigating would start the real
    # probe thread, whose result could land during the capture.
    window._shell.show_screen(Screen.INSTALL)
    _capture(window, destination)


def _progress(app: Adw.Application, destination: Path) -> None:
    """Running state of the INSTALL view: mid-install, phases and console."""
    import queue
    import threading

    from stalker_gamma_linux.gui import jobs
    from stalker_gamma_linux.gui.navigation import Screen
    from stalker_gamma_linux.gui.worker import WorkerEvent

    def blocked(_events: queue.Queue[WorkerEvent], cancel: threading.Event) -> int:
        cancel.wait(timeout=30)
        return 0

    window = _demo_window(app)
    job = jobs.Job(
        title="Installation",
        run=blocked,
        cancellable=True,
        phase_labels=jobs.install_phase_labels(shortcut=False, steam=False),
    )
    window._start_install_job(job)
    view = window._install_view
    task, panel = view._task, view._panel
    if task is None or panel is None:
        raise RuntimeError("the install view did not start the task")
    for event in _DEMO_PROGRESS:
        task.events.put(event)
    for _ in range(4):
        panel._on_poll()
    window._shell.show_screen(Screen.INSTALL)
    _capture(window, destination)
    task.cancel()


def _doctor(app: Adw.Application, destination: Path) -> None:
    from stalker_gamma_linux import doctor
    from stalker_gamma_linux.gui.navigation import Screen
    from stalker_gamma_linux.gui.windows.main_window import MainWindow

    window = MainWindow(application=app)
    window._on_navigate(Screen.DIAGNOSTIC)
    view = window._shell._views[Screen.DIAGNOSTIC]
    # La collecte réelle tourne dans un thread et n'aboutirait pas sans boucle
    # GTK : on la joue ici, sur la machine courante. Si le thread aboutit
    # pendant la capture, il re-rend le même rapport — sans effet.
    view._apply_report(view._generation, doctor.build_full_report(DEMO_ROOT), 0)
    _capture(window, destination)


def _mods(app: Adw.Application, destination: Path) -> None:
    """The MODS view after a check: counters, finding rows and the repair card.

    The demonstration root holds no real mods, so the report the view would get
    from `run_verify`'s `on_report` is fabricated here and pushed through the
    same callback the worker thread uses (`_apply_report`).
    """
    from stalker_gamma_linux.gui.navigation import Screen
    from stalker_gamma_linux.integrity.report import IntegrityReport

    window = _demo_window(app)
    view = window._shell._views[Screen.MODS]
    report = IntegrityReport(
        mods_dir=DEMO_ROOT / "gamma" / "mods",
        changed=(
            "312- Weapon Balance/gamedata/configs/items/weapons/w_ak74.ltx",
            "214- Ballistics/gamedata/scripts/grok_bo.script",
        ),
        removed=("187- UI Overhaul/gamedata/textures/ui/ui_actor_hint_wnd.dds",),
        added=("My Tweaks/configs/my_tweaks/trader_prices.ltx",),
        scanned_files=84210,
    )
    view._apply_report(report, 2)
    # Post-check state: the header button reads CHECK AGAIN, the bar is hidden.
    view._set_running_widgets(False)
    window._shell.show_screen(Screen.MODS)
    _capture(window, destination)


def _demo_backups_patches() -> None:
    """Serve the BACKUPS view a plausible list of stored backups.

    The demonstration root holds no backups; the listing is fabricated at
    module level (the same trick as `_demo_space_patches`), which is what the
    view reads at refresh time.
    """
    from datetime import datetime

    from stalker_gamma_linux import backups
    from stalker_gamma_linux.backups import BackupSet, Manifest, ManifestEntry, StoredBackup

    def stored(identifier: str, when: datetime, explicit: bool, total: int) -> StoredBackup:
        # Split the size across the three sets so the manifest looks real.
        profiles = total // 2
        saves = total // 4
        overwrite = total - profiles - saves
        entries = (
            ManifestEntry(BackupSet.PROFILES, "profiles", "gamma/profiles", 40, profiles),
            ManifestEntry(BackupSet.SAVES, "saves", "gamma/saves", 14, saves),
            ManifestEntry(BackupSet.OVERWRITE, "overwrite", "gamma/overwrite", 20, overwrite),
        )
        return StoredBackup(
            DEMO_ROOT / "backups" / identifier,
            Manifest(identifier, when, entries, explicit=explicit),
        )

    mib = 1024**2
    listing = backups.Listing(
        backups=(
            stored("profiles-20261210-214700", datetime(2026, 12, 10, 21, 47), False, 412 * mib),
            stored("profiles-20261204-190200", datetime(2026, 12, 4, 19, 2), True, 398 * mib),
            stored("profiles-20261128-231500", datetime(2026, 11, 28, 23, 15), False, 377 * mib),
            stored("profiles-20261114-220800", datetime(2026, 11, 14, 22, 8), True, 340 * mib),
        )
    )
    backups.list_backups = lambda _root: listing  # type: ignore[assignment]


def _backups(app: Adw.Application, destination: Path) -> None:
    """The BACKUPS view: the list of stored backups, newest first."""
    from stalker_gamma_linux.gui.navigation import Screen

    _demo_backups_patches()
    window = _demo_window(app)
    window._shell.show_screen(Screen.BACKUPS)
    _capture(window, destination)


def _demo_crash_postmortem():
    """A believable crashed session for the CRASH REPORT capture.

    The real case the attribution was measured on: the engine names a visual,
    two mods provide the file named in the trace — suspects, not proof.
    """
    from stalker_gamma_linux.postmortem.attribution import Attribution, Suspect
    from stalker_gamma_linux.postmortem.outcome import SessionEnd, SessionOutcome
    from stalker_gamma_linux.postmortem.result import Finding, Postmortem

    reference = "actors\\stalker_nebo\\stalker_nebo3_exohead"
    return Postmortem(
        finding=Finding.ENGINE_CRASH,
        root=DEMO_ROOT,
        session=SessionEnd(
            outcome=SessionOutcome.ENGINE_CRASH,
            excerpt=(
                "! error in stalker [sim_default_csky_2], profile [dick_…] with visual",
                f"[{reference}]",
                "FATAL ERROR",
                "stack trace:",
            ),
        ),
        attribution=Attribution(
            suspects=(
                Suspect(
                    mod="29- Dux's Innemurable Characters Kit - DuxFortis",
                    relative=(
                        "29- Dux's Innemurable Characters Kit - DuxFortis/"
                        "gamedata/meshes/actors/stalker_nebo/stalker_nebo3_exohead.ogf"
                    ),
                    reference=reference,
                ),
                Suspect(
                    mod="31- Fixed Vanilla Models and Textures",
                    relative=(
                        "31- Fixed Vanilla Models and Textures/"
                        "gamedata/meshes/actors/stalker_nebo/stalker_nebo3_exohead.ogf"
                    ),
                    reference=reference,
                ),
            )
        ),
    )


def _crash(app: Adw.Application, destination: Path) -> None:
    """The CRASH REPORT view: verdict card, trace excerpt and the suspects.

    The demonstration root holds no game logs, so the analysis the view runs
    on "map" is fabricated at module level (the same trick as the space and
    backups patches): `build_postmortem` is what the view calls at refresh
    time, whatever triggers the refresh.
    """
    from stalker_gamma_linux.gui.navigation import Screen
    from stalker_gamma_linux.gui.windows.views import crash_report as module

    postmortem = _demo_crash_postmortem()
    module.build_postmortem = lambda _target: postmortem  # type: ignore[assignment]

    window = _demo_window(app)
    view = window._shell._views[Screen.CRASH_REPORT]
    # The "map" refresh only fires once the window is presented; run the
    # analysis now so the capture does not race the mapping. The present-time
    # refresh re-renders the same fabricated report — no effect.
    view.refresh()
    deadline = time.monotonic() + _MAP_TIMEOUT_SECONDS
    while time.monotonic() < deadline and not view._results.get_visible():
        _pump(1)
    window._shell.show_screen(Screen.CRASH_REPORT)
    _capture(window, destination)


def _update(app: Adw.Application, destination: Path) -> None:
    """The UPDATE view mid-run: step cards, console and the merge checkbox.

    The run itself blocks (the capture is a snapshot of a download in
    progress); the events it emits feed the timeline exactly as the worker's
    `QueueReporter` would.
    """
    from stalker_gamma_linux import orchestrator
    from stalker_gamma_linux.gui import phases
    from stalker_gamma_linux.gui.navigation import Screen
    from stalker_gamma_linux.updates import UpdateCheck, UpdateStatus

    def blocked(
        _target: Path,
        *,
        reporter: object,
        cancel_event: object,
        merge_modlist: bool,
        on_merge: object,
    ) -> int:
        labels = orchestrator.update_phase_labels(merge_modlist=merge_modlist)
        for position, label in enumerate(labels, start=1):
            if position > 2:
                break  # frozen mid-run: the first step done, the second running
            reporter.step(f"{position}/{len(labels)}", label)  # type: ignore[attr-defined]
        reporter.progress("téléchargement des archives ModDB 120/340")  # type: ignore[attr-defined]
        cancel_event.wait(timeout=30)  # type: ignore[attr-defined]
        return 0

    orchestrator.run_update = blocked  # type: ignore[assignment]

    window = _demo_window(app)
    view = window._update_view
    view.set_update_check(
        UpdateCheck(
            status=UpdateStatus.AVAILABLE,
            detail="",
            local_version="920",
            upstream_version="921",
        )
    )
    button = view.header.action_button
    if button is None:
        raise RuntimeError("the update view has no action button")
    button.emit("clicked")
    task, panel = view._task, view._panel
    if task is None or panel is None:
        raise RuntimeError("the update view did not start the task")
    # The worker emits its events on its own thread: poll until the timeline
    # shows the first phase done and the second running — then snapshot.
    deadline = time.monotonic() + _MAP_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        _pump(1)
        panel._on_poll()
        timeline = view._timeline
        if timeline is not None and any(
            phase.status is phases.PhaseStatus.RUNNING for phase in timeline.phases
        ):
            break
    window._shell.show_screen(Screen.UPDATE)
    _capture(window, destination)
    task.cancel()


def _settings(app: Adw.Application, destination: Path) -> None:
    """The SETTINGS view: the toggle rows, the play command, the kept settings.

    The command line is fabricated to show a representative state: GameMode on
    (the default, no flag), MangoHud and vkBasalt on — the two flags the
    console block can show. The window's own preferences carry the demo root.
    """
    from stalker_gamma_linux.environment.performance import Settings
    from stalker_gamma_linux.gui import prefs
    from stalker_gamma_linux.gui.navigation import Screen

    window = _demo_window(app)
    window._settings_view.show_state(
        prefs.Preferences(
            install_path=DEMO_ROOT,
            performance=Settings(mangohud=True, vkbasalt=True),
        )
    )
    window._shell.show_screen(Screen.SETTINGS)
    _capture(window, destination)


# The French set: nine captures with French names, the INSTALL view shown
# twice (fresh state and running state). Historic layout, kept as-is.
_FRENCH_CAPTURES = (
    ("accueil", _home),
    ("pre-installation", _pre_install),
    ("installation", _progress),
    ("diagnostic", _doctor),
    ("mods", _mods),
    ("backups", _backups),
    ("crash-report", _crash),
    ("update", _update),
    ("settings", _settings),
)

# The English set: one capture per view, named after the view (Screen names).
# INSTALL is captured in its fresh state — the first thing a user meets.
_ENGLISH_CAPTURES = (
    ("play", _home),
    ("install", _pre_install),
    ("diagnostic", _doctor),
    ("mods", _mods),
    ("backups", _backups),
    ("crash-report", _crash),
    ("update", _update),
    ("settings", _settings),
)


def main() -> int:
    global SIZE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "output",
        nargs="?",
        default=Path(__file__).resolve().parent.parent / "docs" / "screenshots",
        type=Path,
    )
    parser.add_argument("--language", default="fr", help="gettext locale for the captures")
    parser.add_argument(
        "--size",
        default="1280x800",
        help="capture size as WIDTHxHEIGHT, e.g. 1920x1080 (default 1280x800)",
    )
    arguments = parser.parse_args()
    # Every capture goes through `SIZE`, so one parse here covers the whole run.
    width, separator, height = arguments.size.partition("x")
    if not separator or not width.isdigit() or not height.isdigit():
        parser.error("--size must be WIDTHxHEIGHT, e.g. 1280x800")
    SIZE = (int(width), int(height))
    os.environ["LANGUAGE"] = arguments.language

    arguments.output.mkdir(parents=True, exist_ok=True)
    _install_demo_state()
    app = _application()

    captures = _ENGLISH_CAPTURES if arguments.language == "en" else _FRENCH_CAPTURES
    for name, render in captures:
        render(app, arguments.output / f"{name}.png")
    return 0


def _demo_progress() -> tuple[object, ...]:
    """Une installation crédible, figée au milieu de la deuxième étape."""
    from stalker_gamma_linux.gui.worker import ReporterEvent

    lines = (
        ReporterEvent("header", "Installation de S.T.A.L.K.E.R. G.A.M.M.A."),
        ReporterEvent("skip", "Anomaly (jeu de base)", index="1/5"),
        ReporterEvent("step", "Modpack G.A.M.M.A (mods + instance MO2)", index="2/5"),
    )
    downloads = tuple(
        ReporterEvent("progress", f"téléchargement des archives ModDB {count}/340")
        for count in (37, 74, 111, 148, 185)
    )
    return (
        *lines,
        *downloads,
        ReporterEvent("progress", "extraction : GAMMA_RC3/mods/185- Screen Space Shaders …"),
    )


if __name__ == "__main__":
    _DEMO_PROGRESS = _demo_progress()
    raise SystemExit(main())
