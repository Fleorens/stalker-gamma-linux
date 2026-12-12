"""Pure decisions of the UPDATE view: subtitle, button states, merge rows.

No `gi` here. The view maps what this module returns to widgets, so every
label and tone is testable without a display. The data comes from
`updates.UpdateCheck` and `mo2.modlist_merge.MergeOutcome` — nothing is
recomputed here, only decided.
"""

from __future__ import annotations

from dataclasses import dataclass

from stalker_gamma_linux.gui.tones import Tone
from stalker_gamma_linux.i18n import _, ngettext
from stalker_gamma_linux.mo2.modlist_merge import MergeOutcome
from stalker_gamma_linux.updates import UpdateCheck, UpdateStatus

__all__ = ["MergeReportRow", "action_button", "merge_report_rows", "subtitle"]


def subtitle(check: UpdateCheck | None, *, updated: bool = False) -> str:
    """The header subtitle: "<local> → <upstream>", "Up to date · <version>" or "".

    `updated` is set after a successful run: the view then reports the version
    the update landed on (the upstream one of the last check), even if the
    check itself still says "available".
    """
    if updated:
        return _up_to_date(check)
    if check is None or check.status is UpdateStatus.UNKNOWN:
        return ""
    if check.status is UpdateStatus.AVAILABLE:
        if check.local_version and check.upstream_version:
            return f"{check.local_version} → {check.upstream_version}"
        return _("Update available")
    return _up_to_date(check)


def _up_to_date(check: UpdateCheck | None) -> str:
    version = ""
    if check is not None:
        # After an update the upstream version is the one that landed; before
        # it, the local one is what we are up to date with.
        version = check.upstream_version or check.local_version
    if version:
        return f"{_('Up to date')} · {version}"
    return _("Up to date")


def action_button(running: bool, updated: bool) -> tuple[str, bool]:
    """The header button: (label, sensitive). Disabled while running and once
    the run succeeded — updating again would be a no-op download."""
    if running:
        return (_("UPDATING…"), False)
    if updated:
        return (_("UP TO DATE"), False)
    return (_("UPDATE NOW"), True)


@dataclass(frozen=True, slots=True)
class MergeReportRow:
    """One line of the merge report: a big number and the sentence it heads."""

    number: int
    text: str
    tone: Tone


def merge_report_rows(outcome: MergeOutcome | None) -> tuple[MergeReportRow, ...]:
    """The design's three rows, from the real `MergeOutcome`; zero counts and
    a missing outcome produce no rows (nothing to report)."""
    if outcome is None or not outcome.merged:
        return ()
    rows: list[MergeReportRow] = []
    toggled = outcome.reactivated + outcome.deactivated
    if toggled:
        rows.append(
            MergeReportRow(
                number=toggled,
                text=ngettext(
                    "mod re-enabled or disabled the way you had them",
                    "mods re-enabled or disabled the way you had them",
                    toggled,
                ),
                tone=Tone.OK,
            )
        )
    if outcome.reinserted:
        rows.append(
            MergeReportRow(
                number=outcome.reinserted,
                text=ngettext(
                    "mod you added put back", "mods you added put back", outcome.reinserted
                ),
                tone=Tone.OK,
            )
        )
    if outcome.removed_upstream:
        # The number carries the count, so the sentence needs no noun and no
        # plural form ("1 removed upstream, not restored").
        rows.append(
            MergeReportRow(
                number=outcome.removed_upstream,
                text=_("removed upstream, not restored"),
                tone=Tone.MUTED,
            )
        )
    return tuple(rows)
