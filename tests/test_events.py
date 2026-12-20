"""Unified gameplay event interface tests (P4-13)."""

import pytest

from src.constants import TILE_SIZE
from src.entities import FirePatch
from src.game import Game
from src.gameplay import (
    EVENT_CHECKPOINT_ACTIVATED,
    EVENT_COLLECTIBLE_COLLECTED,
    EVENT_ENEMY_DEFEATED,
    EVENT_LEVEL_COMPLETED,
    EVENT_PLAYER_DAMAGED,
)


def _game(tmp_path, name="save.json"):
    game = Game(progress_path=str(tmp_path / name))
    game.difficulty = "normal"
    return game


def _record(game, *events):
    captured = {e: [] for e in events}
    for event in events:
        game.register_event_listener(event, captured[event].append)
    return captured


def test_multiple_listeners_and_unknown_events(tmp_path):
    game = _game(tmp_path)
    calls_a, calls_b = [], []
    game.register_event_listener("custom_event", calls_a.append)
    game.register_event_listener("custom_event", calls_b.append)

    game._emit_event("custom_event", value=3)
    game._emit_event("nobody_listens", value=9)

    assert calls_a == [{"value": 3}]
    assert calls_b == [{"value": 3}]


@pytest.mark.parametrize(
    "method,expected_points",
    [("stomp", 30), ("dash", 50), ("shell", 50), ("star", 50)],
)
def test_enemy_defeated_event_for_every_kill_path(tmp_path, method, expected_points):
    game = _game(tmp_path, f"{method}.json")
    game.start_level(0)
    events = _record(game, EVENT_ENEMY_DEFEATED)
    enemy = next(e for e in game.tilemap.enemies if e.etype != "spike_slime")

    game._on_enemy_defeated(enemy, method)

    assert len(events[EVENT_ENEMY_DEFEATED]) == 1
    payload = events[EVENT_ENEMY_DEFEATED][0]
    assert payload["enemy"] is enemy
    assert payload["method"] == method
    assert payload["points"] == expected_points
    assert payload["combo"] == (1 if method == "stomp" else 0)
    assert game.player.score == expected_points
    assert game.level_enemies_defeated == 1


def test_collectible_event_and_double_collect_guard(tmp_path):
    game = _game(tmp_path)
    game.start_level(0)
    events = _record(game, EVENT_COLLECTIBLE_COLLECTED)
    item = next(c for c in game.tilemap.collectibles if c.kind in "oO0")

    assert game._on_collectible_collected(item) is True
    assert game._on_collectible_collected(item) is False

    assert len(events[EVENT_COLLECTIBLE_COLLECTED]) == 1
    payload = events[EVENT_COLLECTIBLE_COLLECTED][0]
    assert payload["item"] is item
    assert payload["kind"] == item.kind
    assert payload["score"] == item.score
    assert game.player.coins == 1
    assert game.player.score == item.score


def test_checkpoint_event_only_when_changed(tmp_path):
    game = _game(tmp_path)
    game.start_level(0)
    events = _record(game, EVENT_CHECKPOINT_ACTIVATED)
    flag = game.tilemap.flag_positions[-1]
    new_cp = (flag[0] * TILE_SIZE, flag[1] * TILE_SIZE)

    assert game._on_checkpoint_activated(new_cp) is True
    assert game._on_checkpoint_activated(new_cp) is False

    assert len(events[EVENT_CHECKPOINT_ACTIVATED]) == 1
    assert events[EVENT_CHECKPOINT_ACTIVATED][0]["checkpoint"] == new_cp
    assert game.tilemap.checkpoint == new_cp


