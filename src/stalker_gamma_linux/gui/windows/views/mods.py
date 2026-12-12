"""The MODS view (T23 slice 6, design §4): integrity check and repair card.

The check is `integrity.run_verify` — the function the CLI's `verify` command
calls — run in a `BackgroundTask`, because hashing ~84k files takes minutes.
The view decides nothing: counters, finding rows and the repair-card texts
come from the pure `gui.mods_check`, the report arrives through `run_verify`'s
`on_report` callback, and the repair promise is `build_repair_plan`'s own
split (mods the player added are never in it).

The repair card is a state machine (idle → confirm → running → done); the
business side is `run_verify(repair_damaged=True)`.
"""

from __future__ import annotations

import queue
import threading
from pathlib import Path
from typing import Literal

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import GLib, Gtk, Pango  # noqa: E402

from stalker_gamma_linux import integrity  # noqa: E402
from stalker_gamma_linux.gui import mods_check  # noqa: E402
from stalker_gamma_linux.gui.navigation import Screen  # noqa: E402
from stalker_gamma_linux.gui.windows.task_panel import TaskPanel  # noqa: E402
from stalker_gamma_linux.gui.windows.widgets import (  # noqa: E402
    ContentPage,
    Lamp,
    apply_tone,
)
from stalker_gamma_linux.gui.worker import (  # noqa: E402
    BackgroundTask,
    QueueReporter,
    ReporterEvent,
    WorkerEvent,
)
from stalker_gamma_linux.i18n import _  # noqa: E402
from stalker_gamma_linux.mo2.paths import Mo2Paths  # noqa: E402

_RepairState = Literal["idle", "confirm", "running", "done"]


def _clear(container: Gtk.Box) -> None:
    """Remove every child of `container` (the findings list is rebuilt wholesale)."""
    child = container.get_first_child()
    while child is not None:
        container.remove(child)
        child = container.get_first_child()


