"""Pure decisions of the Play view (`gui.play_session`): state machine, CTA, status lines."""

from __future__ import annotations

from stalker_gamma_linux.gui.play_session import (
    NEVER_APPEARED_SECONDS,
    LaunchStep,
    PlayPhase,
    PlaySession,
    cta_label,
    format_hms,
    launch_steps,
    status_lines,
    step_for_message,
)
from stalker_gamma_linux.gui.space import SpaceReport, SpaceVerdict
from stalker_gamma_linux.gui.stats import InstallStats
from stalker_gamma_linux.gui.tones import Tone
from stalker_gamma_linux.updates import UpdateCheck, UpdateStatus


class TestStateMachine:
    def test_starts_in_launching_on_the_proton_step(self) -> None:
        session = PlaySession()

        session.start()

        assert session.phase is PlayPhase.LAUNCHING
        assert session.step is LaunchStep.PROTON
        assert session.postmortem_due is False

    def test_progress_advances_the_step_never_backwards(self) -> None:
        session = PlaySession()
        session.start()

        session.note_progress("Provisioning the Proton prefix…")
        assert session.step is LaunchStep.PROTON

        session.note_progress("Launching Mod Organizer 2…")
        assert session.step is LaunchStep.MO2

        session.note_progress("Launching Anomaly via MO2…")
        assert session.step is LaunchStep.ANOMALY

        # Noise must not drag the step back.
        session.note_progress("Game launched, detached from this terminal.")
        assert session.step is LaunchStep.ANOMALY

    def test_progress_is_ignored_outside_launching(self) -> None:
        session = PlaySession()

        session.note_progress("Launching Anomaly via MO2…")

        assert session.phase is PlayPhase.IDLE
        assert session.step is LaunchStep.PROTON

    def test_a_failed_job_drops_straight_to_idle(self) -> None:
        session = PlaySession()
        session.start()

        session.job_finished(1, now=10.0)

        assert session.phase is PlayPhase.IDLE
        assert session.postmortem_due is False

    def test_a_clean_job_waits_for_the_game_to_appear(self) -> None:
        session = PlaySession()
        session.start()

        session.job_finished(0, now=10.0)

        assert session.phase is PlayPhase.LAUNCHING

    def test_the_game_alive_becomes_running(self) -> None:
        session = PlaySession()
        session.start()
        session.job_finished(0, now=10.0)

        session.observe_game(running=True, now=12.0)

        assert session.phase is PlayPhase.RUNNING
        assert session.running_since == 12.0

    def test_the_game_gone_ends_the_session_and_marks_the_postmortem(self) -> None:
        session = PlaySession()
        session.start()
        session.job_finished(0, now=10.0)
        session.observe_game(running=True, now=12.0)

        session.observe_game(running=False, now=600.0)

        assert session.phase is PlayPhase.IDLE
        assert session.postmortem_due is True

    def test_a_game_that_never_appears_gives_up_without_postmortem(self) -> None:
        session = PlaySession()
        session.start()
        session.job_finished(0, now=10.0)

        session.observe_game(running=False, now=10.0 + NEVER_APPEARED_SECONDS - 1)
        assert session.phase is PlayPhase.LAUNCHING

        session.observe_game(running=False, now=10.0 + NEVER_APPEARED_SECONDS)
        assert session.phase is PlayPhase.IDLE
        assert session.postmortem_due is False

    def test_start_resets_everything(self) -> None:
        session = PlaySession()
        session.start()
        session.job_finished(0, now=1.0)
        session.observe_game(running=True, now=2.0)
        session.observe_game(running=False, now=3.0)

        session.start()

        assert session.phase is PlayPhase.LAUNCHING
        assert session.step is LaunchStep.PROTON
        assert session.job_exit is None
        assert session.running_since is None
        assert session.postmortem_due is False

    def test_elapsed_counts_from_the_game_appearing(self) -> None:
        session = PlaySession()
        session.start()
        session.job_finished(0, now=10.0)
        session.observe_game(running=True, now=12.0)

        assert session.elapsed(now=12.0) == 0.0
        assert session.elapsed(now=72.0) == 60.0


class TestStepForMessage:
    def test_proton_keywords_stay_on_proton(self) -> None:
        assert step_for_message("Provisioning the Proton prefix…") is LaunchStep.PROTON

    def test_mod_organizer_message(self) -> None:
        assert step_for_message("Launching Mod Organizer 2…") is LaunchStep.MO2

    def test_anomaly_wins_over_mod_organizer_in_one_message(self) -> None:
        """« Launching Anomaly via MO2 » mentions both: the furthest step wins."""
        message = "Launching Anomaly via MO2 (« Anomaly (DX11) », USVFS)…"
        assert step_for_message(message) is LaunchStep.ANOMALY

    def test_noise_keeps_the_current_step(self) -> None:
        assert step_for_message("Game launched, detached from this terminal.") is None


class TestCtaLabel:
    def test_not_installed_offers_install(self) -> None:
        assert cta_label(PlayPhase.IDLE, installed=False) == "INSTALL"

    def test_idle(self) -> None:
        assert cta_label(PlayPhase.IDLE, installed=True) == "PLAY GAMMA"

    def test_launching(self) -> None:
        assert cta_label(PlayPhase.LAUNCHING, installed=True) == "STARTING…"

    def test_running_carries_the_session_timer(self) -> None:
        label = cta_label(PlayPhase.RUNNING, installed=True, elapsed=3661.0)
        assert label == "IN THE ZONE · 01:01:01"