def test_damage_event_sources_and_protection(tmp_path):
    game = _game(tmp_path)
    game.start_level(0)
    events = _record(game, EVENT_PLAYER_DAMAGED)
    player = game.player
    enemy = game.tilemap.enemies[0]

    # Invincibility frames: no damage, no event.
    player.health = 3
    player.invincible = 30
    assert game._on_player_damaged("enemy", enemy=enemy) is False
    assert events[EVENT_PLAYER_DAMAGED] == []

    # Star absorbs enemy damage: no health change, no event.
    player.invincible = 0
    player.star_invincible = 10
    assert game._on_player_damaged("enemy", enemy=enemy) is False
    assert events[EVENT_PLAYER_DAMAGED] == []
    assert player.health == 3

    # Normal enemy hit applies damage and emits once.
    player.star_invincible = 0
    assert game._on_player_damaged("enemy", enemy=enemy) is True
    assert player.health == 2
    assert len(events[EVENT_PLAYER_DAMAGED]) == 1
    payload = events[EVENT_PLAYER_DAMAGED][0]
    assert payload["source"] == "enemy"
    assert payload["enemy"] is enemy
    assert payload["health"] == 2

    # Pre-applied hits (hazard/fire) only emit, never double-deduct health.
    player.invincible = 0
    hp_before = player.health
    assert game._on_player_damaged("hazard", applied=True) is True
    assert game._on_player_damaged("fire", applied=True) is True
    assert player.health == hp_before
    sources = [p["source"] for p in events[EVENT_PLAYER_DAMAGED][1:]]
    assert sources == ["hazard", "fire"]

    # Falling ignores star protection.
    player.star_invincible = 60
    assert game._on_player_damaged("fall", ignore_star=True) is True
    assert player.health == hp_before - 1
    assert events[EVENT_PLAYER_DAMAGED][-1]["source"] == "fall"


def test_level_completed_event_payload(tmp_path):
    game = _game(tmp_path)
    game.start_level(0)
    events = _record(game, EVENT_LEVEL_COMPLETED)
    game.level_time = 12.0

    game.complete_level()

    assert len(events[EVENT_LEVEL_COMPLETED]) == 1
    payload = events[EVENT_LEVEL_COMPLETED][0]
    assert payload["result"] is game._level_result
    assert payload["level"] == 0
    assert payload["difficulty"] == "normal"


def test_gameplay_update_paths_emit_events(tmp_path):
    # Coin collection + checkpoint via the regular update loop.
    game = _game(tmp_path, "a.json")
    game.start_level(0)
    events = _record(
        game, EVENT_COLLECTIBLE_COLLECTED, EVENT_CHECKPOINT_ACTIVATED
    )
    item = next(c for c in game.tilemap.collectibles if c.kind in "oO0")
    p = game.player
    p.x = item.x + item.size / 2
    p.y = item.draw_y + item.size / 2 - p.h / 2
    p._sync_rect()
    game._update_playing()
    assert events[EVENT_COLLECTIBLE_COLLECTED]
    assert events[EVENT_COLLECTIBLE_COLLECTED][0]["item"] is item

    flag = next(
        f for f in game.tilemap.flag_positions
        if (f[0] * TILE_SIZE, f[1] * TILE_SIZE) != game.tilemap.checkpoint
    )
    p.x = flag[0] * TILE_SIZE + TILE_SIZE / 2
    p.y = flag[1] * TILE_SIZE + 8
    p._sync_rect()
    game._update_playing()
    assert events[EVENT_CHECKPOINT_ACTIVATED][-1]["checkpoint"] == (
        flag[0] * TILE_SIZE, flag[1] * TILE_SIZE
    )

    # Hazard hit via Player.update callback.
    hazard_game = _game(tmp_path, "b.json")
    hazard_game.start_level(3)  # Lava Lake has spikes
    h_events = _record(hazard_game, EVENT_PLAYER_DAMAGED)
    col, row = next(iter(hazard_game.tilemap.hazards))
    hp = hazard_game.player
    hp.health = hp.max_health
    hp.invincible = 0
    hp.x = col * TILE_SIZE + TILE_SIZE / 2
    hp.y = row * TILE_SIZE + TILE_SIZE / 2 - hp.h / 2
    hp._sync_rect()
    hazard_game._update_playing()
    assert h_events[EVENT_PLAYER_DAMAGED]
    assert h_events[EVENT_PLAYER_DAMAGED][0]["source"] == "hazard"
    assert hp.health == hp.max_health - 1

    # Pit fall via update loop.
    fall_game = _game(tmp_path, "c.json")
    fall_game.start_level(0)
    f_events = _record(fall_game, EVENT_PLAYER_DAMAGED)
    fp = fall_game.player
    fp.health = fp.max_health
    fp.invincible = 0
    fp.y = fall_game.tilemap.pixel_h + 150
    fp._sync_rect()
    fall_game._update_playing()
    assert len(f_events[EVENT_PLAYER_DAMAGED]) == 1
    assert f_events[EVENT_PLAYER_DAMAGED][0]["source"] == "fall"
    assert fp.health == fp.max_health  # respawned after the hit


