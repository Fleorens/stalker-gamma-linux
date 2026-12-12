"""The Diagnostic view's pure decisions: accordion rows, distro tabs, counts.

No GTK here — the view (`gui/windows/views/diagnostic.py`) only renders what
these functions decide (T23 slice 5, design §3).
"""

from stalker_gamma_linux.environment.distro import Distro, DistroFamily
from stalker_gamma_linux.environment.models import DISK_SPACE_KEY, Requirement, Status
from stalker_gamma_linux.gui import diagnostic
from stalker_gamma_linux.gui.tones import Tone


def _requirement(
    name: str = "7z",
    status: Status = Status.MISSING,
    detail: str = "not found",
    key: str | None = "7z",
) -> Requirement:
    return Requirement(name=name, status=status, detail=detail, key=key)


class TestStatusDisplay:
    def test_ok_is_lime(self) -> None:
        text, tone = diagnostic.status_display(Status.OK)
        assert text == "OK"
        assert tone is Tone.OK

    def test_missing_and_outdated_are_amber(self) -> None:
        # Distinct msgid from the MODS "Missing" files: the prerequisite status
        # translates to "Manquant", not to "Disparus".
        assert diagnostic.status_display(Status.MISSING) == ("Absent", Tone.WARN)
        assert diagnostic.status_display(Status.OUTDATED) == ("Outdated", Tone.WARN)

    def test_unavailable_and_optional_are_faint(self) -> None:
        text, tone = diagnostic.status_display(Status.UNAVAILABLE)
        assert text == "Not available here"
        assert tone is Tone.MUTED
        text, tone = diagnostic.status_display(Status.OPTIONAL)
        assert text == "Not installed"
        assert tone is Tone.MUTED


class TestAccordionRows:
    def test_one_row_per_requirement_in_report_order(self) -> None:
        requirements = [_requirement("7z"), _requirement("Steam", key="steam")]
        rows = diagnostic.accordion_rows(requirements, DistroFamily.FEDORA)
        assert [row.name for row in rows] == ["7z", "Steam"]
        assert rows[0].detail == "not found"

    def test_blocking_requirement_gets_its_distro_command(self) -> None:
        rows = diagnostic.accordion_rows([_requirement("7z")], DistroFamily.FEDORA)
        assert rows[0].command == "sudo dnf install 7zip"
        assert rows[0].umu_install is False
        assert rows[0].has_fix is True

    def test_debian_and_ubuntu_share_the_debian_commands(self) -> None:
        debian = diagnostic.accordion_rows([_requirement("7z")], DistroFamily.DEBIAN)[0]
        assert debian.command == "sudo apt install p7zip-full"

    def test_umu_row_gets_the_install_action_not_a_command(self) -> None:
        requirement = _requirement("umu-launcher", key="umu-launcher")
        rows = diagnostic.accordion_rows([requirement], DistroFamily.FEDORA)
        assert rows[0].command is None
        assert rows[0].umu_install is True
        assert rows[0].has_fix is True

    def test_ok_rows_have_no_fix(self) -> None:
        rows = diagnostic.accordion_rows([_requirement(status=Status.OK)], DistroFamily.FEDORA)
        assert rows[0].command is None
        assert rows[0].umu_install is False
        assert rows[0].has_fix is False

    def test_optional_and_unavailable_rows_have_no_fix(self) -> None:
        """The design shows those faint and unexpandable: nothing to fix."""
        optional = diagnostic.accordion_rows(
            [_requirement(status=Status.OPTIONAL)], DistroFamily.FEDORA
        )
        assert optional[0].has_fix is False
        unavailable = diagnostic.accordion_rows(
            [_requirement(status=Status.UNAVAILABLE)], DistroFamily.FEDORA
        )
        assert unavailable[0].has_fix is False

    def test_requirements_without_a_key_have_no_fix(self) -> None:
        rows = diagnostic.accordion_rows(
            [_requirement(name="Disk space", key=None)], DistroFamily.FEDORA
        )
        assert rows[0].has_fix is False

    def test_short_disk_space_says_not_enough_space(self) -> None:
        rows = diagnostic.accordion_rows(
            [_requirement(name="Disk space", key=DISK_SPACE_KEY)], DistroFamily.FEDORA
        )
        assert rows[0].status_text == "Not enough space"
        assert rows[0].tone is Tone.WARN
        assert rows[0].has_fix is False

    def test_unknown_family_falls_back_to_flatpak(self) -> None:
        rows = diagnostic.accordion_rows([_requirement("Steam", key="steam")], DistroFamily.UNKNOWN)
        assert rows[0].command == "flatpak install flathub com.valvesoftware.Steam"


class TestDistroTabs:
    def test_four_tabs_in_the_design_order(self) -> None:
        tabs = diagnostic.distro_tabs()
        assert [tab.label for tab in tabs] == ["FEDORA", "ARCH", "DEBIAN", "UBUNTU"]
        assert [tab.family for tab in tabs] == [
            DistroFamily.FEDORA,
            DistroFamily.ARCH,
            DistroFamily.DEBIAN,
            DistroFamily.DEBIAN,
        ]

    def test_detected_fedora_selects_fedora(self) -> None:
        assert diagnostic.active_tab(Distro(DistroFamily.FEDORA, "Fedora 43")) == 0

    def test_detected_ubuntu_selects_the_ubuntu_tab(self) -> None:
        distro = Distro(DistroFamily.DEBIAN, "Ubuntu 24.04.1 LTS")
        assert diagnostic.active_tab(distro) == 3

    def test_detected_debian_selects_the_debian_tab(self) -> None:
        distro = Distro(DistroFamily.DEBIAN, "Debian GNU/Linux 13 (trixie)")
        assert diagnostic.active_tab(distro) == 2

    def test_unknown_distro_selects_no_tab(self) -> None:
        assert diagnostic.active_tab(Distro(DistroFamily.UNKNOWN, "unknown")) is None


class TestMissingCountAndSubtitle:
    def test_count_is_the_blocking_requirements(self) -> None:
        requirements = [
            _requirement(status=Status.OK),
            _requirement("umu-launcher", key="umu-launcher"),
            _requirement("vulkan", status=Status.MISSING, key="vulkan"),
            _requirement("gamemode", status=Status.OPTIONAL, key="gamemode"),
        ]
        assert diagnostic.missing_count(requirements) == 2

    def test_subtitle_names_the_count(self) -> None:
        assert diagnostic.subtitle(3) == "3 things to fix. The game can still run."

    def test_subtitle_is_grammatical_in_the_singular(self) -> None:
        assert diagnostic.subtitle(1) == "1 thing to fix. The game can still run."

    def test_subtitle_when_nothing_is_missing(self) -> None:
        assert diagnostic.subtitle(0) == "All prerequisites satisfied."
