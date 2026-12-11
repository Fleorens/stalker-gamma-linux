"""The tone vocabulary pure GUI decisions speak.

Pure modules return a `Tone`; views map it to the CSS class, never a colour
in Python — the colours live in `gui/theme/style.css` and the design owns
them.
"""

from __future__ import annotations

from enum import Enum, auto

__all__ = ["Tone"]


class Tone(Enum):
    """Semantic state of an indicator: OK (lime), WARN (amber), ERROR (blood),
    MUTED (faint), NONE (no decoration at all)."""

    OK = auto()
    WARN = auto()
    ERROR = auto()
    MUTED = auto()
    NONE = auto()

    @property
    def css_class(self) -> str | None:
        """The CSS class this tone maps to; `None` for `NONE` — nothing to add."""
        return _CSS_CLASSES[self]


_CSS_CLASSES: dict[Tone, str | None] = {
    Tone.OK: "tone-ok",
    Tone.WARN: "tone-warn",
    Tone.ERROR: "tone-error",
    Tone.MUTED: "tone-muted",
    Tone.NONE: None,
}
