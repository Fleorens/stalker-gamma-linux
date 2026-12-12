"""Reusable progress machinery for background tasks: draining, budget, console, banner.

Shared by the install view and the legacy progress page (`progress_view`).
Not a Gtk widget: the owner places `panel.banner` and `panel.console` where its
layout needs them, and receives updates through callbacks — `on_state` for each
rendered ReporterEvent, `on_state_batch` for the backlog settled when the task
ends (state folded once, rendered once), and `on_finished(exit_code)` once.

Rendering obeys two rules, both imposed by the real duration of an install
(several hours, ~400 mods, bursts of hundreds of lines): queue draining is
integral but **rendering** is capped per tick (`_POLL_EVENT_BUDGET`), so the
main loop stays responsive — the Cancel button must stay clickable; and the
console is **bounded** (`_LOG_MAX_LINES`), the full log staying on disk.
"""

from __future__ import annotations

import queue
from collections import deque
from collections.abc import Callable, Sequence
from itertools import islice

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")

from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from stalker_gamma_linux.gui.format import first_url  # noqa: E402
from stalker_gamma_linux.gui.worker import (  # noqa: E402
    BackgroundTask,
    DoneEvent,
    FailedEvent,
    ReporterEvent,
    WorkerEvent,
)
from stalker_gamma_linux.i18n import _  # noqa: E402

_POLL_INTERVAL_MS = 80

# Max number of events *rendered* per `_on_poll` tick.
#
# gamma-launcher outputs in bursts: hundreds of lines at once, several times per
# mod. Without a cap, the whole burst was rendered in a single main-loop
# iteration, and during that time nothing else could run — no repaint, no click
# on Cancel, the only control on this screen.
#
# 200 events per 80 ms is 2500 lines/s, far above the engine's real rate: in
# normal operation the queue is drained entirely at each tick and nothing is
# deferred. During a burst, a tick costs a few ms over the 80 available: the
# main loop keeps most of its time for repaint and clicks. The backlog is
# caught up on later ticks, without losing a single event.
_POLL_EVENT_BUDGET = 200

# Console cap, in lines. A full install (~400 mods, several hours) pushes
# hundreds of thousands of lines: an unbounded `Gtk.TextBuffer` keeps them all,
# with the formatting of each. 5000 lines is about fifty screens of scroll —
# far more than one scrolls back to understand what just failed. The CLI
# already bounds its buffers the same way (`deque(maxlen=...)` in
# `engine/process.py` and `prefix/process.py`).
#
# Truncation concerns DISPLAY only: the full log stays on disk, written by
# `QueueReporter`, which mirrors every event to the application log under
# `~/.local/state/` (see gui/worker.py).
_LOG_MAX_LINES = 5000
# Margin before cutting: lines are removed in chunks rather than one by one,
# because a single deletion in a `TextBuffer` invalidates the TextView geometry.
_LOG_TRIM_CHUNK = 500


