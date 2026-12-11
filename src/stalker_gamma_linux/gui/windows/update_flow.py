"""Update dialogs: check-then-update, off the GTK thread.

The check entry launches **only** a check: it used to launch `run_update` — a
full install, which rewrites the MO2 mod list. A button announcing a check must
install nothing: compare the modpack definitions upstream (a few tens of KiB,
no writes), then offer the real update if there is one.

The update itself warns about what `full-install` really does before starting.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

from gi.repository import Adw, GLib, Gtk

from stalker_gamma_linux import updates
from stalker_gamma_linux.i18n import _
from stalker_gamma_linux.mo2.paths import Mo2Paths

__all__ = ["UpdateFlow"]


class UpdateFlow:
    """Owns the two update dialogs; `start_update()` launches the real job."""

    def __init__(
        self,
        *,
        parent: Callable[[], Gtk.Window],
        get_target: Callable[[], Path],
        start_update: Callable[[], None],
        show_toast: Callable[[str], None],
    ) -> None:
        self._parent = parent
        self._get_target = get_target
        self._start_update = start_update
        self._show_toast = show_toast

    def check(self) -> None:
        """Check upstream, and offer the update if there is one."""
        self._show_toast(_("Checking for updates…"))
        gamma_dir = Mo2Paths.under(self._get_target()).instance

        def worker() -> None:
            result = updates.check_for_updates(gamma_dir)
            GLib.idle_add(self._present_check, result)

        threading.Thread(target=worker, daemon=True).start()

    def confirm_update(self) -> None:
        """Warn about what the update really does, then launch.

        `full-install` replaces `profiles/G.A.M.M.A/modlist.txt` with the
        upstream list. Since T17 the player's deltas are replayed on top, and
        profiles **and** saves are set aside before anything starts — but the
        merge may abstain (see `mo2.modlist_merge`), so the promise stays the
        safety net's, not the miracle's.
        """
        dialog = Adw.AlertDialog(
            heading=_("Update the modpack?"),
            body=_(
                "Only what changed upstream is re-downloaded. Your saves and your "
                "in-game settings are preserved.\n\n"
                "The update rewrites your MO2 mod list with the upstream one, then "
                "your own changes (enabled/disabled mods, load order, mods you added) "
                "are reapplied on top. Your profiles and saved games are backed up to "
                "<target>/backups/ before anything starts — restore them from the "
                "Diagnostic view if the result is not what you expected."
            ),
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("update", _("Update"))
        dialog.set_response_appearance("update", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect(
            "response", lambda _d, response: self._start_update() if response == "update" else None
        )
        dialog.present(self._parent())

    def _present_check(self, result: updates.UpdateCheck) -> bool:
        dialog = Adw.AlertDialog(heading=_("Check for updates"), body=result.message)
        dialog.add_response("close", _("Close"))
        if result.is_available:
            dialog.add_response("update", _("Update now"))
            dialog.set_response_appearance("update", Adw.ResponseAppearance.SUGGESTED)
            dialog.connect(
                "response",
                lambda _d, response: self.confirm_update() if response == "update" else None,
            )
        dialog.present(self._parent())
        return False
