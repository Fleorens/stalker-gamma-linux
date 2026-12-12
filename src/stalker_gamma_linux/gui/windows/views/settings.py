"""The SETTINGS view (v3, design §8): toggle rows, the play command console, kept settings.

No business logic here: the performance and shortcut switches save `gui.prefs`,
the Steam switch calls `steam.run_steam_shortcut` — the same function the
`steam-shortcut` CLI dispatch calls — off the GTK thread. The pure decisions
(the rows, the command line, the missing-tool hints) live in
`gui/settings_view.py` and are tested there.

There is no dialog close to save on: every change persists immediately, and
the window is told through `on_saved` (it only re-probes when the install
target moved). The Steam write needs Steam closed; while it runs its switch is
insensitive, and a refusal snaps the switch back with the message as a toast.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gio, GLib, Gtk  # noqa: E402

from stalker_gamma_linux import steam  # noqa: E402
from stalker_gamma_linux.environment import gamemode, vkbasalt  # noqa: E402
from stalker_gamma_linux.environment import mangohud as mangohud_layer  # noqa: E402
from stalker_gamma_linux.environment.commands import INSTALL_COMMANDS  # noqa: E402
from stalker_gamma_linux.environment.distro import detect_distro  # noqa: E402
from stalker_gamma_linux.gui import prefs  # noqa: E402
from stalker_gamma_linux.gui.navigation import Screen  # noqa: E402
from stalker_gamma_linux.gui.settings_view import (  # noqa: E402
    TOGGLE_ROWS,
    ToggleRow,
    play_command_line,
    unavailable_hint,
)
from stalker_gamma_linux.gui.windows.widgets import ContentPage  # noqa: E402
from stalker_gamma_linux.i18n import _  # noqa: E402
from stalker_gamma_linux.paths_safety import (  # noqa: E402
    UnsafeInstallTargetError,
    validate_install_target,
)

# The desktop-shortcut row is not one of the design's four toggle rows: it is
# a kept preference (the old Preferences dialog), laid out with the same row.
_SHORTCUT_ROW = ToggleRow(
    key="shortcut",
    title=_("Desktop shortcut"),
    description=_("Menu entry that launches the game directly, without the launcher."),
)

# Shown once the entry is written: Steam only rereads the file at startup
# (same wording as `steam.session` prints on the terminal).
_STEAM_ADDED_HINT = _("Start Steam (or restart it) to see the change in your library.")


# The rows whose switch drives an installable tool: only those can be "not
# installed yet". "steam" and "shortcut" are not packages.
_TOOL_KEYS = ("gamemode", "mangohud", "vkbasalt")


def _is_available(key: str) -> bool:
    """Whether the tool behind a performance row is installed on this machine."""
    if key == "gamemode":
        return gamemode.is_available()
    if key == "mangohud":
        return mangohud_layer.is_available()
    return vkbasalt.is_available()


class SettingsView(ContentPage):
    """The SETTINGS screen: four toggle rows, the console line, the kept settings."""

    def __init__(
        self,
        *,
        preferences: prefs.Preferences,
        on_saved: Callable[[prefs.Preferences], None],
        on_uninstall: Callable[[], None],
        on_about: Callable[[], None],
        show_toast: Callable[[str], None],
    ) -> None:
        super().__init__(Screen.SETTINGS)
        self._preferences = preferences
        self._on_saved = on_saved
        self._show_toast = show_toast
        self._syncing = False
        self._disposed = False
        self._steam_busy = False
        self._switches: dict[str, Gtk.Switch] = {}

        toggle_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for row in TOGGLE_ROWS:
            toggle_box.append(self._build_row(row))
        self.append(toggle_box)

        self.append(self._build_console())

        kept_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        kept_box.append(self._build_path_row())
        kept_box.append(self._build_proton_row())
        kept_box.append(self._build_row(_SHORTCUT_ROW))
        self.append(kept_box)

        self.append(self._build_actions(on_uninstall, on_about))

        self.connect("destroy", self._on_destroy)
        self.show_state(preferences)

    # -- construction ---------------------------------------------------------

    def _build_row(self, row: ToggleRow) -> Gtk.Widget:
        """One 66px row: title + description on the left, the switch on the right."""
        line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        line.add_css_class("setting-row")

        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        texts.set_hexpand(True)
        texts.set_valign(Gtk.Align.CENTER)
        title = Gtk.Label(label=row.title, xalign=0, wrap=True)
        title.add_css_class("setting-title")
        description = Gtk.Label(label=self._row_description(row), xalign=0, wrap=True)
        description.add_css_class("setting-desc")
        texts.append(title)
        texts.append(description)
        line.append(texts)

        switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        switch.add_css_class("toggle")
        self._switches[row.key] = switch
        if row.key == "steam":
            switch.connect("notify::active", self._on_steam_toggled)
        else:
            switch.connect("notify::active", self._on_simple_toggled)
        line.append(switch)
        return line

    def _row_description(self, row: ToggleRow) -> str:
        """The row description, plus the install command when the tool is missing.

        Only the three tool rows can be "not installed yet"; Steam and the
        desktop shortcut keep the plain description. The switch stays
        actionable either way — the preference applies as soon as the package
        is there (same stance as the old performance group).
        """
        if row.key not in _TOOL_KEYS or _is_available(row.key):
            return row.description
        return unavailable_hint(
            description=row.description,
            install_command=INSTALL_COMMANDS[row.key].for_family(detect_distro().family),
        )

    def _build_console(self) -> Gtk.Widget:
        """The dark console box: the play command the switches stand for."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.add_css_class("console")
        self._cmd_label = Gtk.Label(xalign=0, wrap=True)
        self._cmd_label.add_css_class("settings-cmd")
        box.append(self._cmd_label)
        return box

    def _build_path_row(self) -> Gtk.Widget:
        """The install directory: current path on the left, folder picker right."""
        line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        line.add_css_class("setting-row")

        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        texts.set_hexpand(True)
        texts.set_valign(Gtk.Align.CENTER)
        title = Gtk.Label(label=_("Install directory"), xalign=0)
        title.add_css_class("setting-title")
        self._path_label = Gtk.Label(xalign=0, wrap=True)
        self._path_label.add_css_class("setting-desc")
        texts.append(title)
        texts.append(self._path_label)
        line.append(texts)

        choose = Gtk.Button(label=_("Choose…"), valign=Gtk.Align.CENTER)
        choose.add_css_class("btn-outline")
        choose.connect("clicked", self._on_choose_path)
        line.append(choose)
        return line

    def _build_proton_row(self) -> Gtk.Widget:
        """The Proton-GE version: empty entry = latest published release."""
        line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        line.add_css_class("setting-row")

        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        texts.set_hexpand(True)
        texts.set_valign(Gtk.Align.CENTER)
        title = Gtk.Label(label=_("Proton-GE version"), xalign=0)
        title.add_css_class("setting-title")
        description = Gtk.Label(
            label=_("Leave empty = latest published release (recommended)."),
            xalign=0,
            wrap=True,
        )
        description.add_css_class("setting-desc")
        texts.append(title)
        texts.append(description)
        line.append(texts)

        self._release_entry = Gtk.Entry(valign=Gtk.Align.CENTER)
        self._release_entry.set_placeholder_text("GE-Proton10-8")
        # No dialog to close: the typed version persists when the field loses
        # focus (and every other save reads the field, so nothing is lost).
        self._release_entry.connect("notify::has-focus", self._on_release_focus)
        line.append(self._release_entry)
        return line

    def _build_actions(
        self, on_uninstall: Callable[[], None], on_about: Callable[[], None]
    ) -> Gtk.Widget:
        """The bottom of the screen: Uninstall… and About, as the placeholder had them."""
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, halign=Gtk.Align.START)
        uninstall = Gtk.Button(label=_("Uninstall…"))
        uninstall.add_css_class("btn-outline")
        uninstall.connect("clicked", lambda *_: on_uninstall())
        about = Gtk.Button(label=_("About"))
        about.add_css_class("btn-outline")
        about.connect("clicked", lambda *_: on_about())
        column.append(uninstall)
        column.append(about)
        return column

    # -- state ------------------------------------------------------------------

    def show_state(self, preferences: prefs.Preferences) -> None:
        """Re-sync every widget from a (possibly new) preferences object."""
        self._syncing = True
        try:
            self._preferences = preferences
            for key, switch in self._switches.items():
                switch.set_active(self._is_active(key))
            self._path_label.set_label(str(preferences.install_path))
            if not self._release_entry.has_focus():
                # Never overwrite what the user is typing when a refresh lands.
                self._release_entry.set_text(preferences.proton_release or "")
            self._refresh_command_line()
        finally:
            self._syncing = False

    def _is_active(self, key: str) -> bool:
        performance = self._preferences.performance
        if key == "gamemode":
            return performance.gamemode
        if key == "mangohud":
            return performance.mangohud
        if key == "vkbasalt":
            return performance.vkbasalt
        if key == "steam":
            return self._preferences.add_to_steam
        return self._preferences.create_direct_shortcut

    # -- toggles ----------------------------------------------------------------

    def _on_simple_toggled(self, _switch: Gtk.Switch, _param: object) -> None:
        """A performance or shortcut switch: persist immediately."""
        if self._syncing:
            return
        self._save()

    def _on_steam_toggled(self, switch: Gtk.Switch, _param: object) -> None:
        """Flip the Steam library entry, off the GTK thread.

        The write needs Steam closed; the refusal comes back through
        `on_error` and snaps the switch back (see `_apply_steam_result`).
        """
        if self._syncing or self._steam_busy or self._disposed:
            return
        enabled = switch.get_active()
        self._steam_busy = True
        switch.set_sensitive(False)
        errors: list[str] = []

        def run() -> None:
            code = steam.run_steam_shortcut(
                self._preferences.install_path,
                remove=not enabled,
                on_error=errors.append,
            )
            GLib.idle_add(self._apply_steam_result, enabled, code, errors[0] if errors else "")

        threading.Thread(target=run, daemon=True).start()

    def _apply_steam_result(self, enabled: bool, code: int, message: str) -> bool:
        """Back on the GTK thread: persist the new state, or snap the switch back."""
        if self._disposed:
            return False
        self._steam_busy = True  # keep the guard up while the switch snaps back
        if code == 0:
            self._preferences = self._preferences.with_add_to_steam(enabled)
            prefs.save_preferences(self._preferences)
            self._on_saved(self._preferences)
            if enabled:
                self._show_toast(_STEAM_ADDED_HINT)
        else:
            self._switches["steam"].set_active(not enabled)
            self._show_toast(message or _("Steam library update failed — see the log."))
        self._steam_busy = False
        self._switches["steam"].set_sensitive(True)
        return False

    # -- kept settings -------------------------------------------------------------

    def _save(self) -> None:
        """Persist what the widgets say right now, then tell the window.

        The Steam switch is not read here: its state is only persisted once the
        write succeeded (`_apply_steam_result`), so a refusal cannot leak into
        the file.
        """
        performance = (
            self._preferences.performance.with_gamemode(self._switches["gamemode"].get_active())
            .with_mangohud(self._switches["mangohud"].get_active())
            .with_vkbasalt(self._switches["vkbasalt"].get_active())
        )
        updated = (
            self._preferences.with_performance(performance)
            .with_create_direct_shortcut(self._switches["shortcut"].get_active())
            .with_proton_release(self._release_entry.get_text().strip())
        )
        prefs.save_preferences(updated)
        self._preferences = updated
        self._refresh_command_line()
        self._on_saved(updated)

    def _refresh_command_line(self) -> None:
        performance = self._preferences.performance
        self._cmd_label.set_label(
            play_command_line(
                gamemode=performance.gamemode,
                mangohud=performance.mangohud,
                vkbasalt=performance.vkbasalt,
            )
        )

    def _on_release_focus(self, _entry: Gtk.Entry, _param: object) -> None:
        """Persist the typed version whenever the field's focus changes.

        Saving on the gain too is harmless (the field holds the saved version
        at that point) and keeps this working wherever the focus state is not
        what the widget reports — observed under a windowless Xvfb.
        """
        if not self._syncing:
            self._save()

    def _on_choose_path(self, _button: Gtk.Button) -> None:
        dialog = Gtk.FileDialog(
            title=_("Choose the install directory"),
            initial_folder=Gio.File.new_for_path(str(self._preferences.install_path)),
        )
        root = self.get_root()
        parent = root if isinstance(root, Gtk.Window) else None
        dialog.select_folder(parent, None, self._on_folder_selected)

    def _on_folder_selected(
        self, dialog: Gtk.FileDialog, result: Gio.AsyncResult, *_args: object
    ) -> None:
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error:
            return  # cancelled
        if folder is None:
            return
        path_str = folder.get_path()
        if path_str is None:
            return
        try:
            path = validate_install_target(Path(path_str))
        except UnsafeInstallTargetError as error:
            # The picker refuses nothing on its own; this is the guard the
            # install path goes through everywhere else (`paths_safety`).
            self._show_toast(str(error))
            return
        self._preferences = self._preferences.with_install_path(path)
        prefs.save_preferences(self._preferences)
        self._path_label.set_label(str(path))
        self._on_saved(self._preferences)

    def _on_destroy(self, _widget: Gtk.Widget) -> None:
        # The Steam thread may still be running when the window dies: drop the
        # idle result so it never touches destroyed widgets.
        self._disposed = True