def test_listeners_added_during_emit_are_not_called_until_next_event(tmp_path):
    game = _game(tmp_path)
    seen = []

    def second(payload):
        seen.append(("second", payload["value"]))

    def first(payload):
        seen.append(("first", payload["value"]))
        game.register_event_listener("custom_event", second)

    game.register_event_listener("custom_event", first)
    game._emit_event("custom_event", value=1)
    assert seen == [("first", 1)]

    game._emit_event("custom_event", value=2)
    assert seen == [("first", 1), ("first", 2), ("second", 2)]


def test_real_gameplay_paths_emit_enemy_and_fire_events(tmp_path):
    # Stomp kill via the regular update loop.
    stomp_game = _game(tmp_path, "stomp.json")
    stomp_game.start_level(0)
    stomp_events = _record(stomp_game, EVENT_ENEMY_DEFEATED)
    enemy = next(e for e in stomp_game.tilemap.enemies
                 if e.etype == "slime" and e.alive)
    p = stomp_game.player
    p.x = enemy.hitbox.centerx
    p.y = enemy.hitbox.centery - 10 - p.h
    p.vx = 0
    p.vy = 6
    p.on_ground = False
    p.prev_feet_y = p.feet_y
    p._sync_rect()
    p.invincible = 0
    stomp_game._update_playing()
    assert not enemy.alive
    assert len(stomp_events[EVENT_ENEMY_DEFEATED]) == 1
    stomp_payload = stomp_events[EVENT_ENEMY_DEFEATED][0]
    assert stomp_payload["enemy"] is enemy
    assert stomp_payload["method"] == "stomp"
    assert stomp_payload["points"] == 30
    assert stomp_payload["combo"] == 1
    assert stomp_game._stomp_combo == 1

    # Star contact kill via the regular update loop.
    star_game = _game(tmp_path, "star.json")
    star_game.start_level(0)
    star_events = _record(star_game, EVENT_ENEMY_DEFEATED)
    enemy = next(e for e in star_game.tilemap.enemies
                 if e.etype == "slime" and e.alive)
    p = star_game.player
    p.x = enemy.hitbox.centerx
    p.y = enemy.hitbox.top
    p.vx = 0
    p.vy = 0
    p.on_ground = False
    p.star_invincible = 5
    p.invincible = 0
    p.prev_feet_y = p.feet_y
    p._sync_rect()
    star_game._update_playing()
    assert not enemy.alive
    assert len(star_events[EVENT_ENEMY_DEFEATED]) == 1
    star_payload = star_events[EVENT_ENEMY_DEFEATED][0]
    assert star_payload["enemy"] is enemy
    assert star_payload["method"] == "star"
    assert star_payload["points"] == 50

    # Fire patch hit via the regular update loop.
    fire_game = _game(tmp_path, "fire.json")
    fire_game.start_level(0)
    fire_events = _record(fire_game, EVENT_PLAYER_DAMAGED)
    fp = fire_game.player
    fp.health = fp.max_health
    fp.invincible = 0
    fire_game.fire_patches.append(
        FirePatch(fp.x, fp.y + fp.h, duration=30, warning=0)
    )
    fire_game._update_playing()
    assert len(fire_events[EVENT_PLAYER_DAMAGED]) == 1
    fire_payload = fire_events[EVENT_PLAYER_DAMAGED][0]
    assert fire_payload["source"] == "fire"
    assert fire_payload["health"] == fp.max_health - 1
    assert fp.health == fp.max_health - 1
