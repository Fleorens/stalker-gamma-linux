"""État de santé du préfixe partagé et réparation (commande `prefix-doctor`)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from stalker_gamma_linux.environment import shader_cache, system
from stalker_gamma_linux.environment.models import Requirement, Status
from stalker_gamma_linux.environment.report import DEFAULT_INSTALL_TARGET
from stalker_gamma_linux.i18n import _
from stalker_gamma_linux.prefix import proton, provision, session, verbs
from stalker_gamma_linux.prefix.errors import PrefixError
from stalker_gamma_linux.prefix.paths import PrefixPaths
from stalker_gamma_linux.prefix.session import ProcessHold
from stalker_gamma_linux.sizing import format_size

_REPAIR_HINT = "stalker-gamma-linux prefix-doctor --repair"

_STATUS_LABEL = {
    Status.OK: _("[ OK ]"),
    Status.MISSING: _("[MISSING]"),
    Status.OUTDATED: _("[OUTDATED]"),
}

# DLL que Proton remplace par les builds DXVK ; celles-ci contiennent la
# chaîne « DXVK » dans le binaire, contrairement aux builtin Wine.
_DXVK_DLLS = ("d3d11.dll", "dxgi.dll")


@dataclass(frozen=True, slots=True)
class PrefixReport:
    requirements: tuple[Requirement, ...]
    # Occupation en cours (MO2/le jeu/wineserver) : purement informatif, ne
    # rentre pas dans `is_healthy` — un préfixe occupé n'est pas un préfixe
    # cassé, voir `prefix.session`.
    hold: ProcessHold | None = None

    @property
    def is_healthy(self) -> bool:
        return all(requirement.status is Status.OK for requirement in self.requirements)


def _check_umu() -> Requirement:
    if system.which("umu-run") is not None:
        return Requirement(name="umu-launcher", status=Status.OK, detail=_("umu-run detected"))
    return Requirement(
        name="umu-launcher",
        status=Status.MISSING,
        detail=_("umu-run not found in PATH"),
        install_hint=_(
            "Install umu-launcher (see `stalker-gamma-linux doctor`); "
            "manual fallback: protontricks, docs/INSTALL-MANUAL.md §6.1-6.2"
        ),
    )


def _check_proton(build: proton.ProtonBuild | None) -> Requirement:
    if build is not None and build.name != proton.PROTON_EXPERIMENTAL:
        return Requirement(name="Proton", status=Status.OK, detail=f"{build.name} ({build.path})")
    install_hint = _("`{hint}` downloads the latest GE-Proton release (checksum verified)").format(
        hint=_REPAIR_HINT
    )
    if build is not None:
        # Détecté, mais `ensure_proton` ne l'utilisera pas pour provisionner
        # (pas de `protonfixes`) : rester en OK tromperait sur ce que `--repair`
        # va réellement faire (télécharger un GE) juste après.
        return Requirement(
            name="Proton",
            status=Status.OUTDATED,
            detail=_(
                "{name} detected, but it has no protonfixes and cannot be used to "
                "repair the prefix — a GE-Proton build will be downloaded"
            ).format(name=build.name),
            install_hint=install_hint,
        )
    return Requirement(
        name="Proton",
        status=Status.MISSING,
        detail=_(
            "no Proton build (neither GE in compatibilitytools.d, nor Steam's Proton Experimental)"
        ),
        install_hint=install_hint,
    )


def _check_prefix(paths: PrefixPaths) -> Requirement:
    if not provision.is_initialized(paths):
        return Requirement(
            name=_("Prefix"),
            status=Status.MISSING,
            detail=_("not initialized ({path} has no system.reg)").format(path=paths.prefix),
            install_hint=_REPAIR_HINT,
        )
    version = system.read_text(paths.version_file)
    detail = _("initialized")
    if version is not None and version.strip():
        detail += _(" (prefix Proton: {version})").format(version=version.strip().splitlines()[0])
    return Requirement(name=_("Prefix"), status=Status.OK, detail=detail)


def _check_verbs(paths: PrefixPaths) -> Requirement:
    missing = verbs.missing_verbs(paths)
    total = len(verbs.REQUIRED_VERBS)
    if not missing:
        return Requirement(
            name=_("Winetricks verbs"),
            status=Status.OK,
            detail=_("{total}/{total} present").format(total=total),
        )
    return Requirement(
        name=_("Winetricks verbs"),
        status=Status.MISSING,
        detail=_("{done}/{total} present — missing: {missing}").format(
            done=total - len(missing), total=total, missing=", ".join(missing)
        ),
        install_hint=_REPAIR_HINT,
    )


def _check_dxvk(paths: PrefixPaths) -> Requirement:
    if not provision.is_initialized(paths):
        return Requirement(
            name="DXVK",
            status=Status.MISSING,
            detail=_("prefix not initialized"),
            install_hint=_REPAIR_HINT,
        )
    for dll in _DXVK_DLLS:
        try:
            data = (paths.system32 / dll).read_bytes()
        except OSError:
            continue
        if b"DXVK" in data:
            return Requirement(
                name="DXVK", status=Status.OK, detail=_("{dll} provided by DXVK").format(dll=dll)
            )
    return Requirement(
        name="DXVK",
        status=Status.MISSING,
        detail=_("no DXVK DLL ({dlls}) detected in system32").format(dlls="/".join(_DXVK_DLLS)),
        install_hint=_(
            "Proton bundles DXVK — never install the winetricks verb `dxvk` "
            "(docs/INSTALL-MANUAL.md §6.2). Retry `{hint}`; if the problem "
            "persists, check the Proton version."
        ).format(hint=_REPAIR_HINT),
    )


def build_prefix_report(
    paths: PrefixPaths, search_dirs: Sequence[Path] | None = None
) -> PrefixReport:
    build = proton.select_proton_build(proton.find_proton_builds(search_dirs))
    return PrefixReport(
        requirements=(
            _check_umu(),
            _check_proton(build),
            _check_prefix(paths),
            _check_verbs(paths),
            _check_dxvk(paths),
        ),
        hold=session.prefix_in_use(paths),
    )


def _hold_line(hold: ProcessHold | None) -> str:
    if hold is None:
        return _("Prefix session: free")
    return _("Prefix session: busy — {name} (pid {pid})").format(name=hold.name, pid=hold.pid)


def format_prefix_report(report: PrefixReport) -> str:
    lines = [_hold_line(report.hold), ""]
    for requirement in report.requirements:
        label = _STATUS_LABEL[requirement.status]
        lines.append(f"{label} {requirement.name} — {requirement.detail}")
        if requirement.status is not Status.OK and requirement.install_hint is not None:
            lines.append(f"           → {requirement.install_hint}")
    lines.append("")
    if report.is_healthy:
        lines.append(_("The prefix is healthy."))
    else:
        lines.append(_("The prefix needs repairing (--repair)."))
    return "\n".join(lines)


def run_prefix_doctor(
    target: Path | None = None,
    *,
    repair: bool = False,
    purge_shaders: bool = False,
    force: bool = False,
    search_dirs: Sequence[Path] | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> int:
    """Vérifie l'état du préfixe partagé ; avec `repair`, le remet à l'état nominal.

    Réparer = rejouer le provisioning idempotent : seuls le Proton, la création
    du préfixe ou les verbs réellement manquants sont refaits. Refuse de réparer
    si MO2 ou le jeu utilisent le préfixe (`force` passe outre) — voir
    `prefix.session`.

    `purge_shaders` (T21) : vide `PrefixPaths.shaders` (DXVK/Mesa/NVIDIA) et
    le recrée vide, avant le contrôle de santé — indépendant de `repair`, qui
    n'y touche jamais (voir `environment.shader_cache.purge`). Même garde que
    `repair` : refuse si le préfixe est occupé, `force` passe outre.

    `on_progress` : chaque ligne qui partirait sur stdout (la GUI n'a pas de
    terminal — T23 slice 5). Défaut `None` : impression sur stdout, comme la
    CLI. Les lignes peuvent être multilignes (`format_prefix_report`).
    """
    root = target if target is not None else DEFAULT_INSTALL_TARGET
    paths = PrefixPaths.under(root)
    say: Callable[[str], None] = print if on_progress is None else on_progress

    if purge_shaders:
        try:
            session.require_free(paths, action=_("purging the shader cache"), force=force)
        except PrefixError as error:
            say(_("Purge failed: {error}").format(error=error))
            return 1
        freed = shader_cache.purge(paths.shaders)
        say(
            _("Shader cache purged: {size} freed ({path}).\n").format(
                size=format_size(freed), path=paths.shaders
            )
        )

    report = build_prefix_report(paths, search_dirs)

    if repair and not report.is_healthy:
        try:
            session.require_free(paths, action=_("repairing the prefix"), force=force)
            provision.ensure_prefix(paths, search_dirs=search_dirs, on_progress=say)
        except PrefixError as error:
            say(format_prefix_report(report))
            say(_("\nRepair failed: {error}").format(error=error))
            return 1
        report = build_prefix_report(paths, search_dirs)

    say(format_prefix_report(report))
    return 0 if report.is_healthy else 1
