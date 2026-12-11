"""Pure decisions of the Play view: state machine, CTA label, status lines.

No `gi` import: the window feeds `PlaySession` with the play job's events and
the `game_running()` polls, and renders whatever this module returns. The
colours stay in `gui/theme/style.css` — this module only picks a `Tone`.

The state machine is deliberately small:

    idle --start--> launching --game alive--> running --game gone--> idle

A failed launch job drops straight back to idle (no session happened, so no
post-mortem). After a successful launch the game process may take a few
seconds to appear (MO2 spawns Anomaly detached); if it never appears within
`NEVER_APPEARED_SECONDS`, the session is abandoned silently — polling stops
and no banner is raised. `now` is always a monotonic timestamp supplied by
the caller; this module never reads a clock.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto
from typing import Literal

from stalker_gamma_linux.gui.space import SpaceReport, SpaceVerdict
from stalker_gamma_linux.gui.stats import InstallStats
from stalker_gamma_linux.gui.tones import Tone
from stalker_gamma_linux.i18n import _
from stalker_gamma_linux.updates import UpdateCheck, UpdateStatus

__all__ = [
    "NEVER_APPEARED_SECONDS",
    "LaunchStep",
    "LaunchStepInfo",
    "PlayPhase",
    "PlaySession",
    "StatusLine",
    "StepState",
    "cta_label",
    "format_hms",
    "launch_steps",
    "status_lines",
    "step_for_message",
]

StepState = Literal["pending", "running", "done"]

# How long the game may stay invisible after a successful launch job before
# we conclude it never started. MO2 needs a few seconds to spawn Anomaly;
# two minutes is generous and stops the 2s polling for good.
NEVER_APPEARED_SECONDS = 120.0


class PlayPhase(Enum):
    """What the PLAY button is doing: waiting, starting, or in a session."""

    IDLE = auto()
    LAUNCHING = auto()
    RUNNING = auto()


class LaunchStep(Enum):
    """The three steps of a launch, in pipeline order — `auto()` keeps them ordered."""

    PROTON = auto()
    MO2 = auto()
    ANOMALY = auto()


@dataclass(frozen=True, slots=True)
class StatusLine:
    """One bullet of the status list: text already translated, tone already picked."""

    text: str
    tone: Tone


@dataclass(frozen=True, slots=True)
class LaunchStepInfo:
    """One of the three launching steps as the view draws it."""

    step: LaunchStep
    label: str
    state: StepState
    tone: Tone
    blink: bool


def format_hms(seconds: float) -> str:
    """« HH:MM:SS » — the session timer of the running CTA; subseconds truncate."""
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


# Keyword match against the play job's progress messages. The play job streams
# raw wine/umu log lines while provisioning the prefix, then the MO2 launch
# line, then « Game launched, detached… ». A message matching no keyword is
# noise: the session keeps the step it already reached.
_STEP_KEYWORDS: tuple[tuple[LaunchStep, tuple[str, ...]], ...] = (
    (LaunchStep.PROTON, ("proton", "prefix", "umu", "wine")),
    (LaunchStep.MO2, ("mod organizer", "mo2")),
    (LaunchStep.ANOMALY, ("anomaly",)),
)


def step_for_message(message: str) -> LaunchStep | None:
    """The furthest launch step a progress message talks about, `None` for noise.

    « Launching Anomaly via MO2 » mentions two steps and the furthest wins:
    at that point MO2 is launching the game, so the earlier steps are done.
    """
    lowered = message.lower()
    furthest: LaunchStep | None = None
    for step, keywords in _STEP_KEYWORDS:
        if any(keyword in lowered for keyword in keywords):
            furthest = step
    return furthest


@dataclass(slots=True)
class PlaySession:
    """The play state machine; the window feeds it and reads `phase` back.

    `job_finished` records the play job's exit code: a non-zero code means
    the game never spawned (failure toast, straight back to idle), a zero
    code means « launched, detached » and the game must now be spotted by
    the `game_running()` polls.
    """

    phase: PlayPhase = PlayPhase.IDLE
    step: LaunchStep = LaunchStep.PROTON
    job_exit: int | None = None
    running_since: float | None = None
    done_at: float | None = None
    postmortem_due: bool = False

    def start(self) -> None:
        """Begin a launch: idle -> launching, on the first step, clean slate."""
        self.phase = PlayPhase.LAUNCHING
        self.step = LaunchStep.PROTON
        self.job_exit = None
        self.running_since = None
        self.done_at = None
        self.postmortem_due = False

    def note_progress(self, message: str) -> None:
        """Advance the launch step from a progress message; noise is ignored."""
        if self.phase is not PlayPhase.LAUNCHING:
            return
        step = step_for_message(message)
        if step is not None and step.value >= self.step.value:
            self.step = step

    def job_finished(self, exit_code: int, now: float) -> None:
        """Record the play job's exit code and when it returned."""
        self.job_exit = exit_code
        self.done_at = now
        if exit_code != 0:
            # The launch failed before the game spawned: no session, no banner.
            self.phase = PlayPhase.IDLE

    def observe_game(self, running: bool, now: float) -> None:
        """Feed one `game_running()` poll.

        While launching, a live game process means the session started. While
        running, its absence ends the session — and the post-mortem is due.
        If the game never appears after a finished job, give up silently once
        the grace period has passed.
        """
        if self.phase is PlayPhase.RUNNING:
            if not running:
                self.phase = PlayPhase.IDLE
                self.postmortem_due = True
            return
        if self.phase is not PlayPhase.LAUNCHING:
            return
        if running:
            self.phase = PlayPhase.RUNNING
            self.running_since = now
        elif (
            self.job_exit == 0
            and self.done_at is not None
            and now - self.done_at >= NEVER_APPEARED_SECONDS
        ):
            self.phase = PlayPhase.IDLE

    def elapsed(self, now: float) -> float:
        """Seconds since the game was first seen alive (the session timer)."""
        if self.running_since is None:
            return 0.0
        return now - self.running_since


