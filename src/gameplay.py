"""Gameplay mixin: simulation update, collision handling and gameplay events."""

from __future__ import annotations

import random

import pygame

from . import assets
from .constants import (
    TILE_SIZE,
    SCREEN_WIDTH,
    SCREEN_HEIGHT,
    FPS,
    JUMP_VELOCITY,
    DIFFICULTY_CONFIG,
    MAX_HEALTH,
    SKILL_DASH,
    SKILL_DOUBLE_JUMP,
    SKILL_SLOW_MO,
    CHARACTER_SKILLS,
    WHITE,
    LIGHT_GRAY,
    RED,
    GREEN,
    YELLOW,
    GOLD,
    PURPLE,
    ORANGE,
    DARK_GRAY,
)
from .entities import FirePatch


# Canonical gameplay event names emitted through ``register_event_listener``.
EVENT_ENEMY_DEFEATED = "enemy_defeated"
EVENT_COLLECTIBLE_COLLECTED = "collectible_collected"
EVENT_PLAYER_DAMAGED = "player_damaged"
EVENT_CHECKPOINT_ACTIVATED = "checkpoint_activated"
EVENT_LEVEL_COMPLETED = "level_completed"

# One-time rule summary the first time a star power-up is collected.
STAR_RULE_HINT = (
    "Star Power! Smash enemies — it also blocks one hazard, then ends."
)


