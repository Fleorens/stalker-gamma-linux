import subprocess
import sys
from pathlib import Path

import pytest

from stalker_gamma_linux import sizing
from stalker_gamma_linux.environment import checks, system
from stalker_gamma_linux.environment.distro import DistroFamily
from stalker_gamma_linux.environment.models import Status

FAMILY = DistroFamily.FEDORA


def _completed(stdout: str = "", returncode: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr="")


def test_check_steam_native(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(system, "which", lambda cmd: "/usr/bin/steam" if cmd == "steam" else None)

    requirement = checks.check_steam(FAMILY)

    assert requirement.status is Status.OK
    assert "Native" in requirement.detail


def test_check_steam_flatpak(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        system, "which", lambda cmd: "/usr/bin/flatpak" if cmd == "flatpak" else None
    )
    monkeypatch.setattr(system, "run", lambda cmd: _completed(returncode=0))

    requirement = checks.check_steam(FAMILY)

    assert requirement.status is Status.OK
    assert "Flatpak" in requirement.detail


def test_check_steam_absent_est_facultatif(monkeypatch: pytest.MonkeyPatch) -> None:
    # Le pipeline passe par umu (runtime autonome, Proton-GE via GitHub) :
    # Steam absent ne doit ni bloquer doctor ni entrer dans le plan « à faire ».
    monkeypatch.setattr(system, "which", lambda cmd: None)

    requirement = checks.check_steam(FAMILY)

    assert requirement.status is Status.OPTIONAL
    assert not requirement.status.is_blocking
    assert requirement.install_hint == "sudo dnf install steam"


def test_check_umu_present(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        system, "which", lambda cmd: "/usr/bin/umu-run" if cmd == "umu-run" else None
    )

    requirement = checks.check_umu(FAMILY)

    assert requirement.status is Status.OK


def test_check_umu_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(system, "which", lambda cmd: None)

    requirement = checks.check_umu(FAMILY)

    assert requirement.status is Status.MISSING
    assert requirement.install_hint is not None


def test_check_protontricks_recent_version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(system, "which", lambda cmd: "/usr/bin/protontricks")
    monkeypatch.setattr(
        system, "run", lambda cmd: _completed(stdout="protontricks, version 1.12.0")
    )

    requirement = checks.check_protontricks(FAMILY)

    assert requirement.status is Status.OK
    assert "1.12.0" in requirement.detail


def test_check_protontricks_outdated_version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(system, "which", lambda cmd: "/usr/bin/protontricks")
    monkeypatch.setattr(system, "run", lambda cmd: _completed(stdout="protontricks, version 1.9.0"))

    requirement = checks.check_protontricks(FAMILY)

    assert requirement.status is Status.OUTDATED
    assert requirement.install_hint is not None


def test_check_protontricks_missing_falls_back_to_flatpak(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        system, "which", lambda cmd: "/usr/bin/flatpak" if cmd == "flatpak" else None
    )
    monkeypatch.setattr(system, "run", lambda cmd: _completed(returncode=0))

    requirement = checks.check_protontricks(FAMILY)

    assert requirement.status is Status.OK
    assert "Flatpak" in requirement.detail


def test_check_protontricks_absent_est_facultatif(monkeypatch: pytest.MonkeyPatch) -> None:
    # Jamais invoqué par le pipeline (verbs posés via umu) : dépannage manuel.
    monkeypatch.setattr(system, "which", lambda cmd: None)

    requirement = checks.check_protontricks(FAMILY)

    assert requirement.status is Status.OPTIONAL
    assert not requirement.status.is_blocking


def test_check_7z_present_as_7zz(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(system, "which", lambda cmd: "/usr/bin/7zz" if cmd == "7zz" else None)

    requirement = checks.check_7z(FAMILY)

    assert requirement.status is Status.OK


def test_check_7z_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(system, "which", lambda cmd: None)

    requirement = checks.check_7z(FAMILY)

    assert requirement.status is Status.MISSING


def _patch_libunrar(
    monkeypatch: pytest.MonkeyPatch,
    *,
    package_output: str = "",
    package_returncode: int = 0,
    package_manager_present: bool = True,
) -> None:
    """libunrar dans le cache ldconfig, le gestionnaire de paquets répondant `package_output`.

    Le tri se fait sur `cmd[0]` : `check_libunrar` enchaîne deux commandes
    (ldconfig puis rpm/pacman/dpkg-query) et chacune doit répondre la sienne.
    """

    def fake_run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        if cmd[0] == "ldconfig":
            return _completed(stdout="libunrar.so.5 => /usr/lib/libunrar.so.5")
        return _completed(stdout=package_output, returncode=package_returncode)

    monkeypatch.setattr(system, "run", fake_run)
    monkeypatch.setattr(
        system, "which", lambda cmd: f"/usr/bin/{cmd}" if package_manager_present else None
    )


def test_check_libunrar_vulnerable_version_is_outdated(monkeypatch: pytest.MonkeyPatch) -> None:
    # 6.1.6 = l'avant-dernière version des sources avant le correctif de
    # CVE-2022-30333 (sources 6.1.7, alias produit « UnRAR 6.12 »).
    _patch_libunrar(monkeypatch, package_output="6.1.6\n")

    requirement = checks.check_libunrar(FAMILY)

    assert requirement.status is Status.OUTDATED
    assert "6.1.6" in requirement.detail
    assert "CVE-2022-30333" in requirement.detail
    assert requirement.install_hint is not None
    assert requirement.install_hint.startswith("sudo dnf install libunrar")
    assert requirement.key == "libunrar"


def test_check_libunrar_patched_version_is_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_libunrar(monkeypatch, package_output="7.1.7\n")

    requirement = checks.check_libunrar(FAMILY)

    assert requirement.status is Status.OK
    assert "7.1.7" in requirement.detail
    assert requirement.install_hint is None


def test_check_libunrar_threshold_version_is_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    # Exactement la version du correctif : corrigée, donc pas d'alerte.
    _patch_libunrar(monkeypatch, package_output="6.1.7\n")

    requirement = checks.check_libunrar(FAMILY)

    assert requirement.status is Status.OK


def test_check_libunrar_reads_pacman_output(monkeypatch: pytest.MonkeyPatch) -> None:
    # `pacman -Q` répond « nom version-release » : c'est bien la version qu'on lit.
    _patch_libunrar(monkeypatch, package_output="libunrar 7.1.6-1\n")

    requirement = checks.check_libunrar(DistroFamily.ARCH)

    assert requirement.status is Status.OK
    assert "7.1.6" in requirement.detail


def test_check_libunrar_reads_dpkg_epoch(monkeypatch: pytest.MonkeyPatch) -> None:
    # dpkg préfixe une epoch (« 1: ») : elle ne doit pas être prise pour la version.
    _patch_libunrar(monkeypatch, package_output="1:6.0.3-1+deb11u1\n")

    requirement = checks.check_libunrar(DistroFamily.DEBIAN)

    assert requirement.status is Status.OUTDATED
    assert "6.0.3" in requirement.detail


def test_check_libunrar_unknown_version_stays_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    # Paquet introuvable (libunrar compilée à la main, nom de paquet exotique) :
    # on ne sait pas, donc on ne crie pas au loup — mais on le dit.
    _patch_libunrar(monkeypatch, package_returncode=1)

    requirement = checks.check_libunrar(FAMILY)

    assert requirement.status is Status.OK
    assert "version" in requirement.detail
    assert requirement.install_hint is None


def test_check_libunrar_without_package_manager_stays_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_libunrar(monkeypatch, package_manager_present=False)

    requirement = checks.check_libunrar(FAMILY)

    assert requirement.status is Status.OK


def test_check_libunrar_unknown_family_stays_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    # Aucune requête connue pour cette famille : présence confirmée, version non.
    _patch_libunrar(monkeypatch, package_output="6.1.6\n")

    requirement = checks.check_libunrar(DistroFamily.UNKNOWN)

    assert requirement.status is Status.OK
    assert "6.1.6" not in requirement.detail


def test_check_libunrar_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        system, "run", lambda cmd: _completed(stdout="libc.so.6 => /usr/lib/libc.so.6")
    )

    requirement = checks.check_libunrar(FAMILY)

    assert requirement.status is Status.MISSING


def test_check_vulkan_tool_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(system, "which", lambda cmd: None)

    requirement = checks.check_vulkan(FAMILY)

    assert requirement.status is Status.MISSING


def test_check_vulkan_no_device_on_bare_metal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(system, "which", lambda cmd: "/usr/bin/vulkaninfo")
    monkeypatch.setattr(system, "run", lambda cmd: _completed(stdout="no devices found"))
    monkeypatch.setattr(system, "detect_virtualization", lambda: None)

    requirement = checks.check_vulkan(FAMILY)

    assert requirement.status is Status.MISSING
    assert requirement.install_hint is not None
    assert requirement.key == "vulkan"


def test_check_vulkan_missing_in_vm_is_informational(monkeypatch: pytest.MonkeyPatch) -> None:
    # En VM (pas de GPU passthrough), l'absence de Vulkan n'est ni actionnable ni
    # bloquante : le GPU ne sert qu'à jouer, pas à installer.
    monkeypatch.setattr(system, "which", lambda cmd: None)
    monkeypatch.setattr(system, "detect_virtualization", lambda: "kvm")

    requirement = checks.check_vulkan(FAMILY)

    assert requirement.status is Status.UNAVAILABLE
    assert not requirement.status.is_blocking
    assert requirement.install_hint is None
    assert "VM" in requirement.detail


def test_check_vulkan_device_found(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(system, "which", lambda cmd: "/usr/bin/vulkaninfo")
    monkeypatch.setattr(system, "run", lambda cmd: _completed(stdout="deviceName = RTX Fake 9000"))

    requirement = checks.check_vulkan(FAMILY)

    assert requirement.status is Status.OK


def test_check_gtk_gui_missing_when_gi_not_importable(monkeypatch: pytest.MonkeyPatch) -> None:
    # `sys.modules[name] = None` fait échouer `import gi` avec ImportError — le
    # même signal qu'un PyGObject réellement absent, sans dépendre de la machine.
    monkeypatch.setitem(sys.modules, "gi", None)

    requirement = checks.check_gtk_gui(FAMILY)

    assert requirement.status is Status.MISSING
    assert requirement.install_hint == "sudo dnf install gtk4 libadwaita python3-gobject"
    # Le chemin de l'interpréteur doit apparaître : un `import gi` qui échoue
    # est indiscernable d'un paquet manquant sans savoir QUEL python a été
    # utilisé (shim mise/pyenv/uv, ou venv --system-site-packages créé contre
    # le mauvais python après une bascule de version — voir check_gtk_gui).
    assert sys.executable in requirement.detail


def test_check_gtk_gui_ok_when_available() -> None:
    # `environment.checks` ne doit jamais imposer `gi` à la CLI (import différé,
    # voir check_gtk_gui) : ce test consomme le vrai PyGObject du venv de dev
    # (--system-site-packages) plutôt que de le mocker, pour vérifier l'intégration.
    pytest.importorskip("gi", reason="GTK4/libadwaita pas installés sur cette machine")

    requirement = checks.check_gtk_gui(FAMILY)

    assert requirement.status is Status.OK


def test_check_disk_space_enough(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(system, "path_exists", lambda path: True)
    monkeypatch.setattr(
        system,
        "disk_usage",
        lambda path: system.DiskUsage(total=500 * sizing.GIB, used=0, free=200 * sizing.GIB),
    )

    requirement = checks.check_disk_space(Path("/games/stalker-gamma"))

    assert requirement.status is Status.OK


def test_check_disk_space_not_enough(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(system, "path_exists", lambda path: True)
    monkeypatch.setattr(
        system,
        "disk_usage",
        lambda path: system.DiskUsage(total=500 * sizing.GIB, used=0, free=10 * sizing.GIB),
    )

    requirement = checks.check_disk_space(Path("/games/stalker-gamma"))

    assert requirement.status is Status.MISSING
    assert requirement.install_hint is not None
    assert requirement.key == "disk-space"


def test_check_disk_space_walks_up_to_existing_ancestor(monkeypatch: pytest.MonkeyPatch) -> None:
    existing = {Path("/games")}
    monkeypatch.setattr(system, "path_exists", lambda path: path in existing)
    probed: list[Path] = []

    def fake_disk_usage(path: Path) -> system.DiskUsage:
        probed.append(path)
        return system.DiskUsage(total=500 * sizing.GIB, used=0, free=200 * sizing.GIB)

    monkeypatch.setattr(system, "disk_usage", fake_disk_usage)

    checks.check_disk_space(Path("/games/stalker-gamma/nested"))

    assert probed == [Path("/games")]
