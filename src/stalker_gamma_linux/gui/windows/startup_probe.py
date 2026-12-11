"""Startup probe: environment, disk space, mods, update and prefix, off the GTK thread.

One pass for everything: the environment analysis spawns subprocesses
(`which`, `ldconfig`, `vulkaninfo`) and the mod count touches the disk — none
of them belong on the thread that must repaint the window. The update check
costs a few tens of KiB of reads (no writes) and falls back to UNKNOWN without
network when the modpack is not installed.

The result is delivered through `on_result` on the GTK thread (GLib idle), and
a generation counter discards stale probes: a probe started before the last
one never overwrites its result.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from gi.repository import GLib

from stalker_gamma_linux import updates
from stalker_gamma_linux.environment.report import build_report
from stalker_gamma_linux.gui import space, stats, summary
from stalker_gamma_linux.mo2.paths import Mo2Paths
from stalker_gamma_linux.prefix import provision
from stalker_gamma_linux.prefix.paths import PrefixPaths

__all__ = ["ProbeResult", "StartupProbe"]


@dataclass(frozen=True, slots=True)
class ProbeResult:
    """What one probe pass collected; every field is display-only."""

    env_summary: summary.SystemSummary
    space_report: space.SpaceReport
    install_stats: stats.InstallStats
    update_check: updates.UpdateCheck | None = None
    prefix_ready: bool = False


class StartupProbe:
    """Runs one probe pass per `start()`; `on_result(ProbeResult)` on the GTK thread."""

    def __init__(self, *, on_result: Callable[[ProbeResult], None]) -> None:
        self._on_result = on_result
        self._generation = 0

    @property
    def generation(self) -> int:
        """The generation of the probe currently in flight (or the last delivered)."""
        return self._generation

    def invalidate(self) -> int:
        """Bump the generation so any in-flight probe result gets discarded."""
        self._generation += 1
        return self._generation

    def start(self, target: Path) -> None:
        self.invalidate()
        generation = self._generation

        def worker() -> None:
            env_summary = summary.summarize(build_report(target))
            space_report = space.assess(target)
            install_stats = stats.collect(target)
            update_check = updates.check_for_updates(Mo2Paths.under(target).instance)
            prefix_ready = provision.is_initialized(PrefixPaths.under(target))
            result = ProbeResult(
                env_summary=env_summary,
                space_report=space_report,
                install_stats=install_stats,
                update_check=update_check,
                prefix_ready=prefix_ready,
            )
            GLib.idle_add(self._deliver, generation, result)

        threading.Thread(target=worker, daemon=True).start()

    def _deliver(self, generation: int, result: ProbeResult) -> bool:
        if generation != self._generation:
            return False  # a newer probe is in flight: drop the stale result
        self._on_result(result)
        return False
