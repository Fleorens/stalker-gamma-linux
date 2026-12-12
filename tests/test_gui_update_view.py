"""Pure decisions of the UPDATE view: subtitle, button states, merge rows.

No GTK here: the view maps what these functions return to widgets, so every
label and tone is testable without a display. The data comes from
`updates.UpdateCheck` and `mo2.modlist_merge.MergeOutcome` — nothing is
recomputed here, only decided.
"""

from __future__ import annotations

from stalker_gamma_linux.gui.tones import Tone
from stalker_gamma_linux.gui.update_view import (
    MergeReportRow,
    action_button,
    merge_report_rows,
    subtitle,
)
from stalker_gamma_linux.mo2.modlist_merge import MergeOutcome
from stalker_gamma_linux.updates import UpdateCheck, UpdateStatus


def _check(status: UpdateStatus, **overrides: object) -> UpdateCheck:
    return UpdateCheck(status, **overrides)  # type: ignore[arg-type]


class TestSubtitle:
    def test_available_with_versions_shows_the_transition(self) -> None:
        check = _check(UpdateStatus.AVAILABLE, local_version="920", upstream_version="921")
        assert subtitle(check) == "920 → 921"

    def test_available_without_versions_is_plain(self) -> None:
        check = _check(UpdateStatus.AVAILABLE)
        assert subtitle(check) == "Update available"

    def test_up_to_date_shows_the_version(self) -> None:
        check = _check(UpdateStatus.UP_TO_DATE, local_version="920")
        assert subtitle(check) == "Up to date · 920"

    def test_up_to_date_without_version_is_plain(self) -> None:
        assert subtitle(_check(UpdateStatus.UP_TO_DATE)) == "Up to date"

    def test_unknown_is_empty(self) -> None:
        assert subtitle(_check(UpdateStatus.UNKNOWN)) == ""

    def test_no_check_is_empty(self) -> None:
        assert subtitle(None) == ""

    def test_updated_prefers_the_upstream_version(self) -> None:
        check = _check(UpdateStatus.AVAILABLE, local_version="920", upstream_version="921")
        assert subtitle(check, updated=True) == "Up to date · 921"

    def test_updated_without_any_version_is_plain(self) -> None:
        assert subtitle(None, updated=True) == "Up to date"


class TestActionButton:
    def test_idle(self) -> None:
        assert action_button(running=False, updated=False) == ("UPDATE NOW", True)

    def test_running(self) -> None:
        assert action_button(running=True, updated=False) == ("UPDATING…", False)

    def test_running_wins_over_updated(self) -> None:
        assert action_button(running=True, updated=True) == ("UPDATING…", False)

    def test_updated_disables_the_button(self) -> None:
        assert action_button(running=False, updated=True) == ("UP TO DATE", False)


def _outcome(**overrides: int) -> MergeOutcome:
    return MergeOutcome(merged=True, **overrides)  # type: ignore[arg-type]


class TestMergeReportRows:
    def test_no_outcome_means_no_rows(self) -> None:
        assert merge_report_rows(None) == ()

    def test_unmerged_outcome_means_no_rows(self) -> None:
        outcome = MergeOutcome(merged=False, reactivated=2, reinserted=1)
        assert merge_report_rows(outcome) == ()

    def test_all_three_rows_in_design_order(self) -> None:
        outcome = _outcome(reactivated=2, deactivated=1, reinserted=3, removed_upstream=1)
        rows = merge_report_rows(outcome)
        assert [row.number for row in rows] == [3, 3, 1]
        assert [row.tone for row in rows] == [Tone.OK, Tone.OK, Tone.MUTED]
        assert rows[0].text == "mods re-enabled or disabled the way you had them"
        assert rows[1].text == "mods you added put back"
        assert rows[2].text == "removed upstream, not restored"

    def test_zero_counts_are_omitted(self) -> None:
        outcome = _outcome(reactivated=0, deactivated=0, reinserted=0, removed_upstream=0)
        assert merge_report_rows(outcome) == ()

    def test_kept_entries_alone_produce_no_rows(self) -> None:
        # Entries kept upstream are not a change the player made — nothing
        # to report there (the orchestrator's own report text covers it).
        outcome = _outcome(kept_upstream_entries=4)
        assert merge_report_rows(outcome) == ()

    def test_singular_wording(self) -> None:
        outcome = _outcome(reactivated=1, deactivated=0, reinserted=1, removed_upstream=1)
        rows = merge_report_rows(outcome)
        assert rows[0].text == "mod re-enabled or disabled the way you had them"
        assert rows[1].text == "mod you added put back"
        assert rows[2].text == "removed upstream, not restored"


def test_merge_report_row_is_a_dataclass() -> None:
    row = MergeReportRow(number=2, text="mods", tone=Tone.OK)
    assert (row.number, row.text, row.tone) == (2, "mods", Tone.OK)
