"""Difficulty rule parameters, time-up failure and reachability (P4-16)."""

import pytest

from src.constants import CHARACTERS, DIFFICULTY_CONFIG, DIFFICULTY_ORDER, FIXED_DT
from src.game import Game
from src.levels import LEVELS
from src.tilemap import TileMap
from tests.simulate import simulate_playthrough


def _game(tmp_path, name="save.json"):
    return Game(progress_path=str(tmp_path / name))


@pytest.mark.parametrize("difficulty", DIFFICULTY_ORDER)
def test_difficulty_parameters_applied_to_level(tmp_path, difficulty):
    cfg = DIFFICULTY_CONFIG[difficulty]
    game = _game(tmp_path, f"{difficulty}.json")
    game.difficulty = difficulty

    game.start_level(1)  # Desert Dash: 3 checkpoints, bees/flies
    assert game.player.lives == cfg["initial_lives"]
    raw = TileMap(LEVELS[1])
    assert len(game.tilemap.enemies) == len(raw.enemies)
    for tuned, base in zip(game.tilemap.enemies, raw.enemies):
        assert tuned.base_speed == pytest.approx(
            base.base_speed * cfg["enemy_speed_mult"]
        )
    assert game.tilemap.conveyor_speed_mult == pytest.approx(
        cfg["conveyor_speed_mult"]
    )
    if cfg["checkpoint_mode"] == "all":
        assert game.tilemap.flag_positions == raw.flag_positions
    else:
        assert game.tilemap.flag_positions == [
            raw.flag_positions[0], raw.flag_positions[-1]
        ]

    game.start_level(4)  # Sky Temple: moving platforms
    raw4 = TileMap(LEVELS[4])
    assert len(game.tilemap.moving_platforms) == len(raw4.moving_platforms)
    for tuned, base in zip(game.tilemap.moving_platforms,
                           raw4.moving_platforms):
        assert tuned.speed == pytest.approx(
            base.speed * cfg["platform_speed_mult"]
        )


@pytest.mark.parametrize("difficulty", ["easy", "normal"])
def test_no_countdown_on_easy_and_normal(tmp_path, difficulty):
    game = _game(tmp_path, f"{difficulty}.json")
    game.difficulty = difficulty
    game.start_level(0)
    game.level_time = game.level_target_time + 10.0
    game._update_playing()
    assert game.state == game.S_PLAYING
    assert game.game_over_reason == ""


def test_difficulty_config_is_monotonic_and_distinct():
    easy = DIFFICULTY_CONFIG["easy"]
    normal = DIFFICULTY_CONFIG["normal"]
    hard = DIFFICULTY_CONFIG["hard"]

    assert easy["initial_lives"] > normal["initial_lives"] > hard["initial_lives"]
    assert (
        easy["enemy_speed_mult"]
        < normal["enemy_speed_mult"]
        < hard["enemy_speed_mult"]
    )
    assert (
        easy["platform_speed_mult"]
        < normal["platform_speed_mult"]
        < hard["platform_speed_mult"]
    )
    assert (
        easy["conveyor_speed_mult"]
        < normal["conveyor_speed_mult"]
        < hard["conveyor_speed_mult"]
    )
    assert easy["checkpoint_mode"] == normal["checkpoint_mode"] == "all"
    assert hard["checkpoint_mode"] == "major"
    assert not easy["countdown"] and not normal["countdown"]
    assert hard["countdown"]
    assert normal["enemy_speed_mult"] == 1.0
    assert normal["platform_speed_mult"] == 1.0
    assert normal["conveyor_speed_mult"] == 1.0


def test_hard_countdown_fails_level_and_saves_high_score(tmp_path):
    path = str(tmp_path / "hard.json")
    game = Game(progress_path=path)
    game.difficulty = "hard"
    game.start_level(0)
    game.total_score = 777
    game.high_score = 0
    game.level_time = game.level_target_time - 0.001

    game._update_playing()

    assert game.state == game.S_GAME_OVER
    assert game.game_over_reason == "TIME UP"
    assert game.high_score == 777
    reloaded = Game(progress_path=path)
    assert reloaded.high_score == 777


def test_hard_countdown_triggers_at_exact_deadline(tmp_path):
    game = _game(tmp_path)
    game.difficulty = "hard"
    game.start_level(0)
    game.level_time = game.level_target_time - FIXED_DT + 1e-9

    game._update_playing()

    assert game.state == game.S_GAME_OVER
    assert game.game_over_reason == "TIME UP"


def test_hard_time_up_does_not_downgrade_saved_high_score(tmp_path):
    path = str(tmp_path / "hard_keep.json")
    game = Game(progress_path=path)
    game.difficulty = "hard"
    game.start_level(0)
    game.high_score = 999
    game._save_high_score()
    game.total_score = 100
    game.level_time = game.level_target_time

    game._update_playing()

    assert game.state == game.S_GAME_OVER
    assert game.high_score == 999
    assert Game(progress_path=path).high_score == 999


def test_easy_has_five_lives_and_hard_two(tmp_path):
    easy = _game(tmp_path, "easy.json")
    easy.difficulty = "easy"
    easy.start_level(0)
    assert easy.player.lives == 5

    hard = _game(tmp_path, "hard.json")
    hard.difficulty = "hard"
    hard.start_level(0)
    assert hard.player.lives == 2
    # Restarting a hard level keeps the reduced maximum.
    hard.start_level(0)
    assert hard.player.lives == 2


@pytest.mark.parametrize("character", CHARACTERS)
@pytest.mark.parametrize("difficulty", DIFFICULTY_ORDER)
@pytest.mark.parametrize("level_index", range(len(LEVELS)))
def test_every_level_is_reachable_on_every_difficulty(
    tmp_path, difficulty, level_index, character
):
    game = _game(tmp_path, f"{difficulty}_{character}_{level_index}.json")
    game.difficulty = difficulty
    result = simulate_playthrough(
        game, level_index=level_index, character=character, max_frames=8000
    )
    assert result.reached, (
        f"{difficulty} {character} level {level_index} not reached: "
        f"x={result.final_x:.1f} frames={result.frames} "
        f"deaths={result.deaths} game_over={result.game_over}"
    )
    assert not result.game_over
