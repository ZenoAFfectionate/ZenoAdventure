"""Settings persistence, audio controls, screen shake, tutorial hints,
key rebinding and legacy high-score migration (P4-15/P4-16)."""

import json
from types import SimpleNamespace

import pygame
import pytest

from src import assets
from src.constants import FPS
from src.game import Game
from src.levels import LEVELS
from src.player import DEFAULT_KEYBINDS, action_keys
from src.progression import ProgressionStore


class _FakeSound:
    def __init__(self):
        self.volumes = []
        self.plays = 0

    def set_volume(self, volume):
        self.volumes.append(volume)

    def play(self):
        self.plays += 1


def _game(tmp_path, name="save.json"):
    return Game(progress_path=str(tmp_path / name))


# ---------------------------------------------------------------------------
# Settings persistence
# ---------------------------------------------------------------------------

def test_all_settings_persist_across_restart(tmp_path):
    path = str(tmp_path / "save.json")
    game = Game(progress_path=path)
    game.set_music_enabled(False)
    game.set_sfx_enabled(False)
    game.set_music_volume(0.4)
    game.set_sfx_volume(0.25)
    game.set_screen_shake(False)
    game.set_tutorial_hints(False)
    game.rebind_key("jump", pygame.K_k)
    game._cycle_difficulty()  # normal -> hard
    assert game.difficulty == "hard"

    stored = json.loads((tmp_path / "save.json").read_text())
    assert stored["settings"]["music_enabled"] is False
    assert stored["settings"]["sfx_enabled"] is False
    assert stored["settings"]["screen_shake"] is False
    assert stored["settings"]["tutorial_hints"] is False
    assert stored["settings"]["difficulty"] == "hard"
    assert stored["settings"]["keybinds"] == {"jump": pygame.K_k}

    reloaded = Game(progress_path=path)
    assert reloaded.music_enabled is False
    assert reloaded.sfx_enabled is False
    assert reloaded.music_volume == pytest.approx(0.4)
    assert reloaded.sfx_volume == pytest.approx(0.25)
    assert reloaded.screen_shake is False
    assert reloaded.show_tutorial is False
    assert reloaded.difficulty == "hard"
    assert reloaded.keybinds == {"jump": pygame.K_k}
    assert reloaded._action_keys("jump") == (pygame.K_k,)
    assert assets.get_music_volume() == pytest.approx(0.4)
    assert assets.get_sfx_volume() == pytest.approx(0.25)
    reloaded.start_level(0)
    assert reloaded.camera.shake_enabled is False


def test_volume_setters_clamp_and_apply_to_assets(tmp_path):
    game = _game(tmp_path)
    game.set_music_volume(2.5)
    assert game.music_volume == 1.0
    assert assets.get_music_volume() == pytest.approx(1.0)
    game.set_music_volume(-0.5)
    assert game.music_volume == 0.0
    assert assets.get_music_volume() == pytest.approx(0.0)
    game.set_sfx_volume(0.333)
    assert game.sfx_volume == 0.333
    assert assets.get_sfx_volume() == pytest.approx(0.333)
    game.set_music_volume(0.12345)
    assert game.music_volume == 0.123
    assert assets.get_music_volume() == pytest.approx(0.123)
    reloaded = Game(progress_path=str(tmp_path / "save.json"))
    assert reloaded.music_volume == pytest.approx(0.123)
    assert reloaded.sfx_volume == pytest.approx(0.333)


def test_malformed_settings_are_normalised_on_load(tmp_path):
    path = tmp_path / "save.json"
    path.write_text(json.dumps({
        "settings": {
            "music_volume": "0.5",
            "sfx_volume": 9,
            "difficulty": "insane",
            "tutorial_hints": 0,
            "screen_shake": 0,
            "music_enabled": 0,
            "sfx_enabled": 0,
            "muted": 1,
            "keybinds": {
                "jump": 107,
                "dash": True,
                "slow": "c",
                "pause": -1,
                "mute": 2000,
                "bogus": 10,
            },
        }
    }))
    store = ProgressionStore(str(path), len(LEVELS))
    settings = store.data["settings"]
    assert settings["music_volume"] == 0.5
    assert settings["sfx_volume"] == 1.0
    assert settings["difficulty"] == "normal"
    assert settings["tutorial_hints"] is False
    assert settings["screen_shake"] is False
    assert settings["music_enabled"] is False
    assert settings["sfx_enabled"] is False
    assert settings["muted"] is True
    assert settings["keybinds"] == {"jump": 107}

    bad_volume = tmp_path / "bad_volume.json"
    bad_volume.write_text(json.dumps({"settings": {"music_volume": "loud"}}))
    loaded = ProgressionStore(str(bad_volume), len(LEVELS))
    assert loaded.data["settings"]["music_volume"] == 1.0

    bad_binds = tmp_path / "bad_binds.json"
    bad_binds.write_text(json.dumps({"settings": {"keybinds": ["jump"]}}))
    loaded_binds = ProgressionStore(str(bad_binds), len(LEVELS))
    assert loaded_binds.data["settings"]["keybinds"] == {}


