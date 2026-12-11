"""Decisions of the INSTALL view — GTK-independent.

The view itself (`gui/windows/views/install.py`) only lays out widgets; every
number, label and verdict shown there is decided here. Thresholds come from
`sizing` and `space` so the GUI never invents its own constants. Labels are
built per call (never cached at module level) because the translation table
is resolved at import time of `i18n`.
"""

from __future__ import annotations

from pathlib import Path

from stalker_gamma_linux import sizing
from stalker_gamma_linux.gui.format import format_gib
from stalker_gamma_linux.gui.play_session import format_hms
from stalker_gamma_linux.gui.space import SpaceReport, SpaceVerdict
from stalker_gamma_linux.gui.tones import Tone
from stalker_gamma_linux.i18n import _
from stalker_gamma_linux.state import InstallState, planned_steps

__all__ = [
    "import_step_labels",
    "install_path_for_volume",
    "interrupted_note",
    "interrupted_step",
    "plan_step_labels",
    "plan_step_states",
    "space_caption",
    "start_button_label",
    "time_line",
    "verdict_label",
    "verdict_tone",
]

# Step 2..4 of the card map the pipeline steps onto the design's four steps.
_DOWNLOAD_STEPS: tuple[str, ...] = ("anomaly", "gamma", "reshade")
_PREFIX_STEPS: tuple[str, ...] = ("prefix", "mo2")
_OPTIONAL_STEPS: tuple[str, ...] = ("shortcut", "steam")

_VERDICT_TONES: dict[SpaceVerdict, Tone] = {
    SpaceVerdict.OK: Tone.OK,
    SpaceVerdict.TIGHT: Tone.WARN,
    SpaceVerdict.INSUFFICIENT: Tone.ERROR,
    SpaceVerdict.UNKNOWN: Tone.MUTED,
}


def interrupted_step(install_state: InstallState, *, planned: tuple[str, ...]) -> int | None:
    """1-based index of the first undone planned step, `None` when there is nothing to resume.

    `None` covers both a fresh install (no planned step done) and a finished
    one (all planned steps done). Anything in between is an interrupted
    install: the completed steps will be skipped on the next run.
    """
    if not planned:
        return None
    done = [install_state.is_done(step) for step in planned]
    if not any(done) or all(done):
        return None
    return done.index(False) + 1


def start_button_label(*, insufficient: bool, interrupted: int | None) -> str:
    """The primary button caption: blocked, resume, or fresh start."""
    if insufficient:
        return _("NOT ENOUGH SPACE")
    if interrupted is not None:
        return _("RESUME INSTALL")
    return _("START INSTALL")


def verdict_tone(verdict: SpaceVerdict) -> Tone:
    """The tone vocabulary colour of a space verdict."""
    return _VERDICT_TONES[verdict]


def verdict_label(report: SpaceReport) -> str:
    """The "212 GiB · tight" row beside the install path."""
    if report.verdict is SpaceVerdict.OK:
        word = _("enough")
    elif report.verdict is SpaceVerdict.TIGHT:
        word = _("tight")
    elif report.verdict is SpaceVerdict.INSUFFICIENT:
        word = _("not enough")
    else:
        word = _("unknown")
    return _("{size} · {verdict}").format(size=report.free_size, verdict=word)


def install_path_for_volume(mount: Path, current: Path) -> Path:
    """Where the install goes when a volume chip is picked.

    A path already on the chosen volume stays untouched; anything else gets
    the default layout (`<mount>/Games/GAMMA`).
    """
    if current == mount or current.is_relative_to(mount):
        return current
    return mount / "Games" / "GAMMA"


def plan_step_labels() -> tuple[str, ...]:
    """The four numbered steps of the "Fresh install" card (design labels).

    The "~160 GiB" figure is the blocking free-space threshold from `sizing`
    (MINIMUM_FREE_GIB), not a new constant.
    """
    return (
        _("Prerequisites check"),
        _("Anomaly and the GAMMA modpack (~{gib} GiB)").format(gib=sizing.MINIMUM_FREE_GIB),
        _("Proton prefix and Mod Organizer 2"),
        _("Shortcut, optionally in Steam"),
    )


def import_step_labels() -> tuple[str, ...]:
    """The three numbered steps of the "Already on disk" card (design labels)."""
    return (
        _("Point to the folder"),
        _("Anomaly and MO2 adopted in place, nothing copied"),
        _("Only the missing steps run"),
    )


def plan_step_states(
    install_state: InstallState, *, shortcut: bool, steam: bool
) -> tuple[bool, bool, bool, bool]:
    """Done flags for the four design steps, from the persisted install state.

    Step 1 (prerequisites) is never "done" here — its live state is the lamp
    row of the card. Step 4 stays pending when no optional step is planned.
    """
    planned = set(planned_steps(shortcut=shortcut, steam=steam))
    optional_planned = [step for step in _OPTIONAL_STEPS if step in planned]
    return (
        False,
        all(install_state.is_done(step) for step in _DOWNLOAD_STEPS),
        all(install_state.is_done(step) for step in _PREFIX_STEPS),
        bool(optional_planned) and all(install_state.is_done(step) for step in optional_planned),
    )


def interrupted_note(step: int) -> str:
    """The amber line under the steps of an interrupted install."""
    return _("Interrupted at step {step}. Completed steps will be skipped.").format(step=step)


def space_caption() -> str:
    """The line under the gauge: "160 GiB minimum · 250 GiB recommended"."""
    return _("{minimum} minimum · {recommended} recommended").format(
        minimum=format_gib(sizing.MINIMUM_FREE_BYTES),
        recommended=format_gib(sizing.RECOMMENDED_FREE_BYTES),
    )


def time_line(elapsed: float, fraction: float) -> str:
    """The running headline: "Elapsed HH:MM:SS · about HH:MM:SS left".

    No estimate before the first progress (fraction 0) or once done: the
    remaining time would be a division by zero or a nonsense zero.
    """
    if 0.0 < fraction < 1.0:
        remaining = elapsed * (1.0 - fraction) / fraction
        return _("Elapsed {elapsed} · about {remaining} left").format(
            elapsed=format_hms(elapsed), remaining=format_hms(remaining)
        )
    return _("Elapsed {elapsed}").format(elapsed=format_hms(elapsed))
