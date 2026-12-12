"""The DIAGNOSTIC view (T23 slice 5, design §3): prerequisite accordion + cards.

Recalculates nothing: `doctor.build_full_report` (T08) does the whole
collection (environment, prefix, install state) — the same one the `doctor`
CLI command uses. It runs in a thread (several subprocesses — `which`,
`ldconfig`, `vulkaninfo`…) so the UI never freezes while collecting.

The decisions (rows, distro tabs, subtitle) live in the pure `gui.diagnostic`.
The integrity and backup/restore groups of the old DoctorPage now have their
own views (`gui/windows/views/mods.py`, `gui/windows/views/backups.py`).
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")

from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from stalker_gamma_linux import doctor, report_bundle  # noqa: E402
from stalker_gamma_linux.environment import shader_cache  # noqa: E402
from stalker_gamma_linux.environment.models import Status  # noqa: E402
from stalker_gamma_linux.environment.report import DEFAULT_INSTALL_TARGET  # noqa: E402
from stalker_gamma_linux.gui import diagnostic  # noqa: E402
from stalker_gamma_linux.gui.navigation import Screen  # noqa: E402
from stalker_gamma_linux.gui.tones import Tone  # noqa: E402
from stalker_gamma_linux.gui.windows.widgets import (  # noqa: E402
    ContentPage,
    Lamp,
    apply_tone,
)
from stalker_gamma_linux.i18n import _  # noqa: E402
from stalker_gamma_linux.prefix import doctor as prefix_doctor  # noqa: E402
from stalker_gamma_linux.prefix.errors import UmuDownloadError  # noqa: E402
from stalker_gamma_linux.prefix.paths import PrefixPaths  # noqa: E402
from stalker_gamma_linux.prefix.umu import install_umu  # noqa: E402
from stalker_gamma_linux.sizing import format_size  # noqa: E402

REPORT_FILENAME = "stalker-gamma-linux-report.txt"


def _clear(container: Gtk.Box) -> None:
    """Remove every child of `container` (the accordion is rebuilt wholesale)."""
    child = container.get_first_child()
    while child is not None:
        container.remove(child)
        child = container.get_first_child()


class DiagnosticView(ContentPage):
    """Accordion of the environment requirements, then the prefix and shader
    cache cards. Built fresh on every visit to the DIAGNOSTIC screen (the old
    DoctorPage did the same), so the collection always lands on what is on
    disk now."""

    def __init__(self, *, target: Path | None, show_toast: Callable[[str], None]) -> None:
        super().__init__(Screen.DIAGNOSTIC)
        self._target = target
        self._root = target if target is not None else DEFAULT_INSTALL_TARGET
        self._show_toast = show_toast
        self._report: doctor.DoctorReport | None = None
        # The distro whose commands the rows carry: `None` until the first
        # report lands (then the detected distro), or whatever tab was clicked.
        self._selected_tab: int | None = None
        # Generation counter so a stale result can never overwrite a newer one.
        self._generation = 0
        self._disposed = False

        self.connect("destroy", self._on_view_destroy)

        self.append(self._build_toolbar())
        self._accordion = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.append(self._accordion)
        self._build_cards()
        self._show_loading()

        self._start_collection()

    def _on_view_destroy(self, *_args: object) -> None:
        self._disposed = True

    # -- toolbar --------------------------------------------------------------------------

    def _build_toolbar(self) -> Gtk.Widget:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        prompt = Gtk.Label(label=_("COMMANDS FOR"), xalign=0)
        prompt.add_css_class("diag-toolbar-prompt")
        row.append(prompt)
        self._distro_buttons: list[Gtk.Button] = []
        for index, tab in enumerate(diagnostic.distro_tabs()):
            if index:
                separator = Gtk.Label(label="|")
                separator.add_css_class("diag-toolbar-prompt")
                row.append(separator)
            button = Gtk.Button(label=tab.label)
            button.add_css_class("distro-tab")
            button.connect("clicked", self._on_distro_clicked, index)
            row.append(button)
            self._distro_buttons.append(button)
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        row.append(spacer)
        self._save_link = Gtk.Button(label=_("Save a report for an issue"))
        self._save_link.add_css_class("text-link")
        self._save_link.add_css_class("diag-save")
        self._save_link.set_halign(Gtk.Align.END)
        self._save_link.connect("clicked", self._on_save_report)
        row.append(self._save_link)
        return row

    def _on_distro_clicked(self, _button: Gtk.Button, index: int) -> None:
        self._selected_tab = index
        self._update_distro_tabs()
        if self._report is not None:
            self._render_accordion()

    def _update_distro_tabs(self) -> None:
        for index, button in enumerate(self._distro_buttons):
            if index == self._selected_tab:
                button.add_css_class("active")
            else:
                button.remove_css_class("active")

    def _on_save_report(self, _button: Gtk.Button) -> None:
        """`doctor --report`: the bundle is written under the home directory."""
        self._save_link.set_sensitive(False)
        self._save_link.set_label(_("Saving…"))
        destination = Path.home() / REPORT_FILENAME

        def run() -> None:
            exit_code = report_bundle.run_report(self._root, destination)
            GLib.idle_add(self._apply_saved_report, exit_code, destination)

        threading.Thread(target=run, daemon=True).start()

    def _apply_saved_report(self, exit_code: int, destination: Path) -> bool:
        if self._disposed:
            return False
        self._save_link.set_sensitive(True)
        if exit_code == 0:
            self._save_link.set_label(_("Report saved to ~/{{name}}").format(name=destination.name))
            self._show_toast(_("Report saved to {path}").format(path=destination))
        else:
            self._save_link.set_label(_("Save a report for an issue"))
            self._show_toast(_("Could not write the report."))
        return False

    # -- collection -----------------------------------------------------------------------

    def _start_collection(self) -> None:
        self._generation += 1
        generation = self._generation
        root = self._root

        def collect() -> None:
            report = doctor.build_full_report(root)
            shader_bytes = shader_cache.cache_size(PrefixPaths.under(root).shaders)
            GLib.idle_add(self._apply_report, generation, report, shader_bytes)

        threading.Thread(target=collect, daemon=True).start()

    def _apply_report(
        self, generation: int, report: doctor.DoctorReport, shader_bytes: int
    ) -> bool:
        if self._disposed or generation != self._generation:
            return False
        self._report = report
        if self._selected_tab is None:
            self._selected_tab = diagnostic.active_tab(report.environment.distro)
        self._update_distro_tabs()
        self.header.set_subtitle(
            diagnostic.subtitle(diagnostic.missing_count(report.environment.requirements))
        )
        self._render_accordion()
        self._render_cards(report, shader_bytes)
        return False

    def _show_loading(self) -> None:
        _clear(self._accordion)
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        box.set_halign(Gtk.Align.CENTER)
        spinner = Gtk.Spinner()
        spinner.set_spinning(True)
        label = Gtk.Label(label=_("Collecting…"))
        label.add_css_class("dim-label")
        box.append(spinner)
        box.append(label)
        self._accordion.append(box)

    # -- accordion ------------------------------------------------------------------------

    def _render_accordion(self) -> None:
        report = self._report
        if report is None:
            return
        tab = (
            diagnostic.distro_tabs()[self._selected_tab] if self._selected_tab is not None else None
        )
        family = tab.family if tab is not None else report.environment.distro.family
        _clear(self._accordion)
        for row in diagnostic.accordion_rows(report.environment.requirements, family):
            self._accordion.append(self._build_row(row))

    def _build_row(self, row: diagnostic.DiagnosticRow) -> Gtk.Widget:
        entry = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        entry.add_css_class("row")
        head = Gtk.Button()
        head.add_css_class("flat")
        head.add_css_class("diag-row-head")
        content, sign = self._build_row_content(row)
        head.set_child(content)
        if row.has_fix and sign is not None:
            revealer = Gtk.Revealer()
            revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
            revealer.set_child(self._build_fix(row))
            entry.append(head)
            entry.append(revealer)
            head.connect("clicked", self._on_row_toggled, (sign, revealer))
        else:
            entry.append(head)
        return entry

    def _build_row_content(
        self, row: diagnostic.DiagnosticRow
    ) -> tuple[Gtk.Widget, Gtk.Label | None]:
        """The row header content: name + detail, status, and the "+" marker
        (only when a fix exists — the marker is returned for the toggle)."""
        grid = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        texts.set_hexpand(True)
        name = Gtk.Label(label=row.name, xalign=0)
        name.add_css_class("row-title")
        # One line, ellipsized at the end: the full text lives in the tooltip,
        # so every row stays compact (design: rows ≥56px).
        detail = Gtk.Label(label=row.detail, xalign=0, ellipsize=Pango.EllipsizeMode.END)
        detail.add_css_class("row-detail")
        detail.set_tooltip_text(row.detail)
        texts.append(name)
        texts.append(detail)
        status = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        status.set_valign(Gtk.Align.CENTER)
        status.append(Lamp(row.tone))
        status_label = Gtk.Label(label=row.status_text)
        apply_tone(status_label, row.tone)
        status.append(status_label)
        grid.append(texts)
        grid.append(status)
        sign: Gtk.Label | None = None
        if row.has_fix:
            sign = Gtk.Label(label="+")
            sign.add_css_class("diag-sign")
            sign.set_valign(Gtk.Align.CENTER)
            grid.append(sign)
        return grid, sign

    def _on_row_toggled(self, _button: Gtk.Button, extras: tuple[Gtk.Label, Gtk.Revealer]) -> None:
        sign, revealer = extras
        opened = not revealer.get_reveal_child()
        revealer.set_reveal_child(opened)
        sign.set_label("−" if opened else "+")

    def _build_fix(self, row: diagnostic.DiagnosticRow) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        box.add_css_class("diag-fix")
        box.set_valign(Gtk.Align.CENTER)
        if row.command is not None:
            console = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
            console.add_css_class("console")
            console.set_hexpand(True)
            command = Gtk.Label(label=f"$ {row.command}", xalign=0, wrap=True)
            command.add_css_class("console-line")
            command.add_css_class("diag-cmd")
            console.append(command)
            box.append(console)
            copy = Gtk.Button(label=_("Copy"))
            copy.add_css_class("btn-outline")
            copy.connect("clicked", self._on_copy, row.command, copy)
            box.append(copy)
        elif row.umu_install:
            note = Gtk.Label(
                label=_("Downloads the official ~420 KiB release into ~/.local/bin. No sudo."),
                xalign=0,
                wrap=True,
            )
            note.set_hexpand(True)
            box.append(note)
            install = Gtk.Button(label=_("INSTALL"))
            install.add_css_class("btn-primary")
            install.connect("clicked", self._on_install_umu, install)
            box.append(install)
        return box

    def _on_copy(self, _button: Gtk.Button, command: str, copy_button: Gtk.Button) -> None:
        display = Gdk.Display.get_default()
        if display is not None:
            display.get_clipboard().set(command)
        copy_button.set_label(_("Copied"))

    def _on_install_umu(self, _button: Gtk.Button, install_button: Gtk.Button) -> None:
        install_button.set_sensitive(False)
        install_button.set_label(_("Installing…"))

        def worker() -> None:
            try:
                target = install_umu()
            except UmuDownloadError as error:
                GLib.idle_add(self._on_umu_install_done, install_button, str(error), "")
                return
            GLib.idle_add(self._on_umu_install_done, install_button, None, str(target))

        threading.Thread(target=worker, daemon=True).start()

    def _on_umu_install_done(self, button: Gtk.Button, error: str | None, target: str = "") -> bool:
        if self._disposed:
            return False
        button.set_sensitive(True)
        button.set_label(_("INSTALL"))
        if error is not None:
            self._show_toast(_("Failed: {error}").format(error=error))
        else:
            self._show_toast(_("umu-run installed ({target})").format(target=target))
            self._start_collection()
        return False

    # -- cards ----------------------------------------------------------------------------

    def _build_cards(self) -> None:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=20)
        row.set_homogeneous(True)
        row.append(self._build_prefix_card())
        row.append(self._build_shader_card())
        self.append(row)

    def _build_prefix_card(self) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        card.add_css_class("card")
        title = Gtk.Label(label=_("Proton prefix"), xalign=0)
        title.add_css_class("card-title")
        self._prefix_status = Gtk.Label(label="…", xalign=0, wrap=True)
        self._prefix_detail = Gtk.Label(label="", xalign=0, wrap=True)
        self._prefix_detail.add_css_class("row-detail")
        self._repair_button = Gtk.Button(label=_("Repair"))
        self._repair_button.add_css_class("btn-outline")
        self._repair_button.set_halign(Gtk.Align.START)
        self._repair_button.connect("clicked", self._on_repair)
        for widget in (title, self._prefix_status, self._prefix_detail, self._repair_button):
            card.append(widget)
        return card

    def _build_shader_card(self) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        card.add_css_class("card")
        title = Gtk.Label(label=_("Shader cache"), xalign=0)
        title.add_css_class("card-title")
        self._shader_size = Gtk.Label(label="…", xalign=0)
        self._shader_size.add_css_class("status-text")
        self._purge_button = Gtk.Button(label=_("Purge"))
        self._purge_button.add_css_class("btn-outline")
        self._purge_button.set_halign(Gtk.Align.START)
        self._purge_button.connect("clicked", self._on_purge)
        for widget in (title, self._shader_size, self._purge_button):
            card.append(widget)
        return card

    def _render_cards(self, report: doctor.DoctorReport, shader_bytes: int) -> None:
        if report.prefix.is_healthy:
            self._prefix_status.set_label(_("Healthy"))
            apply_tone(self._prefix_status, Tone.OK)
            self._prefix_detail.set_label("")
        else:
            problems = ", ".join(
                requirement.name
                for requirement in report.prefix.requirements
                if requirement.status is not Status.OK
            )
            self._prefix_status.set_label(_("Needs repair"))
            apply_tone(self._prefix_status, Tone.WARN)
            self._prefix_detail.set_label(problems)
        self._shader_size.set_label(format_size(shader_bytes))

    def _on_repair(self, _button: Gtk.Button) -> None:
        self._repair_button.set_sensitive(False)
        self._repair_button.set_label(_("Repairing…"))
        self._run_prefix_action(kind="repair", repair=True)

    def _on_purge(self, _button: Gtk.Button) -> None:
        self._purge_button.set_sensitive(False)
        self._purge_button.set_label(_("Purging…"))
        self._run_prefix_action(kind="purge", repair=False)

    def _run_prefix_action(self, *, kind: str, repair: bool) -> None:
        """`prefix-doctor [--repair|--purge-shaders]`, off the GTK thread."""
        lines: list[str] = []

        def run() -> None:
            exit_code = prefix_doctor.run_prefix_doctor(
                self._root, repair=repair, purge_shaders=kind == "purge", on_progress=lines.append
            )
            GLib.idle_add(self._apply_prefix_action, kind, exit_code, list(lines))

        threading.Thread(target=run, daemon=True).start()

    def _apply_prefix_action(self, kind: str, exit_code: int, lines: list[str]) -> bool:
        if self._disposed:
            return False
        button = self._repair_button if kind == "repair" else self._purge_button
        button.set_sensitive(True)
        button.set_label(_("Repair") if kind == "repair" else _("Purge"))
        if exit_code == 0:
            if kind == "repair":
                self._show_toast(_("Prefix repaired."))
            else:
                self._show_toast(lines[-1].strip() if lines else _("Shader cache purged."))
        else:
            self._show_toast(lines[-1].strip() if lines else _("The prefix doctor failed."))
        self._start_collection()
        return False
