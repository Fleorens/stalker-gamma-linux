"""The BACKUPS view (T23 slice 6, design §5): write, list, restore.

The jobs are the CLI's own: `backups.run_backup` and `backups.run_restore`,
each in a `BackgroundTask` (a backup copies profiles, saves and overwrite —
seconds to minutes). The rows and the confirmation texts come from the pure
`gui.backups_view`; the restore confirmation is built from
`build_restore_plan`, the same dry run the CLI prints, and is refused while
the game or MO2 holds the prefix (`prefix_in_use` — the same guard
`run_restore` applies, drawn before the click instead of after the failure).
"""

from __future__ import annotations

import queue
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Gtk  # noqa: E402

from stalker_gamma_linux import backups  # noqa: E402
from stalker_gamma_linux.backups.errors import ManifestError  # noqa: E402
from stalker_gamma_linux.gui import backups_view  # noqa: E402
from stalker_gamma_linux.gui.navigation import Screen  # noqa: E402
from stalker_gamma_linux.gui.tones import Tone  # noqa: E402
from stalker_gamma_linux.gui.windows.task_panel import TaskPanel  # noqa: E402
from stalker_gamma_linux.gui.windows.widgets import ContentPage, Lamp, apply_tone  # noqa: E402
from stalker_gamma_linux.gui.worker import (  # noqa: E402
    BackgroundTask,
    QueueReporter,
    WorkerEvent,
)
from stalker_gamma_linux.i18n import _  # noqa: E402
from stalker_gamma_linux.prefix.paths import PrefixPaths  # noqa: E402
from stalker_gamma_linux.prefix.session import prefix_in_use  # noqa: E402


def _clear(container: Gtk.Box) -> None:
    """Remove every child of `container` (the list is rebuilt wholesale)."""
    child = container.get_first_child()
    while child is not None:
        container.remove(child)
        child = container.get_first_child()


