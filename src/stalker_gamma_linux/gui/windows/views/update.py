"""The UPDATE view (T23 slice 8, design §7): one button, four step cards, the merge report.

The update itself is `orchestrator.run_update` — the function the CLI's
`update` command calls — run in a `BackgroundTask`, because downloading the
modpack takes minutes. The view decides nothing: the button states, the
subtitle and the merge report rows come from the pure `gui.update_view`, the
step cards follow `orchestrator.update_phase_labels` through
`gui.phases.Timeline`, and the merge rows are the real `MergeOutcome` the
orchestrator hands back through `on_merge`.

The "Keep my changes" checkbox is read on the GTK thread when the run starts;
it picks the merge variant of the pipeline (four steps or three), and the
cards are rebuilt from the labels the orchestrator itself numbers.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import GLib, Gtk  # noqa: E402

from stalker_gamma_linux.gui import jobs, phases, update_view  # noqa: E402
from stalker_gamma_linux.gui.navigation import Screen  # noqa: E402
from stalker_gamma_linux.gui.windows.task_panel import TaskPanel  # noqa: E402
from stalker_gamma_linux.gui.windows.widgets import (  # noqa: E402
    BadgeState,
    ContentPage,
    NumberBadge,
    apply_tone,
)
from stalker_gamma_linux.gui.worker import BackgroundTask, ReporterEvent  # noqa: E402
from stalker_gamma_linux.i18n import _  # noqa: E402
from stalker_gamma_linux.mo2.modlist_merge import MergeOutcome  # noqa: E402
from stalker_gamma_linux.updates import UpdateCheck  # noqa: E402

# Phase status → badge state of a step card. Skipped and failed keep the
# neutral pending circle, like the install view: a failed run ends on the
# banner, and the card grid has no failed decoration in the design.
_PHASE_BADGE_STATE: dict[phases.PhaseStatus, BadgeState] = {
    phases.PhaseStatus.PENDING: "pending",
    phases.PhaseStatus.RUNNING: "running",
    phases.PhaseStatus.DONE: "done",
    phases.PhaseStatus.SKIPPED: "pending",
    phases.PhaseStatus.FAILED: "pending",
}


def _clear(container: Gtk.Box | Gtk.Grid) -> None:
    """Remove every child of `container` (the cards are rebuilt wholesale)."""
    child = container.get_first_child()
    while child is not None:
        container.remove(child)
        child = container.get_first_child()


class UpdateView(ContentPage):
    """The UPDATE NOW header action, the merge checkbox, the step cards and
    the console + merge report shown while and after a run."""

    def __init__(
        self,
        *,
        target: Path,
        on_task_finished: Callable[[int], None] | None = None,
    ) -> None:
        super().__init__(Screen.UPDATE, action_label=_("UPDATE NOW"), on_action=self._on_update)
        self._target = target
        self._on_task_finished = on_task_finished
        # Set when the window tears the view down: a late `idle_add` from the
        # worker thread must not touch destroyed widgets.
        self._disposed = False
        self._running = False
        self._updated = False
        self._check: UpdateCheck | None = None
        self._merge_outcome: MergeOutcome | None = None
        self._task: BackgroundTask | None = None
        self._panel: TaskPanel | None = None
        self._timeline: phases.Timeline | None = None
        self._step_cards: list[tuple[NumberBadge, Gtk.Box, int]] = []

        self.connect("destroy", self._on_view_destroy)

        self._keep_changes = Gtk.CheckButton(
            label=_("Keep my changes (toggles, added mods, load order)")
        )
        self._keep_changes.add_css_class("keep-changes")
        self._keep_changes.set_active(True)
        self.append(self._keep_changes)

        self._steps = Gtk.Grid(column_homogeneous=True, column_spacing=14)
        self.append(self._steps)

        self._banner_slot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.append(self._banner_slot)

        self._console_slot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._console_slot.set_visible(False)
        self.append(self._console_slot)

        self._merge_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._merge_box.set_visible(False)
        self.append(self._merge_box)

    def _on_view_destroy(self, *_args: object) -> None:
        self._disposed = True
        if self._panel is not None:
            self._panel.stop()

    # -- the probe result ---------------------------------------------------------

    def set_update_check(self, check: UpdateCheck | None) -> None:
        """Store the startup probe's check and refresh the subtitle.

        The window pushes the probe result here: the view never re-checks on
        its own, the network read stays with the probe.
        """
        self._check = check
        self._render_header()

    # -- the run ------------------------------------------------------------------

    def _on_update(self) -> None:
        if self._running:
            return
        # Read the checkbox on the GTK thread: the worker must not touch widgets.
        merge = self._keep_changes.get_active()
        job = jobs.update(self._target, merge_modlist=merge, on_merge=self._merge_from_worker)

        self._running = True
        self._updated = False
        self._merge_outcome = None
        self._merge_box.set_visible(False)
        self._timeline = phases.Timeline.from_labels(job.phase_labels or ())
        self._build_step_cards(job.phase_labels or ())

        self._task = BackgroundTask(job.run)
        self._panel = TaskPanel(
            task=self._task,
            console_min_height=220,
            on_state=self._on_task_state,
            on_state_batch=self._on_task_state_batch,
            on_finished=self._handle_task_end,
        )
        _clear(self._banner_slot)
        self._banner_slot.append(self._panel.banner)
        _clear(self._console_slot)
        self._console_slot.append(self._panel.console)
        self._console_slot.set_visible(True)

        self._keep_changes.set_sensitive(False)
        self._render_header()
        self._render_steps()

        self._task.start()
        self._panel.begin()

    def _merge_from_worker(self, outcome: MergeOutcome | None) -> None:
        """Worker thread: hand the merge outcome to the GTK thread."""
        GLib.idle_add(self._apply_merge, outcome)

    def _apply_merge(self, outcome: MergeOutcome | None) -> bool:
        if self._disposed:
            return False
        self._merge_outcome = outcome
        self._render_merge_rows()
        return False

    def _handle_task_end(self, exit_code: int) -> None:
        self._running = False
        self._updated = exit_code == 0
        timeline = self._timeline
        if exit_code == 0 and timeline is not None:
            self._timeline = timeline.complete()
        self._keep_changes.set_sensitive(True)
        # The console stays for a failed or cancelled run (the log is what the
        # user needs); a successful run hides it — the merge report is the end.
        if exit_code == 0:
            self._console_slot.set_visible(False)
        self._render_header()
        self._render_steps()
        self._render_merge_rows()
        if self._on_task_finished is not None:
            self._on_task_finished(exit_code)

    def _on_task_state(self, event: ReporterEvent) -> None:
        # `Timeline` is immutable: `apply` returns a new timeline, never mutates.
        if self._timeline is not None:
            self._timeline = self._timeline.apply(event)
        self._render_steps()

    def _on_task_state_batch(self, events: Sequence[ReporterEvent]) -> None:
        if self._timeline is not None:
            for event in events:
                self._timeline = self._timeline.apply(event)
        self._render_steps()

    # -- rendering -----------------------------------------------------------------

    def _render_header(self) -> None:
        label, sensitive = update_view.action_button(self._running, self._updated)
        button = self.header.action_button
        if button is not None:
            button.set_label(label)
            button.set_sensitive(sensitive)
        self.header.set_subtitle(update_view.subtitle(self._check, updated=self._updated))

    def _build_step_cards(self, labels: Sequence[str]) -> None:
        _clear(self._steps)
        self._step_cards = []
        for column, label in enumerate(labels):
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            card.add_css_class("update-step")
            badge = NumberBadge()
            badge.set_state("pending", column + 1)
            card.append(badge)
            name = Gtk.Label(label=label, xalign=0, wrap=True)
            card.append(name)
            self._steps.attach(card, column, 0, 1, 1)
            self._step_cards.append((badge, card, column + 1))

    def _render_steps(self) -> None:
        timeline = self._timeline
        if timeline is None:
            return
        for badge, card, number in self._step_cards:
            if number > len(timeline.phases):
                continue
            phase = timeline.phases[number - 1]
            badge.set_state(_PHASE_BADGE_STATE[phase.status], number)
            card.remove_css_class("update-step-running")
            if phase.status is phases.PhaseStatus.RUNNING:
                card.add_css_class("update-step-running")

    def _render_merge_rows(self) -> None:
        _clear(self._merge_box)
        rows = update_view.merge_report_rows(self._merge_outcome)
        for row in rows:
            line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
            line.add_css_class("merge-row")
            number = Gtk.Label(label=str(row.number), xalign=0)
            number.add_css_class("merge-number")
            apply_tone(number, row.tone)
            line.append(number)
            text = Gtk.Label(label=row.text, xalign=0, wrap=True, hexpand=True)
            text.add_css_class("merge-sentence")
            line.append(text)
            self._merge_box.append(line)
        self._merge_box.set_visible(bool(rows))


__all__ = ["UpdateView"]
