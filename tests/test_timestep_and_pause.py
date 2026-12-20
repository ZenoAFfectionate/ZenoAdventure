"""Fixed-timestep simulation (P4-14) and full pause freeze guards."""

import random

import pygame
import pytest

from src.constants import FIXED_DT, MAX_FIXED_STEPS
from src.entities import FirePatch
from src.game import Game


def _game(tmp_path):
    return Game(progress_path=str(tmp_path / "save.json"))


def _paused_snapshot(game):
    p = game.player
    tm = game.tilemap
    return {
        "level_time": game.level_time,
        "state_timer": game.state_timer,
        "frame_count": game.frame_count,
        "state": game.state,
        "show_key_msg": game.show_key_msg,
        "door_sealed_msg": game.door_sealed_msg,
        "tutorial_hint_timer": game.tutorial_hint_timer,
        "active_tutorial_hint": game.active_tutorial_hint,
        "slow_mo_timer": game.slow_mo_timer,
        "camera": (game.camera.x, game.camera.y, game.camera.shake_timer),
        "player": (
            p.x, p.y, p.vx, p.vy, p.health, p.invincible, p.star_invincible,
            p.skill_cooldown, p.double_jumps_left, p.on_ground,
            p.score, p.coins, p.gems, p.skill_active, p.skill_timer,
            p.dash_vx, p.jumping, p.ducking,
        ),
        "level_stats": (
            game.total_score, game.high_score, game.game_over_reason,
            game.level_hearts_collected, game.level_enemies_defeated,
            game.level_skill_uses, game.level_deaths,
        ),
        "combat": (
            game._stomp_combo, game._stomp_combo_timer,
            game._dash_kill_streak, game._star_hint_shown,
        ),
        "enemies": [
            (e.x, e.y, e.vx, e.vy, e.alive, getattr(e, "state", None))
            for e in tm.enemies
        ],
        "platforms": [(pl.x, pl.y, pl.dir) for pl in tm.moving_platforms],
        "collectibles": [(c.x, c.y, c.bob, c.collected) for c in tm.collectibles],
        "particles": len(game.particles.particles),
        "fire_patches": [(fp.timer, fp.warning) for fp in game.fire_patches],
        "boss": (
            None if tm.boss is None else
            (tm.boss.x, tm.boss.y, tm.boss.hits, tm.boss.state,
             tm.boss.timer, len(tm.boss.waves))
        ),
        "achievement_toasts": [
            (t["record"].get("name"), t["timer"])
            for t in game.achievement_toasts
        ],
    }


def test_fixed_timestep_constants():
    assert FIXED_DT == pytest.approx(1 / 60)
    assert MAX_FIXED_STEPS >= 3


def test_advance_time_runs_single_step_per_fixed_dt(tmp_path):
    game = _game(tmp_path)
    game.start_level(0)
    game.state = game.S_PLAYING
    frame0 = game.frame_count
    time0 = game.level_time

    steps = game._advance_time(FIXED_DT)

    assert steps == 1
    assert game.frame_count == frame0 + 1
    assert game.level_time == pytest.approx(time0 + FIXED_DT)


def test_fractional_frame_deltas_accumulate(tmp_path):
    game = _game(tmp_path)
    game.start_level(0)
    game.state = game.S_PLAYING
    frame0 = game.frame_count

    half = 0.5 * FIXED_DT
    assert game._advance_time(half) == 0
    assert game.frame_count == frame0
    assert game._advance_time(half) == 1
    assert game.frame_count == frame0 + 1

    assert game._advance_time(2 * FIXED_DT) == 2
    assert game.frame_count == frame0 + 3


def test_advance_time_caps_backlog(tmp_path):
    game = _game(tmp_path)
    game.start_level(0)
    game.state = game.S_PLAYING
    frame0 = game.frame_count

    steps = game._advance_time(10.0)

    assert steps == MAX_FIXED_STEPS
    assert game.frame_count == frame0 + MAX_FIXED_STEPS
    assert game._accumulator < FIXED_DT
    # The dropped backlog must not leak into the next frame.
    assert game._advance_time(FIXED_DT) == 1


def test_high_refresh_rate_produces_same_simulation_steps(tmp_path):
    game = _game(tmp_path)
    game.start_level(0)
    game.state = game.S_PLAYING
    frame0 = game.frame_count

    # 120 Hz for 1 second == 60 fixed steps at 60 Hz.
    half = 0.5 * FIXED_DT
    total = sum(game._advance_time(half) for _ in range(120))

    assert total == 60
    assert game.frame_count == frame0 + 60