class BackupsView(ContentPage):
    """The backup list and its inline restore confirmations."""

    def __init__(self, *, target: Path) -> None:
        super().__init__(Screen.BACKUPS, action_label=_("BACK UP NOW"), on_action=self._on_backup)
        self._target = target
        self._task: BackgroundTask | None = None
        self._panel: TaskPanel | None = None
        self._busy = False
        # The row whose inline confirmation is open, and the box itself.
        self._open_identifier: str | None = None
        self._open_box: Gtk.Widget | None = None
        # Row buttons, disabled while a job owns the view.
        self._restore_buttons: list[Gtk.Button] = []

        self.connect("destroy", self._on_view_destroy)

        self._banner_slot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.append(self._banner_slot)

        self._toast_strip = self._build_toast_strip()
        self.append(self._toast_strip)

        self._list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.append(self._list_box)

        self._refresh()

    def _on_view_destroy(self, *_args: object) -> None:
        if self._panel is not None:
            self._panel.stop()

    # -- layout ------------------------------------------------------------------

    def _build_toast_strip(self) -> Gtk.Widget:
        """The lime confirmation strip shown after a backup (design §5)."""
        strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        strip.add_css_class("toast-lime")
        strip.set_visible(False)
        strip.append(Lamp(Tone.OK))
        self._toast_label = Gtk.Label(label="", xalign=0, wrap=True, hexpand=True)
        strip.append(self._toast_label)
        return strip

    def _build_backup_row(self, row: backups_view.BackupRow) -> Gtk.Widget:
        """One 58px line — date, kind, size, Restore — plus the hidden box
        the confirmation expands into below it."""
        entry = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        line = Gtk.Grid(column_spacing=16)
        line.add_css_class("row")
        line.add_css_class("backup-row")

        date = Gtk.Label(label=row.date, xalign=0, hexpand=True)
        date.add_css_class("row-title")
        kind = Gtk.Label(label=row.kind_label, xalign=0)
        kind.add_css_class("backup-kind")
        apply_tone(kind, row.kind_tone)
        size = Gtk.Label(label=row.size, xalign=1)
        size.add_css_class("backup-size")
        restore = Gtk.Button(label=_("Restore"))
        restore.add_css_class("btn-outline")
        restore.add_css_class("btn-compact")
        restore.connect("clicked", lambda *_: self._toggle_confirmation(row, entry))
        self._restore_buttons.append(restore)

        line.attach(date, 0, 0, 1, 1)
        line.attach(kind, 1, 0, 1, 1)
        line.attach(size, 2, 0, 1, 1)
        line.attach(restore, 3, 0, 1, 1)
        entry.append(line)
        return entry

    def _refresh(self) -> None:
        """Re-read the manifests and rebuild the rows (newest first).

        An unreadable backup is shown as such rather than hidden: it takes
        space, and the user must know we cannot put it back.
        """
        _clear(self._list_box)
        self._restore_buttons = []
        self._close_confirmation()
        listing = backups.list_backups(self._target)
        for row in backups_view.backup_rows(listing.backups):
            self._list_box.append(self._build_backup_row(row))
        for path, reason in listing.unreadable:
            label = Gtk.Label(label=f"{path.name}: {reason}", xalign=0, wrap=True)
            label.add_css_class("row-detail")
            self._list_box.append(label)

    # -- the inline confirmation ---------------------------------------------------

    def _toggle_confirmation(self, row: backups_view.BackupRow, entry: Gtk.Box) -> None:
        """Open the confirmation under this row, or close it if already open."""
        identifier = row.backup.identifier
        already_open = self._open_identifier == identifier
        self._close_confirmation()
        if already_open:
            return
        box = self._build_confirmation_box(row)
        entry.append(box)
        self._open_box = box
        self._open_identifier = identifier

    def _close_confirmation(self) -> None:
        if self._open_box is not None:
            parent = self._open_box.get_parent()
            if isinstance(parent, Gtk.Box):
                parent.remove(self._open_box)
        self._open_box = None
        self._open_identifier = None

    def _build_confirmation_box(self, row: backups_view.BackupRow) -> Gtk.Widget:
        """The dry-run box: what the restore replaces, Cancel, Confirm.

        Three outcomes, in the design's order: a manifest we cannot plan from
        (say why, no restore), a held prefix (blood border, no confirm), and
        the normal amber confirmation.
        """
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        box.add_css_class("restore-box")
        text = Gtk.Label(label="", xalign=0, wrap=True, hexpand=True)
        box.append(text)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        buttons.set_valign(Gtk.Align.CENTER)
        cancel = Gtk.Button(label=_("Cancel"))
        cancel.add_css_class("btn-outline")
        cancel.add_css_class("btn-compact")
        cancel.connect("clicked", lambda *_: self._close_confirmation())
        buttons.append(cancel)
        box.append(buttons)

        try:
            plan = backups.build_restore_plan(self._target, row.backup)
        except ManifestError as error:
            box.add_css_class("restore-box-error")
            text.set_label(str(error))
            return box

        if prefix_in_use(PrefixPaths.under(self._target)) is not None:
            box.add_css_class("restore-box-busy")
            text.set_label(backups_view.busy_text())
            return box

        text.set_label(backups_view.restore_confirm_text(plan))
        confirm = Gtk.Button(label=_("Confirm restore"))
        confirm.add_css_class("btn-confirm")
        confirm.connect("clicked", lambda *_: self._start_restore(row.backup.identifier))
        buttons.append(confirm)
        return box

    # -- the jobs -------------------------------------------------------------------

    def _on_backup(self) -> None:
        if self._busy:
            return
        self._busy = True
        action = self.header.action_button
        if action is not None:
            action.set_label(_("Writing…"))
            action.set_sensitive(False)
        self._set_row_buttons_sensitive(False)
        self._toast_strip.set_visible(False)

        def worker(events: queue.Queue[WorkerEvent], _cancel: threading.Event) -> int:
            return backups.run_backup(self._target, reporter=QueueReporter(events))

        self._task = BackgroundTask(worker)
        self._panel = TaskPanel(task=self._task, on_finished=self._on_backup_finished)
        _clear(self._banner_slot)
        self._banner_slot.append(self._panel.banner)
        self._task.start()
        self._panel.begin()

    def _on_backup_finished(self, exit_code: int) -> None:
        self._busy = False
        action = self.header.action_button
        if action is not None:
            action.set_label(_("BACK UP NOW"))
            action.set_sensitive(True)
        self._refresh()
        if exit_code == 0:
            self._toast_label.set_label(
                backups_view.backup_toast_text(backups.backups_root(self._target))
            )
            self._toast_strip.set_visible(True)

    def _start_restore(self, identifier: str) -> None:
        """`backups.restore` off the GTK thread; the list refreshes when done."""
        if self._busy:
            return
        self._busy = True
        action = self.header.action_button
        if action is not None:
            action.set_sensitive(False)
        self._set_row_buttons_sensitive(False)

        def worker(events: queue.Queue[WorkerEvent], _cancel: threading.Event) -> int:
            return backups.run_restore(identifier, self._target, reporter=QueueReporter(events))

        self._task = BackgroundTask(worker)
        self._panel = TaskPanel(task=self._task, on_finished=self._on_restore_finished)
        _clear(self._banner_slot)
        self._banner_slot.append(self._panel.banner)
        self._task.start()
        self._panel.begin()

    def _on_restore_finished(self, exit_code: int) -> None:
        self._busy = False
        action = self.header.action_button
        if action is not None:
            action.set_sensitive(True)
        self._refresh()

    def _set_row_buttons_sensitive(self, sensitive: bool) -> None:
        for button in self._restore_buttons:
            button.set_sensitive(sensitive)
