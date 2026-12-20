"""GameUI mixin: surface caches, menu/overlay input handling and all rendering."""

from __future__ import annotations

import logging
import math
import os
import random

import pygame

from . import assets
from .constants import (
    TILE_SIZE,
    SCREEN_WIDTH,
    SCREEN_HEIGHT,
    TITLE,
    LEVEL_THEMES,
    CHARACTERS,
    DIFFICULTY_CONFIG,
    DIFFICULTY_ORDER,
    MAX_HEALTH,
    SKILL_DASH,
    SKILL_DOUBLE_JUMP,
    SKILL_SLOW_MO,
    CHARACTER_SKILLS,
    WHITE,
    BLACK,
    GRAY,
    LIGHT_GRAY,
    RED,
    GREEN,
    BLUE,
    YELLOW,
    GOLD,
    PURPLE,
    PINK,
    ORANGE,
    DARK_GRAY,
)
from .entities import Camera
from .levels import LEVELS

logger = logging.getLogger(__name__)


def _debug_mode() -> bool:
    return os.environ.get("ZENO_DEBUG", "").strip().lower() in {"1", "true", "yes", "on"}


_SPECIAL_KEY_LABELS = {
    pygame.K_LEFT: "Left",
    pygame.K_RIGHT: "Right",
    pygame.K_UP: "Up",
    pygame.K_DOWN: "Down",
    pygame.K_SPACE: "Space",
    pygame.K_ESCAPE: "ESC",
    pygame.K_RETURN: "Enter",
    pygame.K_TAB: "Tab",
    pygame.K_BACKSPACE: "Backspace",
    pygame.K_LSHIFT: "LShift",
    pygame.K_RSHIFT: "RShift",
}


def _key_label(code: int) -> str:
    code = int(code)
    special = _SPECIAL_KEY_LABELS.get(code)
    if special:
        return special
    name = pygame.key.name(code)
    if not name:
        return f"Key {code}"
    return name.upper() if len(name) == 1 else name.title()


