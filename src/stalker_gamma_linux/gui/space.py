"""Free disk space for an install target — GTK-independent.

Thresholds come from `sizing` (single source, shared with the "Disk space"
line of `doctor` through `environment.checks`): the GUI and the CLI must
reach the same verdict on the same machine.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path

from stalker_gamma_linux.gui.format import UNKNOWN, format_gib
from stalker_gamma_linux.i18n import _
from stalker_gamma_linux.sizing import MINIMUM_FREE_BYTES, RECOMMENDED_FREE_BYTES

__all__ = [
    "MINIMUM_FREE_BYTES",
    "RECOMMENDED_FREE_BYTES",
    "SpaceReport",
    "SpaceVerdict",
    "Volume",
    "assess",
    "candidate_volumes",
    "gauge_fraction",
    "nearest_existing_parent",
    "tick_fraction",
    "verdict_for",
]


class SpaceVerdict(Enum):
    OK = auto()  # >= recommended: nothing to report
    TIGHT = auto()  # between minimum and recommended: possible but tight
    INSUFFICIENT = auto()  # < minimum: the install would fail midway
    UNKNOWN = auto()  # unreadable volume (dropped network share, permissions…)


@dataclass(frozen=True, slots=True)
class SpaceReport:
    free_bytes: int | None
    verdict: SpaceVerdict

    @property
    def free_size(self) -> str:
        """The size alone ("493 GiB") — for a chip already labelled "free space"."""
        if self.free_bytes is None:
            return UNKNOWN
        return format_gib(self.free_bytes)

    @property
    def free_label(self) -> str:
        if self.free_bytes is None:
            return _("unknown free space")
        return _("{size} free").format(size=format_gib(self.free_bytes))


@dataclass(frozen=True, slots=True)
class Volume:
    """A mount point offered as an install destination."""

    mount: Path
    free_bytes: int | None
    verdict: SpaceVerdict


def verdict_for(free_bytes: int) -> SpaceVerdict:
    if free_bytes < MINIMUM_FREE_BYTES:
        return SpaceVerdict.INSUFFICIENT
    if free_bytes < RECOMMENDED_FREE_BYTES:
        return SpaceVerdict.TIGHT
    return SpaceVerdict.OK


def gauge_fraction(report: SpaceReport) -> float:
    """Share of the recommended space already covered by free space, capped at 1.

    The reference is `RECOMMENDED_FREE_BYTES`, not the minimum: a full gauge
    must mean "comfortable", not "it barely fits". An unreadable volume yields
    0 — an empty gauge says the same thing as the label.
    """
    if report.free_bytes is None:
        return 0.0
    return min(1.0, report.free_bytes / RECOMMENDED_FREE_BYTES)


def tick_fraction() -> float:
    """Where the minimum-space tick sits on a gauge scaled to recommended.

    The gauge scale is `RECOMMENDED_FREE_BYTES` (see `gauge_fraction`), so the
    tick marking the 160 GiB minimum sits at minimum/recommended.
    """
    return MINIMUM_FREE_BYTES / RECOMMENDED_FREE_BYTES


def nearest_existing_parent(path: Path) -> Path:
    """First existing ancestor of `path` — the target does not exist before install."""
    for candidate in (path, *path.parents):
        if candidate.exists():
            return candidate
    return Path("/")


def assess(target: Path) -> SpaceReport:
    """Free-space report on the volume that will host `target`."""
    try:
        free = shutil.disk_usage(nearest_existing_parent(target)).free
    except OSError:
        return SpaceReport(free_bytes=None, verdict=SpaceVerdict.UNKNOWN)
    return SpaceReport(free_bytes=free, verdict=verdict_for(free))


# Filesystem types that never hold user data. Excluded by name because an
# os.access() writability probe would reject the root filesystem for every
# non-root user, even though it is a perfectly valid install destination.
_VIRTUAL_FSTYPES = frozenset(
    {
        "autofs",
        "binfmt_misc",
        "bpf",
        "cgroup",
        "cgroup2",
        "configfs",
        "debugfs",
        "devpts",
        "devtmpfs",
        "efivarfs",
        "fusectl",
        "hugetlbfs",
        "iso9660",
        "mqueue",
        "proc",
        "pstore",
        "ramfs",
        "securityfs",
        "sysfs",
        "tmpfs",
        "tracefs",
    }
)

# Mount-point prefixes for removable / secondary drives.
_REMOVABLE_PREFIXES = ("/mnt", "/media", "/run/media")

_MOUNT_UNESCAPES = (("\\040", " "), ("\\011", "\t"), ("\\012", "\n"), ("\\134", "\\"))


def _unescape_mount_field(text: str) -> str:
    for escaped, char in _MOUNT_UNESCAPES:
        text = text.replace(escaped, char)
    return text


def candidate_volumes(
    *, mounts_file: Path | None = None, home: Path | None = None
) -> tuple[Volume, ...]:
    """Mount points worth offering as install destinations.

    The volume holding the home directory, plus anything real under /mnt,
    /media and /run/media. Virtual filesystems are filtered out by fstype;
    mount points must exist on disk. Free space is read through
    `shutil.disk_usage` — an unreadable mount gets an UNKNOWN verdict rather
    than being dropped (the user may still pick it knowingly).
    """
    mounts_path = Path("/proc/mounts") if mounts_file is None else mounts_file
    home_dir = Path.home() if home is None else home

    try:
        raw_lines = mounts_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ()

    # device -> mount point, keeping the shortest mount point per device.
    device_mounts: dict[str, Path] = {}
    for line in raw_lines:
        fields = line.split()
        if len(fields) < 3:
            continue
        device = _unescape_mount_field(fields[0])
        mount_point = _unescape_mount_field(fields[1])
        fstype = fields[2]
        if fstype in _VIRTUAL_FSTYPES:
            continue
        mount = Path(mount_point)
        known = device_mounts.get(device)
        if known is None or len(str(mount)) < len(str(known)):
            device_mounts[device] = mount

    candidates: list[Path] = []
    home_mount: Path | None = None
    for mount in device_mounts.values():
        if not mount.exists():
            continue
        if home_dir == mount or home_dir.is_relative_to(mount):
            # Longest prefix wins: /home beats / when /home is its own device.
            if home_mount is None or len(str(mount)) > len(str(home_mount)):
                home_mount = mount
        elif any(
            mount == Path(prefix) or mount.is_relative_to(Path(prefix))
            for prefix in _REMOVABLE_PREFIXES
        ):
            candidates.append(mount)

    volumes: list[Volume] = []
    ordered: list[Path] = []
    if home_mount is not None:
        ordered.append(home_mount)
    ordered.extend(sorted(candidates, key=str))
    for mount in ordered:
        try:
            free = shutil.disk_usage(mount).free
            volumes.append(Volume(mount=mount, free_bytes=free, verdict=verdict_for(free)))
        except OSError:
            volumes.append(Volume(mount=mount, free_bytes=None, verdict=SpaceVerdict.UNKNOWN))
    return tuple(volumes)
