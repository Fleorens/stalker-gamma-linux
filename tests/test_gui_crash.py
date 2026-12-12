"""Pure decisions of the CRASH REPORT view: verdict card, trace lines, suspects.

No GTK here: the tone, the title, the sentence and the row contents are all
decided in `gui.crash`, so the view only maps them to widgets. The data comes
from `postmortem` — nothing is recomputed, only presented.
"""

from __future__ import annotations

from pathlib import Path

from stalker_gamma_linux.gui.crash import (
    TraceLineKind,
    no_suspect_note,
    suspect_file_line,
    suspect_footnote,
    suspect_rows,
    trace_lines,
    verdict,
)
from stalker_gamma_linux.gui.tones import Tone
from stalker_gamma_linux.mo2.diagnostics import UsvfsDiagnosis
from stalker_gamma_linux.postmortem.attribution import Attribution, Suspect
from stalker_gamma_linux.postmortem.outcome import SessionEnd, SessionOutcome
from stalker_gamma_linux.postmortem.report import headline
from stalker_gamma_linux.postmortem.result import Finding, Postmortem

ROOT = Path("/install")


def _pm(finding: Finding, **overrides: object) -> Postmortem:
    defaults: dict[str, object] = {"finding": finding, "root": ROOT}
    defaults.update(overrides)
    return Postmortem(**defaults)  # type: ignore[arg-type]


class TestVerdict:
    def test_engine_crash_is_blood_with_the_report_sentence(self) -> None:
        pm = _pm(Finding.ENGINE_CRASH)

        card = verdict(pm)

        assert card.tone is Tone.ERROR
        assert card.title == "ENGINE CRASH"
        assert card.sentence == headline(pm)

    def test_clean_exit_is_lime(self) -> None:
        card = verdict(_pm(Finding.CLEAN_SESSION))

        assert card.tone is Tone.OK
        assert card.title == "CLEAN EXIT"
        assert card.sentence == headline(_pm(Finding.CLEAN_SESSION))

    def test_usvfs_is_amber_and_carries_the_diagnosis_message(self) -> None:
        usvfs = UsvfsDiagnosis(
            active=False,
            checked_log=Path("/logs/usvfs.log"),
            enabled_mod_count=3,
            message="Repair the prefix if it happens again.",
        )
        pm = _pm(Finding.USVFS_INACTIVE, usvfs=usvfs)

        card = verdict(pm)

        assert card.tone is Tone.WARN
        assert card.title == "USVFS DIED"
        assert card.detail == "Repair the prefix if it happens again."

    def test_launch_failure_carries_the_remedy_message(self) -> None:
        pm = _pm(Finding.LAUNCH_FAILURE, launch_failure="Reinstall the prefix.")

        card = verdict(pm)

        assert card.tone is Tone.ERROR
        assert card.title == "LAUNCH FAILURE"
        assert card.detail == "Reinstall the prefix."

    def test_out_of_memory_is_blood(self) -> None:
        card = verdict(_pm(Finding.OUT_OF_MEMORY))

        assert card.tone is Tone.ERROR
        assert card.title == "OUT OF MEMORY"

    def test_missing_or_truncated_log_cannot_conclude(self) -> None:
        for finding in (Finding.NO_ENGINE_LOG, Finding.INCONCLUSIVE):
            card = verdict(_pm(finding))

            assert card.tone is Tone.MUTED
            assert card.title == "CANNOT CONCLUDE"

    def test_titles_carry_their_casing(self) -> None:
        # GTK CSS has no text-transform: the uppercase look lives in the data.
        card = verdict(_pm(Finding.ENGINE_CRASH))

        assert card.title == card.title.upper()


