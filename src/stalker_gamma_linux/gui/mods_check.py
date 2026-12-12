"""Pure decisions of the MODS view: counters, finding rows, repair-card labels.

No `gi` here. The view maps what this module returns to widgets, so every
count, label and tone is testable without a display. The data itself comes
from `integrity.report` — nothing is recomputed here, only decided.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from stalker_gamma_linux.gui.format import UNKNOWN
from stalker_gamma_linux.gui.tones import Tone
from stalker_gamma_linux.i18n import _, ngettext
from stalker_gamma_linux.integrity import repair as repair_module
from stalker_gamma_linux.integrity.report import IntegrityReport, group_by_mod

__all__ = [
    "CounterCell",
    "FindingKind",
    "FindingRow",
    "counters",
    "finding_rows",
    "repair_button_label",
    "repair_confirm_text",
    "repair_idle_text",
    "repair_running_text",
    "repair_done_text",
    "repairable_count",
]

_COUNTER_LABELS = (
    _("Files checked"),
    _("Modified"),
    _("Missing"),
    _("Added by you"),
)


@dataclass(frozen=True, slots=True)
class CounterCell:
    """One counter card: label, display value, tone of the value."""

    label: str
    value: str
    tone: Tone


def counters(report: IntegrityReport | None) -> list[CounterCell]:
    """The four counter cards; "—" everywhere before the first check.

    Tone follows the design: Modified amber and Missing blood only once a
    check found them — zero, and every pre-check state, stay undecorated.
    """
    if report is None:
        return [
            CounterCell(label=label, value=UNKNOWN, tone=Tone.NONE) for label in _COUNTER_LABELS
        ]
    values = (
        f"{report.scanned_files:,}",
        str(len(report.changed)),
        str(len(report.removed)),
        str(len(report.added)),
    )
    tones = (
        Tone.NONE,
        Tone.WARN if report.changed else Tone.NONE,
        Tone.ERROR if report.removed else Tone.NONE,
        Tone.NONE,
    )
    return [
        CounterCell(label=label, value=value, tone=tone)
        for label, value, tone in zip(_COUNTER_LABELS, values, tones, strict=True)
    ]


class FindingKind(Enum):
    """What happened to a file, in the words the design uses."""

    MODIFIED = "modified"
    MISSING = "missing"
    ADDED = "added"

    @property
    def label(self) -> str:
        return _LABELS[self]

    @property
    def tone(self) -> Tone:
        return _TONES[self]


_LABELS = {
    FindingKind.MODIFIED: _("Modified"),
    FindingKind.MISSING: _("Missing"),
    FindingKind.ADDED: _("Added"),
}

# Added files are the user's own — information, not damage: faint, never amber.
_TONES = {
    FindingKind.MODIFIED: Tone.WARN,
    FindingKind.MISSING: Tone.ERROR,
    FindingKind.ADDED: Tone.MUTED,
}


@dataclass(frozen=True, slots=True)
class FindingRow:
    """One damaged-or-added file, with the mod that owns it."""

    kind: FindingKind
    path: str
    mod: str

    @property
    def mod_label(self) -> str:
        """The owning mod, or the loose-files note `format_report` uses."""
        return self.mod or _("(loose files under mods/)")


def finding_rows(report: IntegrityReport) -> list[FindingRow]:
    """One row per differing file, grouped by mod (`group_by_mod` order).

    Within a mod: modified, then missing, then added — the symptom first,
    the user's own files last.
    """
    rows: list[FindingRow] = []
    for finding in group_by_mod(report):
        for kind, paths in (
            (FindingKind.MODIFIED, finding.changed),
            (FindingKind.MISSING, finding.removed),
            (FindingKind.ADDED, finding.added),
        ):
            rows.extend(FindingRow(kind=kind, path=path, mod=finding.name) for path in paths)
    return rows


def repairable_count(report: IntegrityReport, *, upstream: frozenset[str]) -> int:
    """How many damaged mods `verify --repair` would actually touch.

    Same split the CLI applies (`build_repair_plan`): mods outside the modpack
    definition and mods holding files the user added are withheld, and are
    never promised by the repair card.
    """
    return len(repair_module.build_repair_plan(report, upstream).repairable)


def repair_button_label(count: int) -> str:
    return ngettext("Repair {count} mod", "Repair {count} mods", count).format(count=count)


def repair_idle_text(count: int) -> str:
    template = ngettext(
        "{count} modpack mod can be repaired. Files you added are left alone.",
        "{count} modpack mods can be repaired. Files you added are left alone.",
        count,
    )
    return template.format(count=count)


def repair_confirm_text(count: int) -> str:
    template = ngettext(
        "The {count} damaged modpack mod will be re-downloaded and reinstalled. "
        "Your own files stay.",
        "The {count} damaged modpack mods will be re-downloaded and reinstalled. "
        "Your own files stay.",
        count,
    )
    return template.format(count=count)


def repair_running_text() -> str:
    return _("Repairing…")


def repair_done_text() -> str:
    return _("Repaired. New reference recorded.")