# ---------------------------------------------------------------------------
# Audio toggles and sfx presence
# ---------------------------------------------------------------------------

def test_play_sound_respects_mute_sfx_toggle_and_volume(tmp_path, monkeypatch):
    fake = _FakeSound()
    monkeypatch.setattr(assets, "get_sound", lambda name: fake)
    game = _game(tmp_path)
    game.set_sfx_volume(0.4)

    game.play_sound("sfx_coin")
    assert fake.plays == 1
    assert fake.volumes == [0.4]

    game.set_sfx_enabled(False)
    game.play_sound("sfx_coin")
    assert fake.plays == 1

    game.set_sfx_enabled(True)
    game.toggle_mute()
    assert game.muted is True
    game.play_sound("sfx_coin")
    assert fake.plays == 1

    game.toggle_mute()
    assert game.muted is False
    game.set_sfx_volume(0.0)
    game.play_sound("sfx_coin")
    assert fake.plays == 1

    game.set_sfx_volume(0.75)
    game.play_sound("sfx_coin")
    assert fake.plays == 2
    assert fake.volumes[-1] == 0.75


def test_toggle_mute_controls_music_and_persists(tmp_path, monkeypatch):
    stopped, played = [], []
    monkeypatch.setattr(assets, "stop_music", lambda: stopped.append(1))
    monkeypatch.setattr(
        assets, "play_music", lambda name, muted=False: played.append((name, muted))
    )
    path = str(tmp_path / "save.json")
    game = Game(progress_path=path)
    game.state = game.S_VICTORY

    game.toggle_mute()
    assert game.muted is True
    assert stopped
    game.toggle_mute()
    assert game.muted is False
    assert played[-1] == ("victory", False)

    reloaded = Game(progress_path=path)
    assert reloaded.muted is False


def test_set_music_enabled_controls_music(tmp_path, monkeypatch):
    stopped, played = [], []
    monkeypatch.setattr(assets, "stop_music", lambda: stopped.append(1))
    monkeypatch.setattr(
        assets, "play_music", lambda name, muted=False: played.append((name, muted))
    )
    game = _game(tmp_path)
    game.state = game.S_VICTORY

    game.set_music_enabled(False)
    assert stopped
    game.set_music_enabled(True)
    assert played[-1] == ("victory", False)

    game.set_music_enabled(False)
    stopped.clear()
    played.clear()
    # Un-muting while music is disabled must not start playback.
    game.muted = True
    game.toggle_mute()
    assert stopped
    assert played == []


def test_victory_music_muted_when_disabled_or_zero_volume(tmp_path, monkeypatch):
    played = []
    monkeypatch.setattr(assets, "stop_music", lambda: None)
    monkeypatch.setattr(
        assets, "play_music", lambda name, muted=False: played.append((name, muted))
    )

    game = _game(tmp_path, "a.json")
    game.set_music_enabled(False)
    game.character_color = "beige"
    game.start_level(4)
    game.complete_level()
    assert played[-1] == ("victory", True)

    game2 = _game(tmp_path, "b.json")
    game2.character_color = "beige"
    game2.start_level(4)
    game2.set_music_volume(0.0)
    game2.complete_level()
    assert played[-1] == ("victory", True)


# ---------------------------------------------------------------------------
# Screen shake
# ---------------------------------------------------------------------------

