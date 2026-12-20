"""game.py - Game state machine, progress/settings and fixed-timestep main loop.

States: MENU → CHARACTER_SELECT → PLAYING → (PAUSED) → LEVEL_COMPLETE
        → next level ... → VICTORY   (or GAME_OVER at any point)
"""

from __future__ import annotations

import math
import os
import random

import pygame

from . import assets
from .constants import (
    TILE_SIZE, SCREEN_WIDTH, SCREEN_HEIGHT, FPS, TITLE,
    JUMP_VELOCITY,
    LEVEL_THEMES, CHARACTERS, STARTING_LIVES, STARTING_HEALTH,
    DIFFICULTY_ORDER, DIFFICULTY_CONFIG,
    MAX_HEALTH, SKILL_DASH, SKILL_DOUBLE_JUMP, SKILL_SLOW_MO, CHARACTER_SKILLS,
    WHITE, BLACK, GRAY, LIGHT_GRAY, RED, GREEN, BLUE, YELLOW,
    GOLD, PURPLE, PINK, ORANGE, DARK_GRAY,
    FIXED_DT, MAX_FIXED_STEPS, KEYBIND_ACTIONS,
)
from .entities import (
    Camera, ParticleSystem, Collectible, Enemy, Player, MovingPlatform, FirePatch,
    BlockGuardian,
)
from .player import action_keys
from .tilemap import TileMap
from .levels import LEVELS
from .progression import ProgressionStore
from .gameplay import GameplayMixin, STAR_RULE_HINT
from .ui import GameUI


LEGACY_HIGH_SCORE_PATH = os.path.join(
    os.path.dirname(os.path.dirname(__file__)), "highscore.txt"
)


# Character-specific skill tutorial shown before Green Hills' first crystal.
SKILL_HINTS = {
    "beige": "Classic Challenge: pure platforming, no skill!",
    "green": "Skill: press X to Dash through enemies!",
    "pink": "Skill: press Jump again in mid-air!",
    "purple": "Skill: press C to slow down time!",
}

