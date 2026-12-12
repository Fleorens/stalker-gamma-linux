"""Pure decisions of the BACKUPS view: rows, restore confirmation, busy state.

No GTK here: the view only maps what `gui.backups_view` returns to widgets.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from stalker_gamma_linux.backups.listing import StoredBackup, format_size
from stalker_gamma_linux.backups.manifest import Manifest, ManifestEntry
from stalker_gamma_linux.backups.paths import BackupSet
from stalker_gamma_linux.backups.restore import RestoreAction, RestorePlan
from stalker_gamma_linux.gui.backups_view import (
    backup_rows,
    backup_toast_text,
    busy_text,
    restore_confirm_text,
)
from stalker_gamma_linux.gui.format import UNKNOWN
from stalker_gamma_linux.gui.tones import Tone

CREATED = datetime(2026, 12, 10, 21, 47)


def _backup(*, explicit: bool = False, legacy: bool = False, size: int = 0) -> StoredBackup:
    entries = (
        ManifestEntry(
            set_name=BackupSet.PROFILES,
            slot="profiles",
            destination="gamma/profiles",
            files=3,
            size_bytes=size,
        ),
    )
    manifest = Manifest(
        identifier="profiles-20261210-214700",
        created_at=CREATED,
        entries=entries,
        explicit=explicit,
        legacy=legacy,
    )
    return StoredBackup(directory=Path("/install/backups/x"), manifest=manifest)


class TestBackupRows:
    def test_yours_row_is_lime_with_the_manifest_date(self) -> None:
        row = backup_rows([_backup(explicit=True, size=412 * 1024**2)])[0]

        assert row.date == "10 Dec 2026 · 21:47"
        assert row.kind_label == "Yours"
        assert row.kind_tone is Tone.OK
        assert row.size == format_size(412 * 1024**2)

    def test_automatic_row_is_faint(self) -> None:
        row = backup_rows([_backup()])[0]

        assert row.kind_label == "Automatic"
        assert row.kind_tone is Tone.MUTED

    def test_legacy_row_does_not_invent_a_size(self) -> None:
        """Pre-manifest backups have unknown sizes; "0 B" would read as measured."""
        row = backup_rows([_backup(legacy=True)])[0]

        assert row.size == UNKNOWN


class TestRestoreConfirmation:
    def test_lists_what_the_plan_replaces(self) -> None:
        plan = RestorePlan(
            root=Path("/install"),
            backup=_backup(),
            actions=(
                RestoreAction(
                    entry=ManifestEntry(BackupSet.PROFILES, "profiles", "gamma/profiles"),
                    source=Path("/src/profiles"),
                    destination=Path("/install/gamma/profiles"),
                    replaces_existing=True,
                ),
                RestoreAction(
                    entry=ManifestEntry(BackupSet.SAVES, "saves", "gamma/saves"),
                    source=Path("/src/saves"),
                    destination=Path("/install/gamma/saves"),
                    replaces_existing=True,
                ),
                RestoreAction(
                    entry=ManifestEntry(BackupSet.OVERWRITE, "overwrite", "gamma/overwrite"),
                    source=Path("/src/overwrite"),
                    destination=Path("/install/gamma/overwrite"),
                    replaces_existing=True,
                ),
            ),
        )

        assert restore_confirm_text(plan) == (
            "Replaces profiles, saves, overwrite. Your current state is saved first."
        )


class TestBusyAndToast:
    def test_busy_text(self) -> None:
        assert busy_text() == "Close the game first: it is using the prefix."

    def test_toast_names_the_folder(self) -> None:
        assert backup_toast_text(Path("/install/backups")) == ("Backup written to /install/backups")
