"""Évaluation d'espace disque pour la cible d'installation (`gui.space`)."""

from __future__ import annotations

from pathlib import Path

import pytest

from stalker_gamma_linux.gui import space

_GIB = 1024**3


class TestVerdictFor:
    def test_insuffisant_sous_le_minimum(self) -> None:
        assert space.verdict_for(space.MINIMUM_FREE_BYTES - 1) is space.SpaceVerdict.INSUFFICIENT

    def test_juste_entre_minimum_et_recommande(self) -> None:
        assert space.verdict_for(space.MINIMUM_FREE_BYTES) is space.SpaceVerdict.TIGHT
        assert space.verdict_for(space.RECOMMENDED_FREE_BYTES - 1) is space.SpaceVerdict.TIGHT

    def test_ok_au_recommande(self) -> None:
        assert space.verdict_for(space.RECOMMENDED_FREE_BYTES) is space.SpaceVerdict.OK


class TestNearestExistingParent:
    def test_cible_existante(self, tmp_path: Path) -> None:
        assert space.nearest_existing_parent(tmp_path) == tmp_path

    def test_remonte_jusqu_au_parent_existant(self, tmp_path: Path) -> None:
        target = tmp_path / "Games" / "stalker-gamma"
        assert space.nearest_existing_parent(target) == tmp_path

    def test_chemin_totalement_absent(self) -> None:
        target = Path("/nulle/part/du/tout")
        assert space.nearest_existing_parent(target) == Path("/")


