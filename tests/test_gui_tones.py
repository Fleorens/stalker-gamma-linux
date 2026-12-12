"""The CSS class each `Tone` member maps to (`gui.tones`)."""

from __future__ import annotations

from stalker_gamma_linux.gui.tones import Tone


class TestCssClass:
    def test_ok_maps_to_tone_ok(self) -> None:
        assert Tone.OK.css_class == "tone-ok"

    def test_warn_maps_to_tone_warn(self) -> None:
        assert Tone.WARN.css_class == "tone-warn"

    def test_error_maps_to_tone_error(self) -> None:
        assert Tone.ERROR.css_class == "tone-error"

    def test_muted_maps_to_tone_muted(self) -> None:
        assert Tone.MUTED.css_class == "tone-muted"

    def test_none_has_no_css_class(self) -> None:
        assert Tone.NONE.css_class is None