def test_screen_shake_toggle_reaches_camera(tmp_path):
    from src.entities import Camera

    game = _game(tmp_path)
    game.start_level(0)
    assert game.camera.shake_enabled is True

    game.set_screen_shake(False)
    assert game.camera.shake_enabled is False
    game.camera.shake(10, 20)
    assert game.camera.shake_timer == 0  # disabled shake is a no-op
    base_x, base_y = game.camera.x, game.camera.y
    for _ in range(30):
        game.camera.begin_draw()
        assert game.camera.offset == (base_x, base_y)

    game.set_screen_shake(True)
    game.camera.shake(10, 20)
    assert game.camera.shake_timer > 0
    offsets = set()
    for _ in range(30):
        game.camera.begin_draw()
        offsets.add(game.camera.offset)
    assert len(offsets) > 1  # shake produces jitter again
    for ox, oy in offsets:
        assert abs(ox - base_x) <= 10
        assert abs(oy - base_y) <= 10

    camera = Camera(1000, 1000)
    camera.shake_enabled = False
    camera.shake(8, 15)
    assert camera.shake_timer == 0
    camera.begin_draw()
    assert camera.offset == (camera.x, camera.y)


def test_enemy_damage_shake_respects_screen_shake_toggle(tmp_path):
    game = _game(tmp_path)
    game.start_level(0)
    enemy = game.tilemap.enemies[0]

    game.set_screen_shake(False)
    game.camera.shake_timer = 0
    p = game.player
    p.health = p.max_health
    p.star_invincible = 0
    p.invincible = 0
    assert game._on_player_damaged("enemy", enemy=enemy) is True
    assert game.camera.shake_timer == 0
    assert p.health == p.max_health - 1

    game.set_screen_shake(True)
    p.star_invincible = 0
    p.invincible = 0
    assert game._on_player_damaged("enemy", enemy=enemy) is True
    assert game.camera.shake_timer > 0


# ---------------------------------------------------------------------------
# Tutorial hints
# ---------------------------------------------------------------------------

def test_tutorial_toggle_persists_and_controls_hints(tmp_path):
    path = str(tmp_path / "save.json")
    game = Game(progress_path=path)
    game.start_level(0)
    game._show_hint("Hello")
    assert game.active_tutorial_hint == "Hello"
    game.set_tutorial_hints(False)
    assert game.show_tutorial is False
    assert game.active_tutorial_hint is None
    assert game.tutorial_hint_timer == 0
    game._show_hint("Hidden")
    assert game.active_tutorial_hint is None

    # Level tutorial triggers stay silent while disabled.
    hint_x = game._tutorial_hints[0]["x"]
    game.player.x = hint_x + 10
    game.player._sync_rect()
    game._update_playing()
    assert game.active_tutorial_hint is None
    assert all(not h["shown"] for h in game._tutorial_hints)

    reloaded = Game(progress_path=path)
    assert reloaded.show_tutorial is False
    reloaded.start_level(0)
    reloaded.player.x = hint_x + 10
    reloaded.player._sync_rect()
    reloaded._update_playing()
    assert reloaded.active_tutorial_hint is None

    reloaded.set_tutorial_hints(True)
    reloaded._show_hint("Back")
    assert reloaded.active_tutorial_hint == "Back"


def test_controls_screen_toggle_persists(tmp_path):
    path = str(tmp_path / "save.json")
    game = Game(progress_path=path)
    game.state = game.S_CONTROLS
    game._handle_keydown(pygame.K_t)
    assert game.show_tutorial is False
    assert Game(progress_path=path).show_tutorial is False
    game._handle_keydown(pygame.K_t)
    assert game.show_tutorial is True


# ---------------------------------------------------------------------------
# Key rebinding
# ---------------------------------------------------------------------------

def test_default_action_keys_match_player_defaults():
    for action, defaults in DEFAULT_KEYBINDS.items():
        assert action_keys(action) == defaults
        assert action_keys(action, {}) == defaults
    assert action_keys("jump") == (
        pygame.K_SPACE, pygame.K_z, pygame.K_j, pygame.K_UP, pygame.K_w,
    )
    assert action_keys("right") == (pygame.K_RIGHT, pygame.K_d)
    assert action_keys("pause") == (pygame.K_ESCAPE,)
    assert action_keys("mute") == (pygame.K_m,)
    assert action_keys("unknown") == ()


