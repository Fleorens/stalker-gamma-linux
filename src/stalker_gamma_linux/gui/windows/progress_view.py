"""Progress page: phase timeline, real fraction, console, cancel.

Two renderings depending on the task:
- pipeline (install/update): `phase_labels` provided → step timeline with
  states (running/done/already-done/failed) and a deterministic progress bar,
  driven by the immutable model `gui.phases.Timeline`;
- session (play/MO2): no labels → pulsing bar, console only.

Pure GTK wiring above `gui.worker.BackgroundTask`: this module knows nothing
of the operations themselves, it renders the queue's events. The console, the
error banner and the draining/budget machinery live in `gui.windows.task_panel`
(`TaskPanel`), shared with the install view.

The page keeps what is specific to it: the headline (status, percent,
elapsed), the timeline, the cancel button and the pulse/clock timers.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, GLib, Gtk, Pango  # noqa: E402

from stalker_gamma_linux.exit_codes import CANCELLED_EXIT_CODE  # noqa: E402
from stalker_gamma_linux.gui import phases  # noqa: E402
from stalker_gamma_linux.gui.format import format_duration  # noqa: E402
from stalker_gamma_linux.gui.windows.task_panel import TaskPanel  # noqa: E402
from stalker_gamma_linux.gui.worker import BackgroundTask, ReporterEvent  # noqa: E402
from stalker_gamma_linux.i18n import _  # noqa: E402

_PULSE_INTERVAL_MS = 200
_CLOCK_INTERVAL_MS = 1000

# Geometry of the timeline rail: width of the icon column, and half the height
# of an icon — the rail stops at the centre of the extreme badges instead of
# overshooting at the top and bottom.
_RAIL_OFFSET = 9
_RAIL_INSET = 11

_STATUS_ICON = {
    phases.PhaseStatus.PENDING: "media-record-symbolic",
    # `object-select-symbolic`: the check always present in Adwaita —
    # `emblem-ok-symbolic` disappeared from recent themes ("broken icon" look).
    phases.PhaseStatus.DONE: "object-select-symbolic",
    phases.PhaseStatus.SKIPPED: "media-skip-forward-symbolic",
    phases.PhaseStatus.FAILED: "process-stop-symbolic",
}
_STATUS_CLASS = {
    phases.PhaseStatus.PENDING: "phase-pending",
    phases.PhaseStatus.RUNNING: "phase-running",
    phases.PhaseStatus.DONE: "phase-done",
    phases.PhaseStatus.SKIPPED: "phase-skipped",
    phases.PhaseStatus.FAILED: "phase-failed",
}


class _PhaseRow(Gtk.Box):
    """One timeline row: status icon, label, detail (single line, ellipsized)."""

    def __init__(self, label: str) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        # `Adw.Spinner` requires libadwaita 1.6, Ubuntu 24.04 has 1.5 — hence
        # the plain `Gtk.Spinner` (same reason in every v3 view).
        self._spinner = Gtk.Spinner(spinning=True)
        self._icon = Gtk.Image()
        self._stack = Gtk.Stack()
        self._stack.add_named(self._icon, "icon")
        self._stack.add_named(self._spinner, "spinner")
        self._stack.set_valign(Gtk.Align.START)
        # The badge is opaque: it is what "cuts" the vertical rail passing
        # behind, and gives the column its waymarked-path look.
        self._stack.add_css_class("phase-node")
        self.append(self._stack)

        self._label = Gtk.Label(label=label, xalign=0, wrap=True)
        self._detail = Gtk.Label(xalign=0, visible=False)
        self._detail.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self._detail.set_max_width_chars(56)
        self._detail.add_css_class("phase-detail")
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        texts.append(self._label)
        texts.append(self._detail)
        self.append(texts)

        self._status: phases.PhaseStatus | None = None
        self.show_phase(phases.Phase(label=label))

    def show_phase(self, phase: phases.Phase) -> None:
        if phase.status is not self._status:
            self._status = phase.status
            # On the whole row: the icon inherits the state colour that way
            # (the `.phase-detail` of the detail label, more specific, survives).
            for css_class in _STATUS_CLASS.values():
                self.remove_css_class(css_class)
            self.add_css_class(_STATUS_CLASS[phase.status])
            if phase.status is phases.PhaseStatus.RUNNING:
                self._stack.set_visible_child_name("spinner")
            else:
                self._stack.set_visible_child_name("icon")
                self._icon.set_from_icon_name(_STATUS_ICON[phase.status])
        suffix = _(" — already done") if phase.status is phases.PhaseStatus.SKIPPED else ""
        self._label.set_label(f"{phase.label}{suffix}")
        self._detail.set_visible(phase.detail is not None)
        if phase.detail is not None:
            self._detail.set_label(phase.detail)


class ProgressPage(Adw.NavigationPage):
    """Runs a `BackgroundTask` and shows its progress to the end.

    `on_finished(exit_code)` is called exactly once (success, failure or
    cancellation) — the main window uses it to refresh its status.
    """

    def __init__(
        self,
        *,
        title: str,
        task: BackgroundTask,
        cancellable: bool,
        on_finished: Callable[[int], None],
        phase_labels: Sequence[str] | None = None,
    ) -> None:
        self._task = task
        self._on_finished = on_finished
        self._finished = False
        self._started_at = time.monotonic()
        self._timeline = phases.Timeline.from_labels(tuple(phase_labels)) if phase_labels else None
        self._phase_rows: list[_PhaseRow] = []
        self._panel = TaskPanel(
            task=task,
            on_state=self._render_state,
            on_state_batch=self._render_state_batch,
            on_finished=self._handle_done,
        )

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        for side in ("top", "bottom", "start", "end"):
            getattr(content, f"set_margin_{side}")(26)

        content.append(self._build_headline())

        # The actionable remedy used to go into the console, mixed with
        # hundreds of engine lines: nobody read it. It now has its own place,
        # at the top, with a button to copy it.
        content.append(self._panel.banner)

        if self._timeline is not None:
            content.append(self._section_label(_("Steps")))
            content.append(self._build_timeline_card())

        content.append(self._section_label(_("Engine log")))
        content.append(self._panel.console)

        self._cancel_button = Gtk.Button(label=_("Cancel"))
        self._cancel_button.add_css_class("destructive-action")
        self._cancel_button.add_css_class("pill")
        self._cancel_button.set_visible(cancellable)
        self._cancel_button.set_halign(Gtk.Align.END)
        self._cancel_button.connect("clicked", self._on_cancel_clicked)
        content.append(self._cancel_button)

        clamp = Adw.Clamp(child=content, maximum_size=760)
        scroller = Gtk.ScrolledWindow(child=clamp, vexpand=True)

        # The shell draws the artwork and the header behind this page: no
        # backdrop and no header bar of its own.
        scroller.add_css_class("over-artwork")
        super().__init__(title=title, child=scroller, can_pop=False)

        self._render_timeline()
        self._task.start()
        if self._timeline is None:
            GLib.timeout_add(_PULSE_INTERVAL_MS, self._on_pulse)
        self._panel.begin()
        GLib.timeout_add(_CLOCK_INTERVAL_MS, self._on_clock)

    # -- construction ------------------------------------------------------

    @staticmethod
    def _section_label(text: str) -> Gtk.Widget:
        label = Gtk.Label(label=text, xalign=0)
        label.add_css_class("section-label")
        label.set_margin_top(4)
        return label

    def _build_headline(self) -> Gtk.Widget:
        """Current step, percentage, elapsed time, bar — in one block.

        Those four pieces of information answer the same question ("where are
        we?") and used to be scattered on either side of the timeline. Together
        they read without sweeping the screen, and the percentage can finally
        be written big enough to be seen from the couch — this is also an
        install watched from a corner of the eye for hours.
        """
        self._status_label = Gtk.Label(label=_("Preparing…"), xalign=0, wrap=True, hexpand=True)
        self._status_label.add_css_class("title-3")
        self._elapsed_label = Gtk.Label(label="", xalign=1)
        self._elapsed_label.add_css_class("elapsed")
        self._percent_label = Gtk.Label(xalign=1)
        self._percent_label.add_css_class("progress-percent")

        readout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0, valign=Gtk.Align.CENTER)
        readout.append(self._percent_label)
        readout.append(self._elapsed_label)

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        top.append(self._status_label)
        top.append(readout)

        self._progress_bar = Gtk.ProgressBar(hexpand=True)

        headline = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        headline.append(top)
        headline.append(self._progress_bar)
        return headline

    def _build_timeline_card(self) -> Gtk.Widget:
        """The steps, waymarked along a vertical rail.

        The rail is placed *under* the rows, in a `Gtk.Overlay` whose main child
        only carries it: overlay children draw above the main child, so the
        reverse order would draw the line over the badges.
        `set_measure_overlay` is needed so the height comes from the rows and
        not from the rail, which has none.
        """
        assert self._timeline is not None
        rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        for phase in self._timeline.phases:
            row = _PhaseRow(phase.label)
            self._phase_rows.append(row)
            rows.append(row)

        self._rail = Gtk.Box(halign=Gtk.Align.START, valign=Gtk.Align.FILL)
        self._rail.add_css_class("phase-rail")
        self._rail.set_margin_start(_RAIL_OFFSET)
        self._rail.set_margin_top(_RAIL_INSET)
        self._rail.set_margin_bottom(_RAIL_INSET)

        rail_layer = Gtk.Box()
        rail_layer.append(self._rail)

        stack = Gtk.Overlay()
        stack.set_child(rail_layer)
        stack.add_overlay(rows)
        stack.set_measure_overlay(rows, True)
        for side in ("top", "bottom", "start", "end"):
            getattr(stack, f"set_margin_{side}")(18)

        card = Gtk.Box()
        card.add_css_class("glass")
        card.append(stack)
        return card

    # -- events ----------------------------------------------------------

    def _on_cancel_clicked(self, _button: Gtk.Button) -> None:
        self._status_label.set_label(_("Cancelling…"))
        self._cancel_button.set_sensitive(False)
        self._task.cancel()

    def _on_pulse(self) -> bool:
        if self._finished:
            return False
        self._progress_bar.pulse()
        return True

    def _on_clock(self) -> bool:
        if self._finished:
            return False
        self._elapsed_label.set_label(format_duration(time.monotonic() - self._started_at))
        return True

    def _render_state(self, event: ReporterEvent) -> None:
        self._apply_reporter_event(event)
        self._render_timeline()

    def _render_state_batch(self, events: Sequence[ReporterEvent]) -> None:
        """Fold a whole burst of state, then render once (see `TaskPanel`)."""
        for event in events:
            self._apply_reporter_event(event)
        self._render_timeline()

    def _apply_reporter_event(self, event: ReporterEvent) -> None:
        """Screen state (timeline, title) — without writing to console.

        The error banner is the panel's own (see `TaskPanel`), not folded here.
        """
        if self._timeline is not None:
            self._timeline = self._timeline.apply(event)
        if event.kind in ("step", "skip"):
            self._status_label.set_label(event.message)

    def _render_timeline(self) -> None:
        if self._timeline is None:
            return
        for row, phase in zip(self._phase_rows, self._timeline.phases, strict=True):
            row.show_phase(phase)
        fraction = self._timeline.fraction
        self._progress_bar.set_fraction(fraction)
        self._percent_label.set_label(f"{fraction:.0%}")

    def _handle_done(self, exit_code: int) -> None:
        self._finished = True
        self._cancel_button.set_visible(False)
        self.set_can_pop(True)
        self._elapsed_label.set_label(format_duration(time.monotonic() - self._started_at))
        if exit_code == 0:
            if self._timeline is not None:
                self._timeline = self._timeline.complete()
                self._render_timeline()
            self._status_label.set_label(_("Done."))
            self._progress_bar.set_fraction(1.0)
            self._percent_label.set_label("100%")
        elif exit_code == CANCELLED_EXIT_CODE:
            self._status_label.set_label(_("Cancelled — will resume where it left off."))
        else:
            self._status_label.set_label(_("Failed."))
        self._on_finished(exit_code)