class TestTraceLines:
    def _excerpt(self, *lines: str) -> Postmortem:
        session = SessionEnd(
            outcome=SessionOutcome.ENGINE_CRASH,
            excerpt=lines,
        )
        return _pm(Finding.ENGINE_CRASH, session=session)

    def test_fatal_markers_are_blood(self) -> None:
        pm = self._excerpt("FATAL ERROR", "stack trace:")

        kinds = [line.kind for line in trace_lines(pm)]

        assert kinds == [TraceLineKind.FATAL, TraceLineKind.FATAL]

    def test_out_of_memory_marker_is_fatal_too(self) -> None:
        pm = self._excerpt("Out of memory. Memory request: 2048000 K")

        assert trace_lines(pm)[0].kind is TraceLineKind.FATAL

    def test_the_post_crash_dump_is_faint(self) -> None:
        pm = self._excerpt(
            "SymInit: Symbol-SearchPath: '...'",
            "OS-Version: 6.2.9200",
            "at address 0x0000:00012345",
        )

        kinds = [line.kind for line in trace_lines(pm)]

        assert kinds == [TraceLineKind.STACK] * 3

    def test_ordinary_and_application_error_lines_stay_log(self) -> None:
        # The `! [ERROR]` line Anomaly emits during normal play must NOT read
        # as a crash marker (the anchored patterns of `postmortem.markers`).
        pm = self._excerpt(
            "Renderer: D3D9",
            "! [ERROR] --- Failed to load script mags_patches",
            "  attempt to index local 'sec' (a nil value)",
        )

        kinds = [line.kind for line in trace_lines(pm)]

        assert kinds == [TraceLineKind.LOG] * 3

    def test_no_excerpt_means_no_trace(self) -> None:
        assert trace_lines(_pm(Finding.CLEAN_SESSION)) == ()


class TestSuspects:
    def test_rows_are_numbered_in_list_order(self) -> None:
        suspects = (
            Suspect(
                mod="Ballistics overhaul",
                relative="Ballistics overhaul/gamedata/scripts/grok_bo.script",
                reference="grok_bo.script",
            ),
            Suspect(
                mod="Weapon tweaks patch",
                relative="Weapon tweaks patch/gamedata/scripts/grok_bo.script",
                reference="grok_bo.script",
            ),
        )
        pm = _pm(Finding.ENGINE_CRASH, attribution=Attribution(suspects=suspects))

        rows = suspect_rows(pm)

        assert [row.number for row in rows] == [1, 2]
        assert rows[0].mod == "Ballistics overhaul"
        assert rows[0].file == "gamedata/scripts/grok_bo.script"
        assert rows[0].reference == "grok_bo.script"

    def test_no_role_is_invented_from_the_attribution_data(self) -> None:
        # The attribution knows which mods provide the file, not which one MO2
        # loads last: the rows carry the file and the reference, nothing more.
        suspect = Suspect(
            mod="Ballistics overhaul",
            relative="Ballistics overhaul/gamedata/scripts/grok_bo.script",
            reference="grok_bo.script",
        )
        pm = _pm(Finding.ENGINE_CRASH, attribution=Attribution(suspects=(suspect,)))

        row = suspect_rows(pm)[0]

        assert row.file == "gamedata/scripts/grok_bo.script"
        assert row.reference == "grok_bo.script"

    def test_no_suspects_means_no_rows(self) -> None:
        assert suspect_rows(_pm(Finding.ENGINE_CRASH)) == ()

    def test_file_line_reuses_the_report_wording_without_its_indent(self) -> None:
        # The msgid keeps `postmortem.report`'s leading indentation so the
        # existing French translation matches; the view strips it.
        row = suspect_rows(
            _pm(
                Finding.ENGINE_CRASH,
                attribution=Attribution(
                    suspects=(
                        Suspect(
                            mod="Ballistics overhaul",
                            relative="Ballistics overhaul/gamedata/scripts/grok_bo.script",
                            reference="grok_bo.script",
                        ),
                    )
                ),
            )
        )[0]

        assert suspect_file_line(row) == (
            "gamedata/scripts/grok_bo.script  (named as: grok_bo.script)"
        )

    def test_footnote_and_note_are_translated_strings(self) -> None:
        assert suspect_footnote() == "Suspects, not a verdict. Disable #1 first in Mod Organizer 2."
        assert no_suspect_note() == (
            "No mod could be named: the trace does not mention a file that any "
            "installed mod provides."
        )
