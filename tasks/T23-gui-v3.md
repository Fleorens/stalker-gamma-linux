# T23 — GUI v3: full-window launcher, text navigation, eight views

**Executor: local model (Qwen4) through `dev run`, one slice at a time, each
reviewed by Claude Code.** **Depends on: T08 (GUI), T12, T17, T18, T20, T21.**

## Context

A new design for the GTK4/libadwaita GUI was handed off on 2026-12-11. The
reference lives **outside git**, in the main clone, under
`design_handoff_gamma_launcher_v3/` (`README.md` = the full spec,
`GAMMA Launcher v3.dc.html` = a clickable HTML prototype with fake data).
Read `README.md` of the handoff for the slice you work on: colours, sizes,
labels and states are given there and are final.

Summary: the `Adw.NavigationView` of pages and dialogs becomes one window with
a header (logo, text navigation `PLAY | INSTALL | … | SETTINGS`, status pill,
window buttons), a `Gtk.Stack` of eight views, the Zone artwork behind
(sharp on Play, pre-blurred elsewhere), and a CRT overlay (scanlines and
vignette) on top.

## Fixed decisions (do not revisit inside a slice)

1. **No business logic in `gui/`** (see `docs/ARCHITECTURE.md`, section
   "GTK4/libadwaita GUI (T08)"). Every action calls the function the CLI
   command calls. When a view needs data the business function does not hand
   back (it only reports through `output.Reporter`), add an **optional**
   keyword parameter to that function, defaulting to `None` so the CLI is
   unchanged — the T08 pattern (`on_progress`, `cancel_event`). Three are
   needed:
   - `integrity.run_verify(..., on_report: Callable[[IntegrityReport], None] | None = None)`
     — called once with the final report (Mods view: counters and rows).
   - `orchestrator.run_update(..., on_merge: Callable[[MergeOutcome | None], None] | None = None)`
     — called once with the merge outcome (Update view: merge report).
   - a public `prefix.session.game_running() -> bool` (or equivalent built on
     the existing `_GAME_PATTERNS` / `_pgrep`) for the Play view's
     "in the Zone" state.
2. **Pure modules stay pure.** Every decision a view makes from data (labels,
   tones, verdicts, dots, counters, accordion rows, distro commands, play
   state machine) lives in a pure module of `gui/` that does not import `gi`,
   with its own `tests/test_gui_<module>.py`. GTK modules only lay out widgets
   and call these modules.
3. **Tone vocabulary**: one enum `gui.tones.Tone` = `OK` (lime), `WARN`
   (amber), `ERROR` (blood), `MUTED` (faint), `NONE`. Pure modules return a
   `Tone`; views map it to the CSS class `tone-ok` / `tone-warn` /
   `tone-error` / `tone-muted`. Never a colour in Python.
4. **Navigation**: `gui.navigation` (pure) defines `Screen` (PLAY, INSTALL,
   DIAGNOSTIC, MODS, BACKUPS, CRASH_REPORT, UPDATE, SETTINGS) with, for each,
   the nav label, the view number ("02 /"), the title and the default
   subtitle; and `nav_dots(...) -> Mapping[Screen, Tone]` computed from the
   shell state (missing prerequisites, unread crash, update available,
   install running). The window shows one view at a time in a `Gtk.Stack`
   (crossfade 500 ms); there is no page push any more.
5. **One stylesheet**, `gui/theme/style.css`, rewritten with the v3 tokens of
   the handoff (`@define-color`, never CSS variables; GTK 4.14 / libadwaita
   1.5). Classes only, never inline CSS. Keyboard focus stays visible.
   `theme.parse_errors()` must stay empty (a smoke test checks it).
6. **Fonts**: not shipped. Font stacks with fallbacks:
   display `"Oswald", "Noto Sans Display Condensed", "Noto Sans", sans-serif`;
   body `"IBM Plex Sans", "Noto Sans", sans-serif`;
   mono `"IBM Plex Mono", "Noto Sans Mono", monospace`.
   (Pango 1.52 on Ubuntu 24.04 cannot register an app font file.)
7. **Artwork and CRT**: `background.jpg` on Play, `background-blur.jpg`
   elsewhere, crossfaded (500 ms). Veils as CSS gradients on boxes stacked in
   a `Gtk.Overlay`. Scanlines: a 1×3 PNG tile (`gui/theme/scanlines.png`,
   first row black at alpha 0.16, two transparent rows) repeated by CSS
   `background-image` on an overlay box with `can-target = False`; the
   stylesheet is loaded **from its path** so `url("scanlines.png")` resolves
   next to `style.css` (declare the PNG in `package-data`). Vignette: a CSS
   `radial-gradient` on the same overlay. No blur at runtime
   (`GSK_RENDERER=cairo`).
