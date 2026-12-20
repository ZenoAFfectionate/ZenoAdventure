"""Full-path coverage for all six achievements (P4-16)."""

import pytest

from src.constants import CHARACTERS
from src.game import Game
from src.progression import ACHIEVEMENTS, ProgressionStore


def _game(tmp_path, name="save.json"):
    game = Game(progress_path=str(tmp_path / name))
    game.difficulty = "normal"
    return game


def _complete(game, level_idx, character="beige", *, explore=False):
    game.character_color = character
    game.start_level(level_idx)
    if explore:
        for item in game.tilemap.collectibles:
            item.collected = True
    game.level_time = 10.0
    game.complete_level()


def _unlocked(game, ach_id):
    return game.progress.data["achievements"].get(ach_id, {}).get("unlocked", False)


def _assert_unlocked_and_persisted(game, ach_id):
    assert _unlocked(game, ach_id)
    assert any(t["record"].get("id") == ach_id
               for t in game.achievement_toasts)
    reloaded = ProgressionStore(game.progress.path, 5)
    assert reloaded.data["achievements"][ach_id]["unlocked"] is True


def test_combo_master_requires_three_combo_stomps(tmp_path):
    game = _game(tmp_path)
    game.start_level(0)
    enemies = list(game.tilemap.enemies)
    enemy = enemies[0]

    game._on_enemy_defeated(enemy, "stomp")
    game._on_enemy_defeated(enemy, "stomp")
    assert not _unlocked(game, "combo_master")

    game._on_enemy_defeated(enemy, "stomp")
    assert _unlocked(game, "combo_master")
    assert any(t["record"]["id"] == "combo_master"
               for t in game.achievement_toasts)
    toasts = len(game.achievement_toasts)

    # Re-triggering must not duplicate the achievement or its toast.
    game._on_enemy_defeated(enemy, "stomp")
    assert len(game.achievement_toasts) == toasts

    reloaded = ProgressionStore(str(tmp_path / "save.json"), 5)
    assert reloaded.data["achievements"]["combo_master"]["unlocked"] is True
    assert any(t["record"]["id"] == "combo_master"
               for t in game.achievement_toasts)


def test_combo_timer_reset_breaks_chain(tmp_path):
    game = _game(tmp_path)
    game.start_level(0)
    enemy = game.tilemap.enemies[0]
    game._on_enemy_defeated(enemy, "stomp")
    game._on_enemy_defeated(enemy, "stomp")
    game._stomp_combo_timer = 1
    game.state = game.S_PLAYING
    game._update_playing()
    assert game._stomp_combo == 0
    assert not _unlocked(game, "combo_master")


def test_all_characters_requires_all_four_characters(tmp_path):
    game = _game(tmp_path)
    for character in CHARACTERS[:-1]:
        _complete(game, 0, character)
        assert not _unlocked(game, "all_characters")

    _complete(game, 0, CHARACTERS[-1])
    _assert_unlocked_and_persisted(game, "all_characters")


def test_all_characters_repeated_character_does_not_unlock(tmp_path):
    game = _game(tmp_path, "repeat.json")
    for _ in range(4):
        _complete(game, 0, "beige")
    assert not _unlocked(game, "all_characters")
    assert not any(t["record"].get("id") == "all_characters"
                   for t in game.achievement_toasts)


def test_full_explorer_requires_every_level_explored(tmp_path):
    game = _game(tmp_path)
    for level_idx in range(4):
        _complete(game, level_idx, explore=True)
        assert not _unlocked(game, "full_explorer")

    _complete(game, 4, explore=True)
    _assert_unlocked_and_persisted(game, "full_explorer")

    # Missing exploration on the final level must not unlock it.
    other = _game(tmp_path, "other.json")
    for level_idx in range(4):
        _complete(other, level_idx, explore=True)
    _complete(other, 4, explore=False)
    assert not _unlocked(other, "full_explorer")


def test_lava_purity_blocks_when_heart_collected(tmp_path):
    clean = _game(tmp_path, "clean.json")
    _complete(clean, 3)
    assert clean.level_hearts_collected == 0
    _assert_unlocked_and_persisted(clean, "lava_purity")

    tainted = _game(tmp_path, "tainted.json")
    tainted.start_level(3)
    heart = next(c for c in tainted.tilemap.collectibles if c.kind == "H")
    p = tainted.player
    p.x = heart.x + heart.size / 2
    p.y = heart.draw_y + heart.size / 2 - p.h / 2
    p._sync_rect()
    tainted._update_playing()
    assert heart.collected
    assert tainted.level_hearts_collected == 1
    tainted.level_time = 10.0
    tainted.complete_level()
    assert not _unlocked(tainted, "lava_purity")


@pytest.mark.parametrize("character", ["beige", "green"])
def test_beige_final_requires_beige_on_final_level(tmp_path, character):
    game = _game(tmp_path, f"{character}.json")
    _complete(game, 4, character)
    assert game.state == game.S_VICTORY
    assert _unlocked(game, "beige_final") is (character == "beige")
    if character == "beige":
        _assert_unlocked_and_persisted(game, "beige_final")
    else:
        assert not any(t["record"].get("id") == "beige_final"
                       for t in game.achievement_toasts)


def test_beige_final_not_granted_on_earlier_levels(tmp_path):
    game = _game(tmp_path)
    _complete(game, 0, "beige")
    assert not _unlocked(game, "beige_final")


@pytest.mark.parametrize("difficulty,expected", [("hard", True), ("normal", False)])
def test_hard_victory_requires_hard_final_level(tmp_path, difficulty, expected):
    game = Game(progress_path=str(tmp_path / f"{difficulty}.json"))
    game.difficulty = difficulty
    _complete(game, 4, "green")
    assert game.state == game.S_VICTORY
    assert _unlocked(game, "hard_victory") is expected
    if expected:
        _assert_unlocked_and_persisted(game, "hard_victory")
    else:
        assert not any(t["record"].get("id") == "hard_victory"
                       for t in game.achievement_toasts)


def test_hard_victory_not_granted_on_earlier_hard_levels(tmp_path):
    game = Game(progress_path=str(tmp_path / "hard_early.json"))
    game.difficulty = "hard"
    _complete(game, 3, "green")
    assert game.state != game.S_VICTORY
    assert not _unlocked(game, "hard_victory")
    assert not any(t["record"].get("id") == "hard_victory"
                   for t in game.achievement_toasts)


def test_achievement_unknown_id_raises(tmp_path):
    game = _game(tmp_path)
    with pytest.raises(KeyError):
        game._unlock_achievement("not_a_real_achievement")


def test_all_achievement_definitions_are_reachable(tmp_path):
    """Sanity: all six achievement ids exist with names/descriptions."""
    assert set(ACHIEVEMENTS) == {
        "combo_master", "all_characters", "beige_final",
        "full_explorer", "lava_purity", "hard_victory",
    }
    for definition in ACHIEVEMENTS.values():
        assert definition["name"] and definition["desc"]
