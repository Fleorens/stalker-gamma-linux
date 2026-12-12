"""Pure decisions of the SETTINGS view: toggle rows, play command line, hints."""

from stalker_gamma_linux.gui.settings_view import (
    TOGGLE_ROWS,
    ToggleRow,
    play_command_line,
    unavailable_hint,
)


def test_toggle_rows_are_the_design_four_in_order() -> None:
    assert [row.key for row in TOGGLE_ROWS] == ["gamemode", "mangohud", "vkbasalt", "steam"]
    assert all(isinstance(row, ToggleRow) for row in TOGGLE_ROWS)


def test_toggle_rows_carry_the_design_titles_and_descriptions() -> None:
    assert [row.title for row in TOGGLE_ROWS] == [
        "GameMode",
        "MangoHud",
        "vkBasalt",
        "Steam library",
    ]
    assert [row.description for row in TOGGLE_ROWS] == [
        "Requests performance mode while you play.",
        "FPS and frametime overlay.",
        "Sharpening and colour grading, ReShade-like.",
        "Launch from Gaming Mode on Steam Deck.",
    ]


def test_command_line_is_the_exact_play_invocation() -> None:
    line = play_command_line(gamemode=True, mangohud=True, vkbasalt=True)
    assert line == "$ stalker-gamma-linux play --mangohud --vkbasalt"


def test_command_line_flags_the_gamemode_escape_hatch_only_when_off() -> None:
    # GameMode is on by default (cf. `environment.performance.Settings`): the
    # flag exists to turn it OFF, never to turn it on.
    assert play_command_line(gamemode=True, mangohud=False, vkbasalt=False) == (
        "$ stalker-gamma-linux play"
    )
    assert play_command_line(gamemode=False, mangohud=False, vkbasalt=False) == (
        "$ stalker-gamma-linux play --no-gamemode"
    )


def test_command_line_matches_the_prototype_assembly() -> None:
    # The prototype builds it as: base + (gm ? '' : --no-gamemode)
    # + (mh ? --mangohud) + (vk ? --vkbasalt).
    for gm in (True, False):
        for mh in (True, False):
            for vk in (True, False):
                expected = "$ stalker-gamma-linux play"
                if not gm:
                    expected += " --no-gamemode"
                if mh:
                    expected += " --mangohud"
                if vk:
                    expected += " --vkbasalt"
                assert play_command_line(gamemode=gm, mangohud=mh, vkbasalt=vk) == expected


def test_unavailable_hint_joins_description_and_install_command() -> None:
    hint = unavailable_hint(
        description="FPS and frametime overlay.",
        install_command="sudo apt install mangohud",
    )
    assert hint == "FPS and frametime overlay. Not installed yet. sudo apt install mangohud"


def test_unavailable_hint_without_a_command_stays_short() -> None:
    assert unavailable_hint(description="FPS and frametime overlay.", install_command=None) == (
        "FPS and frametime overlay. Not installed yet."
    )