8. **Long actions** run in `gui.worker.BackgroundTask` (or a plain daemon
   thread + `GLib.idle_add` for short reads), never on the GTK thread. The
   button that started one shows the "…ing…" label and is insensitive while
   it runs. The `Job` descriptions stay in `gui/jobs.py`.
9. **Features the design does not show are kept**, moved to Settings: install
   folder, Proton-GE version, desktop shortcut, Uninstall, About. Import of an
   existing install moves to the Install view ("Already on disk" card).
   "Check for updates" becomes automatic: one `updates.check_for_updates` in
   the startup probe thread (a few tens of KB, no write), result shown on
   Play and Update and as the Update nav dot.
10. **The prototype's demo switch** (Crash report: "DEMO CRASH | CLEAN |
    USVFS | NO LOG") is not implemented.
11. **Strings**: English, wrapped in `_()`. French translations are done in
    the last slice, for all strings at once.

## Module layout (target)

```
gui/
  tones.py          Tone enum (pure)
  navigation.py     Screen, nav labels/titles, nav_dots, status pill label (pure)
  play_session.py   play state machine idle/launching/running + launch steps (pure)
  diagnostic.py     accordion rows from DoctorReport + distro commands (pure)
  crash.py          Postmortem -> verdict, tone, sentence, trace lines, suspects (pure)
  mods_check.py     IntegrityReport -> counters, rows, repair count (pure)
  backups_view.py   StoredBackup -> rows, restore dry-run sentence (pure)
  update_view.py    update steps, MergeOutcome -> report lines (pure)
  (existing) viewmodel, worker, jobs, phases, prefs, space, summary, stats, format
  windows/
    main_window.py  composes the shell, owns prefs and the job wiring
    shell.py        background layers, header (logo, nav, pill), view stack, CRT overlay
    views/          one module per view: play, install, diagnostic, mods,
                    backups, crash_report, update, settings
    widgets.py      shared widgets: ViewHeader ("0N /", h1, subtitle, action
                    button), Lamp (7 px square with tone), NumberBadge
                    (30 px circle: pending/running/done), Toggle row, Console
```

Old modules replaced (delete them in the slice that replaces them, with their
tests adapted): `hero.py`, `tiles.py`, `status_pill.py`, `install_dialog.py`,
`doctor_view.py`, `preferences.py`, `progress_view.py` (its event draining,
budget and console logic move into a reusable progress widget used by the
Install and Update views — keep `_POLL_EVENT_BUDGET`, `_LOG_MAX_LINES` and
the tests that guard them).

## Slices (one `dev run` each, in this order)

| # | Slice | Done when |
|---|---|---|
| 1 | `tones.py`, `navigation.py` + tests; `style.css` v3 tokens and base classes; `scanlines.png`; theme loaded from path | check passes, `parse_errors()` empty |
| 2 | `shell.py` + `widgets.py`; `main_window.py` rebuilt on the shell, every view a placeholder except Play ported as-is | check passes, window builds in smoke test |
| 3 | Play view + `play_session.py` (status list, crash banner, CTA states, launch steps, text links) + `game_running()` | idem |
| 4 | Install view: target state (two cards, volume chips, gauge, resume) + running state (progress widget from `progress_view`) | idem |
| 5 | Diagnostic view + `diagnostic.py` (accordion, distro commands, report, prefix and shader cards) | idem |
| 6 | Mods view + `mods_check.py` + `run_verify(on_report=)` | idem |
| 7 | Backups view + `backups_view.py` | idem |
| 8 | Crash report view + `crash.py` | idem |
| 9 | Update view + `update_view.py` + `run_update(on_merge=)` | idem |
| 10 | Settings view (toggles, play command line, kept preferences, Uninstall, About) | idem |
| 11 | French translations, `capture_screenshots.py` for the eight views, `docs/ARCHITECTURE.md` GUI section, README screenshots | idem |

## Verification

- `bash .devbox/check` passes after every slice.
- `tests/test_gui_smoke.py` builds every view (under `xvfb-run`).
- Visual check: `xvfb-run -a .venv/bin/python scripts/capture_screenshots.py <dir>`
  compared with the prototype. Final validation on a real screen is
  Florian's.