class GameplayMixin:
    def _update(self):
        if self.state == self.S_PLAYING:
            self._update_playing()
        elif self.state == self.S_LEVEL_COMPLETE:
            if self.state_timer > 600:  # auto-advance after 10s
                self.start_level(self.current_level + 1)
        self._update_achievement_toasts()

    def _notify_skill_ready(self):
        """One-shot feedback when a cooldown skill becomes usable again."""
        if getattr(self, "_skill_ready_frame", -1) == self.frame_count:
            return
        self._skill_ready_frame = self.frame_count
        self.play_sound("sfx_select")
        self.particles.emit_float_text(
            self.player.center_x, self.player.y - 14, "SKILL READY!", GREEN
        )

    def _refund_skill_cooldown(self, frames: int = 60):
        """Combat fuels skills: each defeated enemy shortens the active cooldown."""
        cd = self.player.skill_cooldown
        if cd <= 0:
            return
        self.player.skill_cooldown = max(0, cd - frames)
        if self.player.skill_cooldown == 0:
            self._notify_skill_ready()

    def _on_enemy_defeated(self, enemy, method: str):
        """Apply scoring, statistics, and feedback for every kill path."""
        self.level_enemies_defeated += 1
        color = WHITE
        if method == "stomp":
            self._stomp_combo = getattr(self, "_stomp_combo", 0) + 1
            points = 30 * self._stomp_combo
            self._stomp_combo_timer = 120
            color = YELLOW if self._stomp_combo > 1 else WHITE
            slow_bonus = getattr(self, "slow_mo_timer", 0) > 0
            if slow_bonus:
                points = int(points * 1.5)
                self.slow_mo_timer = min(240, self.slow_mo_timer + 30)
                color = PURPLE
            label = f"+{points}"
            if self._stomp_combo > 1:
                label += f"  x{self._stomp_combo}!"
            if slow_bonus:
                label += "  TIME+"
            self.play_sound("sfx_bump")
            if self._stomp_combo >= 3:
                self._unlock_achievement("combo_master")
        elif method == "dash":
            chain = getattr(self, "_dash_kill_streak", 0)
            base = 100 if enemy.etype == "spike_slime" else 50
            bonus = min(125, chain * 25)
            points = base + bonus
            if enemy.etype == "spike_slime":
                # Armoured enemy broken: louder, clearer reward.
                color = ORANGE
                label = f"+{points} ARMOR BREAK!"
            else:
                color = GREEN
                label = f"+{points} DASH"
            if chain > 0:
                label += f" CHAIN x{chain + 1}!"
            self._dash_kill_streak = min(5, chain + 1)
            self.play_sound("sfx_disappear")
        elif method == "shell":
            points = 50
            color = LIGHT_GRAY
            label = "+50 SHELL"
            self.play_sound("sfx_disappear")
        else:
            if enemy.etype == "spike_slime":
                points = 100
                color = ORANGE
                label = "+100 ARMOR BREAK!"
            else:
                points = 50
                color = GOLD
                label = "+50 STAR"
            self.play_sound("sfx_disappear")
        self._refund_skill_cooldown()
        self.player.score += points
        self.particles.emit_burst(
            enemy.x + enemy.size / 2, enemy.y + enemy.size / 2,
            color, count=14, speed=4, size=4, life=25,
        )
        self.particles.emit_float_text(
            enemy.x + enemy.size / 2, enemy.y, label, color
        )
        if enemy.etype == "fire_slime" and method == "stomp":
            self.fire_patches.append(FirePatch(enemy.x, enemy.y + enemy.size))
        self._emit_event(
            EVENT_ENEMY_DEFEATED,
            enemy=enemy,
            method=method,
            points=points,
            combo=getattr(self, "_stomp_combo", 0),
        )

    # ---- Unified gameplay event handlers ----
    def _on_collectible_collected(self, item):
        """Single collection path for scoring, pickups, hints and events."""
        if item.collected:
            return False
        item.collected = True
        self.player.score += item.score
        if item.kind in "oO0":
            self.player.coins += 1
        elif item.kind in "bgry":
            self.player.gems += 1
        elif item.kind == "H":
            self.player.health = min(
                self.player.max_health, self.player.health + item.heal
            )
            self.level_hearts_collected += 1
        elif item.kind == "*":
            self.player.activate_star(self.particles, self.play_sound)
            if not self._star_hint_shown:
                self._star_hint_shown = True
                self._show_hint(STAR_RULE_HINT)
        elif item.kind == "c":
            self.player.reset_skill_cooldown()
            self.player.double_jumps_left = 1
            self.particles.emit_float_text(
                item.x + item.size / 2, item.y - 10, "SKILL CHARGED!", GREEN
            )
        self.play_sound(item.sound_name)
        self.particles.emit_burst(
            item.x + item.size / 2, item.y + item.size / 2,
            item.color, count=10, speed=3, size=4, life=25
        )
        if item.score > 0:
            self.particles.emit_float_text(
                item.x + item.size / 2, item.y,
                f"+{item.score}", item.color
            )
        self._emit_event(
            EVENT_COLLECTIBLE_COLLECTED,
            item=item,
            kind=item.kind,
            score=item.score,
        )
        return True

    def _on_player_damaged(self, source: str, *, enemy=None,
                           ignore_star: bool = False, applied: bool = False):
        """Single damage entry point for enemies, hazards, fire and falling."""
        if not applied:
            if not self.player.take_damage(ignore_star=ignore_star):
                return False
        self._emit_event(
            EVENT_PLAYER_DAMAGED,
            source=source,
            enemy=enemy,
            health=self.player.health,
        )
        if source == "enemy":
            dx = self.player.center_x - (enemy.x + enemy.size / 2)
            self.player.vx = 6 if dx > 0 else -6
            self.play_sound("sfx_hurt")
            self.camera.shake(8, 15)
            self.particles.emit_burst(
                self.player.center_x, self.player.center_y,
                RED, count=16, speed=5, size=5, life=30
            )
        elif source == "fall":
            self.play_sound("sfx_hurt")
        return True

    def _on_checkpoint_activated(self, new_cp):
        """Set a new checkpoint (if different) and emit checkpoint_activated."""
        if self.tilemap.checkpoint == new_cp:
            return False
        self.tilemap.checkpoint = new_cp
        self.play_sound("sfx_select")
        fx, fy = new_cp
        self.particles.emit_burst(
            fx + TILE_SIZE / 2, fy + TILE_SIZE / 2,
            YELLOW, count=12, speed=3, size=4, life=25
        )
        self._emit_event(
            EVENT_CHECKPOINT_ACTIVATED,
            checkpoint=new_cp,
        )
        return True

    def _on_level_completed(self, result):
        """Emit level_completed with the authoritative result payload."""
        self._emit_event(
            EVENT_LEVEL_COMPLETED,
            result=result,
            level=self.current_level,
            difficulty=self.difficulty,
        )

    def _update_playing(self):
        self.level_time += 1 / FPS
        if self._difficulty_rules().get("countdown") and self.level_time >= self.level_target_time:
            self.game_over_reason = "TIME UP"
            self.state = self.S_GAME_OVER
            self.state_timer = 0
            if self.total_score > self.high_score:
                self.high_score = self.total_score
                self._save_high_score()
            return
        keys = pygame.key.get_pressed()

        # Level 1 tutorial triggers (each fires once, can be disabled)
        if self.current_level == 0 and self.show_tutorial:
            for hint in self._tutorial_hints:
                if not hint["shown"] and self.player.x >= hint["x"]:
                    hint["shown"] = True
                    self._show_hint(hint["text"], 180)
        if self.tutorial_hint_timer > 0:
            self.tutorial_hint_timer -= 1
            if self.tutorial_hint_timer == 0:
                self.active_tutorial_hint = None

        # Update player
        cd_before = self.player.skill_cooldown
        self.player.update(
            keys,
            self.tilemap,
            self.particles,
            self.play_sound,
            keybinds=self.keybinds,
            on_hazard_hit=lambda: self._on_player_damaged(
                "hazard", applied=True
            ),
        )

        # Update skill (dash enemy kills, etc.)
        self.player.update_skill(
            self.tilemap, self.tilemap.enemies, self.particles,
            self.play_sound, self._on_enemy_defeated,
        )

        # Skill cooldown just finished naturally → celebrate with a small cue.
        if cd_before > 0 and self.player.skill_cooldown == 0 and not self.player.skill_active:
            self._notify_skill_ready()
        # Dash chain resets once the dash ends.
        if not self.player.skill_active and getattr(self, "_dash_kill_streak", 0):
            self._dash_kill_streak = 0

        # Camera
        self.camera.update(self.player.center_x, self.player.center_y)

        # Update enemies and moving platforms (with slow-mo effect).
        # Slow-mo stretches the *danger rhythm* of active machinery to 25%
        # speed, matching how enemies are slowed.
        slow_mo_active = self.slow_mo_timer > 0
        if slow_mo_active:
            self.slow_mo_timer -= 1
            # Only update enemies every 4th frame (25% speed)
            if self.frame_count % 4 == 0:
                for enemy in self.tilemap.enemies:
                    enemy.update(self.tilemap)
            if self.slow_mo_timer <= 0:
                self.player.skill_active = False
        else:
            for enemy in self.tilemap.enemies:
                enemy.update(self.tilemap)

        # Update collectibles
        for item in self.tilemap.collectibles:
            item.update()

        # Update moving platforms (frozen on 3 of 4 slow-mo frames)
        platforms_active = not slow_mo_active or self.frame_count % 4 == 0
        for mp in self.tilemap.moving_platforms:
            mp.update(platforms_active)

        # Fire patches: slow-mo stretches the warning only, never the burn.
        slow_warning = slow_mo_active and self.frame_count % 4 != 0
        patches = self.fire_patches
        if patches:
            player_rect = self.player.rect
            kept = 0
            for patch in patches:
                patch.update(slow_warning)
                if patch.dangerous and player_rect.colliderect(patch.rect):
                    if self.player.take_hazard_hit(self.particles, self.play_sound):
                        self.player.vx *= -0.5
                        self._on_player_damaged("fire", applied=True)
                if patch.alive:
                    patches[kept] = patch
                    kept += 1
                else:
                    # Extinguished patches puff out a small cloud of smoke
                    self.particles.emit_burst(
                        patch.rect.centerx, patch.rect.top, (160, 160, 160),
                        count=6, speed=1.5, size=4, life=25, gravity=-0.05,
                    )
            if kept < len(patches):
                del patches[kept:]

        # ---- Block guardian (frozen on pause; stretched by slow-mo) ----
        if self.tilemap.boss:
            if not slow_mo_active or self.frame_count % 4 == 0:
                self.tilemap.boss.update(
                    self.player, self.particles, self.play_sound, self.camera
                )
            if self.tilemap.boss.defeated and not self.tilemap.door_open:
                self.tilemap.open_door()
                self.particles.emit_float_text(
                    self.tilemap.boss.center_x, self.tilemap.boss.floor_top - 80,
                    "The way is open!", GOLD
                )

        # Update spring timers
        spring_timers = self.tilemap.spring_timers
        if spring_timers:
            expired = None
            for key in spring_timers:
                value = spring_timers[key] - 1
                spring_timers[key] = value
                if value <= 0:
                    if expired is None:
                        expired = [key]
                    else:
                        expired.append(key)
            if expired is not None:
                for key in expired:
                    del spring_timers[key]

        # Update particles
        self.particles.update()

        # ---- Collisions: player vs collectibles ----
        pr = self.player.rect
        px, py, pright, pbottom = pr.x, pr.y, pr.right, pr.bottom
        for item in self.tilemap.collectibles:
            if item.collected:
                continue
            ix = int(item.x)
            iy = int(item.draw_y)
            isz = item.size
            if not (px < ix + isz and pright > ix and py < iy + isz and pbottom > iy):
                continue
            self._on_collectible_collected(item)

        # ---- Collisions: player vs enemies ----
        for enemy in self.tilemap.enemies:
            if not enemy.alive:
                continue
            if pr.colliderect(enemy.hitbox):
                # Star invincibility: kill any killable enemy on contact
                # (armoured spike slimes included; saws never).
                if self.player.star_invincible > 0 and enemy.dashable:
                    enemy.kill()
                    self._on_enemy_defeated(enemy, "star")
                    continue
                # Check if stomping (falling and feet were above enemy center)
                stomp = (self.player.vy > 0 and
                         self.player.prev_feet_y <= enemy.hitbox.centery + 4)
                if stomp and enemy.stompable:
                    enemy.stomp()
                    killed = not enemy.alive
                    if killed:
                        self._on_enemy_defeated(enemy, "stomp")
                    else:
                        self.play_sound("sfx_bump")
                    # Higher combo gives a stronger bounce, making aerial
                    # chains feel rewarding and feasible.
                    bounce = 0.9 if killed and self._stomp_combo >= 3 else 0.7
                    self.player.vy = JUMP_VELOCITY * bounce
                    self.player.jumping = True
                    self.player.on_ground = False
                    # Stomping refreshes Pink's double jump (air-stomp chains).
                    if self.player.skill_type == SKILL_DOUBLE_JUMP:
                        self.player.double_jumps_left = 1
                elif enemy.etype == "snail" and enemy.in_shell \
                        and abs(enemy.vx) < 1.5:
                    # Kick a stationary shell instead of taking damage.
                    direction = 1 if self.player.center_x < enemy.x + enemy.size / 2 else -1
                    if enemy.kick(direction):
                        self.play_sound("sfx_bump")
                        self.particles.emit_burst(
                            enemy.x + enemy.size / 2, enemy.y + enemy.size / 2,
                            LIGHT_GRAY, count=8, speed=3, size=4, life=20,
                        )
                else:
                    self._on_player_damaged("enemy", enemy=enemy)

        # ---- Kicked shells defeat the first enemy they hit ----
        for shell in self.tilemap.enemies:
            if not (shell.alive and shell.etype == "snail"
                    and shell.in_shell and abs(shell.vx) >= 1.5):
                continue
            for other in self.tilemap.enemies:
                if other is shell or not other.alive:
                    continue
                if shell.hitbox.colliderect(other.hitbox):
                    other.kill()
                    self._on_enemy_defeated(other, "shell")
                    shell.vx *= 0.2  # chain damage limited: shell nearly stops
                    break

        # ---- Collisions: player vs keys ----
        if not self.tilemap.has_key:
            for (col, row) in self.tilemap.key_positions:
                kx = col * TILE_SIZE
                ky = row * TILE_SIZE
                if (px < kx + TILE_SIZE and pright > kx
                        and py < ky + TILE_SIZE and pbottom > ky):
                    self.tilemap.collect_key()
                    self.play_sound("sfx_gem")
                    self.show_key_msg = 120
                    self.particles.emit_burst(
                        kx + TILE_SIZE / 2, ky + TILE_SIZE / 2,
                        YELLOW, count=20, speed=5, size=5, life=35
                    )

        # ---- Collisions: player vs flags (checkpoints) ----
        for (col, row) in self.tilemap.flag_positions:
            fx = col * TILE_SIZE
            fy = row * TILE_SIZE
            if (px < fx + TILE_SIZE and pright > fx
                    and py < fy + TILE_SIZE and pbottom > fy):
                self._on_checkpoint_activated((fx, fy))

        # ---- Collisions: player vs door ----
        if self.tilemap.door_pos:
            dcol, drow = self.tilemap.door_pos
            dx = dcol * TILE_SIZE
            dy = drow * TILE_SIZE
            if (px < dx + TILE_SIZE and pright > dx
                    and py < dy + TILE_SIZE * 2 and pbottom > dy):
                # Need key if there are locks; the guardian seals its door.
                has_locks = len(self.tilemap.locks) > 0
                boss_ok = self.tilemap.boss is None or self.tilemap.boss.defeated
                if (not has_locks or self.tilemap.locks_open) and boss_ok:
                    self.tilemap.open_door()
                    self.complete_level()
                    self.play_sound("sfx_magic")
                elif not boss_ok and self.door_sealed_msg <= 0:
                    self.door_sealed_msg = 150
                    self.play_sound("sfx_hurt")

        # ---- Fall death / respawn ----
        if self.player.y > self.tilemap.pixel_h + 100:
            if self._on_player_damaged("fall", ignore_star=True):
                if self.player.health > 0:
                    self.respawn_player()

        # ---- Health death (single resolution point per tick) ----
        if self.player.health <= 0:
            self.player_died()

        if self.show_key_msg > 0:
            self.show_key_msg -= 1
        if self.door_sealed_msg > 0:
            self.door_sealed_msg -= 1

        # Stomp combo timer
        if hasattr(self, '_stomp_combo_timer') and self._stomp_combo_timer > 0:
            self._stomp_combo_timer -= 1
            if self._stomp_combo_timer <= 0:
                self._stomp_combo = 0

    # ---- Draw ----