def test_rebind_key_validation_and_reset(tmp_path):
    game = _game(tmp_path)
    with pytest.raises(KeyError):
        game.rebind_key("fly", pygame.K_k)
    for bad in (True, False, "k", -1, 1025, 3.5, None):
        with pytest.raises(ValueError):
            game.rebind_key("jump", bad)

    game.rebind_key("jump", pygame.K_k)
    assert game.keybinds == {"jump": pygame.K_k}
    assert game._action_keys("jump") == (pygame.K_k,)

    game.reset_keybinds()
    assert game.keybinds == {}
    assert game._action_keys("jump") == DEFAULT_KEYBINDS["jump"]
    reloaded = Game(progress_path=str(tmp_path / "save.json"))
    assert reloaded.keybinds == {}


def test_rebound_movement_keys_drive_player(tmp_path, make_tilemap, make_player,
                                            particles, fake_keys, noop_sound):
    tilemap = make_tilemap(LEVELS[0])
    rebinds = {"right": pygame.K_l, "left": pygame.K_h}

    mover = make_player(tilemap.player_start[0], tilemap.player_start[1])
    keys = fake_keys()
    keys[pygame.K_l] = True
    mover.update(keys, tilemap, particles, noop_sound, keybinds=rebinds)
    assert mover.vx > 0

    idle = make_player(tilemap.player_start[0], tilemap.player_start[1])
    old_keys = fake_keys()
    old_keys[pygame.K_d] = True
    idle.update(old_keys, tilemap, particles, noop_sound, keybinds=rebinds)
    assert old_keys[pygame.K_d]
    assert idle.vx == 0


def test_rebound_jump_key_replaces_old_key(tmp_path):
    game = _game(tmp_path)
    game.character_color = "beige"
    game.start_level(0)
    game.state = game.S_PLAYING
    game._update_playing()
    game.player.jump_buffer = 0
    game.player.coyote = 8
    game.rebind_key("jump", pygame.K_k)

    game._handle_keydown(pygame.K_SPACE)
    assert not game.player.jumping
    assert game.player.jump_buffer == 0

    game._handle_keydown(pygame.K_k)
    assert game.player.jumping or game.player.jump_buffer > 0


def test_rebound_pause_key_replaces_escape(tmp_path):
    game = _game(tmp_path)
    game.start_level(0)
    game.rebind_key("pause", pygame.K_b)
    game._handle_keydown(pygame.K_ESCAPE)
    assert game.state == game.S_PLAYING
    game._handle_keydown(pygame.K_b)
    assert game.state == game.S_PAUSED
    game._handle_keydown(pygame.K_ESCAPE)
    assert game.state == game.S_PAUSED
    game._handle_keydown(pygame.K_b)
    assert game.state == game.S_PLAYING


def test_rebound_dash_and_slow_keys_trigger_skills(tmp_path):
    dash_game = _game(tmp_path, "dash.json")
    dash_game.character_color = "green"
    dash_game.start_level(0)
    dash_game.state = dash_game.S_PLAYING
    dash_game.rebind_key("dash", pygame.K_v)
    dash_game._handle_keydown(pygame.K_x)
    assert dash_game.level_skill_uses == 0
    dash_game._handle_keydown(pygame.K_v)
    assert dash_game.level_skill_uses == 1
    assert dash_game.player.skill_cooldown > 0

    slow_game = _game(tmp_path, "slow.json")
    slow_game.character_color = "purple"
    slow_game.start_level(0)
    slow_game.state = slow_game.S_PLAYING
    slow_game.rebind_key("slow", pygame.K_v)
    slow_game._handle_keydown(pygame.K_c)
    assert slow_game.slow_mo_timer == 0
    slow_game._handle_keydown(pygame.K_v)
    assert slow_game.level_skill_uses == 1
    assert slow_game.slow_mo_timer > 0


def test_rebound_jump_key_works_for_double_jump(tmp_path):
    game = _game(tmp_path)
    game.character_color = "pink"
    game.start_level(0)
    game.state = game.S_PLAYING
    game.player.coyote = 0
    game.player.double_jumps_left = 1
    game.rebind_key("jump", pygame.K_k)
    game._handle_keydown(pygame.K_k)
    assert game.player.double_jumps_left == 0


def test_controls_page_reflects_rebound_keys(tmp_path):
    game = _game(tmp_path)
    game.rebind_key("jump", pygame.K_k)
    game.rebind_key("pause", pygame.K_b)
    game.rebind_key("mute", pygame.K_n)
    assert game._bind_label("jump", "Space") == "K"
    assert game._bind_label("pause", "ESC") == "B"
    assert game._bind_label("mute", "M") == "N"
    assert game._bind_label("dash", "X") == "X"  # unbound shows default
    game.state = game.S_CONTROLS
    game._draw()  # must render without error with custom bindings


