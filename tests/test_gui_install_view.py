"""Decisions of the INSTALL view (`gui.install_view`) — pure module, no GTK."""

from __future__ import annotations

from pathlib import Path

import pytest

from stalker_gamma_linux.gui import install_view
from stalker_gamma_linux.gui.space import SpaceReport, SpaceVerdict
from stalker_gamma_linux.gui.tones import Tone
from stalker_gamma_linux.state import InstallState, planned_steps

_GIB = 1024**3

_ALL_PLANNED = planned_steps(shortcut=True, steam=True)
_CORE_PLANNED = planned_steps(shortcut=False, steam=False)


class TestInterruptedStep:
    def test_fresh_install_has_nothing_to_resume(self) -> None:
        state = InstallState()

        assert install_view.interrupted_step(state, planned=_ALL_PLANNED) is None

    def test_finished_install_has_nothing_to_resume(self) -> None:
        state = InstallState(**{step: True for step in _ALL_PLANNED})

        assert install_view.interrupted_step(state, planned=_ALL_PLANNED) is None

    def test_partial_install_points_at_the_first_undone_step(self) -> None:
        state = InstallState(anomaly=True, gamma=True)

        assert install_view.interrupted_step(state, planned=_ALL_PLANNED) == 3

    def test_index_is_position_in_the_planned_list(self) -> None:
        # reshade done but prefix not: resume position depends on the plan.
        state = InstallState(anomaly=True, gamma=True, reshade=True)

        assert install_view.interrupted_step(state, planned=_CORE_PLANNED) == 4

    def test_empty_plan_never_interrupts(self) -> None:
        assert install_view.interrupted_step(InstallState(), planned=()) is None


class TestStartButtonLabel:
    def test_insufficient_space_blocks_the_button(self) -> None:
        assert install_view.start_button_label(insufficient=True, interrupted=None) == (
            "NOT ENOUGH SPACE"
        )

    def test_insufficient_space_wins_over_resume(self) -> None:
        assert install_view.start_button_label(insufficient=True, interrupted=3) == (
            "NOT ENOUGH SPACE"
        )

    def test_interrupted_install_offers_resume(self) -> None:
        assert install_view.start_button_label(insufficient=False, interrupted=2) == (
            "RESUME INSTALL"
        )

    def test_fresh_install_offers_start(self) -> None:
        assert install_view.start_button_label(insufficient=False, interrupted=None) == (
            "START INSTALL"
        )


class TestVerdictTone:
    @pytest.mark.parametrize(
        ("verdict", "expected"),
        [
            (SpaceVerdict.OK, Tone.OK),
            (SpaceVerdict.TIGHT, Tone.WARN),
            (SpaceVerdict.INSUFFICIENT, Tone.ERROR),
            (SpaceVerdict.UNKNOWN, Tone.MUTED),
        ],
    )
    def test_every_verdict_maps_to_a_tone(self, verdict: SpaceVerdict, expected: Tone) -> None:
        assert install_view.verdict_tone(verdict) is expected


class TestVerdictLabel:
    def test_size_and_word_joined(self) -> None:
        report = SpaceReport(free_bytes=493 * _GIB, verdict=SpaceVerdict.OK)

        assert install_view.verdict_label(report) == "493 GiB · enough"

    def test_tight_and_insufficient_words(self) -> None:
        tight = SpaceReport(free_bytes=200 * _GIB, verdict=SpaceVerdict.TIGHT)
        low = SpaceReport(free_bytes=100 * _GIB, verdict=SpaceVerdict.INSUFFICIENT)

        assert install_view.verdict_label(tight) == "200 GiB · tight"
        assert install_view.verdict_label(low) == "100 GiB · not enough"

    def test_unknown_space_reads_as_unknown(self) -> None:
        report = SpaceReport(free_bytes=None, verdict=SpaceVerdict.UNKNOWN)

        assert install_view.verdict_label(report) == "— · unknown"