class Game(GameplayMixin, GameUI):
    # State constants
    S_MENU = "menu"
    S_CHARSELECT = "charselect"
    S_PLAYING = "playing"
    S_PAUSED = "paused"
    S_LEVEL_COMPLETE = "level_complete"
    S_GAME_OVER = "game_over"
    S_VICTORY = "victory"
    S_CONTROLS = "controls"
    S_LEVEL_SELECT = "level_select"

    def __init__(self, progress_path: str | None = None):
        pygame.init()
        assets.init_audio()
        self.screen = pygame.display.set_mode((SCREEN_WIDTH, SCREEN_HEIGHT))
        pygame.display.set_caption(TITLE)
        self.clock = pygame.time.Clock()

        project_root = os.path.dirname(os.path.dirname(__file__))
        self.progress = ProgressionStore(
            progress_path or os.path.join(project_root, "save.json"), len(LEVELS)
        )
        settings = self.progress.data["settings"]
        self.muted = bool(settings.get("muted", False))
        self.music_enabled = bool(settings.get("music_enabled", True))
        self.sfx_enabled = bool(settings.get("sfx_enabled", True))
        self.music_volume = float(settings.get("music_volume", 1.0))
        self.sfx_volume = float(settings.get("sfx_volume", 1.0))
        self.keybinds = dict(settings.get("keybinds", {}))
        self.show_tutorial = bool(settings.get("tutorial_hints", True))
        self.screen_shake = bool(settings.get("screen_shake", True))
        assets.set_music_volume(self.music_volume)
        assets.set_sfx_volume(self.sfx_volume)
        self.difficulty = self._normalise_difficulty(
            settings.get("difficulty", "normal")
        )
        self.state = self.S_MENU
        self.state_timer = 0
        self.frame_count = 0
        self._accumulator = 0.0
        self.game_over_reason = ""
        self._event_listeners: dict[str, list] = {}

        # Game data
        self.character_color = "beige"
        self.current_level = 0
        self.total_score = 0
        self.total_time = 0.0
        self.level_time = 0.0
        stored_high = int(self.progress.data.get("high_score", 0))
        legacy_high = self._load_high_score()
        self.high_score = max(stored_high, legacy_high)
        self.new_high_score = False
        self.progress.data["high_score"] = self.high_score
        if legacy_high > stored_high:
            # Persist migrated legacy score immediately.
            self.progress.save()

        # Level objects
        self.tilemap: TileMap | None = None
        self.player: Player | None = None
        self.camera: Camera | None = None
        self.particles = ParticleSystem()

        # Menu
        self.menu_index = 0
        self.char_index = 0
        self.menu_items = []
        self._sync_menu_items()
        self.level_select_index = 0

        # Transition
        self.transition_alpha = 0
        self.transition_dir = 0  # 0=none, 1=fading out, -1=fading in

        # Fonts
        self.font_big = assets.get_font(56, bold=True)
        self.font_med = assets.get_font(32, bold=True)
        self.font_small = assets.get_font(20)
        self.font_tiny = assets.get_font(16)

        # Cached surfaces
        self._sky_cache: dict[str, pygame.Surface] = {}
        self._menu_bg: pygame.Surface | None = None
        self._bg_scaled_cache: dict[str, pygame.Surface] = {}
        self._bg_opaque_cache: dict[str, bool] = {}
        self._menu_tint_bg: pygame.Surface | None = None
        self._menu_layer: pygame.Surface | None = None
        self._menu_layer_key: tuple | None = None
        self._paused_frame: pygame.Surface | None = None
        self._overlay_cache: dict[tuple, pygame.Surface] = {}
        self._text_cache: dict[tuple, pygame.Surface] = {}
        self._hud_msg_cache: dict[tuple, pygame.Surface] = {}
        self._hud_icons: dict[str, pygame.Surface] | None = None
        self._toast_cache: dict[str, pygame.Surface] = {}

        # Key/lock HUD
        self.show_key_msg = 0
        # "The Guardian seals the door" message timer
        self.door_sealed_msg = 0

        # Slow-mo skill timer
        self.slow_mo_timer = 0
        self.fire_patches: list[FirePatch] = []

        # Tutorial hints (Level 1). The "skill" entry is resolved against the
        # chosen character in start_level() (Beige shows Classic Challenge).
        self._tutorial_hint_specs = [
            (2, "Arrow Keys / WASD: Move    Space: Jump"),
            (11, "Hold Jump for higher jumps!"),
            (28, "skill"),  # just before the first charge crystal (col 32)
            (42, "Stomp enemies from above!"),
            (54, "Find the Key to open the Lock!"),
            (69, "Reach the Door to complete the level!"),
        ]
        self._tutorial_hints: list[dict] = []
        self.active_tutorial_hint = None
        self.tutorial_hint_timer = 0
        self._star_hint_shown = False
        self.achievement_toasts: list[dict] = []
        self.level_achievements_unlocked: list[dict] = []
        self._final_result: dict | None = None

    # ---- Utility ----
    def _normalise_difficulty(self, value) -> str:
        value = str(value).lower()
        return value if value in DIFFICULTY_CONFIG else "normal"

    def _difficulty_rules(self) -> dict:
        return DIFFICULTY_CONFIG.get(self.difficulty, DIFFICULTY_CONFIG["normal"])

    # ---- Settings / events ----
    def _action_keys(self, action: str) -> tuple[int, ...]:
        return action_keys(action, self.keybinds)

    def _save_settings(self):
        settings = self.progress.data["settings"]
        settings.update({
            "muted": self.muted,
            "music_enabled": self.music_enabled,
            "sfx_enabled": self.sfx_enabled,
            "music_volume": self.music_volume,
            "sfx_volume": self.sfx_volume,
            "tutorial_hints": self.show_tutorial,
            "screen_shake": self.screen_shake,
            "difficulty": self.difficulty,
            "keybinds": dict(self.keybinds),
        })
        self.progress.save()

    def set_screen_shake(self, enabled: bool):
        self.screen_shake = bool(enabled)
        if self.camera is not None:
            self.camera.shake_enabled = self.screen_shake
        self._save_settings()

    def set_tutorial_hints(self, enabled: bool):
        self.show_tutorial = bool(enabled)
        if not self.show_tutorial:
            self.active_tutorial_hint = None
            self.tutorial_hint_timer = 0
        self._save_settings()

    def toggle_mute(self):
        self.muted = not self.muted
        self._save_settings()
        if self.muted or not self.music_enabled or self.music_volume <= 0:
            assets.stop_music()
        elif self.state == self.S_VICTORY:
            assets.play_music("victory", muted=False)

    def set_music_enabled(self, enabled: bool):
        self.music_enabled = bool(enabled)
        self._save_settings()
        if not self.music_enabled or self.muted:
            assets.stop_music()
        elif self.state == self.S_VICTORY:
            assets.play_music("victory", muted=False)

    def set_sfx_enabled(self, enabled: bool):
        self.sfx_enabled = bool(enabled)
        self._save_settings()

    def set_music_volume(self, volume: float):
        self.music_volume = round(max(0.0, min(1.0, float(volume))), 3)
        assets.set_music_volume(self.music_volume)
        self._save_settings()

    def set_sfx_volume(self, volume: float):
        self.sfx_volume = round(max(0.0, min(1.0, float(volume))), 3)
        assets.set_sfx_volume(self.sfx_volume)
        self._save_settings()

    def rebind_key(self, action: str, key: int):
        if action not in KEYBIND_ACTIONS:
            raise KeyError(f"unknown action: {action}")
        if isinstance(key, bool) or not isinstance(key, int) or not (0 <= key <= 1024):
            raise ValueError(f"invalid key code: {key}")
        self.keybinds[action] = key
        self._save_settings()

    def reset_keybinds(self):
        self.keybinds.clear()
        self._save_settings()

    def register_event_listener(self, event_name: str, callback):
        """Register a callback(payload_dict) for a gameplay event."""
        self._event_listeners.setdefault(event_name, []).append(callback)

    def _emit_event(self, event_name: str, **payload):
        listeners = self._event_listeners.get(event_name)
        if not listeners:
            return
        for callback in tuple(listeners):
            callback(payload)

    def play_sound(self, name: str):
        if self.muted or not self.sfx_enabled or self.sfx_volume <= 0:
            return
        snd = assets.get_sound(name)
        if snd:
            snd.set_volume(self.sfx_volume)
            snd.play()

    def _load_high_score(self) -> int:
        try:
            with open(LEGACY_HIGH_SCORE_PATH, "r", encoding="utf-8") as f:
                return max(0, int(f.read().strip()))
        except (FileNotFoundError, ValueError, OSError):
            return 0

    def _save_high_score(self):
        self.progress.data["high_score"] = max(
            int(self.progress.data.get("high_score", 0)), self.high_score
        )
        self.progress.save()

    def _unlock_achievement(self, achievement_id: str):
        record = self.progress.unlock_achievement(achievement_id)
        if not record:
            return None
        self.level_achievements_unlocked.append(record)
        self.achievement_toasts.append({"record": record, "timer": 240})
        self.play_sound("sfx_gem")
        return record

    def _evaluate_completion_achievements(self):
        if self.current_level == len(LEVELS) - 1 and self.character_color == "beige":
            self._unlock_achievement("beige_final")
        if self.current_level == len(LEVELS) - 1 and self.difficulty == "hard":
            self._unlock_achievement("hard_victory")
        if self.current_level == 3 and getattr(self, "level_hearts_collected", 0) == 0:
            self._unlock_achievement("lava_purity")

        completed_characters = set()
        for record in self.progress.data.get("levels", {}).values():
            completed_characters.update(record.get("characters", []))
        if set(CHARACTERS).issubset(completed_characters):
            self._unlock_achievement("all_characters")

        if all(
            self.progress.level_record(i).get("badges", {}).get("exploration", False)
            for i in range(len(LEVELS))
        ):
            self._unlock_achievement("full_explorer")

    def _update_achievement_toasts(self):
        for toast in self.achievement_toasts:
            toast["timer"] -= 1
        self.achievement_toasts = [
            toast for toast in self.achievement_toasts if toast["timer"] > 0
        ]

    # ---- Level management ----
    def start_level(self, level_idx: int):
        assets.stop_music()
        self.game_over_reason = ""
        self._final_result = None
        self.current_level = level_idx
        level_data = LEVELS[level_idx]
        self.tilemap = TileMap(level_data)
        # Pre-warm scaled backgrounds + sky gradient during the level transition
        # so the first gameplay frames do not stall on smoothscale/raster work.
        theme = LEVEL_THEMES.get(self.tilemap.theme, LEVEL_THEMES["grass"])
        for bg_name in (theme.get("bg_far"), theme.get("bg_image")):
            if bg_name:
                self._get_scaled_bg(bg_name)
        self._ensure_sky_cache(self.tilemap.theme)
        # Pre-warm animated tile + HUD sprites too, so first-frame drawing is smooth.
        for spr in (
            "spring", "spring_out", "spikes", "lava", "lava_top",
            "water", "water_top", "torch_on_a", "torch_on_b",
            "flag_yellow_a", "flag_yellow_b",
        ):
            assets.get_tile_scaled(spr, TILE_SIZE)
        assets.get_tile_scaled("hud_heart", 32)
        assets.get_tile_scaled("hud_heart_empty", 32)
        assets.get_tile_scaled("hud_coin", 28)
        assets.get_tile_scaled("hud_key_yellow", 28)
        assets.preload_sounds()
        self._apply_difficulty_to_level()
        self.particles = ParticleSystem()

        # Reset stomp combo for the new level
        self._stomp_combo = 0
        self._stomp_combo_timer = 0
        self._dash_kill_streak = 0
        self._skill_ready_frame = -1

        # Reset slow-mo
        self.slow_mo_timer = 0
        self.fire_patches = []

        # Rebuild tutorial hints (skill hint depends on the character)
        self._build_tutorial_hints()

        # Preserve lives across levels
        initial_lives = int(self._difficulty_rules().get("initial_lives", STARTING_LIVES))
        prev_lives = self.player.lives if self.player else initial_lives

        px, py = self.tilemap.player_start
        self.player = Player(px, py, self.character_color)
        self.player.health = STARTING_HEALTH
        self.player.lives = initial_lives if level_idx == 0 else max(1, min(prev_lives, initial_lives))
        self.player.score = self.total_score

        self.camera = Camera(self.tilemap.pixel_w, self.tilemap.pixel_h)
        self.camera.shake_enabled = self.screen_shake
        self.camera.x = max(0, px - SCREEN_WIDTH / 2)
        self.camera.y = max(0, py - SCREEN_HEIGHT / 2)

        self.level_time = 0.0
        self.level_deaths = 0
        self.level_enemies_defeated = 0
        self.level_skill_uses = 0
        self.level_hearts_collected = 0
        self.level_target_time = float(level_data["time_limit"])
        self.level_achievements_unlocked = []
        self._level_result = None
        self.state = self.S_PLAYING
        self.state_timer = 0
        self._paused_frame = None

    def _apply_difficulty_to_level(self):
        """Apply parameter-only difficulty tuning to the freshly built map."""
        rules = self._difficulty_rules()
        enemy_mult = float(rules.get("enemy_speed_mult", 1.0))
        platform_mult = float(rules.get("platform_speed_mult", 1.0))
        self.tilemap.conveyor_speed_mult = float(rules.get("conveyor_speed_mult", 1.0))

        for enemy in self.tilemap.enemies:
            enemy.base_speed *= enemy_mult
            if enemy.vx:
                enemy.vx *= enemy_mult
        for platform in self.tilemap.moving_platforms:
            platform.speed *= platform_mult

        if rules.get("checkpoint_mode") == "major" and len(self.tilemap.flag_positions) > 1:
            flags = sorted(self.tilemap.flag_positions)
            self.tilemap.flag_positions = [flags[0], flags[-1]]

    def _build_tutorial_hints(self):
        """Resolve per-character hint text and reset the one-shot flags."""
        self._tutorial_hints = []
        for x_tiles, text in self._tutorial_hint_specs:
            if text == "skill":
                text = SKILL_HINTS.get(self.character_color, SKILL_HINTS["beige"])
            self._tutorial_hints.append(
                {"x": x_tiles * TILE_SIZE, "text": text, "shown": False}
            )
        self.active_tutorial_hint = None
        self.tutorial_hint_timer = 0

    def _show_hint(self, text: str, duration: int = 210):
        """Display a transient rule hint (respects the tutorial setting)."""
        if not self.show_tutorial:
            return
        self.active_tutorial_hint = text
        self.tutorial_hint_timer = duration

    def respawn_player(self):
        if self.tilemap.checkpoint:
            px, py = self.tilemap.checkpoint
        else:
            px, py = self.tilemap.player_start
        self.player.reset(px, py)
        # A failed attempt resets the guardian fight
        if self.tilemap.boss:
            self.tilemap.boss.reset()
        self.fire_patches = []
        self.player.health = STARTING_HEALTH
        self.camera.x = max(0, px - SCREEN_WIDTH / 2)
        self.camera.y = max(0, py - SCREEN_HEIGHT / 2)
        # Reset stomp combo on respawn
        self._stomp_combo = 0
        self._stomp_combo_timer = 0
        self._dash_kill_streak = 0

    def player_died(self):
        self.level_deaths += 1
        self.player.lives -= 1
        if self.player.lives <= 0:
            self.state = self.S_GAME_OVER
            self.state_timer = 0
            if self.total_score > self.high_score:
                self.high_score = self.total_score
                self._save_high_score()
        else:
            self.respawn_player()

    def complete_level(self):
        previous_high_score = self.high_score
        target_time = max(1.0, self.level_target_time)
        time_bonus = max(0, int(500 * (1.0 - self.level_time / target_time)))
        self.total_score = self.player.score
        self.total_score += time_bonus
        self.total_time += self.level_time
        total_items = len(self.tilemap.collectibles)
        collected_items = sum(1 for item in self.tilemap.collectibles if item.collected)
        collection_ratio = collected_items / total_items if total_items else 1.0
        badges = {
            "complete": True,
            "exploration": collection_ratio >= 1.0,
            "skill": self.level_time <= target_time and self.level_deaths == 0,
        }
        stars = sum(badges.values())
        self._time_bonus = time_bonus
        self._level_result = {
            "name": self.tilemap.name,
            "time": self.level_time,
            "target_time": target_time,
            "score": self.player.score + time_bonus,
            "total_score": self.total_score,
            "collected": collected_items,
            "total_items": total_items,
            "collection_ratio": collection_ratio,
            "enemies_defeated": self.level_enemies_defeated,
            "total_enemies": len(self.tilemap.enemies),
            "deaths": self.level_deaths,
            "stars": stars,
            "badges": badges,
            "character": self.character_color,
            "difficulty": self.difficulty,
            "achievements": [],
        }
        self.progress.record_level(self.current_level, self._level_result)
        self._evaluate_completion_achievements()
        self._level_result["achievements"] = list(self.level_achievements_unlocked)
        self.high_score = max(self.high_score, int(self.progress.data["high_score"]))
        self.new_high_score = self.total_score > previous_high_score

        if self.current_level + 1 >= len(LEVELS):
            self._final_result = dict(self._level_result)
            self.state = self.S_VICTORY
            self.state_timer = 0
            if self.total_score > self.high_score:
                self.high_score = self.total_score
                self._save_high_score()
            music_muted = (
                self.muted or not self.music_enabled or self.music_volume <= 0
            )
            assets.play_music("victory", muted=music_muted)
        else:
            self.state = self.S_LEVEL_COMPLETE
            self.state_timer = 0
        self._on_level_completed(self._level_result)

    # ---- Main loop (fixed 60 Hz simulation, render-rate independent) ----
    def _fixed_step(self):
        """Advance exactly one simulation tick (60 Hz). Paused freezes all timers."""
        if self.state == self.S_PAUSED:
            return
        self.frame_count += 1
        self.state_timer += 1
        self._update()

    def _advance_time(self, dt: float) -> int:
        """Feed elapsed seconds into the accumulator and run fixed steps.

        Returns the number of simulation steps executed. A backlog larger than
        ``MAX_FIXED_STEPS`` is dropped instead of spiralling.
        """
        if not math.isfinite(dt) or dt <= 0:
            return 0
        self._accumulator += min(float(dt), MAX_FIXED_STEPS * FIXED_DT)
        steps = 0
        while self._accumulator >= FIXED_DT and steps < MAX_FIXED_STEPS:
            self._accumulator -= FIXED_DT
            self._fixed_step()
            steps += 1
        if self._accumulator >= FIXED_DT:
            self._accumulator = 0.0
        return steps

    def run(self):
        running = True
        while running:
            dt = self.clock.tick(FPS) / 1000.0

            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    running = False
                elif event.type == pygame.KEYDOWN:
                    if event.key in self._action_keys("mute"):
                        self.toggle_mute()
                    else:
                        self._handle_keydown(event.key)

            self._advance_time(dt)
            self._draw()
            pygame.display.flip()

        pygame.quit()

