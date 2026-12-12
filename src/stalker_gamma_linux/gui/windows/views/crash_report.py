"""The CRASH REPORT view (T23 slice 8, design §6): verdict, trace, suspects.

The analysis is `postmortem.analysis.build_postmortem` — the function the CLI's
`postmortem` command calls — run on a thread each time the view is shown: the
read is bounded but touches the disk, and the GTK thread must stay free. The
view decides nothing: the verdict's tone, title and sentence, the trace line
roles and the suspect rows come from the pure `gui.crash`, which reuses
`postmortem.report`'s own texts.

The view refreshes on "map" — the Stack maps a page exactly when it becomes
visible, so both the nav link and the play view's crash banner land here.
"""

from __future__ import annotations

import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import GLib, Gtk  # noqa: E402

from stalker_gamma_linux.gui import crash  # noqa: E402
from stalker_gamma_linux.gui.navigation import Screen  # noqa: E402
from stalker_gamma_linux.gui.windows.widgets import ContentPage, apply_tone  # noqa: E402
from stalker_gamma_linux.i18n import _  # noqa: E402
from stalker_gamma_linux.postmortem.analysis import build_postmortem  # noqa: E402
from stalker_gamma_linux.postmortem.result import Postmortem  # noqa: E402

# Trace line role -> console class: fatal blocks blood, dump lines faint,
# ordinary log lines green (the console colour vocabulary of style.css).
_TRACE_CLASSES: dict[crash.TraceLineKind, str] = {
    crash.TraceLineKind.FATAL: "console-error",
    crash.TraceLineKind.STACK: "console-cmd",
    crash.TraceLineKind.LOG: "console-log",
}


def _clear(container: Gtk.Box) -> None:
    """Remove every child of `container` (the report is rebuilt wholesale)."""
    child = container.get_first_child()
    while child is not None:
        container.remove(child)
        child = container.get_first_child()


class CrashReportView(ContentPage):
    """The verdict card, then — for a crash — the trace excerpt and the
    numbered suspects side by side."""

    def __init__(self, *, target: Path) -> None:
        super().__init__(Screen.CRASH_REPORT)
        self._target = target
        # Set when the window tears the view down: a late `idle_add` from the
        # analysis thread must not touch destroyed widgets.
        self._disposed = False
        # Bumped on every analysis start; a stale delivery is discarded.
        self._generation = 0
        self._running = False

        self._status = Gtk.Label(label=_("Reading the last session…"), xalign=0, wrap=True)
        self._status.add_css_class("dim-label")
        self.append(self._status)

        self._results = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        self._results.set_visible(False)
        self.append(self._results)

        self.connect("map", self._on_map)
        self.connect("destroy", self._on_view_destroy)

    def _on_view_destroy(self, *_args: object) -> None:
        self._disposed = True

    def _on_map(self, *_args: object) -> None:
        self.refresh()

    def refresh(self) -> None:
        """Run the analysis again, off the GTK thread."""
        if self._disposed or self._running:
            return
        self._running = True
        self._generation += 1
        generation = self._generation
        self._status.set_label(_("Reading the last session…"))
        self._status.set_visible(True)
        self._results.set_visible(False)

        def worker() -> None:
            try:
                postmortem: Postmortem | None = build_postmortem(self._target)
            except Exception:
                # The read failed (unreadable install): the status line says
                # so instead of leaving "Reading…" on screen forever.
                postmortem = None
            GLib.idle_add(self._apply, generation, postmortem)

        threading.Thread(target=worker, daemon=True).start()

    def _apply(self, generation: int, postmortem: Postmortem | None) -> bool:
        """GTK thread: render one analysis, or the failure line."""
        if self._disposed or generation != self._generation:
            return False
        self._running = False
        if postmortem is None:
            self._status.set_label(_("Could not read the last session."))
            return False
        self._status.set_visible(False)
        _clear(self._results)
        self._results.append(self._build_verdict_card(postmortem))

        trace = crash.trace_lines(postmortem)
        suspects = crash.suspect_rows(postmortem)
        if trace or suspects:
            self._results.append(self._build_crash_section(trace, suspects))
        self._results.set_visible(self._results.get_first_child() is not None)
        return False

    # -- layout ------------------------------------------------------------------

    def _build_verdict_card(self, postmortem: Postmortem) -> Gtk.Widget:
        card = crash.verdict(postmortem)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.add_css_class("verdict-card")
        # The tone class drives the 4px left border; the CSS keeps the
        # sentence and detail neutral despite it.
        apply_tone(box, card.tone)
        title = Gtk.Label(label=card.title, xalign=0, wrap=True)
        title.add_css_class("verdict-title")
        apply_tone(title, card.tone)
        box.append(title)
        sentence = Gtk.Label(label=card.sentence, xalign=0, wrap=True)
        sentence.add_css_class("verdict-sentence")
        box.append(sentence)
        if card.detail:
            detail = Gtk.Label(label=card.detail, xalign=0, wrap=True)
            detail.add_css_class("verdict-detail")
            box.append(detail)
        return box

    def _build_crash_section(
        self, trace: tuple[crash.TraceLine, ...], suspects: tuple[crash.SuspectRow, ...]
    ) -> Gtk.Widget:
        section = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=24)
        section.append(self._build_trace_scroller(trace))
        section.append(self._build_suspects_column(suspects))
        return section

    def _build_trace_scroller(self, trace: tuple[crash.TraceLine, ...]) -> Gtk.Widget:
        """The excerpt: one wrapping label per line, coloured by its role.

        Per-line labels (not one text buffer) because the console TextView of
        the task panel cannot colour individual lines, and TextTag colours
        would be colours chosen in Python — the design owns them, in CSS.
        """
        scroller = Gtk.ScrolledWindow()
        scroller.add_css_class("console")
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_min_content_height(280)
        scroller.set_hexpand(True)
        lines = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for line in trace:
            label = Gtk.Label(label=line.text, xalign=0, wrap=True)
            label.add_css_class("console-line")
            label.add_css_class(_TRACE_CLASSES[line.kind])
            lines.append(label)
        scroller.set_child(lines)
        return scroller

    def _build_suspects_column(self, suspects: tuple[crash.SuspectRow, ...]) -> Gtk.Widget:
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        column.set_size_request(320, -1)
        for row in suspects:
            line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            circle = Gtk.Label(label=str(row.number))
            circle.add_css_class("suspect-circle")
            if row.number == 1:
                circle.add_css_class("suspect-circle-first")
            circle.set_valign(Gtk.Align.CENTER)
            line.append(circle)
            texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            texts.set_hexpand(True)
            mod = Gtk.Label(label=row.mod, xalign=0, wrap=True)
            mod.add_css_class("row-title")
            texts.append(mod)
            file_label = Gtk.Label(label=crash.suspect_file_line(row), xalign=0, wrap=True)
            file_label.add_css_class("path-label")
            file_label.add_css_class("dim-label")
            texts.append(file_label)
            line.append(texts)
            column.append(line)
        note = Gtk.Label(
            label=crash.suspect_footnote() if suspects else crash.no_suspect_note(),
            xalign=0,
            wrap=True,
        )
        note.add_css_class("row-detail")
        column.append(note)
        return column