class TestInstallPathForVolume:
    def test_path_already_on_the_volume_is_kept(self, tmp_path: Path) -> None:
        current = tmp_path / "Games" / "stalker-gamma"

        assert install_view.install_path_for_volume(tmp_path, current) == current

    def test_mount_itself_is_kept(self, tmp_path: Path) -> None:
        assert install_view.install_path_for_volume(tmp_path, tmp_path) == tmp_path

    def test_other_volume_gets_the_default_layout(self, tmp_path: Path) -> None:
        mount = tmp_path / "mnt" / "data"
        current = tmp_path / "Games" / "stalker-gamma"

        assert install_view.install_path_for_volume(mount, current) == mount / "Games" / "GAMMA"


class TestPlanStepLabels:
    def test_four_design_labels(self) -> None:
        labels = install_view.plan_step_labels()

        assert len(labels) == 4
        assert labels[0] == "Prerequisites check"
        assert labels[3] == "Shortcut, optionally in Steam"

    def test_download_step_carries_the_existing_threshold(self) -> None:
        labels = install_view.plan_step_labels()

        assert "160 GiB" in labels[1]  # sizing.MINIMUM_FREE_GIB, never a new constant


class TestImportStepLabels:
    def test_three_design_labels(self) -> None:
        labels = install_view.import_step_labels()

        assert labels == (
            "Point to the folder",
            "Anomaly and MO2 adopted in place, nothing copied",
            "Only the missing steps run",
        )


class TestPlanStepStates:
    def test_empty_state_marks_everything_pending(self) -> None:
        states = install_view.plan_step_states(InstallState(), shortcut=True, steam=True)

        assert states == (False, False, False, False)

    def test_download_steps_then_prefix_steps(self) -> None:
        downloaded = InstallState(anomaly=True, gamma=True, reshade=True)
        prefix_done = InstallState(anomaly=True, gamma=True, reshade=True, prefix=True, mo2=True)

        assert install_view.plan_step_states(downloaded, shortcut=True, steam=True) == (
            False,
            True,
            False,
            False,
        )
        assert install_view.plan_step_states(prefix_done, shortcut=True, steam=True) == (
            False,
            True,
            True,
            False,
        )

    def test_prerequisites_step_never_marks_done(self) -> None:
        everything = InstallState(**{step: True for step in _ALL_PLANNED})

        assert install_view.plan_step_states(everything, shortcut=True, steam=True)[0] is False

    def test_optional_step_done_when_every_planned_optional_step_is_done(self) -> None:
        everything = InstallState(**{step: True for step in _ALL_PLANNED})

        assert install_view.plan_step_states(everything, shortcut=True, steam=True)[3] is True

    def test_one_missing_optional_step_keeps_it_pending(self) -> None:
        almost = InstallState(
            anomaly=True, gamma=True, reshade=True, prefix=True, mo2=True, shortcut=True
        )

        assert install_view.plan_step_states(almost, shortcut=True, steam=True)[3] is False

    def test_no_planned_optional_step_stays_pending(self) -> None:
        core = InstallState(anomaly=True, gamma=True, reshade=True, prefix=True, mo2=True)

        assert install_view.plan_step_states(core, shortcut=False, steam=False)[3] is False


class TestInterruptedNote:
    def test_note_carries_the_step_number(self) -> None:
        note = install_view.interrupted_note(3)

        assert "3" in note
        assert "Completed steps will be skipped" in note


class TestSpaceCaption:
    def test_caption_uses_the_existing_thresholds(self) -> None:
        assert install_view.space_caption() == "160 GiB minimum · 250 GiB recommended"


class TestTimeLine:
    def test_no_estimate_before_the_first_progress(self) -> None:
        assert install_view.time_line(elapsed=0.0, fraction=0.0) == "Elapsed 00:00:00"

    def test_estimate_from_the_current_fraction(self) -> None:
        line = install_view.time_line(elapsed=600.0, fraction=0.5)

        assert line == "Elapsed 00:10:00 · about 00:10:00 left"

    def test_no_estimate_once_done(self) -> None:
        assert install_view.time_line(elapsed=300.0, fraction=1.0) == "Elapsed 00:05:00"
