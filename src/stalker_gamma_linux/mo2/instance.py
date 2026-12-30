"""Configure the MO2 instance shipped with GAMMA.

gamma-launcher builds the instance outside Wine, so `gamePath` points to an
invalid path and the profile/executable are not ready. Write the required values
directly to `ModOrganizer.ini` to avoid first-launch interaction:

- `gamePath` -> the Anomaly folder in **Windows path** form (`Z:\\...`).
- `selected_profile` -> `G.A.M.M.A` during initial setup; preserve MO2's valid
  selection during normal launches.
- `gameName` and `first_start=false` when creating the `.ini` from scratch.

The default executable, "Anomaly (DX11)", is supplied at launch through
`moshortcut://` (see `mo2/launch.py`), avoiding dependence on MO2 toolbar state.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from stalker_gamma_linux.environment import system
from stalker_gamma_linux.mo2 import ini
from stalker_gamma_linux.mo2.errors import AnomalyNotFoundError, Mo2NotInstalledError
from stalker_gamma_linux.mo2.paths import Mo2Paths
from stalker_gamma_linux.mo2.winepath import to_windows_path

# Profil livré par GAMMA (dossier `profiles/G.A.M.M.A/`).
GAMMA_PROFILE = "G.A.M.M.A"

# Nom du plugin de jeu MO2 pour Anomaly. Écrit uniquement si on crée un `.ini`
# de zéro (l'instance GAMMA le fournit déjà). ⚠ À VALIDER : casse exacte du nom.
ANOMALY_GAME_NAME = "STALKER Anomaly"

# Fichier qui atteste qu'un dossier est bien une install Anomaly.
_ANOMALY_MARKER = "AnomalyLauncher.exe"

_GENERAL = "General"
_GAME_PATH_KEY = "gamePath"
_PROFILE_KEY = "selected_profile"


@dataclass(frozen=True, slots=True)
class InstanceConfig:
    """Résultat d'une configuration d'instance."""

    game_path: str
    profile: str
    changed: bool
    backup: Path | None


def _backup_path(mo2: Mo2Paths) -> Path:
    return mo2.instance / f"{mo2.organizer_ini.name}.bak"


def read_game_path(mo2: Mo2Paths) -> str | None:
    """Chemin Windows actuellement écrit dans `gamePath`, ou None si non défini."""
    text = system.read_text(mo2.organizer_ini)
    if text is None:
        return None
    return ini.read_bytearray_key(text, _GENERAL, _GAME_PATH_KEY)


def _existing_profile(mo2: Mo2Paths, text: str) -> str | None:
    """Return MO2's selected profile only when it names an existing profile directory."""
    profile = ini.read_bytearray_key(text, _GENERAL, _PROFILE_KEY)
    if not profile or profile in {".", ".."} or "/" in profile or "\\" in profile:
        return None
    return profile if mo2.profile(profile).is_dir() else None


def is_configured(mo2: Mo2Paths, anomaly_dir: Path, *, profile: str = GAMMA_PROFILE) -> bool:
    """Vrai si le `.ini` pointe déjà vers ce dossier Anomaly et ce profil."""
    text = system.read_text(mo2.organizer_ini)
    if text is None:
        return False
    game_ok = ini.read_bytearray_key(text, _GENERAL, _GAME_PATH_KEY) == to_windows_path(anomaly_dir)
    profile_ok = ini.read_bytearray_key(text, _GENERAL, _PROFILE_KEY) == profile
    return game_ok and profile_ok


def configure_instance(
    mo2: Mo2Paths,
    anomaly_dir: Path,
    *,
    profile: str | None = GAMMA_PROFILE,
    backup: bool = True,
) -> InstanceConfig:
    """Configure paths and the MO2 profile in `ModOrganizer.ini`.

    When `profile` is None, preserve MO2's selected profile if its directory
    exists; otherwise fall back to GAMMA. Raises `Mo2NotInstalledError` if
    `ModOrganizer.exe` is absent, or `AnomalyNotFoundError` if `anomaly_dir`
    is not a valid Anomaly install. Writes only when the file changes and
    keeps one backup of the original `ModOrganizer.ini`.
    """
    if not system.path_exists(mo2.executable):
        raise Mo2NotInstalledError(mo2.executable)
    if not system.path_exists(anomaly_dir / _ANOMALY_MARKER):
        raise AnomalyNotFoundError(anomaly_dir)

    game_path = to_windows_path(anomaly_dir)
    original = system.read_text(mo2.organizer_ini)
    base = original if original is not None else ""

    # Les exécutables GAMMA (« Anomaly (DX11) »…) sont des `[customExecutables]`
    # aux chemins **absolus** baked-in vers l'ancien dossier Anomaly (constaté sur
    # une vraie instance). On les rebase vers le dossier réel pour que le
    # lancement par `moshortcut://` vise le bon binaire — pas seulement `gamePath`.
    old_root = ini.read_bytearray_key(base, _GENERAL, _GAME_PATH_KEY)
    updated = base if old_root is None else ini.rebase_windows_path(base, old_root, game_path)

    existing_profile = _existing_profile(mo2, base) if profile is None else None
    selected_profile = profile if profile is not None else existing_profile or GAMMA_PROFILE
    updated = ini.set_bytearray_key(updated, _GENERAL, _GAME_PATH_KEY, game_path)
    if profile is not None or existing_profile is None:
        updated = ini.set_bytearray_key(updated, _GENERAL, _PROFILE_KEY, selected_profile)
    if original is None:
        updated = ini.set_key(updated, _GENERAL, "gameName", ANOMALY_GAME_NAME)
        updated = ini.set_key(updated, _GENERAL, "first_start", "false")

    changed = updated != (original or "")
    backup_written: Path | None = None
    if changed:
        if backup and original is not None:
            backup_written = _backup_path(mo2)
            if not backup_written.exists():
                backup_written.write_text(original, encoding="utf-8")
        mo2.organizer_ini.write_text(updated, encoding="utf-8")

    return InstanceConfig(
        game_path=game_path, profile=selected_profile, changed=changed, backup=backup_written
    )