def test_fixed_step_matches_direct_tick_for_player(tmp_path):
    """The 60 Hz accumulator must not alter jump/gravity feel."""
    direct = _game(tmp_path / "a")
    fixed = _game(tmp_path / "b")
    for g in (direct, fixed):
        g.difficulty = "normal"
        g.start_level(0)
        g.state = g.S_PLAYING

    for _ in range(30):
        direct._update_playing()
    for _ in range(30):
        fixed._advance_time(FIXED_DT)

    assert fixed.player.x == pytest.approx(direct.player.x)
    assert fixed.player.y == pytest.approx(direct.player.y)
    assert fixed.player.vx == pytest.approx(direct.player.vx)
    assert fixed.player.vy == pytest.approx(direct.player.vy)
    assert fixed.level_time == pytest.approx(direct.level_time)


def test_pause_freezes_all_simulation_state(tmp_path):
    game = _game(tmp_path)
    game.difficulty = "hard"  # hard has a countdown that must also freeze
    game.start_level(4)       # boss + moving platforms + enemies
    game.state = game.S_PLAYING
    game._update_playing()    # populate runtime state

    # Give all timers non-zero values so a stray update would be visible.
    game.level_time = 5.0
    game.state_timer = 17
    game.frame_count = 40
    game.show_key_msg = 50
    game.door_sealed_msg = 40
    game.tutorial_hint_timer = 60
    game.active_tutorial_hint = "Hint"
    game.slow_mo_timer = 90
    game.camera.shake(8, 30)
    p = game.player
    p.invincible = 45
    p.star_invincible = 70
    p.skill_cooldown = 30
    p.double_jumps_left = 1
    p.score = 120
    p.coins = 4
    p.gems = 2
    p.skill_active = True
    p.skill_timer = 18
    p.dash_vx = 3.5
    p.jumping = True
    p.ducking = True
    game.level_hearts_collected = 2
    game.level_enemies_defeated = 3
    game.level_skill_uses = 4
    game.level_deaths = 1
    game.total_score = 120
    game.high_score = 90
    game._stomp_combo = 2
    game._stomp_combo_timer = 80
    game._dash_kill_streak = 3
    game._star_hint_shown = True
    game.particles.emit_burst(p.center_x, p.center_y, (255, 255, 255))
    game.fire_patches.append(FirePatch(p.center_x, p.center_y + 60))
    game.achievement_toasts.append(
        {"record": {"name": "test"}, "timer": 45}
    )

    game.state = game.S_PAUSED
    before = _paused_snapshot(game)

    total_steps = 0
    for _ in range(5):
        total_steps += game._advance_time(FIXED_DT)
    assert total_steps == 5
    for _ in range(90):  # 1.5s pause, would expire timers/countdown if not frozen
        game._advance_time(FIXED_DT)

    assert _paused_snapshot(game) == before
    assert game.state == game.S_PAUSED


def test_pause_resume_does_not_skip_simulation_time(tmp_path):
    game = _game(tmp_path)
    game.start_level(0)
    game.state = game.S_PLAYING
    for _ in range(10):
        game._advance_time(FIXED_DT)
    time_before = game.level_time
    frames_before = game.frame_count

    game.state = game.S_PAUSED
    for _ in range(120):
        game._advance_time(FIXED_DT)
    assert game.level_time == time_before
    assert game.frame_count == frames_before

    game.state = game.S_PLAYING
    assert game._advance_time(FIXED_DT) == 1
    assert game.level_time == pytest.approx(time_before + FIXED_DT)
    assert game.frame_count == frames_before + 1


def test_paused_state_ignores_direct_fixed_step(tmp_path):
    game = _game(tmp_path)
    game.start_level(0)
    game.state = game.S_PAUSED
    before = _paused_snapshot(game)
    for _ in range(10):
        game._fixed_step()
    assert _paused_snapshot(game) == before


def test_pause_still_processes_keydown_resume(tmp_path):
    game = _game(tmp_path)
    game.start_level(0)
    game.state = game.S_PLAYING
    game._handle_keydown(pygame.K_ESCAPE)
    assert game.state == game.S_PAUSED
    assert game._paused_frame is None
    game._handle_keydown(pygame.K_p)
    assert game.state == game.S_PLAYING


def test_advance_time_ignores_nonpositive_and_nonfinite_dt(tmp_path):
    game = _game(tmp_path)
    game.start_level(0)
    game.state = game.S_PLAYING
    frame0 = game.frame_count
    time0 = game.level_time

    assert game._advance_time(0.0) == 0
    assert game._advance_time(-FIXED_DT) == 0
    assert game._advance_time(float("nan")) == 0
    assert game._advance_time(float("inf")) == 0
    assert game._advance_time(float("-inf")) == 0
    assert game._accumulator == 0.0
    assert game.frame_count == frame0
    assert game.level_time == time0

    # Non-finite dt must never poison the accumulator: normal stepping works.
    assert game._advance_time(FIXED_DT) == 1
    assert game.level_time == pytest.approx(time0 + FIXED_DT)
    assert game._accumulator < FIXED_DT