class TestAssess:
    def test_rapport_nominal(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        def fake_disk_usage(path: str | Path) -> tuple[int, int, int]:
            assert Path(path) == tmp_path
            usage = type("Usage", (), {"free": 300 * _GIB})
            return usage()  # type: ignore[return-value]

        monkeypatch.setattr(space.shutil, "disk_usage", fake_disk_usage)
        report = space.assess(tmp_path / "Games" / "stalker-gamma")
        assert report.verdict is space.SpaceVerdict.OK
        assert report.free_bytes == 300 * _GIB
        assert report.free_label == "300 GiB free"

    def test_volume_illisible(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        def failing_disk_usage(_path: str | Path) -> tuple[int, int, int]:
            raise OSError("volume déconnecté")

        monkeypatch.setattr(space.shutil, "disk_usage", failing_disk_usage)
        report = space.assess(tmp_path)
        assert report.verdict is space.SpaceVerdict.UNKNOWN
        assert report.free_bytes is None
        assert report.free_label == "unknown free space"


class TestGaugeFraction:
    """La jauge du dialog d'installation se lit par rapport au *recommandé*."""

    def test_pleine_au_recommande(self) -> None:
        report = space.SpaceReport(
            free_bytes=space.RECOMMENDED_FREE_BYTES, verdict=space.SpaceVerdict.OK
        )

        assert space.gauge_fraction(report) == 1.0

    def test_plafonnee_au_dela_du_recommande(self) -> None:
        report = space.SpaceReport(
            free_bytes=space.RECOMMENDED_FREE_BYTES * 4, verdict=space.SpaceVerdict.OK
        )

        assert space.gauge_fraction(report) == 1.0

    def test_proportionnelle_en_dessous(self) -> None:
        report = space.SpaceReport(
            free_bytes=space.RECOMMENDED_FREE_BYTES // 2, verdict=space.SpaceVerdict.TIGHT
        )

        assert space.gauge_fraction(report) == pytest.approx(0.5)

    def test_volume_illisible_rend_une_jauge_vide(self) -> None:
        """Une jauge vide dit la même chose que le libellé « espace inconnu »."""
        report = space.SpaceReport(free_bytes=None, verdict=space.SpaceVerdict.UNKNOWN)

        assert space.gauge_fraction(report) == 0.0


class TestFreeSize:
    def test_taille_seule_pour_une_tuile_deja_etiquetee(self) -> None:
        report = space.SpaceReport(free_bytes=493 * _GIB, verdict=space.SpaceVerdict.OK)

        assert report.free_size == "493 GiB"
        assert "free" in report.free_label  # le libellé long, lui, porte le mot

    def test_taille_inconnue(self) -> None:
        report = space.SpaceReport(free_bytes=None, verdict=space.SpaceVerdict.UNKNOWN)

        assert report.free_size == "—"


class TestTickFraction:
    def test_the_tick_sits_at_minimum_over_recommended(self) -> None:
        assert space.tick_fraction() == pytest.approx(
            space.MINIMUM_FREE_BYTES / space.RECOMMENDED_FREE_BYTES
        )


class TestCandidateVolumes:
    """The install view offers one chip per candidate volume."""

    @staticmethod
    def _write_mounts(tmp_path: Path, lines: list[str]) -> Path:
        path = tmp_path / "mounts"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def test_home_volume_first_then_removable_drives(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        home = tmp_path / "home"
        data = tmp_path / "mnt" / "data"
        home.mkdir(parents=True)
        data.mkdir(parents=True)
        mounts = self._write_mounts(
            tmp_path,
            [
                f"/dev/sda1 {tmp_path} ext4 rw 0 0",  # root filesystem, holds home
                "proc /proc proc rw 0 0",  # virtual, excluded
                "tmpfs /run tmpfs rw 0 0",  # virtual, excluded
                f"/dev/sdb1 {data} ext4 rw 0 0",  # secondary drive
                "server:/share /mnt/nix nfs rw 0 0",  # not on disk, dropped
            ],
        )
        monkeypatch.setattr(space, "_REMOVABLE_PREFIXES", (str(tmp_path / "mnt"),))

        volumes = space.candidate_volumes(mounts_file=mounts, home=home)

        assert [volume.mount for volume in volumes] == [tmp_path, data]

    def test_longest_prefix_wins_for_the_home_volume(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        home = tmp_path / "home"
        home.mkdir(parents=True)
        mounts = self._write_mounts(
            tmp_path,
            [
                f"/dev/sda1 {tmp_path} ext4 rw 0 0",
                f"/dev/sdb1 {home} ext4 rw 0 0",
            ],
        )

        volumes = space.candidate_volumes(mounts_file=mounts, home=home)

        assert [volume.mount for volume in volumes] == [home]

    def test_same_device_keeps_the_shortest_mount_point(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        home = tmp_path / "home"
        second = tmp_path / "mnt" / "data"
        home.mkdir(parents=True)
        second.mkdir(parents=True)
        mounts = self._write_mounts(
            tmp_path,
            [
                f"/dev/sda1 {tmp_path} ext4 rw 0 0",
                f"/dev/sda1 {second} ext4 rw 0 0",  # bind mount of the same device
            ],
        )
        monkeypatch.setattr(space, "_REMOVABLE_PREFIXES", ())

        volumes = space.candidate_volumes(mounts_file=mounts, home=home)

        assert [volume.mount for volume in volumes] == [tmp_path]

    def test_mount_points_with_spaces_are_unescaped(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        home = tmp_path / "home"
        data = tmp_path / "mnt" / "my disk"
        home.mkdir(parents=True)
        data.mkdir(parents=True)
        escaped = str(data).replace(" ", r"\040")
        mounts = self._write_mounts(tmp_path, [f"/dev/sdb1 {escaped} ext4 rw 0 0"])
        monkeypatch.setattr(space, "_REMOVABLE_PREFIXES", (str(tmp_path / "mnt"),))

        volumes = space.candidate_volumes(mounts_file=mounts, home=home)

        assert [volume.mount for volume in volumes] == [data]

    def test_unreadable_mount_gets_an_unknown_verdict(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        home = tmp_path / "home"
        home.mkdir(parents=True)
        mounts = self._write_mounts(tmp_path, [f"/dev/sda1 {tmp_path} ext4 rw 0 0"])
        monkeypatch.setattr(space, "_REMOVABLE_PREFIXES", ())

        def failing_disk_usage(_path: str | Path) -> tuple[int, int, int]:
            raise OSError("volume déconnecté")

        monkeypatch.setattr(space.shutil, "disk_usage", failing_disk_usage)

        volumes = space.candidate_volumes(mounts_file=mounts, home=home)

        assert len(volumes) == 1
        assert volumes[0].free_bytes is None
        assert volumes[0].verdict is space.SpaceVerdict.UNKNOWN

    def test_missing_mounts_file_yields_nothing(self, tmp_path: Path) -> None:
        volumes = space.candidate_volumes(mounts_file=tmp_path / "absent", home=tmp_path / "home")

        assert volumes == ()