def test_main_loop_uses_rebound_mute_and_fixed_timestep(tmp_path, monkeypatch):
    path = str(tmp_path / "save.json")
    game = Game(progress_path=path)
    game.start_level(0)
    game.state = game.S_PLAYING
    game.rebind_key("mute", pygame.K_n)
    stopped = []
    monkeypatch.setattr(assets, "stop_music", lambda: stopped.append(1))
    monkeypatch.setattr(assets, "play_music", lambda *a, **kw: None)

    events = iter([
        [pygame.event.Event(pygame.KEYDOWN, key=pygame.K_m)],
        [pygame.event.Event(pygame.KEYDOWN, key=pygame.K_n)],
        [pygame.event.Event(pygame.QUIT)],
    ])
    monkeypatch.setattr(pygame.event, "get", lambda: next(events, []))
    monkeypatch.setattr(game, "clock", SimpleNamespace(tick=lambda fps: 17))
    monkeypatch.setattr(game, "_draw", lambda: None)
    monkeypatch.setattr(pygame.display, "flip", lambda: None)
    monkeypatch.setattr(pygame, "quit", lambda: None)

    game.run()

    # Old default mute key no longer works; rebound key does.
    assert game.muted is True
    assert stopped
    assert game.frame_count == 3
    assert game.level_time == pytest.approx(3 / FPS)
    assert Game(progress_path=path).muted is True


def test_main_loop_pause_freezes_fixed_step_and_resume_continues(tmp_path, monkeypatch):
    game = _game(tmp_path)
    game.start_level(0)
    game.state = game.S_PLAYING
    events = iter([
        [pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE)],
        [pygame.event.Event(pygame.QUIT)],
    ])
    monkeypatch.setattr(pygame.event, "get", lambda: next(events, []))
    monkeypatch.setattr(game, "clock", SimpleNamespace(tick=lambda fps: 17))
    monkeypatch.setattr(game, "_draw", lambda: None)
    monkeypatch.setattr(pygame.display, "flip", lambda: None)
    monkeypatch.setattr(pygame, "quit", lambda: None)

    game.run()

    assert game.state == game.S_PAUSED
    assert game.frame_count == 0
    assert game.level_time == 0.0

    game.state = game.S_PLAYING
    assert game._advance_time(17 / 1000.0) == 1
    assert game.frame_count == 1
    assert game.level_time == pytest.approx(1 / FPS)


# ---------------------------------------------------------------------------
# Legacy high-score migration
# ---------------------------------------------------------------------------

def test_legacy_high_score_is_migrated_and_saved(tmp_path, monkeypatch):
    legacy = tmp_path / "highscore.txt"
    legacy.write_text("1234\n")
    monkeypatch.setattr("src.game.LEGACY_HIGH_SCORE_PATH", str(legacy))
    save = tmp_path / "save.json"

    game = Game(progress_path=str(save))
    assert game.high_score == 1234
    assert game.progress.data["high_score"] == 1234
    stored = json.loads(save.read_text())
    assert stored["high_score"] == 1234


def test_legacy_high_score_does_not_downgrade_stored(tmp_path, monkeypatch):
    legacy = tmp_path / "highscore.txt"
    legacy.write_text("500")
    monkeypatch.setattr("src.game.LEGACY_HIGH_SCORE_PATH", str(legacy))
    save = tmp_path / "save.json"
    save.write_text(json.dumps({"high_score": 9999}))

    game = Game(progress_path=str(save))
    assert game.high_score == 9999
    assert json.loads(save.read_text())["high_score"] == 9999


@pytest.mark.parametrize("content", ["", "abc", "-50", "not a number"])
def test_invalid_legacy_high_score_is_ignored(tmp_path, monkeypatch, content):
    legacy = tmp_path / "highscore.txt"
    legacy.write_text(content)
    monkeypatch.setattr("src.game.LEGACY_HIGH_SCORE_PATH", str(legacy))
    game = Game(progress_path=str(tmp_path / "save.json"))
    assert game.high_score == 0


def test_missing_legacy_high_score_file_is_ignored(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.game.LEGACY_HIGH_SCORE_PATH", str(tmp_path / "missing.txt")
    )
    game = Game(progress_path=str(tmp_path / "save.json"))
    assert game.high_score == 0