class ModsView(ContentPage):
    """Check counters, finding rows and the repair card of the MODS screen."""

    def __init__(self, *, target: Path) -> None:
        super().__init__(Screen.MODS, action_label=_("CHECK"), on_action=self._on_check)
        self._target = target
        # Set when the window tears the view down: a late `idle_add` from the
        # worker thread must not touch destroyed widgets.
        self._disposed = False
        self._task: BackgroundTask | None = None
        self._panel: TaskPanel | None = None
        self._busy = False
        # The run currently in flight is a repair (not a plain check).
        self._repairing = False
        # How many mods `verify --repair` would touch, from the last report.
        self._repairable = 0
        self._repair_state: _RepairState = "idle"
        # A pass that ends without a report (the very first one only records
        # the reference) must still say what it did: its last verdict line.
        self._got_report = False
        self._last_verdict = ""

        self.connect("destroy", self._on_view_destroy)

        self._banner_slot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.append(self._banner_slot)

        counter_grid, self._counter_values = self._build_counters()
        self.append(counter_grid)

        self.append(self._build_options_row())

        self._verdict_label = Gtk.Label(label="", xalign=0, wrap=True)
        self._verdict_label.add_css_class("dim-label")
        self._verdict_label.set_visible(False)
        self.append(self._verdict_label)

        self._gauge = Gtk.ProgressBar()
        self._gauge.add_css_class("gauge")
        self._gauge.set_visible(False)
        self.append(self._gauge)

        self._results_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        self._results_box.set_visible(False)
        self.append(self._results_box)

        self._findings_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._results_box.append(self._findings_box)

        self._repair_card = self._build_repair_card()
        self._results_box.append(self._repair_card)

    def _on_view_destroy(self, *_args: object) -> None:
        self._disposed = True
        if self._panel is not None:
            self._panel.stop()

    # -- layout ------------------------------------------------------------------

    def _build_counters(self) -> tuple[Gtk.Grid, list[Gtk.Label]]:
        """The four counter cards; only their values change between passes."""
        grid = Gtk.Grid(column_homogeneous=True, column_spacing=14)
        values: list[Gtk.Label] = []
        for column, cell in enumerate(mods_check.counters(None)):
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            card.add_css_class("card")
            card.add_css_class("card-compact")
            value = Gtk.Label(label=cell.value, xalign=0)
            value.add_css_class("counter-value")
            caption = Gtk.Label(label=cell.label, xalign=0)
            caption.add_css_class("row-detail")
            card.append(value)
            card.append(caption)
            grid.attach(card, column, 0, 1, 1)
            values.append(value)
        return grid, values

    def _build_options_row(self) -> Gtk.Widget:
        """The full-rehash checkbox, with the scanning line on its right."""
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self._full_rehash = Gtk.CheckButton(label=_("Full rehash (slower, catches bit rot)"))
        row.append(self._full_rehash)
        self._progress_label = Gtk.Label(
            label="", xalign=1, hexpand=True, ellipsize=Pango.EllipsizeMode.END
        )
        self._progress_label.add_css_class("path-label")
        self._progress_label.add_css_class("dim-label")
        self._progress_label.set_visible(False)
        row.append(self._progress_label)
        return row

    def _build_repair_card(self) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        card.add_css_class("card")
        card.add_css_class("card-compact")
        card.add_css_class("repair-card")
        card.set_visible(False)
        self._repair_text = Gtk.Label(label="", xalign=0, wrap=True, hexpand=True)
        self._repair_buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self._repair_buttons.set_valign(Gtk.Align.CENTER)
        card.append(self._repair_text)
        card.append(self._repair_buttons)
        return card

    def _build_finding_row(self, row: mods_check.FindingRow) -> Gtk.Widget:
        """One 50px row: kind lamp + label, the file (mono, ellipsized), its mod."""
        line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        line.add_css_class("row")
        line.add_css_class("finding-row")

        kind = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        kind.append(Lamp(row.kind.tone))
        kind_label = Gtk.Label(label=row.kind.label, xalign=0)
        kind_label.add_css_class("finding-kind")
        apply_tone(kind_label, row.kind.tone)
        kind.append(kind_label)
        line.append(kind)

        path = Gtk.Label(label=row.path, xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END)
        path.add_css_class("path-label")
        line.append(path)

        mod = Gtk.Label(label=row.mod_label, xalign=0, ellipsize=Pango.EllipsizeMode.END)
        mod.add_css_class("dim-label")
        mod.add_css_class("finding-mod")
        line.append(mod)
        return line

    # -- the check ----------------------------------------------------------------

    def _on_check(self) -> None:
        if self._busy:
            return
        self._start_run(repair=False)

    def _start_run(self, *, repair: bool) -> None:
        """One `run_verify` pass, off the GTK thread: plain check or repair."""
        # Read the checkbox on the GTK thread: the worker must not touch widgets.
        full_scan = self._full_rehash.get_active()
        self._busy = True
        self._repairing = repair
        if repair:
            self._repair_state = "running"
            self._render_repair_card()
        self._set_running_widgets(True)
        self._progress_label.set_label("")
        self._got_report = False
        self._last_verdict = ""
        self._verdict_label.set_visible(False)

        def worker(events: queue.Queue[WorkerEvent], cancel_event: threading.Event) -> int:
            return integrity.run_verify(
                self._target,
                repair_damaged=repair,
                full_scan=full_scan,
                reporter=QueueReporter(events),
                cancel_event=cancel_event,
                on_report=self._report_from_worker,
            )

        self._task = BackgroundTask(worker)
        self._panel = TaskPanel(
            task=self._task, on_state=self._on_event, on_finished=self._on_finished
        )
        # The design has no console on this screen: the banner slot takes the
        # panel's error banner only, the console widget stays unparented.
        _clear(self._banner_slot)
        self._banner_slot.append(self._panel.banner)
        self._task.start()
        self._panel.begin()

    def _set_running_widgets(self, running: bool) -> None:
        action = self.header.action_button
        if action is not None:
            action.set_label(_("CHECKING…") if running else _("CHECK AGAIN"))
            action.set_sensitive(not running)
        self._gauge.set_visible(running)
        self._progress_label.set_visible(running)
        if running:
            # No total is known from the progress events (files only), so the
            # bar pulses instead of filling — the message line carries the detail.
            self._gauge.pulse()

    def _report_from_worker(self, report: integrity.IntegrityReport) -> None:
        """Worker thread: decide the repair count, then hand both to the GTK thread.

        `upstream_mod_names` reads the modpack definition off disk — the same
        split `build_repair_plan` applies on the CLI side. Without it nothing
        can be told apart from the player's own additions, so a missing
        definition promises no repair at all.
        """
        try:
            upstream = integrity.upstream_mod_names(Mo2Paths.under(self._target).instance)
        except (integrity.IntegrityError, OSError):
            upstream = frozenset()
        count = mods_check.repairable_count(report, upstream=upstream)
        GLib.idle_add(self._apply_report, report, count)

    def _apply_report(self, report: integrity.IntegrityReport, repairable: int) -> bool:
        """GTK thread: counters, finding rows and the repair card of one pass."""
        if self._disposed:
            return False
        self._repairable = repairable
        self._got_report = True
        for value, cell in zip(self._counter_values, mods_check.counters(report), strict=True):
            value.set_label(cell.value)
            apply_tone(value, cell.tone)

        _clear(self._findings_box)
        for row in mods_check.finding_rows(report):
            self._findings_box.append(self._build_finding_row(row))

        if self._repair_state == "running":
            # The card keeps its "Repairing…" state until the run ends.
            pass
        elif self._repair_state == "done":
            if repairable > 0:
                # Damaged again: the done card steps back to the idle one.
                self._repair_state = "idle"
        else:
            self._repair_state = "idle"
        self._render_repair_card()

        self._results_box.set_visible(
            self._findings_box.get_first_child() is not None or self._repair_card.get_visible()
        )
        return False

    def _on_event(self, event: ReporterEvent) -> None:
        if event.kind == "progress":
            self._progress_label.set_label(event.message.strip())
        elif event.kind in ("success", "warn"):
            self._last_verdict = event.message.strip()

    def _on_finished(self, exit_code: int) -> None:
        self._busy = False
        self._set_running_widgets(False)
        if not self._got_report and exit_code == 0 and self._last_verdict:
            # First pass: the reference was recorded, nothing was compared, so
            # the counters stay empty; this line says why and what to do next.
            self._verdict_label.set_label(self._last_verdict)
            self._verdict_label.set_visible(True)
        if self._repairing:
            self._repairing = False
            self._repair_state = "done" if exit_code == 0 else "idle"
            self._render_repair_card()

    # -- the repair card ----------------------------------------------------------

    def _enter_confirm(self) -> None:
        self._repair_state = "confirm"
        self._render_repair_card()

    def _leave_confirm(self) -> None:
        self._repair_state = "idle"
        self._render_repair_card()

    def _render_repair_card(self) -> None:
        state = self._repair_state
        count = self._repairable
        self._repair_card.set_visible(state == "done" or count > 0)

        for border in ("card-confirm", "card-done"):
            self._repair_card.remove_css_class(border)
        if state == "confirm":
            self._repair_card.add_css_class("card-confirm")
        elif state == "done":
            self._repair_card.add_css_class("card-done")

        texts = {
            "idle": mods_check.repair_idle_text(count),
            "confirm": mods_check.repair_confirm_text(count),
            "running": mods_check.repair_running_text(),
            "done": mods_check.repair_done_text(),
        }
        self._repair_text.set_label(texts[state])

        _clear(self._repair_buttons)
        if state == "idle":
            button = Gtk.Button(label=mods_check.repair_button_label(count))
            button.add_css_class("btn-primary")
            button.connect("clicked", lambda *_: self._enter_confirm())
            self._repair_buttons.append(button)
        elif state == "confirm":
            cancel = Gtk.Button(label=_("Cancel"))
            cancel.add_css_class("btn-outline")
            cancel.connect("clicked", lambda *_: self._leave_confirm())
            confirm = Gtk.Button(label=_("Confirm"))
            confirm.add_css_class("btn-primary")
            confirm.connect("clicked", lambda *_: self._start_run(repair=True))
            self._repair_buttons.append(cancel)
            self._repair_buttons.append(confirm)