class TaskPanel:
    """Console, error banner and event draining for one `BackgroundTask`.

    The task itself is started by the owner, not here: `begin()` only arms the
    poll timer. `on_finished(exit_code)` fires exactly once, on success,
    failure or cancellation.
    """

    def __init__(
        self,
        *,
        task: BackgroundTask,
        console_min_height: int = 170,
        on_state: Callable[[ReporterEvent], None] | None = None,
        on_state_batch: Callable[[Sequence[ReporterEvent]], None] | None = None,
        on_finished: Callable[[int], None] | None = None,
    ) -> None:
        self._task = task
        self._on_state = on_state
        self._on_state_batch = on_state_batch
        self._on_finished = on_finished
        self._finished = False
        self._error_message = ""
        self._error_url: str | None = None
        # Events taken off the queue but not yet rendered: draining is not
        # capped (it costs nothing), rendering is.
        self._backlog: deque[WorkerEvent] = deque()
        self._task_end: DoneEvent | FailedEvent | None = None
        self._scroll_pending = False
        self._poll_id = 0

        self.banner = self._build_error_banner()
        self.console = self._build_console(console_min_height)

    @property
    def finished(self) -> bool:
        return self._finished

    # -- console -------------------------------------------------------------

    def _build_console(self, min_content_height: int) -> Gtk.ScrolledWindow:
        self._log_buffer = Gtk.TextBuffer()
        self._log_end_mark = self._log_buffer.create_mark(
            None, self._log_buffer.get_end_iter(), False
        )
        # No word wrap (design §2): engine lines are long and mid-token
        # wrapping makes them unreadable and uncopyable; the scroller's
        # automatic horizontal scrollbar takes over instead.
        self._log_view = Gtk.TextView(
            buffer=self._log_buffer,
            editable=False,
            cursor_visible=False,
            monospace=True,
            wrap_mode=Gtk.WrapMode.NONE,
            top_margin=10,
            bottom_margin=10,
            left_margin=12,
            right_margin=12,
        )
        scroller = Gtk.ScrolledWindow(
            child=self._log_view, min_content_height=min_content_height, vexpand=True, hexpand=True
        )
        scroller.add_css_class("console")
        # `scroll_to_mark` alone is not enough to stay glued to the bottom: GTK
        # validates line heights in small batches, well after the insertion, so
        # `upper` keeps growing once the scroll happened — the console used to
        # stop dozens of lines too high. The view is therefore re-pinned at
        # every geometry revision: same perceived behaviour (the console follows
        # the last line) but at GTK's pace, not the burst's.
        scroller.get_vadjustment().connect("changed", self._pin_console_to_bottom)
        return scroller

    def _pin_console_to_bottom(self, adjustment: Gtk.Adjustment) -> None:
        """Re-pin the console to its last line at every geometry revision.

        Two gestures, both needed:

        - `scroll_to_mark` goes through the **view**, which then sets its
          internal offset and adjustment agreement. Without it, a buffer shorter
          than the window stayed scrolled *below* its content — the adjustment
          announced 0 while the view displayed from 96 px, and the console
          looked empty while containing everything;
        - the exact adjustment pinning afterwards, because `scroll_to_mark`
          only makes the mark *visible*: on a log of thousands of lines, that
          leaves the last line flush with the edge.

        Nothing to do when everything fits in the view: `bottom` then equals
        the bottom of the range, and forcing a value would only reopen the gap.
        """
        self._log_view.scroll_to_mark(self._log_end_mark, 0.0, False, 0.0, 1.0)
        bottom = adjustment.get_upper() - adjustment.get_page_size()
        if bottom > adjustment.get_lower() and adjustment.get_value() != bottom:
            adjustment.set_value(bottom)

    def _append_log(self, message: str) -> None:
        # No `scroll_to_mark` here: scrolling per line forces GTK to revalidate
        # the TextView geometry on every insertion, and a burst counts hundreds.
        # Scrolling happens once per tick, after draining (`_scroll_console`) —
        # the console still follows the last line, in one validation instead of N.
        self._log_buffer.insert(self._log_buffer.get_end_iter(), f"{message}\n")
        self._scroll_pending = True
        self._trim_log()

    def _trim_log(self) -> None:
        """Bound the console: past the cap, the oldest lines go.

        DISPLAY only — the full log stays on disk (see `_LOG_MAX_LINES`).
        Without this, the buffer of a full install reached hundreds of thousands
        of lines, never read again and never freed.
        """
        line_count = self._log_buffer.get_line_count()
        if line_count <= _LOG_MAX_LINES + _LOG_TRIM_CHUNK:
            return
        found, cut = self._log_buffer.get_iter_at_line(line_count - _LOG_MAX_LINES)
        if not found:
            return
        self._log_buffer.delete(self._log_buffer.get_start_iter(), cut)

    def _scroll_console(self) -> None:
        """Follow the last line — once per tick, never once per line."""
        if not self._scroll_pending:
            return
        self._scroll_pending = False
        self._log_view.scroll_to_mark(self._log_end_mark, 0.0, False, 0.0, 1.0)

    # -- error banner ----------------------------------------------------------

    def _build_error_banner(self) -> Gtk.Widget:
        self._error_title = Gtk.Label(xalign=0, wrap=True)
        self._error_title.add_css_class("error-banner-title")
        self._error_hint = Gtk.Label(xalign=0, wrap=True, selectable=True)
        self._error_hint.add_css_class("error-banner-hint")

        self._error_copy = Gtk.Button(
            label=_("Copy"), valign=Gtk.Align.CENTER, halign=Gtk.Align.END
        )
        self._error_copy.add_css_class("flat")
        self._error_copy.connect("clicked", self._on_copy_error)

        # Some remedies start with "open this page" (ModDB wall: download the
        # file by hand). Copying a long URL from a banner by mouse is exactly
        # the friction that makes people give up — hence the button, shown only
        # when there is a URL.
        self._error_open = Gtk.Button(
            label=_("Open page"), valign=Gtk.Align.CENTER, halign=Gtk.Align.END
        )
        self._error_open.add_css_class("flat")
        self._error_open.connect("clicked", self._on_open_error_url)
        self._error_open.set_visible(False)

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True)
        text_box.append(self._error_title)
        text_box.append(self._error_hint)

        buttons = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, valign=Gtk.Align.CENTER)
        buttons.append(self._error_copy)
        buttons.append(self._error_open)

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(14)
        box.append(text_box)
        box.append(buttons)

        banner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        banner.add_css_class("error-banner")
        banner.append(box)
        banner.set_visible(False)
        return banner

    def _show_error(self, message: str, hint: str | None) -> None:
        self._error_message = message if hint is None else f"{message}\n\n{hint}"
        self._error_title.set_label(message)
        self._error_hint.set_label(hint or "")
        self._error_hint.set_visible(hint is not None)
        self._error_url = first_url(self._error_message)
        self._error_open.set_visible(self._error_url is not None)
        self.banner.set_visible(True)

    def _on_copy_error(self, _button: Gtk.Button) -> None:
        display = Gdk.Display.get_default()
        if display is None:
            return
        display.get_clipboard().set(self._error_message)
        self._error_copy.set_label(_("Copied"))

    def _on_open_error_url(self, _button: Gtk.Button) -> None:
        if self._error_url is None:
            return
        # `Gtk.UriLauncher` goes through the portal when there is one and falls
        # back to the default browser otherwise — nothing to do with the result:
        # if the opening fails, the URL stays readable and copyable in the banner.
        root = self.console.get_root()
        parent = root if isinstance(root, Gtk.Window) else None
        Gtk.UriLauncher(uri=self._error_url).launch(parent, None, None)

    # -- draining and budget ----------------------------------------------------

    def begin(self) -> None:
        """Arm the poll timer; the owner is responsible for starting the task."""
        self._poll_id = GLib.timeout_add(_POLL_INTERVAL_MS, self._on_poll)

    def stop(self) -> None:
        """Disarm the poll timer — the owner is tearing the panel's widgets down."""
        if self._poll_id:
            GLib.source_remove(self._poll_id)
            self._poll_id = 0

    def _on_poll(self) -> bool:
        if self._finished:
            return False
        self._drain_events()
        if self._task_end is not None:
            self._flush_final()
        else:
            # Budget: the rest of the backlog waits for the next tick. Nothing
            # is lost, unrendered events stay in `_backlog`. The loop variable
            # is not `_`, which would shadow the translation function.
            for _i in range(min(_POLL_EVENT_BUDGET, len(self._backlog))):
                self._handle_event(self._backlog.popleft())
        self._scroll_console()
        return not self._finished

    def _drain_events(self) -> None:
        """Empty the queue into `_backlog`, rendering nothing.

        `get_nowait` costs nothing (no GTK work): everything is taken at each
        tick. That is what lets a `DoneEvent`/`FailedEvent` published behind a
        burst be noticed on the very tick it lands, instead of waiting for the
        dozens of ticks needed to render the backlog.
        """
        while True:
            try:
                event = self._task.events.get_nowait()
            except queue.Empty:
                return
            if isinstance(event, DoneEvent | FailedEvent):
                self._task_end = event
            else:
                self._backlog.append(event)

    def _flush_final(self) -> None:
        """Settle the backlog then close the task, on the tick the end is seen.

        Nothing more will arrive after the task end, and making it wait behind a
        burst would leave the window announcing "running" while everything is
        over. The backlog is therefore settled in one go, but in two steps to
        avoid paying the rendering of thousands of lines:

        - the STATE is folded over *all* pending events — none is ignored, in
          particular the `error` carrying the remedy, which would otherwise be
          lost from view;
        - only the lines still visible after truncation are actually inserted:
          the oldest ones would be removed by `_trim_log` right away, and the
          full log is on disk anyway.
        """
        assert self._task_end is not None
        reporters = [event for event in self._backlog if isinstance(event, ReporterEvent)]
        # The error banner belongs to the panel: its state is folded over the
        # whole backlog here, even when the owner renders state in batch.
        for event in reporters:
            if event.kind == "error":
                self._show_error(event.message, event.hint)
        if self._on_state_batch is not None:
            if reporters:
                self._on_state_batch(reporters)
        elif self._on_state is not None:
            for event in reporters:
                self._on_state(event)
        skipped = max(0, len(self._backlog) - _LOG_MAX_LINES)
        for pending in islice(self._backlog, skipped, None):
            if isinstance(pending, ReporterEvent):
                self._log_reporter_event(pending)
        self._backlog.clear()
        end = self._task_end
        self._task_end = None
        self._handle_event(end)

    def _handle_event(self, event: WorkerEvent) -> None:
        if isinstance(event, ReporterEvent):
            if event.kind == "error":
                self._show_error(event.message, event.hint)
            if self._on_state is not None:
                self._on_state(event)
            self._log_reporter_event(event)
        elif isinstance(event, DoneEvent):
            self._finished = True
            if self._on_finished is not None:
                self._on_finished(event.exit_code)
        elif isinstance(event, FailedEvent):
            message = _("Unexpected error: {error}").format(error=event.error)
            self._append_log(message)
            self._show_error(message, _("Please attach a diagnostic report to your issue."))
            self._finished = True
            if self._on_finished is not None:
                self._on_finished(1)

    def _log_reporter_event(self, event: ReporterEvent) -> None:
        if event.kind in ("step", "skip"):
            self._append_log(f"[{event.index}] {event.message}" if event.index else event.message)
        elif event.kind == "error":
            self._append_log(_("Error: {message}").format(message=event.message))
            if event.hint is not None:
                self._append_log(f"→ {event.hint}")
        else:
            self._append_log(event.message)
