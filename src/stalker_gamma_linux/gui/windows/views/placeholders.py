"""Transitional placeholder views for the GUI v3 redesign (task T23).

Every screen the navigation offers must have a view, but slices 3-10 replace
these placeholders one by one with the real views. They only keep the existing
features reachable: the window owns the callbacks, these functions lay out the
buttons. No business logic here.

MODS and BACKUPS keep the integrity/backup/restore parts of the old DoctorPage
until their own views land (slices 6 and 7).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk  # noqa: E402

from stalker_gamma_linux import backups  # noqa: E402
from stalker_gamma_linux.environment.report import DEFAULT_INSTALL_TARGET  # noqa: E402
from stalker_gamma_linux.gui.navigation import Screen  # noqa: E402
from stalker_gamma_linux.gui.windows.widgets import ContentPage  # noqa: E402
from stalker_gamma_linux.i18n import _  # noqa: E402

__all__ = [
    "build_backups_view",
    "build_crash_view",
    "build_mods_view",
    "build_settings_view",
    "build_update_view",
]


def _button_column() -> Gtk.Box:
    """The vertical button column every placeholder view ends with."""
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, halign=Gtk.Align.START)


def _button(
    label: str,
    handler: Callable[[], None],
    *,
    primary: bool = False,
    danger: bool = False,
) -> Gtk.Button:
    button = Gtk.Button(label=label)
    # Classes already in `gui/theme/style.css`: no inline CSS, no new class.
    if primary:
        button.add_css_class("btn-primary")
    else:
        button.add_css_class("btn-outline")
        if danger:
            button.add_css_class("btn-danger-hover")
    button.connect("clicked", lambda *_: handler())
    return button


def _note(page: ContentPage, text: str) -> None:
    label = Gtk.Label(label=text, xalign=0, wrap=True)
    label.add_css_class("row-detail")
    page.append(label)


def _section(page: ContentPage, title: str, description: str) -> None:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    heading = Gtk.Label(label=title, xalign=0)
    heading.add_css_class("row-title")
    detail = Gtk.Label(label=description, xalign=0, wrap=True)
    detail.add_css_class("row-detail")
    box.append(heading)
    box.append(detail)
    page.append(box)


def build_mods_view(*, on_verify: Callable[[bool], None]) -> ContentPage:
    """MODS until slice 6: the integrity check of the old DoctorPage.

    Check only reads; Repair re-downloads the damaged mods — the two gestures
    do not cost the same, hence two buttons and a confirmation for Repair.
    """
    page = ContentPage(Screen.MODS)
    _note(
        page,
        _("The full MODS view arrives in the next slice — the integrity check works here."),
    )
    _section(
        page,
        _("Installed mods"),
        _(
            "Compares the mod files on disk against a reference fingerprint. The "
            "first run records that reference; later runs report what changed "
            "since. Files you added yourself are never touched."
        ),
    )
    column = _button_column()
    column.append(_button(_("Check"), lambda: on_verify(False)))
    column.append(_button(_("Repair"), lambda: _confirm_repair(page, on_verify), danger=True))
    page.append(column)
    return page


def _confirm_repair(page: Gtk.Widget, on_verify: Callable[[bool], None]) -> None:
    dialog = Adw.AlertDialog(
        heading=_("Repair the damaged mods?"),
        body=_(
            "The damaged mods that come from the modpack will be removed (folder + "
            "cached archive) and downloaded again. The engine then reinstalls the "
            "whole modpack over your mods folder, so other mods may be updated in "
            "passing. Nothing you added is deleted — neither your own mods, nor a "
            "file you dropped inside one."
        ),
    )
    dialog.add_response("cancel", _("Cancel"))
    dialog.add_response("repair", _("Repair"))
    dialog.set_response_appearance("repair", Adw.ResponseAppearance.DESTRUCTIVE)
    dialog.set_default_response("cancel")
    dialog.set_close_response("cancel")

    def _on_response(_dialog: Adw.AlertDialog, response: str) -> None:
        if response == "repair":
            on_verify(True)

    dialog.connect("response", _on_response)
    dialog.present(page)


def build_backups_view(
    *,
    target: Path | None,
    on_backup: Callable[[], None],
    on_restore: Callable[[str], None],
) -> ContentPage:
    """BACKUPS until slice 7: create and restore, from the old DoctorPage.

    The list comes from `backups.list_backups` — the manifests, not a folder
    walk redone here. An unreadable backup is shown as such rather than hidden:
    it takes space, and the user must know we cannot put it back.
    """
    page = ContentPage(Screen.BACKUPS)
    _note(
        page,
        _(
            "The Backups view arrives in the next slice — creating and restoring "
            "backups works here."
        ),
    )
    _section(
        page,
        _("Backups"),
        _(
            "Your MO2 profiles (mod list, load order), your saved games and the "
            "overwrite folder. One is written automatically before each update; "
            "the ones you create here are never rotated away."
        ),
    )
    column = _button_column()
    column.append(_button(_("Back up now"), on_backup, primary=True))
    page.append(column)

    root = target if target is not None else DEFAULT_INSTALL_TARGET
    listing = backups.list_backups(root)
    for stored in listing.backups:
        page.append(_backup_row(stored, on_restore))
    for path, reason in listing.unreadable:
        label = Gtk.Label(label=f"{path.name}: {reason}", xalign=0, wrap=True)
        label.add_css_class("row-detail")
        page.append(label)
    return page


def _backup_row(stored: backups.StoredBackup, on_restore: Callable[[str], None]) -> Gtk.Widget:
    manifest = stored.manifest
    size = (
        _("size unknown (written before manifests)")
        if manifest.legacy
        else backups.format_size(manifest.size_bytes)
    )
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    row.add_css_class("row")
    texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    texts.set_hexpand(True)
    title = Gtk.Label(label=f"{manifest.created_at:%Y-%m-%d %H:%M}", xalign=0)
    title.add_css_class("row-title")
    detail = Gtk.Label(label=f"{backups.describe_sets(manifest.sets)}\n{size}", xalign=0, wrap=True)
    detail.add_css_class("row-detail")
    texts.append(title)
    texts.append(detail)
    row.append(texts)
    row.append(
        _button(_("Restore"), lambda: _confirm_restore(row, stored, on_restore), danger=True)
    )
    return row


def _confirm_restore(
    parent: Gtk.Widget, stored: backups.StoredBackup, on_restore: Callable[[str], None]
) -> None:
    dialog = Adw.AlertDialog(
        heading=_("Restore this backup?"),
        body=_(
            "{sets} will be replaced by what this backup holds. Your current state "
            "is backed up first, so this can be undone."
        ).format(sets=backups.describe_sets(stored.manifest.sets)),
    )
    dialog.add_response("cancel", _("Cancel"))
    dialog.add_response("restore", _("Restore"))
    dialog.set_response_appearance("restore", Adw.ResponseAppearance.DESTRUCTIVE)
    dialog.set_default_response("cancel")
    dialog.set_close_response("cancel")

    def _on_response(_dialog: Adw.AlertDialog, response: str) -> None:
        if response == "restore":
            on_restore(stored.identifier)

    dialog.connect("response", _on_response)
    dialog.present(parent)


def build_crash_view(*, on_analyze: Callable[[], None]) -> ContentPage:
    """Crash report: runs the existing postmortem analysis until slice 8."""
    page = ContentPage(Screen.CRASH_REPORT)
    column = _button_column()
    column.append(_button(_("Analyze the last session"), on_analyze))
    page.append(column)
    return page


def build_update_view(
    *, on_check: Callable[[], None], on_update: Callable[[], None]
) -> ContentPage:
    """Update screen: the existing check and the existing confirm-update flow."""
    page = ContentPage(Screen.UPDATE)
    column = _button_column()
    column.append(_button(_("Check for updates"), on_check))
    column.append(_button(_("Update"), on_update))
    page.append(column)
    return page


def build_settings_view(
    *,
    on_preferences: Callable[[], None],
    on_uninstall: Callable[[], None],
    on_about: Callable[[], None],
) -> ContentPage:
    """Settings screen: the dialogs the header menu used to carry."""
    page = ContentPage(Screen.SETTINGS)
    column = _button_column()
    column.append(_button(_("Preferences"), on_preferences))
    column.append(_button(_("Uninstall…"), on_uninstall))
    column.append(_button(_("About"), on_about))
    page.append(column)
    return page