def cta_label(phase: PlayPhase, *, installed: bool, elapsed: float | None = None) -> str:
    """The label of the PLAY button; built at call time so `_()` sees the language."""
    if not installed:
        return _("INSTALL")
    if phase is PlayPhase.LAUNCHING:
        return _("STARTING…")
    if phase is PlayPhase.RUNNING:
        return _("IN THE ZONE · {timer}").format(timer=format_hms(elapsed or 0.0))
    return _("PLAY GAMMA")


def _step_label(step: LaunchStep) -> str:
    return {
        LaunchStep.PROTON: _("Proton"),
        LaunchStep.MO2: _("Mod Organizer 2"),
        LaunchStep.ANOMALY: _("Anomaly"),
    }[step]


def launch_steps(current: LaunchStep) -> tuple[LaunchStepInfo, ...]:
    """The three launching steps with their state, tone and blink flag.

    pending = `Tone.NONE` (the base `.lamp` background is the design's 7%
    white), running = amber blinking, done = lime.
    """
    infos: list[LaunchStepInfo] = []
    for step in LaunchStep:
        if step.value < current.value:
            state: StepState = "done"
            tone, blink = Tone.OK, False
        elif step is current:
            state = "running"
            tone, blink = Tone.WARN, True
        else:
            state = "pending"
            tone, blink = Tone.NONE, False
        infos.append(
            LaunchStepInfo(step=step, label=_step_label(step), state=state, tone=tone, blink=blink)
        )
    return tuple(infos)


def _mods_line(stats: InstallStats | None) -> StatusLine:
    # "Deployed" means *active* in MO2: a mod present on disk but disabled in
    # the modlist is not deployed. `active_mod_count` falls back to the raw
    # count when the modlist cannot be read.
    count: int | None = None
    if stats is not None:
        count = stats.active_mod_count if stats.active_mod_count is not None else stats.mod_count
    if count is None:
        return StatusLine(_("No modpack deployed yet"), Tone.MUTED)
    return StatusLine(
        _("{count} mods deployed through Mod Organizer 2").format(count=count),
        Tone.OK,
    )


_SPACE_TONES: dict[SpaceVerdict, Tone] = {
    SpaceVerdict.OK: Tone.OK,
    SpaceVerdict.TIGHT: Tone.WARN,
    SpaceVerdict.INSUFFICIENT: Tone.ERROR,
    SpaceVerdict.UNKNOWN: Tone.MUTED,
}


def _space_line(space: SpaceReport | None) -> StatusLine:
    if space is None:
        return StatusLine(_("Free space unknown"), Tone.MUTED)
    # `free_label` already handles the unreadable volume (« unknown free space »).
    return StatusLine(space.free_label, _SPACE_TONES[space.verdict])


def _update_line(update: UpdateCheck | None) -> StatusLine:
    if update is None:
        return StatusLine(_("Checking for updates…"), Tone.MUTED)
    if update.is_available:
        return StatusLine(_("Modpack update available"), Tone.WARN)
    if update.status is UpdateStatus.UP_TO_DATE:
        return StatusLine(_("Modpack up to date"), Tone.OK)
    return StatusLine(_("Modpack update status unknown"), Tone.MUTED)


def status_lines(
    stats: InstallStats | None,
    space: SpaceReport | None,
    *,
    prefix_ready: bool,
    update: UpdateCheck | None,
) -> tuple[StatusLine, ...]:
    """The four status lines of the design, from the startup probe's answers.

    A probe result still missing (`None`) renders as a muted line: the list
    never disappears, it just stays faint until the probe answers.
    """
    return (
        _mods_line(stats),
        _space_line(space),
        StatusLine(
            _("Shared Proton prefix ready") if prefix_ready else _("Proton prefix not created yet"),
            Tone.OK if prefix_ready else Tone.MUTED,
        ),
        _update_line(update),
    )
