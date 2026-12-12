from pathlib import Path
from typing import Any

import pytest

from stalker_gamma_linux.environment import system
from stalker_gamma_linux.environment.models import Status
from stalker_gamma_linux.prefix import doctor, proton, provision, session
from stalker_gamma_linux.prefix.errors import UmuNotFoundError
from stalker_gamma_linux.prefix.paths import PrefixPaths
from stalker_gamma_linux.prefix.verbs import REQUIRED_VERBS


def _make_healthy_prefix(root: Path) -> PrefixPaths:
    paths = PrefixPaths.under(root)
    pfx = paths.prefix / "pfx"
    system32 = pfx / "drive_c" / "windows" / "system32"
    system32.mkdir(parents=True)
    (pfx / "system.reg").write_text("WINE REGISTRY\n")
    (pfx / "winetricks.log").write_text("\n".join(REQUIRED_VERBS) + "\n")
    (system32 / "d3d11.dll").write_bytes(b"\x00\x01DXVK\x00")
    (paths.prefix / "version").write_text("GE-Proton10-34\n")
    return paths


def _make_proton_dir(root: Path) -> Path:
    compat = root / "compatibilitytools.d"
    build = compat / "GE-Proton10-34"
    build.mkdir(parents=True)
    (build / "proton").write_text("#!/bin/sh\n")
    return compat


def _make_experimental_dir(root: Path) -> Path:
    common = root / "steamapps" / "common"
    build = common / proton.PROTON_EXPERIMENTAL
    build.mkdir(parents=True)
    (build / "proton").write_text("#!/bin/sh\n")
    return common


def _statuses(report: doctor.PrefixReport) -> dict[str, Status]:
    return {requirement.name: requirement.status for requirement in report.requirements}


def test_report_all_missing_on_empty_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(system, "which", lambda cmd: None)
    paths = PrefixPaths.under(tmp_path / "install")

    report = doctor.build_prefix_report(paths, [tmp_path / "vide"])

    assert not report.is_healthy
    assert set(_statuses(report).values()) == {Status.MISSING}


def test_report_healthy_prefix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(system, "which", lambda cmd: "/usr/bin/umu-run")
    paths = _make_healthy_prefix(tmp_path / "install")
    compat = _make_proton_dir(tmp_path)

    report = doctor.build_prefix_report(paths, [compat])

    assert report.is_healthy
    assert set(_statuses(report).values()) == {Status.OK}


