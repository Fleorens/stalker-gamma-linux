"""The INSTALL view: target state and running state (GUI v3 redesign, design §2).

Two pages in one stack:

- **target**: the two cards of the design — "Fresh install" (numbered steps,
  volume chips, space gauge with the 160 GiB tick, prerequisites, options,
  START INSTALL / RESUME INSTALL / NOT ENOUGH SPACE) and "Already on disk"
  (the import flow: folder picker → adoption plan → confirmation);
- **running**: one card with the percent, the bar, elapsed / remaining time,
  CANCEL (no Pause — the backend cannot pause), the phase list and the
  console. At 100%: "Done. Ready to play." and a PLAY button.

Display wiring only: every decision (labels, verdicts, thresholds, resumed
step) comes from `gui.install_view` and `gui.space`; the install itself runs
as a `gui.worker.BackgroundTask` whose events feed a `gui.windows.task_panel`.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio, GLib, Gtk, Pango  # noqa: E402

from stalker_gamma_linux import adopt, state  # noqa: E402
from stalker_gamma_linux.environment.models import Requirement  # noqa: E402
from stalker_gamma_linux.environment.report import build_report  # noqa: E402
from stalker_gamma_linux.exit_codes import CANCELLED_EXIT_CODE  # noqa: E402
from stalker_gamma_linux.gui import install_view, phases, prefs, space  # noqa: E402
from stalker_gamma_linux.gui.navigation import Screen  # noqa: E402
from stalker_gamma_linux.gui.tones import Tone  # noqa: E402
from stalker_gamma_linux.gui.windows.task_panel import TaskPanel  # noqa: E402
from stalker_gamma_linux.gui.windows.widgets import (  # noqa: E402
    BadgeState,
    ContentPage,
    Lamp,
    NumberBadge,
    apply_tone,
)
from stalker_gamma_linux.gui.worker import BackgroundTask, ReporterEvent  # noqa: E402
from stalker_gamma_linux.i18n import _  # noqa: E402
from stalker_gamma_linux.paths_safety import (  # noqa: E402
    UnsafeInstallTargetError,
    validate_install_target,
)

_CLOCK_INTERVAL_MS = 1000

# Phase status → badge state of the running card. Skipped and failed keep the
# neutral pending circle: the status text on the right carries the outcome
# (the design has no failed badge), and a failed run ends on the banner.
_PHASE_BADGE_STATE: dict[phases.PhaseStatus, BadgeState] = {
    phases.PhaseStatus.PENDING: "pending",
    phases.PhaseStatus.RUNNING: "running",
    phases.PhaseStatus.DONE: "done",
    phases.PhaseStatus.SKIPPED: "pending",
    phases.PhaseStatus.FAILED: "pending",
}


def _clear(container: Gtk.Box | Gtk.FlowBox) -> None:
    """Remove every child of `container` (the cards are rebuilt on state changes)."""
    child = container.get_first_child()
    while child is not None:
        sibling = child.get_next_sibling()
        container.remove(child)
        child = sibling


def _phase_status_text(status: phases.PhaseStatus) -> str:
    """The right-hand status word of a phase row; empty while running."""
    if status is phases.PhaseStatus.PENDING:
        return _("pending")
    if status is phases.PhaseStatus.DONE:
        return _("done")
    if status is phases.PhaseStatus.SKIPPED:
        return _("skipped")
    if status is phases.PhaseStatus.FAILED:
        return _("failed")
    return ""


class InstallView(ContentPage):
    """`on_start(prefs)` fires on START INSTALL; the window owns the task."""

    def __init__(
        self,
        *,
        on_start: Callable[[prefs.Preferences], None],
        on_path_chosen: Callable[[Path], None],
        on_adopted: Callable[[Path], None],
        on_show_diagnostic: Callable[[], None] | None = None,
        on_play: Callable[[], None],
        on_task_finished: Callable[[int], None],
    ) -> None:
        super().__init__(Screen.INSTALL)
        self._on_start = on_start
        self._on_path_chosen = on_path_chosen
        self._on_adopted = on_adopted
        self._on_show_diagnostic = on_show_diagnostic
        self._on_play = on_play
        self._on_task_finished = on_task_finished

        self._preferences = prefs.default_preferences()
        self._install_state = state.InstallState()

        # Prerequisites probe: a thread reading the machine, guarded by a
        # generation counter so a stale result can never overwrite a newer one.
        self._probe_generation = 0
        self._probe_target: Path | None = None
        self._probe_in_flight = False
        self._blockers: tuple[Requirement, ...] | None = None

        self._last_report: space.SpaceReport | None = None

        # Running state.
        self._task: BackgroundTask | None = None
        self._panel: TaskPanel | None = None
        self._timeline: phases.Timeline | None = None
        self._started_at: float | None = None
        self._clock_id = 0
        self._phase_widgets: list[tuple[NumberBadge, Gtk.Label, Gtk.Label, int]] = []

        self._stack = Gtk.Stack()
        self._stack.set_hexpand(True)
        self._stack.set_vexpand(True)
        self._stack.add_named(self._build_target_page(), "target")
        self._stack.add_named(self._build_running_page(), "running")
        self.append(self._stack)
        # Timers are process-global: when the window tears the view down,
        # disarm them so a late tick cannot touch destroyed widgets.
        self.connect("destroy", self._on_view_destroy)

    def _on_view_destroy(self, *_args: object) -> None:
        if self._clock_id:
            GLib.source_remove(self._clock_id)
            self._clock_id = 0
        if self._panel is not None:
            self._panel.stop()

    # -- target page ----------------------------------------------------------

    # The RECOMMENDED tag overhangs the fresh card's top edge by this much
    # (design: top:-13px); both cards keep the same top margin so their
    # borders stay aligned despite the tag.
    _TAG_OVERHANG = 13

    def _build_target_page(self) -> Gtk.Widget:
        columns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=20)
        columns.set_homogeneous(True)
        columns.set_margin_bottom(26)
        columns.set_margin_start(26)
        columns.set_margin_end(26)
        columns.append(self._build_fresh_column())
        columns.append(self._build_import_card())
        return columns

    def _build_fresh_column(self) -> Gtk.Widget:
        """The fresh card wrapped so the tag can straddle its top edge.

        The card itself clips its own overflow, so a tag inside it cannot
        overhang. The overlay is taller than the card by the overhang: the
        tag (aligned top-left of the overlay) sits half above the card's
        border, the card half below — the design's straddle, and both cards
        keep the same top margin, so nothing pushes the left card lower.
        """
        card = self._build_fresh_card()
        card.set_margin_top(self._TAG_OVERHANG)
        column = Gtk.Overlay()
        column.set_child(card)

        tag = Gtk.Label(label=_("RECOMMENDED"), xalign=0)
        tag.add_css_class("tag-recommended")
        tag.set_halign(Gtk.Align.START)
        tag.set_valign(Gtk.Align.START)
        tag.set_margin_start(24)
        column.add_overlay(tag)
        column.set_valign(Gtk.Align.START)
        return column

    def _build_fresh_card(self) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        card.add_css_class("card")
        card.add_css_class("card-recommended")

        title = Gtk.Label(label=_("FRESH INSTALL"), xalign=0)
        title.add_css_class("card-title")
        card.append(title)

        steps = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self._step_badges: list[NumberBadge] = []
        for number, label in enumerate(install_view.plan_step_labels(), start=1):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            badge = NumberBadge(tinted=True)
            badge.set_state("pending", number)
            name = Gtk.Label(label=label, xalign=0, wrap=True)
            name.set_hexpand(True)
            name.set_valign(Gtk.Align.CENTER)
            row.append(badge)
            row.append(name)
            steps.append(row)
            self._step_badges.append(badge)
        card.append(steps)

        self._interrupted_label = Gtk.Label(label="", xalign=0, wrap=True)
        self._interrupted_label.set_visible(False)
        card.append(self._interrupted_label)

        section = Gtk.Label(label=_("Install to"), xalign=0)
        section.add_css_class("section-label")
        card.append(section)

        self._chips = Gtk.FlowBox()
        self._chips.set_selection_mode(Gtk.SelectionMode.NONE)
        self._chips.set_max_children_per_line(60)
        self._chips.set_homogeneous(False)
        self._chips.set_row_spacing(8)
        self._chips.set_column_spacing(8)
        self._chips.set_halign(Gtk.Align.START)
        card.append(self._chips)

        # The path row carries only the path and the free-space verdict (the
        # design's "path ↔ verdict" row); the picker used to sit in the same
        # row and squeezed the middle-ellipsized path down to "/… A".
        path_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self._path_label = Gtk.Label(label="", xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE)
        self._path_label.add_css_class("path-label")
        self._path_label.set_hexpand(True)
        self._verdict_label = Gtk.Label(label="", xalign=1)
        self._verdict_label.set_valign(Gtk.Align.CENTER)
        path_row.append(self._path_label)
        path_row.append(self._verdict_label)
        card.append(path_row)

        choose_button = Gtk.Button(label=_("Choose another directory"))
        choose_button.add_css_class("btn-outline")
        choose_button.set_halign(Gtk.Align.START)
        choose_button.connect("clicked", self._on_choose_target_clicked)
        card.append(choose_button)

        gauge_overlay = Gtk.Overlay()
        self._gauge = Gtk.ProgressBar()
        self._gauge.add_css_class("gauge")
        self._gauge.set_fraction(0.0)
        self._gauge_tick = Gtk.Box()
        self._gauge_tick.add_css_class("gauge-tick")
        self._gauge_tick.set_halign(Gtk.Align.START)
        self._gauge_tick.set_valign(Gtk.Align.FILL)
        gauge_overlay.set_child(self._gauge)
        gauge_overlay.add_overlay(self._gauge_tick)
        # The tick sits at the 160 GiB minimum on the free/RECOMMENDED scale;
        # its position follows the gauge's allocated width.
        self._gauge.connect("notify::width", self._position_gauge_tick)
        card.append(gauge_overlay)

        caption = Gtk.Label(label=install_view.space_caption(), xalign=0, wrap=True)
        caption.add_css_class("dim-label")
        card.append(caption)

        prereq_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self._prereq_lamp = Lamp(Tone.MUTED)
        self._prereq_label = Gtk.Label(label=_("Checking…"), xalign=0, wrap=True)
        self._prereq_label.set_hexpand(True)
        self._diagnostic_button = Gtk.Button(label=_("Diagnostic"))
        self._diagnostic_button.add_css_class("flat")
        self._diagnostic_button.add_css_class("text-link")
        self._diagnostic_button.set_valign(Gtk.Align.CENTER)
        self._diagnostic_button.set_visible(False)
        self._diagnostic_button.connect("clicked", self._on_show_diagnostic_clicked)
        prereq_row.append(self._prereq_lamp)
        prereq_row.append(self._prereq_label)
        prereq_row.append(self._diagnostic_button)
        card.append(prereq_row)

        self._prereq_note = Gtk.Label(
            label=_("Install them before starting — the install cannot succeed without them."),
            xalign=0,
            wrap=True,
        )
        self._prereq_note.add_css_class("dim-label")
        self._prereq_note.set_visible(False)
        card.append(self._prereq_note)

        self._shortcut_switch = self._option_row(
            card,
            _("« Play directly » menu entry"),
            _("In addition to the launcher (already in your menu)"),
        )
        self._steam_switch = self._option_row(
            card,
            _("Add to the Steam library"),
            _(
                "Entry + artwork, for Gaming Mode and the Steam Deck. "
                "Steam must be closed when the install reaches that step."
            ),
        )

        self._start_button = Gtk.Button(label=_("START INSTALL"))
        self._start_button.add_css_class("btn-primary")
        self._start_button.set_size_request(-1, 54)
        self._start_button.set_sensitive(False)
        self._start_button.connect("clicked", self._on_start_clicked)
        card.append(self._start_button)
        return card

    def _option_row(self, card: Gtk.Box, title: str, subtitle: str) -> Gtk.Switch:
        """An option row (title, subtitle, toggle); returns its switch."""
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        texts.set_hexpand(True)
        title_label = Gtk.Label(label=title, xalign=0, wrap=True)
        title_label.add_css_class("row-title")
        subtitle_label = Gtk.Label(label=subtitle, xalign=0, wrap=True)
        subtitle_label.add_css_class("row-detail")
        texts.append(title_label)
        texts.append(subtitle_label)
        switch = Gtk.Switch()
        switch.add_css_class("toggle")
        switch.set_valign(Gtk.Align.CENTER)
        switch.set_halign(Gtk.Align.END)
        switch.connect("notify::active", self._on_options_changed)
        row.append(texts)
        row.append(switch)
        card.append(row)
        return switch

    def _build_import_card(self) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        card.add_css_class("card")
        # Same top margin as the fresh card (inside its overlay): the two
        # borders stay aligned, and neither card stretches to the window
        # bottom (design: the grid is `align-items:start`).
        card.set_margin_top(self._TAG_OVERHANG)
        card.set_valign(Gtk.Align.START)

        title = Gtk.Label(label=_("ALREADY ON DISK"), xalign=0)
        title.add_css_class("card-title")
        card.append(title)

        steps = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for number, label in enumerate(install_view.import_step_labels(), start=1):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            badge = NumberBadge()
            badge.set_state("pending", number)
            name = Gtk.Label(label=label, xalign=0, wrap=True)
            name.set_hexpand(True)
            name.set_valign(Gtk.Align.CENTER)
            row.append(badge)
            row.append(name)
            steps.append(row)
        card.append(steps)

        note = Gtk.Label(
            label=_(
                "Nothing is copied: Anomaly and Mod Organizer 2 are linked where they "
                "already are, and only the missing steps run."
            ),
            xalign=0,
            wrap=True,
        )
        note.add_css_class("dim-label")
        card.append(note)

        # No spacer: the button follows the note right away (prototype), so
        # at 1060x720 the card and its button are visible without scrolling.
        choose_folder = Gtk.Button(label=_("CHOOSE FOLDER"))
        choose_folder.add_css_class("btn-outline")
        choose_folder.set_size_request(-1, 46)
        choose_folder.connect("clicked", self._on_choose_folder_clicked)
        card.append(choose_folder)
        return card

    # -- target refresh ---------------------------------------------------------

    def show_state(self, preferences: prefs.Preferences, install_state: state.InstallState) -> None:
        """Push the current preferences and persisted install state into the card."""
        self._preferences = preferences
        self._install_state = install_state
        self._shortcut_switch.set_active(preferences.create_direct_shortcut)
        self._steam_switch.set_active(preferences.add_to_steam)
        self._refresh_target()

    def show_target_page(self) -> None:
        """Show the target page (called when navigation lands here mid-idle)."""
        self._stack.set_visible_child_name("target")

    def _refresh_target(self) -> None:
        target = self._preferences.install_path
        self._path_label.set_label(str(target))
        report = space.assess(target)
        self._last_report = report
        self._verdict_label.set_label(install_view.verdict_label(report))
        apply_tone(self._verdict_label, install_view.verdict_tone(report.verdict))
        self._gauge.set_fraction(space.gauge_fraction(report))
        apply_tone(self._gauge, install_view.verdict_tone(report.verdict))
        self._position_gauge_tick()
        self._rebuild_chips()
        self._refresh_plan()

    def _refresh_plan(self) -> None:
        shortcut = self._shortcut_switch.get_active()
        steam = self._steam_switch.get_active()
        for index, (badge, done) in enumerate(
            zip(
                self._step_badges,
                install_view.plan_step_states(self._install_state, shortcut=shortcut, steam=steam),
                strict=True,
            ),
            start=1,
        ):
            badge.set_state("done" if done else "pending", index)

        planned = state.planned_steps(shortcut=shortcut, steam=steam)
        interrupted = install_view.interrupted_step(self._install_state, planned=planned)
        if interrupted is None:
            self._interrupted_label.set_visible(False)
        else:
            self._interrupted_label.set_label(install_view.interrupted_note(interrupted))
            apply_tone(self._interrupted_label, Tone.WARN)
            self._interrupted_label.set_visible(True)

        insufficient = self._last_report is not None and (
            self._last_report.verdict is space.SpaceVerdict.INSUFFICIENT
        )
        self._start_button.set_label(
            install_view.start_button_label(insufficient=insufficient, interrupted=interrupted)
        )
        self._update_start_sensitivity()

    def _update_start_sensitivity(self) -> None:
        """START stays dead until space is workable and prerequisites are clear.

        Same rule as the old install dialog: an unknown verdict does not block
        (the install itself re-checks), but a blocking prerequisite does.
        """
        space_ok = self._last_report is not None and (
            self._last_report.verdict is not space.SpaceVerdict.INSUFFICIENT
        )
        self._start_button.set_sensitive(space_ok and self._blockers == ())

    def _rebuild_chips(self) -> None:
        _clear(self._chips)
        target = self._preferences.install_path
        for volume in space.candidate_volumes():
            button = Gtk.Button()
            button.add_css_class("volume-chip")
            if target == volume.mount or target.is_relative_to(volume.mount):
                button.add_css_class("active")
            child = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            lamp = Lamp(install_view.verdict_tone(volume.verdict))
            child.append(lamp)
            child.append(Gtk.Label(label=str(volume.mount)))
            button.set_child(child)
            button.connect("clicked", self._on_chip_clicked, volume.mount)
            self._chips.append(button)

    def _position_gauge_tick(self, *_args: object) -> None:
        self._gauge_tick.set_margin_start(int(space.tick_fraction() * self._gauge.get_width()))

    def _on_chip_clicked(self, _button: Gtk.Button, mount: Path) -> None:
        chosen = install_view.install_path_for_volume(mount, self._preferences.install_path)
        if chosen != self._preferences.install_path:
            self._set_install_path(chosen)

    def _set_install_path(self, chosen: Path) -> None:
        try:
            chosen = validate_install_target(chosen)
        except UnsafeInstallTargetError as error:
            self._alert(_("Unusable directory"), str(error))
            return
        self._preferences = self._preferences.with_install_path(chosen)
        self._refresh_target()
        self._on_path_chosen(chosen)
        self._start_prerequisites_probe()

    def _on_options_changed(self, _switch: Gtk.Switch, *_args: object) -> None:
        self._refresh_plan()

    def _on_start_clicked(self, _button: Gtk.Button) -> None:
        updated = self._preferences.with_create_direct_shortcut(
            self._shortcut_switch.get_active()
        ).with_add_to_steam(self._steam_switch.get_active())
        prefs.save_preferences(updated)
        self._on_start(updated)

    # -- prerequisites probe ------------------------------------------------------

    def ensure_prerequisites_probe(self) -> None:
        """Probe once per target; called when navigation lands on INSTALL."""
        if self._probe_in_flight:
            return
        if self._blockers is not None and self._probe_target == self._preferences.install_path:
            return
        self._start_prerequisites_probe()

    def _start_prerequisites_probe(self) -> None:
        self._probe_generation += 1
        generation = self._probe_generation
        target = self._preferences.install_path
        self._probe_target = target
        self._probe_in_flight = True
        self._blockers = None
        self._prereq_lamp.set_tone(Tone.MUTED)
        self._prereq_lamp.set_blinking(True)
        self._prereq_label.set_label(_("Checking…"))
        self._prereq_note.set_visible(False)
        self._diagnostic_button.set_visible(False)
        self._update_start_sensitivity()

        def probe() -> None:
            blockers = build_report(target).install_blockers
            GLib.idle_add(self._apply_prerequisites, generation, blockers)

        threading.Thread(target=probe, daemon=True).start()

    def _apply_prerequisites(self, generation: int, blockers: tuple[Requirement, ...]) -> bool:
        if generation != self._probe_generation:
            return False
        self._probe_in_flight = False
        self._blockers = blockers
        if blockers:
            self._prereq_lamp.set_tone(Tone.ERROR)
            self._prereq_lamp.set_blinking(False)
            names = ", ".join(requirement.name for requirement in blockers)
            self._prereq_label.set_label(names)
            self._prereq_note.set_visible(True)
            self._diagnostic_button.set_visible(self._on_show_diagnostic is not None)
        else:
            self._prereq_lamp.set_tone(Tone.OK)
            self._prereq_lamp.set_blinking(False)
            self._prereq_label.set_label(_("All present"))
        self._update_start_sensitivity()
        return False

    def _on_show_diagnostic_clicked(self, _button: Gtk.Button) -> None:
        if self._on_show_diagnostic is not None:
            self._on_show_diagnostic()

    # -- folder pickers -----------------------------------------------------------

    def _dialog_parent(self) -> Gtk.Window | None:
        root = self.get_root()
        return root if isinstance(root, Gtk.Window) else None

    def _on_choose_target_clicked(self, _button: Gtk.Button) -> None:
        dialog = Gtk.FileDialog(
            title=_("Choose the install directory"),
            initial_folder=Gio.File.new_for_path(str(self._preferences.install_path)),
            modal=True,
        )
        dialog.select_folder(self._dialog_parent(), None, self._on_target_selected)

    def _on_target_selected(
        self, dialog: Gtk.FileDialog, result: Gio.AsyncResult, *_args: object
    ) -> None:
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error:
            return
        if folder is None or folder.get_path() is None:
            return
        self._set_install_path(Path(str(folder.get_path())))

    def _on_choose_folder_clicked(self, _button: Gtk.Button) -> None:
        dialog = Gtk.FileDialog(title=_("Choose the folder holding your GAMMA install"), modal=True)
        dialog.select_folder(self._dialog_parent(), None, self._on_import_folder_selected)

    def _on_import_folder_selected(
        self, dialog: Gtk.FileDialog, result: Gio.AsyncResult, *_args: object
    ) -> None:
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error:
            return
        if folder is None or folder.get_path() is None:
            return
        self._preview_adoption(Path(str(folder.get_path())))

    # -- import flow ---------------------------------------------------------------

    def _preview_adoption(self, source: Path) -> None:
        try:
            adoption = adopt.plan(adopt.discover(source))
        except adopt.AdoptionError:
            self._alert(
                _("Nothing to import"),
                _("The folder holds neither Anomaly nor Mod Organizer 2."),
            )
            return
        dialog = Adw.AlertDialog(
            heading=_("Import this install?"), body=adopt.format_plan(adoption)
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("import", _("Import"))
        dialog.set_response_appearance("import", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("import")
        dialog.set_close_response("cancel")
        dialog.connect("response", self._on_import_confirmed, adoption)
        dialog.present(self._dialog_parent())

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
        self._on_adopted(adoption.root)

    def _alert(self, heading: str, body: str) -> None:
        dialog = Adw.AlertDialog(heading=heading, body=body)
        dialog.add_response("ok", _("OK"))
        dialog.set_default_response("ok")
        dialog.present(self._dialog_parent())

    # -- running page ----------------------------------------------------------------

    def _build_running_page(self) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        card.add_css_class("card")
        card.set_margin_bottom(26)
        card.set_margin_start(26)
        card.set_margin_end(26)
        card.set_vexpand(True)

        headline = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        self._percent_label = Gtk.Label(label="0%", xalign=0)
        self._percent_label.add_css_class("big-number")
        self._percent_label.set_valign(Gtk.Align.CENTER)
        middle = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        middle.set_hexpand(True)
        middle.set_valign(Gtk.Align.CENTER)
        self._bar = Gtk.ProgressBar()
        self._bar.set_fraction(0.0)
        self._time_label = Gtk.Label(label="", xalign=0)
        self._time_label.add_css_class("elapsed")
        middle.append(self._bar)
        middle.append(self._time_label)
        self._cancel_button = Gtk.Button(label=_("CANCEL"))
        self._cancel_button.add_css_class("btn-outline")
        self._cancel_button.add_css_class("btn-danger-hover")
        self._cancel_button.set_valign(Gtk.Align.CENTER)
        self._cancel_button.connect("clicked", self._on_cancel_clicked)
        headline.append(self._percent_label)
        headline.append(middle)
        headline.append(self._cancel_button)
        card.append(headline)

        self._done_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self._done_row.set_visible(False)
        done_label = Gtk.Label(label=_("Done. Ready to play."), xalign=0)
        done_label.add_css_class("status-text")
        done_label.set_hexpand(True)
        self._play_button = Gtk.Button(label=_("PLAY"))
        self._play_button.add_css_class("btn-primary")
        self._play_button.set_size_request(-1, 46)
        self._play_button.set_visible(False)
        self._play_button.connect("clicked", lambda *_: self._on_play())
        self._done_row.append(done_label)
        self._done_row.append(self._play_button)
        card.append(self._done_row)

        self._banner_slot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card.append(self._banner_slot)

        columns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=20)
        columns.set_vexpand(True)
        self._phase_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._phase_list.set_valign(Gtk.Align.START)
        self._console_slot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._console_slot.set_hexpand(True)
        columns.append(self._phase_list)
        columns.append(self._console_slot)
        card.append(columns)
        return card

    def start_install(self, task: BackgroundTask, phase_labels: Sequence[str]) -> None:
        """Switch to the running page and drive `task` through a `TaskPanel`."""
        self._task = task
        self._started_at = time.monotonic()
        self._timeline = phases.Timeline.from_labels(tuple(phase_labels))
        self._panel = TaskPanel(
            task=task,
            console_min_height=300,
            on_state=self._on_task_state,
            on_state_batch=self._on_task_state_batch,
            on_finished=self._handle_task_end,
        )
        self._build_phase_rows(tuple(phase_labels))
        _clear(self._banner_slot)
        self._banner_slot.append(self._panel.banner)
        _clear(self._console_slot)
        self._console_slot.append(self._panel.console)

        self._percent_label.set_label("0%")
        self._bar.set_fraction(0.0)
        self._time_label.set_label(install_view.time_line(0.0, 0.0))
        self._cancel_button.set_visible(True)
        self._cancel_button.set_sensitive(True)
        self._done_row.set_visible(False)
        self._play_button.set_visible(False)
        self._stack.set_visible_child_name("running")
        self._render_running()

        task.start()
        self._panel.begin()
        self._clock_id = GLib.timeout_add(_CLOCK_INTERVAL_MS, self._on_clock)

    def _build_phase_rows(self, labels: tuple[str, ...]) -> None:
        _clear(self._phase_list)
        self._phase_widgets = []
        for number, label in enumerate(labels, start=1):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            badge = NumberBadge()
            badge.set_state("pending", number)
            texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            texts.set_hexpand(True)
            name = Gtk.Label(label=label, xalign=0, wrap=True)
            detail = Gtk.Label(label="", xalign=0, wrap=True)
            detail.add_css_class("phase-live")
            detail.set_visible(False)
            texts.append(name)
            texts.append(detail)
            status = Gtk.Label(label="", xalign=1)
            status.add_css_class("dim-label")
            status.set_valign(Gtk.Align.CENTER)
            row.append(badge)
            row.append(texts)
            row.append(status)
            self._phase_list.append(row)
            self._phase_widgets.append((badge, detail, status, number))

    def _render_running(self) -> None:
        timeline = self._timeline
        if timeline is None:
            return
        fraction = timeline.fraction
        self._bar.set_fraction(fraction)
        self._percent_label.set_label(f"{fraction:.0%}")
        for widgets, phase in zip(self._phase_widgets, timeline.phases, strict=True):
            badge, detail, status, number = widgets
            badge.set_state(_PHASE_BADGE_STATE[phase.status], number)
            if phase.detail is None:
                detail.set_visible(False)
            else:
                detail.set_label(phase.detail)
                detail.set_visible(True)
            text = _phase_status_text(phase.status)
            status.set_label(text)
            status.set_visible(bool(text))
            tone = Tone.ERROR if phase.status is phases.PhaseStatus.FAILED else Tone.NONE
            apply_tone(status, tone)

    def _on_task_state(self, event: ReporterEvent) -> None:
        # `Timeline` is immutable: `apply` returns a new timeline, never mutates.
        if self._timeline is not None:
            self._timeline = self._timeline.apply(event)
        self._render_running()

    def _on_task_state_batch(self, events: Sequence[ReporterEvent]) -> None:
        if self._timeline is not None:
            for event in events:
                self._timeline = self._timeline.apply(event)
        self._render_running()

    def _on_clock(self) -> bool:
        if self._started_at is None or self._timeline is None:
            return False
        elapsed = time.monotonic() - self._started_at
        self._time_label.set_label(install_view.time_line(elapsed, self._timeline.fraction))
        return True

    def _on_cancel_clicked(self, _button: Gtk.Button) -> None:
        # No pause (decided): cancelling stops the task; the next START INSTALL
        # resumes from the interrupted step.
        self._cancel_button.set_sensitive(False)
        if self._task is not None:
            self._task.cancel()

    def _handle_task_end(self, exit_code: int) -> None:
        if self._clock_id:
            GLib.source_remove(self._clock_id)
            self._clock_id = 0
        elapsed = time.monotonic() - self._started_at if self._started_at is not None else 0.0
        timeline = self._timeline
        if exit_code == 0:
            if timeline is not None:
                self._timeline = timeline.complete()
            self._render_running()
            self._percent_label.set_label("100%")
            self._bar.set_fraction(1.0)
            self._time_label.set_label(install_view.time_line(elapsed, 1.0))
            self._cancel_button.set_visible(False)
            self._done_row.set_visible(True)
            self._play_button.set_visible(True)
        elif exit_code == CANCELLED_EXIT_CODE:
            self._stack.set_visible_child_name("target")
        self._on_task_finished(exit_code)


__all__ = ["InstallView"]