def test_fixed_step_matches_direct_tick_for_world(tmp_path):
    """Enemies, platforms, collectibles and boss must also stay identical."""
    direct = _game(tmp_path / "world_a")
    fixed = _game(tmp_path / "world_b")
    for g in (direct, fixed):
        random.seed(4321)
        g.difficulty = "normal"
        g.start_level(4)
        g.state = g.S_PLAYING

    for _ in range(30):
        direct._update_playing()
    for _ in range(30):
        fixed._advance_time(FIXED_DT)

    for attr in ("x", "y", "vx", "vy"):
        assert [getattr(e, attr) for e in fixed.tilemap.enemies] == pytest.approx(
            [getattr(e, attr) for e in direct.tilemap.enemies]
        )
    assert [
        (e.alive, getattr(e, "state", None), e.etype)
        for e in fixed.tilemap.enemies
    ] == [
        (e.alive, getattr(e, "state", None), e.etype)
        for e in direct.tilemap.enemies
    ]
    assert [
        (pl.x, pl.y) for pl in fixed.tilemap.moving_platforms
    ] == pytest.approx([
        (pl.x, pl.y) for pl in direct.tilemap.moving_platforms
    ])
    assert [pl.dir for pl in fixed.tilemap.moving_platforms] == [
        pl.dir for pl in direct.tilemap.moving_platforms
    ]
    assert [
        (c.x, c.y, c.bob, c.collected) for c in fixed.tilemap.collectibles
    ] == pytest.approx([
        (c.x, c.y, c.bob, c.collected) for c in direct.tilemap.collectibles
    ])
    assert fixed.tilemap.boss is not None and direct.tilemap.boss is not None
    assert (
        fixed.tilemap.boss.x, fixed.tilemap.boss.y,
        fixed.tilemap.boss.hits, fixed.tilemap.boss.timer,
    ) == pytest.approx((
        direct.tilemap.boss.x, direct.tilemap.boss.y,
        direct.tilemap.boss.hits, direct.tilemap.boss.timer,
    ))
    assert fixed.tilemap.boss.state == direct.tilemap.boss.state
    assert fixed.level_time == pytest.approx(direct.level_time)


def test_non_playing_states_do_not_advance_play_simulation(tmp_path):
    game = _game(tmp_path)
    game.start_level(0)
    game.state = game.S_VICTORY
    game.level_time = 3.0
    game.state_timer = 7
    game.frame_count = 11
    game.show_key_msg = 20
    game.slow_mo_timer = 30
    game.achievement_toasts.append({"record": {"name": "menu_notice"}, "timer": 2})
    player_before = (game.player.x, game.player.y, game.player.vx, game.player.vy)

    steps = game._advance_time(2 * FIXED_DT)

    assert steps == 2
    assert game.state == game.S_VICTORY
    assert game.level_time == 3.0
    assert game.state_timer == 9
    assert game.frame_count == 13
    assert game.show_key_msg == 20
    assert game.slow_mo_timer == 30
    assert (game.player.x, game.player.y, game.player.vx,
            game.player.vy) == player_before
    # Achievement toasts still tick down outside gameplay.
    assert game.achievement_toasts == []


def test_level_complete_state_auto_advances_through_fixed_step(tmp_path):
    game = _game(tmp_path)
    game.start_level(0)
    game.state = game.S_LEVEL_COMPLETE
    game.state_timer = 600

    steps = game._advance_time(FIXED_DT)

    assert steps == 1
    assert game.current_level == 1
    assert game.state == game.S_PLAYING
    assert game.level_time == pytest.approx(0.0)


def test_paused_draw_reuses_cached_frame_without_state_drift(tmp_path):
    game = _game(tmp_path)
    game.start_level(0)
    game.state = game.S_PLAYING
    for _ in range(5):
        game._advance_time(FIXED_DT)
    game.particles.emit_burst(
        game.player.center_x, game.player.center_y, (255, 255, 255)
    )
    game.achievement_toasts.append(
        {"record": {"name": "paused_toast"}, "timer": 50}
    )
    game.state = game.S_PAUSED
    game._paused_frame = None

    game._draw()
    cached = game._paused_frame
    assert cached is not None
    before = _paused_snapshot(game)

    game._draw()
    game._draw()
    game._advance_time(FIXED_DT)

    assert game._paused_frame is cached
    assert _paused_snapshot(game) == before
