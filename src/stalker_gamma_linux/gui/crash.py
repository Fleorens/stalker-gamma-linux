"""Pure decisions of the CRASH REPORT view (T23 slice 8, design §6).

No `gi` here: the verdict card, the trace lines and the suspect rows are all
decided in this module, the view only maps them to widgets. The data comes
from `postmortem` — nothing is recomputed, only presented: the sentence is
`report.headline`, the trace is `Postmortem.excerpt`, the suspects are
`Attribution.suspects`.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto

from stalker_gamma_linux.gui.tones import Tone
from stalker_gamma_linux.i18n import _
from stalker_gamma_linux.postmortem import markers
from stalker_gamma_linux.postmortem.report import headline
from stalker_gamma_linux.postmortem.result import Finding, Postmortem

__all__ = [
    "SuspectRow",
    "TraceLine",
    "TraceLineKind",
    "Verdict",
    "no_suspect_note",
    "suspect_file_line",
    "suspect_footnote",
    "suspect_rows",
    "trace_lines",
    "verdict",
]


@dataclass(frozen=True, slots=True)
class Verdict:
    """The verdict card: a tone, a short title, one sentence, an optional detail.

    The title is uppercased in the data: GTK CSS has no text-transform, so the
    casing the design shows (Oswald uppercase) is carried here, like the nav
    labels do. The sentence is `report.headline` — the CLI report's own wording.
    """

    tone: Tone
    title: str
    sentence: str
    detail: str | None = None


_TITLES: dict[Finding, str] = {
    Finding.LAUNCH_FAILURE: _("Launch failure"),
    Finding.OUT_OF_MEMORY: _("Out of memory"),
    Finding.ENGINE_CRASH: _("Engine crash"),
    Finding.USVFS_INACTIVE: _("USVFS died"),
    Finding.CLEAN_SESSION: _("Clean exit"),
    Finding.NO_ENGINE_LOG: _("Cannot conclude"),
    Finding.INCONCLUSIVE: _("Cannot conclude"),
}

_TONES: dict[Finding, Tone] = {
    Finding.LAUNCH_FAILURE: Tone.ERROR,
    Finding.OUT_OF_MEMORY: Tone.ERROR,
    Finding.ENGINE_CRASH: Tone.ERROR,
    Finding.USVFS_INACTIVE: Tone.WARN,
    Finding.CLEAN_SESSION: Tone.OK,
    Finding.NO_ENGINE_LOG: Tone.MUTED,
    Finding.INCONCLUSIVE: Tone.MUTED,
}


def verdict(postmortem: Postmortem) -> Verdict:
    """The card the design describes: title in the verdict tone, one sentence.

    `detail` carries the actionable message the text report already gives for
    the two findings whose remedy is not the sentence itself: the launch
    failure's own message, and the USVFS diagnosis.
    """
    finding = postmortem.finding
    detail: str | None = None
    if finding is Finding.LAUNCH_FAILURE:
        detail = postmortem.launch_failure
    elif finding is Finding.USVFS_INACTIVE and postmortem.usvfs is not None:
        detail = postmortem.usvfs.message
    return Verdict(
        tone=_TONES[finding],
        title=_TITLES[finding].upper(),
        sentence=headline(postmortem),
        detail=detail,
    )


class TraceLineKind(Enum):
    """The role of an excerpt line in the trace block."""

    LOG = auto()  # ordinary engine log line — console green
    FATAL = auto()  # the engine's fatal marker — blood
    STACK = auto()  # the post-crash dump — faint


@dataclass(frozen=True, slots=True)
class TraceLine:
    text: str
    kind: TraceLineKind


def trace_lines(postmortem: Postmortem) -> tuple[TraceLine, ...]:
    """The excerpt, each line classified for the console block.

    Empty unless the session ended badly: `Postmortem.excerpt` is empty for a
    clean or inconclusive session, so the view shows no trace block then. The
    classification reuses `postmortem.markers` — the same anchored patterns the
    verdict itself was read with, so an application `! [ERROR]` line from normal
    play never reads as a crash marker.
    """
    return tuple(_classify(line) for line in postmortem.excerpt)


def _classify(line: str) -> TraceLine:
    if (
        markers.FATAL_ERROR_RE.match(line)
        or markers.OUT_OF_MEMORY_RE.match(line)
        or markers.STACK_TRACE_RE.match(line)
    ):
        return TraceLine(text=line, kind=TraceLineKind.FATAL)
    if markers.CRASH_DUMP_RE.match(line):
        return TraceLine(text=line, kind=TraceLineKind.STACK)
    return TraceLine(text=line, kind=TraceLineKind.LOG)


@dataclass(frozen=True, slots=True)
class SuspectRow:
    """One numbered suspect: the mod to look at, the file it provides.

    No "winning provider / overridden" role: the attribution knows which mods
    provide the file named in the trace, not which one MO2 loads last — naming
    a winner would be a guess. The footnote carries the "look first" guidance.
    """

    number: int
    mod: str
    file: str
    reference: str


_LOOSE_FILES = _("(loose files under mods/)")


def suspect_rows(postmortem: Postmortem) -> tuple[SuspectRow, ...]:
    """The attribution's suspects, numbered in the order they are listed."""
    return tuple(
        SuspectRow(
            number=index,
            mod=suspect.mod or _LOOSE_FILES,
            file=suspect.within_mod,
            reference=suspect.reference,
        )
        for index, suspect in enumerate(postmortem.attribution.suspects, start=1)
    )


def suspect_file_line(row: SuspectRow) -> str:
    """The file line under a suspect's mod name.

    Reuses `postmortem.report`'s translated wording — the msgid keeps its
    leading indentation so the existing French translation matches; the view
    strips it for its own layout.
    """
    return (
        _("      {path}  (named as: {reference})")
        .format(path=row.file, reference=row.reference)
        .strip()
    )


def suspect_footnote() -> str:
    """The line under the suspects — the design's own wording."""
    return _("Suspects, not a verdict. Disable #1 first in Mod Organizer 2.")


def no_suspect_note() -> str:
    """The muted line shown when the trace names no file any mod provides.

    The first sentence of `report.py`'s no-suspect line: its second sentence
    ("the excerpt below…") points at the text report's layout, not this view's.
    """
    return _(
        "No mod could be named: the trace does not mention a file that any installed mod provides."
    )
