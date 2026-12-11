"""Play wiring: the launch job, its 2s poll, and the session post-mortem.

`jobs.play` returns as soon as MO2 spawned Anomaly detached — the game is
still running when the job ends. A 2s GLib timeout drains the job's events and
checks whether the game process is alive instead of holding the window; every
decision lives in the pure `gui/play_session.py`, this module only wires the
timers, the threads and the view.

`game_running()` is a `pgrep` subprocess: it runs on a worker thread, never on
the GTK thread — the poll only consumes its result through `GLib.idle_add`.
"""

from __future__ import annotations

import queue
import threading
import time
from collections.abc import Callable
from pathlib import Path

from gi.repository import GLib

from stalker_gamma_linux.gui import jobs
from stalker_gamma_linux.gui.navigation import Screen
from stalker_gamma_linux.gui.play_session import (
    PlayPhase,
    PlaySession,
    cta_label,
    launch_steps,
)
from stalker_gamma_linux.gui.windows.shell import Shell
from stalker_gamma_linux.gui.windows.views.play import PlayView
from stalker_gamma_linux.gui.worker import (
    BackgroundTask,
    DoneEvent,
    FailedEvent,
    ReporterEvent,
)
from stalker_gamma_linux.i18n import _
from stalker_gamma_linux.postmortem.analysis import build_postmortem
from stalker_gamma_linux.postmortem.result import Postmortem
from stalker_gamma_linux.prefix.session import game_running

# Cadence of the poll: `game_running()` is off the GTK thread now, so the poll
# only drains the queue — 2s is the rhythm the design asks for, fine enough for
# the session timer, slow enough not to wake the machine for nothing.
_PLAY_POLL_MS = 2000

__all__ = ["PlayRunner"]


class PlayRunner:
    """Owns the play session, its background task and the poll timers."""

    def __init__(
        self,
        *,
        view: PlayView,
        shell: Shell,
        get_target: Callable[[], Path],
        get_installed: Callable[[], bool],
        show_toast: Callable[[str], None],
        set_crash_unread: Callable[[bool], None],
    ) -> None:
        self._view = view
        self._shell = shell
        self._get_target = get_target
        self._get_installed = get_installed
        self._show_toast = show_toast
        self._set_crash_unread = set_crash_unread
        self.session = PlaySession()
        self.task: BackgroundTask | None = None
        self._poll_id = 0
        self._last_message: str | None = None
        self._game_probe_in_flight = False

    def start(self, job: jobs.Job) -> None:
        """Launch the job in the background and arm the poll."""
        task = BackgroundTask(job.run)
        self.task = task
        self._last_message = None
        self.session.start()
        self.render()
        task.start()
        self._arm_poll()

    def render(self) -> None:
        """Draw the PLAY view from the session's decisions."""
        installed = self._get_installed()
        phase = self.session.phase
        elapsed = self.session.elapsed(time.monotonic()) if phase is PlayPhase.RUNNING else None
        label = cta_label(phase, installed=installed, elapsed=elapsed)
        self._view.show_cta(label, phase=phase)
        self._view.show_launch_steps(
            launch_steps(self.session.step) if phase is PlayPhase.LAUNCHING else ()
        )

    def poll(self) -> bool:
        """Drain the job's events and probe the game; returns False when over."""
        task = self.task
        if task is None:
            return False
        self._drain_events(task)
        self._probe_game()
        if self.session.phase is PlayPhase.IDLE:
            self.task = None
            self._poll_id = 0
            return False
        return True

    def stop(self) -> None:
        """Disarm the poll (window destroyed)."""
        if self._poll_id:
            GLib.source_remove(self._poll_id)
            self._poll_id = 0

    def apply_session_postmortem(self, postmortem: Postmortem) -> bool:
        """Raise the crash banner on a problem; a clean session raises nothing."""
        if not postmortem.finding.is_problem:
            return False
        self._set_crash_unread(True)
        self._view.set_crash_banner(True)
        return False

    def on_crash_banner(self) -> None:
        """The banner opens the Crash report and clears the unread flag."""
        self._set_crash_unread(False)
        self._view.set_crash_banner(False)
        self._shell.show_screen(Screen.CRASH_REPORT)

    # -- internals --------------------------------------------------------------

    def _arm_poll(self) -> None:
        if not self._poll_id:
            self._poll_id = GLib.timeout_add(_PLAY_POLL_MS, self.poll)

    def _drain_events(self, task: BackgroundTask) -> None:
        """Move every queued worker event into the state machine (non-blocking)."""
        while True:
            try:
                event = task.events.get_nowait()
            except queue.Empty:
                return
            if isinstance(event, ReporterEvent):
                # "Error: …" arrives as a progress message on `run_play`'s
                # failure path: the last trace becomes the toast text.
                self._last_message = event.message
                if event.kind == "progress":
                    self.session.note_progress(event.message)
            elif isinstance(event, DoneEvent):
                self.session.job_finished(event.exit_code, time.monotonic())
                if event.exit_code != 0:
                    self._show_toast(self._last_message or _("Failed to launch the game."))
            elif isinstance(event, FailedEvent):
                self.session.job_finished(1, time.monotonic())
                self._show_toast(str(event.error) or _("Failed to launch the game."))

    def _probe_game(self) -> None:
        """Ask the worker thread whether the game process is alive.

        One probe in flight at a time; the answer comes back through
        `GLib.idle_add`. `pgrep` must never run on the GTK thread.
        """
        if self._game_probe_in_flight:
            return
        self._game_probe_in_flight = True

        def worker() -> None:
            alive = game_running()
            GLib.idle_add(self._apply_game_alive, alive)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_game_alive(self, alive: bool) -> bool:
        self._game_probe_in_flight = False
        if self.task is None:
            # The session ended while the probe was in flight: nothing to feed.
            return False
        self.session.observe_game(alive, time.monotonic())
        self.render()
        if self.session.postmortem_due:
            self.session.postmortem_due = False
            self._start_session_postmortem()
        if self.session.phase is PlayPhase.IDLE:
            self.task = None
            self._poll_id = 0
            return False
        return True

    def _start_session_postmortem(self) -> None:
        """Analyse the session end off the GTK thread; the banner only appears
        when the post-mortem finds a problem (`Finding.is_problem`)."""
        target = self._get_target()

        def worker() -> None:
            result = build_postmortem(target)
            GLib.idle_add(self.apply_session_postmortem, result)

        threading.Thread(target=worker, daemon=True).start()
