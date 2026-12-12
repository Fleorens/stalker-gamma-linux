"""Decisions of the DIAGNOSTIC view — pure module, no GTK (T23 slice 5).

Turns a `doctor` report into the accordion rows of the view (design §3):
one row per environment requirement, with its status text + tone and its fix
(a distro command for the selected family, the umu-launcher install action,
or none). The collection itself (`doctor.build_full_report`, several
subprocesses) stays with the caller, in a thread — like `gui/summary.py` on
the home screen.

Also decides what the view header says: the missing count shared by the
status pill, the nav dot and the subtitle.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from stalker_gamma_linux.environment.commands import INSTALL_COMMANDS
from stalker_gamma_linux.environment.distro import Distro, DistroFamily
from stalker_gamma_linux.environment.models import DISK_SPACE_KEY, Requirement, Status
from stalker_gamma_linux.gui.tones import Tone
from stalker_gamma_linux.i18n import _, ngettext

__all__ = [
    "DiagnosticRow",
    "DistroTab",
    "accordion_rows",
    "active_tab",
    "distro_tabs",
    "missing_count",
    "status_display",
    "subtitle",
]

# The one prerequisite we install ourselves (official zipapp, no sudo).
UMU_KEY = "umu-launcher"


@dataclass(frozen=True, slots=True)
class DiagnosticRow:
    """One accordion row: a requirement, its status, and what fixes it."""

    name: str
    detail: str
    status_text: str
    tone: Tone
    # Distro command for the selected family; a caveat rides along as a shell
    # comment (`for_family` appends it). `None` when there is no command.
    command: str | None = None
    # The umu-launcher row gets the INSTALL button (we run `install_umu`
    # ourselves) instead of a copyable command.
    umu_install: bool = False

    @property
    def has_fix(self) -> bool:
        """The design shows the "+" only when a fix exists; rows without one
        stay collapsed and unclickable."""
        return self.command is not None or self.umu_install


def status_display(status: Status) -> tuple[str, Tone]:
    """Status text and tone of one row (design §3 vocabulary).

    Built per call: `_()` must see the language active when the view is drawn.
    """
    return {
        Status.OK: (_("OK"), Tone.OK),
        # Distinct msgid from the MODS "Missing" files ("Disparus" in French):
        # a prerequisite that is not there is "Absent" → "Manquant".
        Status.MISSING: (_("Absent"), Tone.WARN),
        Status.OUTDATED: (_("Outdated"), Tone.WARN),
        Status.UNAVAILABLE: (_("Not available here"), Tone.MUTED),
        Status.OPTIONAL: (_("Not installed"), Tone.MUTED),
    }[status]


def accordion_rows(
    requirements: Sequence[Requirement], family: DistroFamily
) -> tuple[DiagnosticRow, ...]:
    """One row per requirement, in the report's order (the CLI's order)."""
    rows: list[DiagnosticRow] = []
    for requirement in requirements:
        text, tone = status_display(requirement.status)
        if requirement.key == DISK_SPACE_KEY and requirement.status is Status.MISSING:
            # "Absent" reads wrong for a volume that is there but too small.
            text = _("Not enough space")
        command, umu_install = _fix_for(requirement, family)
        rows.append(
            DiagnosticRow(
                name=requirement.name,
                detail=requirement.detail,
                status_text=text,
                tone=tone,
                command=command,
                umu_install=umu_install,
            )
        )
    return tuple(rows)


def _fix_for(requirement: Requirement, family: DistroFamily) -> tuple[str | None, bool]:
    """The fix of one row: the umu action, a distro command, or none.

    Only the statuses that block get a fix — the accordion lists things to
    fix: OK rows have nothing, UNAVAILABLE is a constat, OPTIONAL rows are
    niceties the design shows faint and unexpandable.
    """
    if not requirement.status.is_blocking:
        return (None, False)
    if requirement.key == UMU_KEY:
        # The one prerequisite with no distro package everywhere: we install
        # it ourselves (zipapp → ~/.local/bin, no sudo), so the row gets the
        # INSTALL button rather than a command to copy.
        return (None, True)
    command = INSTALL_COMMANDS.get(requirement.key) if requirement.key else None
    if command is None:
        return (None, False)
    return (command.for_family(family), False)


@dataclass(frozen=True, slots=True)
class DistroTab:
    """One toolbar tab: a stable `key`, the UPPERCASE label (GTK CSS has no
    text-transform, so the data carries the casing) and the distro family its
    commands come from. DEBIAN and UBUNTU share the Debian family — same
    package manager; the tabs differ only in which one the detected distro
    highlights."""

    key: str
    label: str
    family: DistroFamily


def distro_tabs() -> tuple[DistroTab, ...]:
    """The four tabs of the toolbar, in the design's order."""
    return (
        DistroTab(key="fedora", label=_("FEDORA"), family=DistroFamily.FEDORA),
        DistroTab(key="arch", label=_("ARCH"), family=DistroFamily.ARCH),
        DistroTab(key="debian", label=_("DEBIAN"), family=DistroFamily.DEBIAN),
        DistroTab(key="ubuntu", label=_("UBUNTU"), family=DistroFamily.DEBIAN),
    )


def active_tab(distro: Distro) -> int | None:
    """Index of the tab the detected distro selects, `None` when the family is
    unknown (no tab highlighted; rows then carry no distro command).

    Ubuntu is detected as the Debian family, so it is told apart by its name:
    the UBUNTU tab lights up, with the same commands as DEBIAN.
    """
    tabs = distro_tabs()
    if distro.family is DistroFamily.DEBIAN and "ubuntu" in distro.pretty_name.lower():
        return _index_of(tabs, "ubuntu")
    return _index_of(tabs, distro.family.value)


def _index_of(tabs: Sequence[DistroTab], key: str) -> int | None:
    for index, tab in enumerate(tabs):
        if tab.key == key:
            return index
    return None


def missing_count(requirements: Sequence[Requirement]) -> int:
    """The count the header pill and the DIAGNOSTIC nav dot carry — same rule
    as `gui.summary.summarize`: the blocking requirements of the report."""
    return sum(1 for requirement in requirements if requirement.status.is_blocking)


def subtitle(missing: int) -> str:
    """The view subtitle, carrying the same count as the pill and the dot."""
    if missing <= 0:
        return _("All prerequisites satisfied.")
    template = ngettext(
        "{count} thing to fix. The game can still run.",
        "{count} things to fix. The game can still run.",
        missing,
    )
    return template.format(count=missing)