def test_report_flags_proton_experimental_only_as_not_ok(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bug rapporté (issue GitHub, Fedora 44, 0.6.0) : sans GE installé, seul
    Proton Experimental de Steam est détecté — il n'a pas `protonfixes`, donc
    `--repair` devra télécharger un GE plutôt que réutiliser ce build. Rester
    en OK tromperait l'utilisateur sur ce qui va se passer.

    `search_dirs` par défaut (None), comme la CLI : seul ce cas fait aussi
    chercher dans `steam_common_dirs`, là où vit Experimental."""
    monkeypatch.setattr(system, "which", lambda cmd: "/usr/bin/umu-run")
    common = _make_experimental_dir(tmp_path)
    monkeypatch.setattr(proton, "default_search_dirs", lambda: (tmp_path / "compat",))
    monkeypatch.setattr(proton, "default_steam_common_dirs", lambda: (common,))
    paths = PrefixPaths.under(tmp_path / "install")

    report = doctor.build_prefix_report(paths)

    assert _statuses(report)["Proton"] is Status.OUTDATED
    assert not report.is_healthy


def test_report_flags_missing_verbs_and_native_dxvk_dll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(system, "which", lambda cmd: "/usr/bin/umu-run")
    paths = _make_healthy_prefix(tmp_path / "install")
    paths.winetricks_log.write_text("vcrun2022\n")
    (paths.system32 / "d3d11.dll").write_bytes(b"builtin wine, sans marqueur")
    compat = _make_proton_dir(tmp_path)

    report = doctor.build_prefix_report(paths, [compat])

    statuses = _statuses(report)
    assert statuses["Winetricks verbs"] is Status.MISSING
    assert statuses["DXVK"] is Status.MISSING
    assert statuses["Prefix"] is Status.OK


def test_format_prefix_report_shows_status_and_hints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(system, "which", lambda cmd: None)
    paths = PrefixPaths.under(tmp_path / "install")

    output = doctor.format_prefix_report(doctor.build_prefix_report(paths, []))

    assert "[MISSING]" in output
    assert "--repair" in output
    assert "repairing" in output.lower()


def test_run_prefix_doctor_exit_codes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(system, "which", lambda cmd: "/usr/bin/umu-run")
    root = tmp_path / "install"
    _make_healthy_prefix(root)
    compat = _make_proton_dir(tmp_path)

    assert doctor.run_prefix_doctor(root, search_dirs=[compat]) == 0
    assert doctor.run_prefix_doctor(tmp_path / "vide", search_dirs=[compat]) == 1
    assert "The prefix is healthy." in capsys.readouterr().out


def test_run_prefix_doctor_repair_invokes_provisioning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(system, "which", lambda cmd: "/usr/bin/umu-run")
    root = tmp_path / "install"
    compat = _make_proton_dir(tmp_path)
    repairs: list[PrefixPaths] = []

    def fake_ensure_prefix(paths: PrefixPaths, **kwargs: Any) -> None:
        repairs.append(paths)
        _make_healthy_prefix(root)

    monkeypatch.setattr(provision, "ensure_prefix", fake_ensure_prefix)

    exit_code = doctor.run_prefix_doctor(root, repair=True, search_dirs=[compat])

    assert exit_code == 0
    assert len(repairs) == 1
    assert "The prefix is healthy." in capsys.readouterr().out


def test_run_prefix_doctor_repair_reports_typed_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(system, "which", lambda cmd: None)

    def failing_ensure_prefix(paths: PrefixPaths, **kwargs: Any) -> None:
        raise UmuNotFoundError

    monkeypatch.setattr(provision, "ensure_prefix", failing_ensure_prefix)

    exit_code = doctor.run_prefix_doctor(tmp_path / "install", repair=True, search_dirs=[])

    assert exit_code == 1
    assert "Repair failed" in capsys.readouterr().out


def test_run_prefix_doctor_repair_refuses_when_mo2_is_running(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(system, "which", lambda cmd: None)
    monkeypatch.setattr(
        session,
        "prefix_in_use",
        lambda paths: session.ProcessHold(pid=12345, name="Mod Organizer 2", what_to_close="it"),
    )
    repairs: list[PrefixPaths] = []
    monkeypatch.setattr(provision, "ensure_prefix", lambda paths, **kwargs: repairs.append(paths))

    exit_code = doctor.run_prefix_doctor(tmp_path / "install", repair=True, search_dirs=[])

    assert exit_code == 1
    assert repairs == []
    output = capsys.readouterr().out
    assert "12345" in output
    assert "Mod Organizer 2" in output
    assert "--force" in output


def test_run_prefix_doctor_repair_force_bypasses_busy_prefix(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(system, "which", lambda cmd: "/usr/bin/umu-run")
    root = tmp_path / "install"
    compat = _make_proton_dir(tmp_path)
    monkeypatch.setattr(
        session,
        "prefix_in_use",
        lambda paths: session.ProcessHold(pid=1, name="Mod Organizer 2", what_to_close="it"),
    )
    repairs: list[PrefixPaths] = []

    def fake_ensure_prefix(paths: PrefixPaths, **kwargs: Any) -> None:
        repairs.append(paths)
        _make_healthy_prefix(root)

    monkeypatch.setattr(provision, "ensure_prefix", fake_ensure_prefix)

    exit_code = doctor.run_prefix_doctor(root, repair=True, force=True, search_dirs=[compat])

    assert exit_code == 0
    assert len(repairs) == 1


def test_build_prefix_report_exposes_session_hold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(system, "which", lambda cmd: None)
    hold = session.ProcessHold(pid=99, name="the game (Anomaly)", what_to_close="it")
    monkeypatch.setattr(session, "prefix_in_use", lambda paths: hold)
    paths = PrefixPaths.under(tmp_path / "install")

    report = doctor.build_prefix_report(paths, [])

    assert report.hold is hold
    formatted = doctor.format_prefix_report(report)
    assert "busy" in formatted.lower()
    assert "the game (Anomaly)" in formatted


def test_build_prefix_report_free_prefix_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(system, "which", lambda cmd: None)
    monkeypatch.setattr(session, "prefix_in_use", lambda paths: None)
    paths = PrefixPaths.under(tmp_path / "install")

    formatted = doctor.format_prefix_report(doctor.build_prefix_report(paths, []))

    assert "free" in formatted.lower()


def test_run_prefix_doctor_purge_shaders_deletes_and_recreates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(system, "which", lambda cmd: "/usr/bin/umu-run")
    monkeypatch.setattr(session, "prefix_in_use", lambda paths: None)
    root = tmp_path / "install"
    paths = _make_healthy_prefix(root)
    compat = _make_proton_dir(tmp_path)
    (paths.shaders / "dxvk").mkdir(parents=True)
    (paths.shaders / "dxvk" / "game.dxvk.bin").write_bytes(b"x" * 1000)

    exit_code = doctor.run_prefix_doctor(root, purge_shaders=True, search_dirs=[compat])

    assert exit_code == 0
    assert paths.shaders.is_dir()
    assert list(paths.shaders.iterdir()) == []
    assert "1000 B" in capsys.readouterr().out


def test_run_prefix_doctor_purge_shaders_noop_when_absent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(system, "which", lambda cmd: "/usr/bin/umu-run")
    monkeypatch.setattr(session, "prefix_in_use", lambda paths: None)
    root = tmp_path / "install"

    exit_code = doctor.run_prefix_doctor(root, purge_shaders=True, search_dirs=[])

    assert exit_code == 1  # préfixe absent — sans rapport avec la purge, qui n'a rien à faire
    assert "0 B" in capsys.readouterr().out


def test_run_prefix_doctor_purge_shaders_refuses_when_busy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(system, "which", lambda cmd: None)
    monkeypatch.setattr(
        session,
        "prefix_in_use",
        lambda paths: session.ProcessHold(pid=12345, name="Anomaly", what_to_close="it"),
    )
    root = tmp_path / "install"
    paths = PrefixPaths.under(root)
    paths.shaders.mkdir(parents=True)
    (paths.shaders / "leftover.bin").write_bytes(b"x")

    exit_code = doctor.run_prefix_doctor(root, purge_shaders=True, search_dirs=[])

    assert exit_code == 1
    assert (paths.shaders / "leftover.bin").exists()
    assert "12345" in capsys.readouterr().out


def test_run_prefix_doctor_purge_shaders_force_bypasses_busy_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(system, "which", lambda cmd: "/usr/bin/umu-run")
    monkeypatch.setattr(
        session,
        "prefix_in_use",
        lambda paths: session.ProcessHold(pid=1, name="Anomaly", what_to_close="it"),
    )
    root = tmp_path / "install"
    paths = PrefixPaths.under(root)
    paths.shaders.mkdir(parents=True)
    (paths.shaders / "leftover.bin").write_bytes(b"x")

    doctor.run_prefix_doctor(root, purge_shaders=True, force=True, search_dirs=[])

    assert not (paths.shaders / "leftover.bin").exists()


def test_run_prefix_doctor_routes_output_through_on_progress(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The GUI passes a collector instead of printing to stdout (T23 slice 5)."""
    monkeypatch.setattr(system, "which", lambda cmd: "/usr/bin/umu-run")
    monkeypatch.setattr(session, "prefix_in_use", lambda paths: None)
    root = tmp_path / "install"
    paths = _make_healthy_prefix(root)
    compat = _make_proton_dir(tmp_path)
    (paths.shaders / "dxvk").mkdir(parents=True)
    (paths.shaders / "dxvk" / "game.dxvk.bin").write_bytes(b"x" * 1000)

    lines: list[str] = []
    exit_code = doctor.run_prefix_doctor(
        root, purge_shaders=True, search_dirs=[compat], on_progress=lines.append
    )

    assert exit_code == 0
    assert capsys.readouterr().out == ""
    assert any("1000 B" in line for line in lines)
    assert any("prefix" in line.lower() for line in lines)
