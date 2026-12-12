"""Uninstall dialog: confirm before removing, showing the exact plan.

Reuses `uninstall`'s plan/apply separation: it literally shows what will
disappear instead of a blind "are you sure?". Game data is never touched here —
that is `stalker-gamma-linux uninstall --game-data`, and it has to be asked
for.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from gi.repository import Adw, Gtk

from stalker_gamma_linux import uninstall
from stalker_gamma_linux.i18n import _

__all__ = ["UninstallFlow"]


class UninstallFlow:
    """Owns the uninstall confirmation dialog."""

    def __init__(
        self,
        *,
        parent: Callable[[], Gtk.Window],
        get_target: Callable[[], Path],
        show_toast: Callable[[str], None],
    ) -> None:
        self._parent = parent
        self._get_target = get_target
        self._show_toast = show_toast

    def confirm(self) -> None:
        """Show the plan, then remove on confirmation."""
        plan = uninstall.build_plan(self._get_target())
        if plan.is_empty:
            self._show_toast(_("Nothing to remove — already clean."))
            return

        dialog = Adw.AlertDialog(
            heading=_("Remove GAMMA Linux Launcher?"),
            body=uninstall.format_plan(plan)
            + "\n\n"
            + _("Your game install is NOT affected: {root}").format(root=self._get_target()),
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("remove", _("Remove"))
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", self._on_response, plan)
        dialog.present(self._parent())

    def _on_response(
        self, _dialog: Adw.AlertDialog, response: str, plan: uninstall.UninstallPlan
    ) -> None:
        if response != "remove":
            return
        removed = uninstall.apply_plan(plan)
        self._show_toast(
            _("{count} item(s) removed. Close the window to finish.").format(count=len(removed))
        )
