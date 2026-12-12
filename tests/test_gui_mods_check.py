"""Pure decisions of the MODS view: counters, finding rows, repair-card labels.

No GTK here: every count, label and tone the view renders is decided in
`gui.mods_check`, so the view only maps them to widgets.
"""

from __future__ import annotations

from pathlib import Path

from stalker_gamma_linux.gui.format import UNKNOWN
from stalker_gamma_linux.gui.mods_check import (
    FindingKind,
    counters,
    finding_rows,
    repair_button_label,
    repair_confirm_text,
    repair_idle_text,
    repairable_count,
)
from stalker_gamma_linux.gui.tones import Tone
from stalker_gamma_linux.integrity.report import IntegrityReport

MODS_DIR = Path("/install/gamma/mods")

MOD_A = "101- Mod A"
MOD_B = "102- Mod B"


def _report(**overrides: object) -> IntegrityReport:
    defaults: dict[str, object] = {"mods_dir": MODS_DIR, "scanned_files": 84210}
    defaults.update(overrides)
    return IntegrityReport(**defaults)


class TestCounters:
    def test_unknown_before_the_first_check(self) -> None:
        cells = counters(None)

        assert [cell.label for cell in cells] == [
            "Files checked",
            "Modified",
            "Missing",
            "Added by you",
        ]
        assert all(cell.value == UNKNOWN for cell in cells)
        assert all(cell.tone is Tone.NONE for cell in cells)

    def test_numbers_and_tones_once_a_check_ran(self) -> None:
        report = _report(
            changed=(f"{MOD_A}/gamedata/x.ltx",),
            removed=(f"{MOD_A}/textures/z.dds",),
            added=(f"{MOD_A}/my.ltx",),
        )

        cells = counters(report)

        assert [cell.value for cell in cells] == ["84,210", "1", "1", "1"]
        assert [cell.tone for cell in cells] == [Tone.NONE, Tone.WARN, Tone.ERROR, Tone.NONE]

    def test_neutral_when_the_check_is_clean(self) -> None:
        """Added files alone are not damage: the counters stay undecorated."""
        report = _report(added=(f"{MOD_A}/my.ltx",))

        cells = counters(report)

        assert [cell.value for cell in cells] == ["84,210", "0", "0", "1"]
        assert all(cell.tone is Tone.NONE for cell in cells)


class TestFindingRows:
    def test_rows_group_files_by_mod_then_by_kind(self) -> None:
        report = _report(
            changed=(f"{MOD_A}/gamedata/x.ltx", f"{MOD_B}/scripts/y.script"),
            removed=(f"{MOD_A}/textures/z.dds",),
            added=(f"{MOD_A}/my.ltx",),
        )

        rows = finding_rows(report)

        assert [(row.kind, row.path, row.mod) for row in rows] == [
            (FindingKind.MODIFIED, f"{MOD_A}/gamedata/x.ltx", MOD_A),
            (FindingKind.MISSING, f"{MOD_A}/textures/z.dds", MOD_A),
            (FindingKind.ADDED, f"{MOD_A}/my.ltx", MOD_A),
            (FindingKind.MODIFIED, f"{MOD_B}/scripts/y.script", MOD_B),
        ]

    def test_kind_labels_and_tones(self) -> None:
        assert FindingKind.MODIFIED.label == "Modified"
        assert FindingKind.MODIFIED.tone is Tone.WARN
        assert FindingKind.MISSING.label == "Missing"
        assert FindingKind.MISSING.tone is Tone.ERROR
        assert FindingKind.ADDED.label == "Added"
        assert FindingKind.ADDED.tone is Tone.MUTED

    def test_loose_files_are_labelled(self) -> None:
        report = _report(changed=("loose.ltx",))

        row = finding_rows(report)[0]

        assert row.mod == ""
        assert row.mod_label == "(loose files under mods/)"


class TestRepairCard:
    def test_repairable_count_excludes_withheld_mods(self) -> None:
        """Only what `verify --repair` would actually touch is promised."""
        report = _report(changed=(f"{MOD_A}/gamedata/x.ltx",))

        assert repairable_count(report, upstream=frozenset({MOD_A})) == 1
        assert repairable_count(report, upstream=frozenset()) == 0

    def test_repairable_count_excludes_mods_holding_user_files(self) -> None:
        report = _report(
            changed=(f"{MOD_A}/gamedata/x.ltx",),
            added=(f"{MOD_A}/my.ltx",),
        )

        assert repairable_count(report, upstream=frozenset({MOD_A})) == 0

    def test_button_label_is_plural(self) -> None:
        assert repair_button_label(1) == "Repair 1 mod"
        assert repair_button_label(3) == "Repair 3 mods"

    def test_idle_text(self) -> None:
        assert repair_idle_text(3) == (
            "3 modpack mods can be repaired. Files you added are left alone."
        )
        assert repair_idle_text(1) == (
            "1 modpack mod can be repaired. Files you added are left alone."
        )

    def test_confirm_text(self) -> None:
        assert repair_confirm_text(3) == (
            "The 3 damaged modpack mods will be re-downloaded and reinstalled. Your own files stay."
        )
        assert repair_confirm_text(1) == (
            "The 1 damaged modpack mod will be re-downloaded and reinstalled. Your own files stay."
        )