class GameUI:
    def _sync_menu_items(self):
        label = self._difficulty_rules().get("label", self.difficulty.title())
        self.menu_items = [
            "Start Game",
            "Select Character",
            "Controls",
            "Level Select",
            f"Difficulty: {label}",
            "Quit",
        ]
        self.menu_index = min(getattr(self, "menu_index", 0), len(self.menu_items) - 1)

    def _cycle_difficulty(self):
        idx = DIFFICULTY_ORDER.index(self.difficulty)
        self.difficulty = DIFFICULTY_ORDER[(idx + 1) % len(DIFFICULTY_ORDER)]
        self.progress.data["settings"]["difficulty"] = self.difficulty
        self.progress.save()
        self._sync_menu_items()

    def _get_menu_bg(self) -> pygame.Surface:
        """Cached dark gradient background for menu screens."""
        if self._menu_bg is None:
            surf = pygame.Surface((SCREEN_WIDTH, SCREEN_HEIGHT))
            for i in range(SCREEN_HEIGHT):
                t = i / SCREEN_HEIGHT
                r = int(30 + (60 - 30) * t)
                g = int(25 + (45 - 25) * t)
                b = int(50 + (90 - 50) * t)
                pygame.draw.line(surf, (r, g, b), (0, i), (SCREEN_WIDTH, i))
            self._menu_bg = surf
        return self._menu_bg

    def _get_scaled_bg(self, name: str) -> pygame.Surface:
        """Cached scaled background image for parallax."""
        scaled = self._bg_scaled_cache.get(name)
        if scaled is None:
            bg_surf = assets.get_background(name)
            scaled = pygame.transform.smoothscale(bg_surf, (SCREEN_WIDTH, SCREEN_HEIGHT))
            # Opaque layers blit much faster (and use 25% less memory) as RGB.
            if self._bg_is_opaque(name):
                scaled = scaled.convert()
            self._bg_scaled_cache[name] = scaled
        return scaled

    def _bg_is_opaque(self, name: str) -> bool:
        """True when a background image has no transparent pixels (cached)."""
        opaque = self._bg_opaque_cache.get(name)
        if opaque is None:
            surf = assets.get_background(name)
            mask = pygame.mask.from_surface(surf)
            opaque = mask.count() >= surf.get_width() * surf.get_height()
            self._bg_opaque_cache[name] = opaque
        return opaque

    def _get_menu_tint_bg(self) -> pygame.Surface:
        """Pre-composited menu backdrop (gradient + tinted trees) — one blit per frame."""
        if self._menu_tint_bg is None:
            bg = self._get_menu_bg().copy().convert()
            tree = self._get_scaled_bg("background_color_trees").convert_alpha()
            tree.set_alpha(60)
            bg.blit(tree, (0, 0))
            self._menu_tint_bg = bg
        return self._menu_tint_bg

    def _get_overlay(self, key: tuple, size: tuple[int, int], color) -> pygame.Surface:
        """Reusable solid-colour overlay surface (caller sets alpha before blitting)."""
        surf = self._overlay_cache.get(key)
        if surf is None:
            w, h = size
            if len(color) == 4 and color[3] < 255:
                surf = pygame.Surface((w, h), pygame.SRCALPHA)
                surf.fill(color)
            else:
                surf = pygame.Surface((w, h)).convert()
                surf.fill(color[:3])
            self._overlay_cache[key] = surf
        return surf

    def _text(self, font, text: str, color) -> pygame.Surface:
        """Render and cache fixed text so static labels are not re-rasterised per frame."""
        key = (id(font), text, color)
        surf = self._text_cache.get(key)
        if surf is None:
            if len(self._text_cache) >= 512:
                self._text_cache.clear()
            surf = font.render(text, True, color)
            self._text_cache[key] = surf
        return surf

    def _hud_msg_surface(self, font, text: str, color) -> pygame.Surface:
        """Cached HUD message surface (callers may tweak alpha freely)."""
        key = (id(font), text, color)
        cache = self._hud_msg_cache
        surf = cache.get(key)
        if surf is None:
            if len(cache) >= 64:
                cache.clear()
            surf = font.render(text, True, color)
            cache[key] = surf
        return surf

    def _toast_surface(self, record: dict) -> pygame.Surface:
        """Cached achievement toast banner (alpha is applied by the caller)."""
        name = record["name"]
        surf = self._toast_cache.get(name)
        if surf is None:
            surf = pygame.Surface((310, 54), pygame.SRCALPHA)
            surf.fill((20, 18, 32, 230))
            pygame.draw.rect(surf, (255, 200, 40, 230), surf.get_rect(), 2, border_radius=6)
            title = self.font_tiny.render("ACHIEVEMENT UNLOCKED", True, GOLD)
            label = self.font_small.render(name, True, WHITE)
            surf.blit(title, (12, 8))
            surf.blit(label, (12, 26))
            self._toast_cache[name] = surf
        return surf

    # ---- Input ----
    def _handle_keydown(self, key: int):
        if self.state == self.S_MENU:
            if key in (pygame.K_UP, pygame.K_w):
                self.menu_index = (self.menu_index - 1) % len(self.menu_items)
                self.play_sound("sfx_select")
            elif key in (pygame.K_DOWN, pygame.K_s):
                self.menu_index = (self.menu_index + 1) % len(self.menu_items)
                self.play_sound("sfx_select")
            elif key in (pygame.K_RETURN, pygame.K_SPACE):
                self._menu_action()
            elif key == pygame.K_ESCAPE:
                pygame.event.post(pygame.event.Event(pygame.QUIT))

        elif self.state == self.S_CONTROLS:
            if key in (pygame.K_ESCAPE, pygame.K_RETURN, pygame.K_SPACE):
                self.state = self.S_MENU
            elif key == pygame.K_t:
                # Accessibility: tutorial hints can be turned off
                self.set_tutorial_hints(not self.show_tutorial)
                self.play_sound("sfx_select")

        elif self.state == self.S_CHARSELECT:
            if key in (pygame.K_LEFT, pygame.K_a):
                self.char_index = (self.char_index - 1) % len(CHARACTERS)
                self.play_sound("sfx_select")
            elif key in (pygame.K_RIGHT, pygame.K_d):
                self.char_index = (self.char_index + 1) % len(CHARACTERS)
                self.play_sound("sfx_select")
            elif key in (pygame.K_RETURN, pygame.K_SPACE):
                self.character_color = CHARACTERS[self.char_index]
                self.state = self.S_MENU
                self.play_sound("sfx_gem")
            elif key == pygame.K_ESCAPE:
                self.state = self.S_MENU

        elif self.state == self.S_LEVEL_SELECT:
            unlocked = int(self.progress.data.get("unlocked_level", 0))
            if key in (pygame.K_LEFT, pygame.K_a):
                self.level_select_index = max(0, self.level_select_index - 1)
                self.play_sound("sfx_select")
            elif key in (pygame.K_RIGHT, pygame.K_d):
                self.level_select_index = min(
                    min(unlocked, len(LEVELS) - 1), self.level_select_index + 1
                )
                self.play_sound("sfx_select")
            elif key in (pygame.K_RETURN, pygame.K_SPACE):
                if self.level_select_index <= unlocked:
                    self.total_score = 0
                    self.total_time = 0
                    self.player = None
                    self.start_level(self.level_select_index)
                    self.play_sound("sfx_gem")
            elif key == pygame.K_ESCAPE:
                self.state = self.S_MENU

        elif self.state == self.S_PLAYING:
            if key in self._action_keys("jump"):
                self.player.try_jump(self.tilemap, self.play_sound)
            elif key in self._action_keys("dash"):
                activated = self.player.try_skill(
                    self, self.tilemap, self.tilemap.enemies,
                    self.particles, self.play_sound,
                )
                if activated:
                    self.level_skill_uses += 1
            elif key in self._action_keys("slow"):
                activated = self.player.try_skill(
                    self, self.tilemap, self.tilemap.enemies,
                    self.particles, self.play_sound,
                )
                if activated:
                    self.level_skill_uses += 1
            elif key in self._action_keys("pause"):
                self.state = self.S_PAUSED
                self.state_timer = 0
                self._paused_frame = None

        elif self.state == self.S_PAUSED:
            if key in self._action_keys("pause") or key == pygame.K_p:
                self.state = self.S_PLAYING
            elif key == pygame.K_r:
                self.start_level(self.current_level)
            elif key == pygame.K_q:
                self.state = self.S_MENU
                self.state_timer = 0

        elif self.state == self.S_LEVEL_COMPLETE:
            if key in (pygame.K_RETURN, pygame.K_SPACE):
                self.start_level(self.current_level + 1)
            elif key == pygame.K_ESCAPE:
                self.state = self.S_MENU

        elif self.state == self.S_GAME_OVER:
            if key in (pygame.K_RETURN, pygame.K_SPACE):
                self.total_score = 0
                self.total_time = 0
                self.start_level(0)
            elif key == pygame.K_ESCAPE:
                self.state = self.S_MENU
                self.total_score = 0

        elif self.state == self.S_VICTORY:
            if key in (pygame.K_RETURN, pygame.K_SPACE, pygame.K_ESCAPE):
                assets.stop_music()
                self.state = self.S_MENU
                self.total_score = 0
                self.total_time = 0

    def _menu_action(self):
        action = self.menu_items[self.menu_index]
        self.play_sound("sfx_gem")
        if action == "Start Game":
            self.total_score = 0
            self.total_time = 0
            self.start_level(0)
        elif action == "Select Character":
            self.state = self.S_CHARSELECT
        elif action == "Controls":
            self.state = self.S_CONTROLS
        elif action == "Level Select":
            self.level_select_index = min(
                self.level_select_index,
                int(self.progress.data.get("unlocked_level", 0)),
            )
            self.state = self.S_LEVEL_SELECT
        elif action.startswith("Difficulty:"):
            self._cycle_difficulty()
            self.play_sound("sfx_select")
        elif action == "Quit":
            pygame.event.post(pygame.event.Event(pygame.QUIT))

    def _draw(self):
        if self.state == self.S_MENU:
            self._draw_menu()
        elif self.state == self.S_CHARSELECT:
            self._draw_charselect()
        elif self.state == self.S_LEVEL_SELECT:
            self._draw_level_select()
        elif self.state == self.S_CONTROLS:
            self._draw_controls()
        elif self.state == self.S_PLAYING:
            self.camera.begin_draw()
            self._draw_playing()
        elif self.state == self.S_PAUSED:
            cached = getattr(self, "_paused_frame", None)
            if cached is None:
                self.camera.begin_draw()
                self._draw_playing()
                self._draw_paused_overlay()
                cached = pygame.Surface((SCREEN_WIDTH, SCREEN_HEIGHT)).convert()
                cached.blit(self.screen, (0, 0))
                self._paused_frame = cached
            else:
                self.screen.blit(cached, (0, 0))
        elif self.state == self.S_LEVEL_COMPLETE:
            self.camera.begin_draw()
            self._draw_playing()
            self._draw_level_complete()
        elif self.state == self.S_GAME_OVER:
            self._draw_game_over()
        elif self.state == self.S_VICTORY:
            self._draw_victory()
        if self.achievement_toasts:
            self._draw_achievement_toasts()

    def _ensure_sky_cache(self, theme_name: str) -> pygame.Surface:
        """Return the cached vertical sky gradient for a level theme."""
        cache_key = f"sky:{theme_name}"
        surf = self._sky_cache.get(cache_key)
        if surf is None:
            theme = LEVEL_THEMES.get(theme_name, LEVEL_THEMES["grass"])
            surf = pygame.Surface((SCREEN_WIDTH, SCREEN_HEIGHT)).convert()
            top = theme["sky_top"]
            bot = theme["sky_bot"]
            for i in range(SCREEN_HEIGHT):
                t = i / SCREEN_HEIGHT
                r = int(top[0] + (bot[0] - top[0]) * t)
                g = int(top[1] + (bot[1] - top[1]) * t)
                b = int(top[2] + (bot[2] - top[2]) * t)
                pygame.draw.line(surf, (r, g, b), (0, i), (SCREEN_WIDTH, i))
            self._sky_cache[cache_key] = surf
        return surf

    def _safe_draw_bg_layer(self, name: str, ox: float):
        """Blit one parallax layer, logging/recovering from rendering errors."""
        try:
            self._blit_parallax(self._get_scaled_bg(name), ox)
        except (pygame.error, OSError, ValueError) as exc:
            if _debug_mode():
                raise
            logged = getattr(self, "_bg_error_logged", None)
            if logged is None:
                logged = set()
                self._bg_error_logged = logged
            key = (name, type(exc).__name__, str(exc))
            if key not in logged:
                logged.add(key)
                logger.warning("Background layer %r failed to draw: %s", name, exc)

    def _draw_background(self, cam: Camera):
        """Draw sky gradient + parallax background images."""
        theme = LEVEL_THEMES.get(self.tilemap.theme, LEVEL_THEMES["grass"])

        bg_far_name = theme.get("bg_far")
        bg_near_name = theme.get("bg_image")

        # Opaque full-screen layers fully cover anything drawn beneath them.
        # Skipping hidden layers removes redundant full-screen blits without
        # changing the visible result.
        near_opaque = bool(bg_near_name) and self._bg_is_opaque(bg_near_name)
        far_opaque = bool(bg_far_name) and self._bg_is_opaque(bg_far_name)

        if not near_opaque and not far_opaque:
            self.screen.blit(self._ensure_sky_cache(self.tilemap.theme), (0, 0))

        # Far background (parallax 0.3) — skipped when an opaque near layer
        # completely hides it.
        if bg_far_name and not near_opaque:
            self._safe_draw_bg_layer(bg_far_name, -cam.x * 0.3 % SCREEN_WIDTH)

        # Near background (parallax 0.6)
        if bg_near_name:
            self._safe_draw_bg_layer(bg_near_name, -cam.x * 0.6 % SCREEN_WIDTH)

    def _blit_parallax(self, bg_scaled: pygame.Surface, ox: float):
        """Blit a horizontally wrapped background, copying only visible pixels."""
        x = int(ox)
        if x == 0:
            self.screen.blit(bg_scaled, (0, 0))
            return
        w = SCREEN_WIDTH
        h = SCREEN_HEIGHT
        # Right piece: source [0, w-x) -> dest x
        self.screen.blit(bg_scaled, (x, 0), (0, 0, w - x, h))
        # Left piece: source [w-x, w) -> dest 0
        self.screen.blit(bg_scaled, (0, 0), (w - x, 0, x, h))

    def _draw_playing(self):
        self._draw_background(self.camera)

        # Static tiles
        self.tilemap.draw_static(self.screen, self.camera)

        # Animated tiles
        self.tilemap.draw_animated(self.screen, self.camera, self.frame_count)

        # Moving platforms
        for mp in self.tilemap.moving_platforms:
            mp.draw(self.screen, self.camera)

        # Collectibles (skip those fully off-screen)
        ox, oy = self.camera.offset
        for item in self.tilemap.collectibles:
            if item.collected:
                continue
            sx = item.x - ox
            sy = item.draw_y - oy
            if sx > SCREEN_WIDTH or sx + item.size < 0 or sy > SCREEN_HEIGHT or sy + item.size < 0:
                continue
            item.draw(self.screen, self.camera)

        # Enemies
        for enemy in self.tilemap.enemies:
            if enemy.x - ox > SCREEN_WIDTH + 64 or enemy.x + enemy.size - ox < -64:
                continue
            if enemy.y - oy > SCREEN_HEIGHT + 64 or enemy.y + enemy.size - oy < -64:
                continue
            enemy.draw(self.screen, self.camera)

        # Block guardian (and its shockwaves)
        if self.tilemap.boss:
            self.tilemap.boss.draw(self.screen, self.camera, self.frame_count)

        for patch in self.fire_patches:
            patch.draw(self.screen, self.camera, self.frame_count)

        # Player
        self.player.draw(self.screen, self.camera)

        # Particles
        self.particles.draw(self.screen, self.camera)

        # HUD
        self._draw_hud()

        # Level intro overlay (first 120 frames)
        if self.state_timer < 120:
            alpha = 255
            if self.state_timer < 15:
                alpha = int(255 * self.state_timer / 15)
            elif self.state_timer > 90:
                alpha = int(255 * (120 - self.state_timer) / 30)
            intro = self._text(
                self.font_big, f"Level {self.current_level + 1}", WHITE
            )
            name = self._text(self.font_med, self.tilemap.name, GOLD)
            if alpha < 255:
                intro.set_alpha(alpha)
                name.set_alpha(alpha)
            self.screen.blit(intro, intro.get_rect(center=(SCREEN_WIDTH // 2, SCREEN_HEIGHT // 2 - 30)))
            self.screen.blit(name, name.get_rect(center=(SCREEN_WIDTH // 2, SCREEN_HEIGHT // 2 + 20)))
            if alpha < 255:
                intro.set_alpha(255)
                name.set_alpha(255)

    def _draw_hud(self):
        icons = self._hud_icons
        if icons is None:
            icons = {
                "heart": assets.get_tile_scaled("hud_heart", 32),
                "heart_empty": assets.get_tile_scaled("hud_heart_empty", 32),
                "coin": assets.get_tile_scaled("hud_coin", 28),
                "key": assets.get_tile_scaled("hud_key_yellow", 28),
            }
            self._hud_icons = icons
        # Hearts
        heart_full = icons["heart"]
        heart_empty = icons["heart_empty"]
        player_max_hp = self.player.max_health
        for i in range(player_max_hp):
            x = 15 + i * 34
            y = 12
            img = heart_full if i < self.player.health else heart_empty
            self.screen.blit(img, (x, y))

        # Lives
        lives_text = self._text(self.font_small, f"x{self.player.lives}", WHITE)
        self.screen.blit(lives_text, (15 + player_max_hp * 34 + 5, 18))

        # Coins
        coin_icon = icons["coin"]
        self.screen.blit(coin_icon, (SCREEN_WIDTH // 2 - 50, 14))
        coin_text = self._text(self.font_med, f"{self.player.coins}", WHITE)
        self.screen.blit(coin_text, (SCREEN_WIDTH // 2 - 18, 14))

        # Score
        score_text = self._text(self.font_med, f"{self.player.score:06d}", WHITE)
        self.screen.blit(score_text, (SCREEN_WIDTH - score_text.get_width() - 15, 14))

        # Level name + timer
        level_text = self._text(
            self.font_small,
            f"Level {self.current_level + 1}: {self.tilemap.name}",
            WHITE,
        )
        self.screen.blit(level_text, (15, SCREEN_HEIGHT - 30))
        target = getattr(self, "level_target_time", 0)
        if self._difficulty_rules().get("countdown"):
            remaining = max(0.0, target - self.level_time)
            time_color = RED if remaining <= 10 else YELLOW
            timer_label = f"Hard: {remaining:.1f}s left"
        else:
            time_color = WHITE if self.level_time <= target else ORANGE
            timer_label = f"Time: {self.level_time:.1f}s / {target:.0f}s"
        time_text = self._text(self.font_small, timer_label, time_color)
        self.screen.blit(time_text, (SCREEN_WIDTH - time_text.get_width() - 15, SCREEN_HEIGHT - 30))

        # Key indicator
        if self.tilemap.has_key:
            key_icon = icons["key"]
            self.screen.blit(key_icon, (SCREEN_WIDTH // 2 + 40, 14))

        # Collectible progress
        total_items = len(self.tilemap.collectibles)
        collected_items = sum(1 for c in self.tilemap.collectibles if c.collected)
        if total_items > 0:
            progress_text = self._text(
                self.font_tiny,
                f"Items: {collected_items}/{total_items}",
                LIGHT_GRAY,
            )
            self.screen.blit(progress_text, (SCREEN_WIDTH // 2 + 80, 18))

        # Combo indicator
        combo = getattr(self, '_stomp_combo', 0)
        if combo > 1:
            combo_text = self._hud_msg_surface(
                self.font_med, f"COMBO x{combo}!", YELLOW)
            combo_timer = getattr(self, '_stomp_combo_timer', 0)
            alpha = min(255, combo_timer * 3)
            combo_text.set_alpha(alpha)
            combo_rect = combo_text.get_rect(center=(SCREEN_WIDTH // 2, 60))
            self.screen.blit(combo_text, combo_rect)
            # Combo window bar: shows how long the chain can still be extended.
            bar_w = 110
            bar_x = SCREEN_WIDTH // 2 - bar_w // 2
            bar_y = combo_rect.bottom + 2
            frac = max(0.0, min(1.0, combo_timer / 120))
            pygame.draw.rect(self.screen, DARK_GRAY, (bar_x, bar_y, bar_w, 4))
            if frac > 0:
                pygame.draw.rect(
                    self.screen, YELLOW, (bar_x, bar_y, int(bar_w * frac), 4)
                )

        # Key collected message
        if self.show_key_msg > 0:
            alpha = min(255, self.show_key_msg * 4) if self.show_key_msg < 30 else 255
            msg = self._hud_msg_surface(
                self.font_med, "Key Collected! Locks Opened!", YELLOW)
            msg.set_alpha(alpha)
            rect = msg.get_rect(center=(SCREEN_WIDTH // 2, 80))
            self.screen.blit(msg, rect)

        # Guardian-sealed door message
        if self.door_sealed_msg > 0:
            alpha = min(255, self.door_sealed_msg * 4) if self.door_sealed_msg < 30 else 255
            msg = self._hud_msg_surface(
                self.font_med, "The Guardian seals the door!", RED)
            msg.set_alpha(alpha)
            rect = msg.get_rect(center=(SCREEN_WIDTH // 2, 80))
            self.screen.blit(msg, rect)

        # Mute indicator
        if self.muted:
            mute_text = self._text(self.font_tiny, "MUTED (M)", LIGHT_GRAY)
            self.screen.blit(mute_text, (SCREEN_WIDTH - mute_text.get_width() - 15, 50))

        # Skill cooldown indicator (bottom-left)
        skill_info = CHARACTER_SKILLS.get(self.player.color, {})
        skill_name = skill_info.get("name", "")
        if skill_name:
            max_cd = skill_info.get("cooldown", 0)
            if max_cd > 0:
                cd_frac = 1.0 - (self.player.skill_cooldown / max_cd) if max_cd > 0 else 1.0
                cd_color = GREEN if self.player.skill_cooldown == 0 else GRAY
                cd_label = (
                    f"{skill_name}: {'READY' if self.player.skill_cooldown == 0 else f'{self.player.skill_cooldown // 60 + 1}s'}"
                )
                cd_text = self._text(self.font_tiny, cd_label, cd_color)
                self.screen.blit(cd_text, (15, SCREEN_HEIGHT - 55))
                # Cooldown bar
                bar_w = 120
                bar_h = 6
                bar_x = 15
                bar_y = SCREEN_HEIGHT - 40
                pygame.draw.rect(self.screen, DARK_GRAY, (bar_x, bar_y, bar_w, bar_h))
                pygame.draw.rect(self.screen, cd_color, (bar_x, bar_y, int(bar_w * cd_frac), bar_h))
            else:
                # No-cooldown skill (double jump)
                dj_color = YELLOW if self.player.double_jumps_left > 0 else GRAY
                dj_label = f"{skill_name}: {'READY' if self.player.double_jumps_left > 0 else 'USED'}"
                dj_text = self._text(self.font_tiny, dj_label, dj_color)
                self.screen.blit(dj_text, (15, SCREEN_HEIGHT - 55))

        # Star invincibility timer
        if self.player.star_invincible > 0:
            star_text = self._text(
                self.font_small, f"STAR {self.player.star_invincible // 60 + 1}s", GOLD
            )
            self.screen.blit(star_text, (SCREEN_WIDTH // 2 - star_text.get_width() // 2, 50))

        # Slow-mo timer overlay
        if self.slow_mo_timer > 0:
            overlay = self._get_overlay(
                ("slowmo",), (SCREEN_WIDTH, SCREEN_HEIGHT), (160, 80, 220)
            )
            edge_alpha = min(40, self.slow_mo_timer)
            overlay.set_alpha(edge_alpha)
            self.screen.blit(overlay, (0, 0))
            sm_text = self._text(
                self.font_small, f"SLOW MO {self.slow_mo_timer // 60 + 1}s", PURPLE
            )
            self.screen.blit(sm_text, sm_text.get_rect(center=(SCREEN_WIDTH // 2, 75)))

        # Tutorial / rule hints (triggered in any level)
        if self.active_tutorial_hint:
            hint_text = self._hud_msg_surface(
                self.font_small, self.active_tutorial_hint, YELLOW)
            hint_text.set_alpha(min(220, self.tutorial_hint_timer * 5))
            self.screen.blit(
                hint_text,
                hint_text.get_rect(center=(SCREEN_WIDTH // 2, SCREEN_HEIGHT - 80)),
            )

    # ---- Menu screens ----
    def _draw_menu(self):
        # The menu is fully static between key presses: cache the composited
        # layer and blit it in one operation until its inputs change.
        key = (self.menu_index, tuple(self.menu_items),
               self.character_color, self.high_score)
        layer = self._menu_layer
        if layer is None or key != self._menu_layer_key:
            if layer is None:
                layer = pygame.Surface((SCREEN_WIDTH, SCREEN_HEIGHT)).convert()
                self._menu_layer = layer
            self._render_menu(layer)
            self._menu_layer_key = key
        self.screen.blit(layer, (0, 0))

    def _render_menu(self, target: pygame.Surface):
        # Cached gradient + pre-tinted decorative background (single blit)
        target.blit(self._get_menu_tint_bg(), (0, 0))

        # Title
        title = self._text(self.font_big, "ZENO'S ADVENTURE", GOLD)
        title_rect = title.get_rect(center=(SCREEN_WIDTH // 2, 130))
        # Shadow
        shadow = self._text(self.font_big, "ZENO'S ADVENTURE", BLACK)
        target.blit(shadow, (title_rect.x + 3, title_rect.y + 3))
        target.blit(title, title_rect)

        subtitle = self._text(self.font_small, "A Platformer Adventure", LIGHT_GRAY)
        target.blit(subtitle, subtitle.get_rect(center=(SCREEN_WIDTH // 2, 175)))

        # Menu items
        for i, item in enumerate(self.menu_items):
            y = 230 + i * 42
            color = YELLOW if i == self.menu_index else WHITE
            text = self._text(self.font_med, item, color)
            rect = text.get_rect(center=(SCREEN_WIDTH // 2, y))
            if i == self.menu_index:
                # Draw selection indicator
                arrow = self._text(self.font_med, ">", YELLOW)
                target.blit(arrow, (rect.x - 30, rect.y))
            target.blit(text, rect)

        # Character preview
        char_idle = assets.load_character_set(self.character_color, 0.8)["idle"][0]
        char_rect = char_idle.get_rect(center=(SCREEN_WIDTH // 2, SCREEN_HEIGHT - 90))
        target.blit(char_idle, char_rect)
        char_label = self._text(
            self.font_small, f"Character: {self.character_color.title()}", LIGHT_GRAY
        )
        target.blit(char_label, char_label.get_rect(center=(SCREEN_WIDTH // 2, SCREEN_HEIGHT - 45)))

        # High score
        if self.high_score > 0:
            hs_text = self._text(
                self.font_small, f"High Score: {self.high_score:06d}", GOLD
            )
            target.blit(hs_text, (15, SCREEN_HEIGHT - 30))

        # Instructions
        hint = self._text(self.font_tiny, "Arrow Keys/WASD: Navigate   Enter: Select   ESC: Quit", GRAY)
        target.blit(hint, hint.get_rect(center=(SCREEN_WIDTH // 2, SCREEN_HEIGHT - 15)))

    def _draw_charselect(self):
        # Cached background
        self.screen.blit(self._get_menu_bg(), (0, 0))

        title = self._text(self.font_big, "SELECT CHARACTER", GOLD)
        self.screen.blit(title, title.get_rect(center=(SCREEN_WIDTH // 2, 100)))

        # Show all characters with skill descriptions
        spacing = SCREEN_WIDTH // (len(CHARACTERS) + 1)
        for i, color in enumerate(CHARACTERS):
            x = spacing * (i + 1)
            y = SCREEN_HEIGHT // 2 - 20
            frames = assets.load_character_set(color, 1.0)
            sprite = frames["idle"][0]
            if i == self.char_index:
                # Highlight
                pygame.draw.rect(self.screen, YELLOW,
                                 (x - 96, y - 80, 192, 220), 3, border_radius=6)
                # Bounce effect
                y += math.sin(self.frame_count * 0.1) * 5
            self.screen.blit(sprite, sprite.get_rect(center=(x, y)))

            # Character name
            label = self._text(
                self.font_small, color.title(),
                WHITE if i != self.char_index else YELLOW,
            )
            self.screen.blit(label, label.get_rect(center=(x, y + 70)))

            # Skill name
            skill_info = CHARACTER_SKILLS.get(color, {})
            skill_name = skill_info.get("name", "")
            skill_desc = skill_info.get("desc", "")
            name_text = self._text(
                self.font_tiny, skill_name,
                YELLOW if i == self.char_index else LIGHT_GRAY,
            )
            self.screen.blit(name_text, name_text.get_rect(center=(x, y + 90)))
            desc_text = self._text(self.font_tiny, skill_desc, LIGHT_GRAY)
            self.screen.blit(desc_text, desc_text.get_rect(center=(x, y + 108)))

        hint = self._text(
            self.font_small, "Left/Right: Choose   Enter: Confirm   ESC: Back", LIGHT_GRAY
        )
        self.screen.blit(hint, hint.get_rect(center=(SCREEN_WIDTH // 2, SCREEN_HEIGHT - 60)))

    def _draw_level_select(self):
        self.screen.blit(self._get_menu_bg(), (0, 0))
        title = self._text(self.font_big, "LEVEL SELECT", GOLD)
        self.screen.blit(title, title.get_rect(center=(SCREEN_WIDTH // 2, 95)))

        unlocked = int(self.progress.data.get("unlocked_level", 0))
        card_w = 180
        gap = 14
        total_w = len(LEVELS) * card_w + (len(LEVELS) - 1) * gap
        start_x = (SCREEN_WIDTH - total_w) // 2
        for i, level in enumerate(LEVELS):
            x = start_x + i * (card_w + gap)
            selected = i == self.level_select_index
            available = i <= unlocked
            border = YELLOW if selected else GRAY
            fill = (45, 42, 65) if available else (28, 27, 38)
            pygame.draw.rect(self.screen, fill, (x, 205, card_w, 220), border_radius=6)
            pygame.draw.rect(
                self.screen, border, (x, 205, card_w, 220),
                3 if selected else 1, border_radius=6,
            )
            number = self._text(self.font_med, str(i + 1), WHITE if available else GRAY)
            self.screen.blit(number, number.get_rect(center=(x + card_w // 2, 245)))
            name = self._text(self.font_tiny, level["name"], WHITE if available else GRAY)
            self.screen.blit(name, name.get_rect(center=(x + card_w // 2, 290)))

            record = self.progress.level_record(i)
            stars = int(record.get("stars", 0)) if available else 0
            stars_text = self._text(
                self.font_med,
                " ".join("*" if n < stars else "-" for n in range(3)),
                GOLD if available else GRAY,
            )
            self.screen.blit(stars_text, stars_text.get_rect(center=(x + card_w // 2, 335)))
            if record:
                best = self._text(
                    self.font_tiny, f"Best {float(record['best_time']):.1f}s", LIGHT_GRAY
                )
                self.screen.blit(best, best.get_rect(center=(x + card_w // 2, 380)))
            elif not available:
                locked = self._text(self.font_tiny, "LOCKED", GRAY)
                self.screen.blit(locked, locked.get_rect(center=(x + card_w // 2, 380)))

        hint = self._text(
            self.font_small, "Left/Right: Choose   Enter: Play   ESC: Back", LIGHT_GRAY
        )
        self.screen.blit(hint, hint.get_rect(center=(SCREEN_WIDTH // 2, 500)))

    def _bind_label(self, action: str, default: str) -> str:
        code = self.keybinds.get(action)
        return _key_label(code) if code is not None else default

    def _draw_controls(self):
        # Cached background
        self.screen.blit(self._get_menu_bg(), (0, 0))

        title = self._text(self.font_big, "CONTROLS", GOLD)
        self.screen.blit(title, title.get_rect(center=(SCREEN_WIDTH // 2, 100)))

        controls = [
            ("Move Left/Right",
             f"{self._bind_label('left', 'Arrow Keys / A')} / "
             f"{self._bind_label('right', 'Arrow Keys / D')}"),
            ("Jump", self._bind_label("jump", "Space / Z / J / Up / W")),
            ("Duck", self._bind_label("down", "Down / S")),
            ("Climb Ladder",
             f"{self._bind_label('up', 'Up / W')} (on ladder)"),
            ("Use Skill",
             f"{self._bind_label('dash', 'X')} (Dash) / "
             f"{self._bind_label('slow', 'C')} (Slow) / "
             f"{self._bind_label('jump', 'Space')} (Double Jump)"),
            ("Pause", self._bind_label("pause", "ESC")),
            ("Mute Sound", self._bind_label("mute", "M")),
            ("Stomp Enemies", "Jump on them from above"),
            ("Collect Items", "Walk into coins, gems, hearts"),
            ("Find the Key", "Unlocks the door"),
            ("Reach the Door", "Complete the level"),
        ]

        y = 165
        for action, keys in controls:
            a_text = self._text(self.font_small, action, LIGHT_GRAY)
            k_text = self._text(self.font_small, keys, WHITE)
            self.screen.blit(a_text, (SCREEN_WIDTH // 2 - 200, y))
            self.screen.blit(k_text, (SCREEN_WIDTH // 2 + 20, y))
            y += 31

        toggle_state = "ON" if self.show_tutorial else "OFF"
        toggle = self._text(
            self.font_small,
            f"Tutorial Hints: {toggle_state}  (press T to toggle)",
            GREEN,
        )
        self.screen.blit(toggle, toggle.get_rect(center=(SCREEN_WIDTH // 2, y + 12)))

        settings_line = (
            f"Shake: {'ON' if self.screen_shake else 'OFF'}   "
            f"Music: {'ON' if self.music_enabled else 'OFF'} "
            f"{int(round(self.music_volume * 100))}%   "
            f"SFX: {'ON' if self.sfx_enabled else 'OFF'} "
            f"{int(round(self.sfx_volume * 100))}%"
        )
        settings_text = self._text(self.font_tiny, settings_line, LIGHT_GRAY)
        self.screen.blit(
            settings_text, settings_text.get_rect(center=(SCREEN_WIDTH // 2, y + 38))
        )

        diff = self._difficulty_rules()
        diff_text = self._text(
            self.font_tiny,
            f"Difficulty: {diff['label']} — change from main menu",
            LIGHT_GRAY,
        )
        self.screen.blit(diff_text, diff_text.get_rect(center=(SCREEN_WIDTH // 2, y + 62)))

        hint = self._text(self.font_small, "Press ESC or Enter to go back", YELLOW)
        self.screen.blit(hint, hint.get_rect(center=(SCREEN_WIDTH // 2, SCREEN_HEIGHT - 42)))

    def _draw_paused_overlay(self):
        overlay = self._get_overlay(("dark",), (SCREEN_WIDTH, SCREEN_HEIGHT), (0, 0, 0))
        overlay.set_alpha(160)
        self.screen.blit(overlay, (0, 0))

        title = self._text(self.font_big, "PAUSED", WHITE)
        self.screen.blit(title, title.get_rect(center=(SCREEN_WIDTH // 2, 220)))

        items = ["ESC: Resume", "R: Restart Level", "Q: Quit to Menu"]
        for i, item in enumerate(items):
            text = self._text(self.font_med, item, LIGHT_GRAY)
            self.screen.blit(text, text.get_rect(center=(SCREEN_WIDTH // 2, 320 + i * 50)))

    def _draw_level_complete(self):
        overlay = self._get_overlay(("dark",), (SCREEN_WIDTH, SCREEN_HEIGHT), (0, 0, 0))
        alpha = min(200, self.state_timer * 8)
        overlay.set_alpha(alpha)
        self.screen.blit(overlay, (0, 0))

        if self.state_timer < 15:
            return

        title = self._text(self.font_big, "LEVEL COMPLETE!", GREEN)
        self.screen.blit(title, title.get_rect(center=(SCREEN_WIDTH // 2, 180)))

        result = self._level_result or {}
        stars = int(result.get("stars", 1))
        star_text = self._text(
            self.font_big,
            " ".join("*" if i < stars else "-" for i in range(3)),
            GOLD,
        )
        self.screen.blit(star_text, star_text.get_rect(center=(SCREEN_WIDTH // 2, 250)))

        score_text = self._text(self.font_med, f"Score: {self.total_score:06d}", WHITE)
        self.screen.blit(score_text, score_text.get_rect(center=(SCREEN_WIDTH // 2, 300)))

        time_bonus = getattr(self, "_time_bonus", 0)
        bonus_text = self._text(self.font_med, f"Time Bonus: +{time_bonus}", YELLOW)
        self.screen.blit(bonus_text, bonus_text.get_rect(center=(SCREEN_WIDTH // 2, 352)))

        stats_text = self._text(
            self.font_small,
            f"Items {result.get('collected', 0)}/{result.get('total_items', 0)}"
            f"   Enemies {result.get('enemies_defeated', 0)}/{result.get('total_enemies', 0)}"
            f"   Deaths {result.get('deaths', 0)}",
            LIGHT_GRAY,
        )
        self.screen.blit(stats_text, stats_text.get_rect(center=(SCREEN_WIDTH // 2, 400)))

        achievements = result.get("achievements", [])
        if achievements:
            names = ", ".join(a["name"] for a in achievements[:3])
            ach_text = self._text(
                self.font_small, f"Achievement unlocked: {names}", GOLD
            )
            self.screen.blit(ach_text, ach_text.get_rect(center=(SCREEN_WIDTH // 2, 440)))
            next_y = 480
        else:
            next_y = 440

        if self.current_level + 1 < len(LEVELS):
            next_name = LEVELS[self.current_level + 1]["name"]
            next_text = self._text(self.font_small, f"Next: {next_name}", LIGHT_GRAY)
            self.screen.blit(next_text, next_text.get_rect(center=(SCREEN_WIDTH // 2, next_y)))

        hint = self._text(self.font_small, "Press Enter to continue", YELLOW)
        # Blink
        if self.state_timer % 60 < 40:
            self.screen.blit(hint, hint.get_rect(center=(SCREEN_WIDTH // 2, SCREEN_HEIGHT - 80)))

    def _draw_game_over(self):
        # Dark background
        self.screen.fill((20, 10, 15))

        title = self._text(self.font_big, "GAME OVER", RED)
        self.screen.blit(title, title.get_rect(center=(SCREEN_WIDTH // 2, 200)))

        if self.game_over_reason:
            reason = self._text(self.font_med, self.game_over_reason, YELLOW)
            self.screen.blit(reason, reason.get_rect(center=(SCREEN_WIDTH // 2, 250)))

        score_text = self._text(
            self.font_med, f"Final Score: {self.total_score:06d}", WHITE
        )
        self.screen.blit(score_text, score_text.get_rect(center=(SCREEN_WIDTH // 2, 300)))

        if self.high_score > 0:
            hs_text = self._text(
                self.font_small, f"High Score: {self.high_score:06d}", GOLD
            )
            self.screen.blit(hs_text, hs_text.get_rect(center=(SCREEN_WIDTH // 2, 350)))

        hint = self._text(self.font_small, "Enter: Retry   ESC: Main Menu", YELLOW)
        if self.state_timer % 60 < 40:
            self.screen.blit(hint, hint.get_rect(center=(SCREEN_WIDTH // 2, 450)))

    def _draw_victory(self):
        # Cached celebratory background
        cache_key = "victory_bg"
        if cache_key not in self._sky_cache:
            surf = pygame.Surface((SCREEN_WIDTH, SCREEN_HEIGHT))
            for i in range(SCREEN_HEIGHT):
                t = i / SCREEN_HEIGHT
                r = int(30 + (80 - 30) * t)
                g = int(20 + (60 - 20) * t)
                b = int(60 + (120 - 60) * t)
                pygame.draw.line(surf, (r, g, b), (0, i), (SCREEN_WIDTH, i))
            self._sky_cache[cache_key] = surf
        self.screen.blit(self._sky_cache[cache_key], (0, 0))

        # Confetti particles
        if self.state_timer % 5 == 0:
            x = random.randint(0, SCREEN_WIDTH)
            color = random.choice([RED, GREEN, BLUE, YELLOW, GOLD, PURPLE, PINK, ORANGE])
            self.particles.emit_burst(x, -10, color, count=3, speed=2, size=5, life=120, gravity=0.1)
        self.particles.update()
        self.particles.draw(self.screen, Camera(SCREEN_WIDTH, SCREEN_HEIGHT))

        title = self._text(self.font_big, "VICTORY!", GOLD)
        shadow = self._text(self.font_big, "VICTORY!", BLACK)
        self.screen.blit(shadow, shadow.get_rect(center=(SCREEN_WIDTH // 2 + 3, 163)))
        self.screen.blit(title, title.get_rect(center=(SCREEN_WIDTH // 2, 160)))

        sub = self._text(self.font_med, "You completed all levels!", WHITE)
        self.screen.blit(sub, sub.get_rect(center=(SCREEN_WIDTH // 2, 230)))

        score_text = self._text(self.font_med, f"Total Score: {self.total_score:06d}", YELLOW)
        self.screen.blit(score_text, score_text.get_rect(center=(SCREEN_WIDTH // 2, 310)))

        time_text = self._text(self.font_med, f"Total Time: {self.total_time:.1f}s", WHITE)
        self.screen.blit(time_text, time_text.get_rect(center=(SCREEN_WIDTH // 2, 360)))

        final = self._final_result or {}
        if final:
            diff_label = DIFFICULTY_CONFIG.get(
                final.get("difficulty", "normal"), DIFFICULTY_CONFIG["normal"]
            )["label"]
            medals = " ".join("*" if i < int(final.get("stars", 0)) else "-" for i in range(3))
            final_text = self._text(
                self.font_small,
                f"Final Stage ({diff_label}): {medals}   "
                f"Items {final.get('collected', 0)}/{final.get('total_items', 0)}   "
                f"Enemies {final.get('enemies_defeated', 0)}/{final.get('total_enemies', 0)}   "
                f"Deaths {final.get('deaths', 0)}",
                LIGHT_GRAY,
            )
            self.screen.blit(final_text, final_text.get_rect(center=(SCREEN_WIDTH // 2, 405)))
            achievements = final.get("achievements", [])
            if achievements:
                ach_names = ", ".join(a["name"] for a in achievements[:3])
                ach_text = self._text(
                    self.font_small, f"New Achievements: {ach_names}", GOLD
                )
                self.screen.blit(ach_text, ach_text.get_rect(center=(SCREEN_WIDTH // 2, 438)))

        if self.new_high_score:
            new_record = self._text(self.font_med, "NEW HIGH SCORE!", GOLD)
            if self.state_timer % 30 < 20:
                self.screen.blit(new_record, new_record.get_rect(center=(SCREEN_WIDTH // 2, 475)))

        hint = self._text(self.font_small, "Press Enter to return to menu", LIGHT_GRAY)
        self.screen.blit(hint, hint.get_rect(center=(SCREEN_WIDTH // 2, SCREEN_HEIGHT - 60)))

    def _draw_achievement_toasts(self):
        """Non-blocking achievement popups tucked into the upper-right HUD."""
        for i, toast in enumerate(self.achievement_toasts[:3]):
            record = toast["record"]
            timer = toast["timer"]
            alpha = min(230, timer * 4) if timer < 45 else 230
            box = self._toast_surface(record)
            box.set_alpha(alpha)
            self.screen.blit(box, (SCREEN_WIDTH - 330, 82 + i * 62))
