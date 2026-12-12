"""Pure decisions of the BACKUPS view: rows, restore confirmation, busy state.

No `gi` here. The view maps what this module returns to widgets; the data
itself comes from `backups.listing` and `backups.restore` — nothing is
recomputed here, only decided.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from stalker_gamma_linux.backups.listing import StoredBackup, format_size
from stalker_gamma_linux.backups.restore import RestorePlan
from stalker_gamma_linux.gui.format import UNKNOWN
from stalker_gamma_linux.gui.tones import Tone
from stalker_gamma_linux.i18n import _

__all__ = [
    "BackupRow",
    "backup_rows",
    "backup_toast_text",
    "busy_text",
    "restore_confirm_text",
]


@dataclass(frozen=True, slots=True)
class BackupRow:
    """One line of the backup list, ready to render: date, kind, size."""

    backup: StoredBackup
    date: str
    kind_label: str
    kind_tone: Tone
    size: str


def backup_rows(backups: Iterable[StoredBackup]) -> list[BackupRow]:
    """Rows in the order given (the listing already sorts newest first).

    Kind comes from the manifest, never from the folder name: "Yours" is the
    backup the user asked for (lime), "Automatic" the one written before an
    update (faint). A legacy backup's size stays "—": its manifest carries
    none, and "0 B" would read as a measurement.
    """
    rows: list[BackupRow] = []
    for backup in backups:
        manifest = backup.manifest
        rows.append(
            BackupRow(
                backup=backup,
                date=f"{manifest.created_at:%d %b %Y} · {manifest.created_at:%H:%M}",
                kind_label=_("Yours") if manifest.explicit else _("Automatic"),
                kind_tone=Tone.OK if manifest.explicit else Tone.MUTED,
                size=UNKNOWN if manifest.legacy else format_size(manifest.size_bytes),
            )
        )
    return rows


def restore_confirm_text(plan: RestorePlan) -> str:
    """One line saying what the restore rewrites — built from the plan itself.

    The set names are the manifest's own (`profiles`, `saves`, `overwrite`),
    the vocabulary the CLI prints; the second sentence is the safety net
    `run_restore` really applies: a snapshot of the current state goes first.
    """
    sets = ", ".join(action.entry.set_name for action in plan.actions)
    return _("Replaces {sets}. Your current state is saved first.").format(sets=sets)


def busy_text() -> str:
    """The confirmation line when the game or MO2 holds the prefix."""
    return _("Close the game first: it is using the prefix.")


def backup_toast_text(backups_dir: Path) -> str:
    """The lime strip after a backup: where the folder landed."""
    return _("Backup written to {path}").format(path=backups_dir)