class TestFormatHms:
    def test_zero(self) -> None:
        assert format_hms(0.0) == "00:00:00"

    def test_truncates_subseconds(self) -> None:
        assert format_hms(59.9) == "00:00:59"

    def test_hours(self) -> None:
        assert format_hms(3661.0) == "01:01:01"


class TestLaunchSteps:
    def test_proton_running_the_rest_pending(self) -> None:
        infos = launch_steps(LaunchStep.PROTON)

        assert [(i.step, i.state) for i in infos] == [
            (LaunchStep.PROTON, "running"),
            (LaunchStep.MO2, "pending"),
            (LaunchStep.ANOMALY, "pending"),
        ]
        assert infos[0].tone is Tone.WARN
        assert infos[0].blink is True
        assert infos[1].tone is Tone.NONE
        assert infos[2].tone is Tone.NONE

    def test_anomaly_running_the_earlier_steps_done(self) -> None:
        infos = launch_steps(LaunchStep.ANOMALY)

        assert [i.state for i in infos] == ["done", "done", "running"]
        assert infos[0].tone is Tone.OK
        assert infos[1].tone is Tone.OK
        assert infos[2].blink is True

    def test_labels_are_the_design_ones(self) -> None:
        assert [i.label for i in launch_steps(LaunchStep.PROTON)] == [
            "Proton",
            "Mod Organizer 2",
            "Anomaly",
        ]


class TestStatusLines:
    def test_mods_line_counts_the_modpack(self) -> None:
        lines = status_lines(
            InstallStats(mod_count=412, active_mod_count=412, version="0.7.0"),
            SpaceReport(free_bytes=None, verdict=SpaceVerdict.UNKNOWN),
            prefix_ready=True,
            update=None,
        )

        assert lines[0].text == "412 mods deployed through Mod Organizer 2"
        assert lines[0].tone is Tone.OK

    def test_mods_line_counts_active_mods_not_the_disk_count(self) -> None:
        # "Deployed" means active in MO2: disabled mods on disk do not count.
        lines = status_lines(
            InstallStats(mod_count=728, active_mod_count=579, version="0.7.0"),
            SpaceReport(free_bytes=None, verdict=SpaceVerdict.UNKNOWN),
            prefix_ready=True,
            update=None,
        )

        assert lines[0].text == "579 mods deployed through Mod Organizer 2"
        assert lines[0].tone is Tone.OK

    def test_mods_line_falls_back_to_mod_count_without_an_active_count(self) -> None:
        lines = status_lines(
            InstallStats(mod_count=412, active_mod_count=None, version="0.7.0"),
            SpaceReport(free_bytes=None, verdict=SpaceVerdict.UNKNOWN),
            prefix_ready=True,
            update=None,
        )

        assert lines[0].text == "412 mods deployed through Mod Organizer 2"
        assert lines[0].tone is Tone.OK

    def test_mods_line_is_muted_without_stats(self) -> None:
        lines = status_lines(
            None,
            SpaceReport(free_bytes=None, verdict=SpaceVerdict.UNKNOWN),
            prefix_ready=False,
            update=None,
        )

        assert lines[0].tone is Tone.MUTED

    def test_space_line_follows_the_verdict(self) -> None:
        cases = [
            (SpaceVerdict.OK, Tone.OK),
            (SpaceVerdict.TIGHT, Tone.WARN),
            (SpaceVerdict.INSUFFICIENT, Tone.ERROR),
            (SpaceVerdict.UNKNOWN, Tone.MUTED),
        ]
        for verdict, tone in cases:
            lines = status_lines(
                InstallStats(mod_count=1, active_mod_count=1, version="0.7.0"),
                SpaceReport(free_bytes=200 * 1024**3, verdict=verdict),
                prefix_ready=True,
                update=None,
            )
            assert lines[1].tone is tone, verdict

    def test_prefix_line(self) -> None:
        space = SpaceReport(free_bytes=None, verdict=SpaceVerdict.UNKNOWN)
        ready = status_lines(None, space, prefix_ready=True, update=None)
        assert ready[2].tone is Tone.OK

        missing = status_lines(None, space, prefix_ready=False, update=None)
        assert missing[2].tone is Tone.MUTED

    def test_update_line(self) -> None:
        stats = InstallStats(mod_count=1, active_mod_count=1, version="0.7.0")
        space = SpaceReport(free_bytes=None, verdict=SpaceVerdict.UNKNOWN)

        available = status_lines(
            stats, space, prefix_ready=True, update=UpdateCheck(status=UpdateStatus.AVAILABLE)
        )
        assert available[3].text == "Modpack update available"
        assert available[3].tone is Tone.WARN

        up_to_date = status_lines(
            stats, space, prefix_ready=True, update=UpdateCheck(status=UpdateStatus.UP_TO_DATE)
        )
        assert up_to_date[3].text == "Modpack up to date"
        assert up_to_date[3].tone is Tone.OK

        unknown = status_lines(stats, space, prefix_ready=True, update=None)
        assert unknown[3].tone is Tone.MUTED
