"""Player: movement, jumping, skills, hazards and animation."""

from __future__ import annotations

import pygame

from . import assets
from .constants import (
    TILE_SIZE,
    SCREEN_WIDTH,
    SCREEN_HEIGHT,
    GRAVITY,
    MAX_FALL_SPEED,
    JUMP_VELOCITY,
    JUMP_CUT_VELOCITY,
    PLAYER_FRICTION,
    PLAYER_MAX_SPEED,
    CLIMB_SPEED,
    COYOTE_TIME,
    JUMP_BUFFER,
    SPRING_VELOCITY,
    INVINCIBILITY_FRAMES,
    PLAYER_SCALE,
    ENEMY_SCALE,
    COLLECTIBLE_SCALE,
    STARTING_HEALTH,
    MAX_HEALTH,
    SKILL_NONE,
    SKILL_DASH,
    SKILL_DOUBLE_JUMP,
    SKILL_SLOW_MO,
    CHARACTER_SKILLS,
    STAR_INVINCIBILITY_FRAMES,
    WHITE,
    RED,
    GREEN,
    BLUE,
    YELLOW,
    GOLD,
    PURPLE,
    ORANGE,
)
from .entities import MovingPlatform
from .enemies import _get_flipped

# Default key bindings shared by Player input and Game keydown handling.
# settings.keybinds may override any action with a single key code.
DEFAULT_KEYBINDS = {
    "left": (pygame.K_LEFT, pygame.K_a),
    "right": (pygame.K_RIGHT, pygame.K_d),
    "up": (pygame.K_UP, pygame.K_w),
    "down": (pygame.K_DOWN, pygame.K_s),
    "jump": (pygame.K_SPACE, pygame.K_z, pygame.K_j, pygame.K_UP, pygame.K_w),
    "dash": (pygame.K_x,),
    "slow": (pygame.K_c,),
    "pause": (pygame.K_ESCAPE,),
    "mute": (pygame.K_m,),
}
_JUMP_HELD_DEFAULTS = (pygame.K_SPACE, pygame.K_z, pygame.K_j)


def action_keys(action: str, keybinds: dict | None = None) -> tuple[int, ...]:
    """Return the key codes bound to an action, honouring user overrides."""
    if keybinds:
        override = keybinds.get(action)
        if isinstance(override, int) and not isinstance(override, bool):
            return (override,)
    return DEFAULT_KEYBINDS.get(action, ())

# Player
# ---------------------------------------------------------------------------
class Player:
    # States
    IDLE = "idle"
    WALK = "walk"
    JUMP = "jump"
    DUCK = "duck"
    CLIMB = "climb"
    HIT = "hit"

    def __init__(self, x: float, y: float, color: str = "beige"):
        self.color = color
        self.frames = assets.load_character_set(color, PLAYER_SCALE)
        self.sprite_w = self.frames["idle"][0].get_width()
        self.sprite_h = self.frames["idle"][0].get_height()

        # Skill info (needed early for max_health and passive traits)
        from .constants import CHARACTER_SKILLS
        self._skill_info = CHARACTER_SKILLS.get(color, {})

        # Hitbox (narrower than sprite for tight platforming)
        self.stand_w = 38
        self.stand_h = 58
        self.duck_w = 38
        self.duck_h = 34

        self.x = x
        self.y = y
        self.vx = 0.0
        self.vy = 0.0
        self.facing = 1  # 1 = right, -1 = left
        self.state = self.IDLE
        self.on_ground = False
        self.on_ladder = False
        self.climbing = False
        self.ducking = False

        # Hitbox (positioned so feet are at y + h)
        self.w = self.stand_w
        self.h = self.stand_h
        self.rect = pygame.Rect(0, 0, self.w, self.h)
        self._sync_rect()

        # Health
        self.max_health = self._skill_info.get("max_health", MAX_HEALTH)
        self.health = STARTING_HEALTH
        self.lives = 3
        self.invincible = 0

        # Jump mechanics
        self.coyote = 0
        self.jump_buffer = 0
        self.jumping = False

        # Previous state (for stomp detection)
        self.prev_feet_y = 0.0

        # Animation
        self.anim_timer = 0
        self.anim_frame = 0

        # Score
        self.score = 0
        self.coins = 0
        self.gems = 0

        # Spring bounce flag
        self.spring_bounce = False

        # Footstep dust timer
        self.dust_timer = 0

        # Previous velocity (for landing detection)
        self.prev_vy = 0.0

        # Flipped frame cache (shared globally)
        self._speed_mult = self._skill_info.get("passive_speed_mult", 1.0)
        self._iframes_mult = self._skill_info.get("passive_iframes_mult", 1.0)
        self._col_rect = pygame.Rect(0, 0, 0, 0)
        self._unduck_rect = pygame.Rect(0, 0, 0, 0)

        # ---- Skill system ----
        self.skill_type = self._skill_info.get("skill", SKILL_NONE)
        self.skill_cooldown = 0       # frames remaining on cooldown
        self.skill_active = False     # is skill currently active?
        self.skill_timer = 0          # frames remaining for active skill
        self.dash_vx = 0.0

        # Double jump
        self.double_jumps_left = 1

        # Star power-up invincibility
        self.star_invincible = 0

        # Moving platform the player is currently standing on (if any)
        self.riding: MovingPlatform | None = None

    def _sync_rect(self):
        """Position the hitbox centered on x, with bottom at y + h."""
        self.rect.x = int(self.x - self.w / 2)
        self.rect.y = int(self.y)
        self.rect.w = self.w
        self.rect.h = self.h

    @property
    def center_x(self) -> float:
        return self.x

    @property
    def center_y(self) -> float:
        return self.y + self.h / 2

    @property
    def feet_y(self) -> float:
        return self.y + self.h

    def reset(self, x: float, y: float):
        self.x = x
        self.y = y
        self.vx = 0
        self.vy = 0
        self.state = self.IDLE
        self.on_ground = False
        self.climbing = False
        self.ducking = False
        self.w = self.stand_w
        self.h = self.stand_h
        self.invincible = 0
        self.coyote = 0
        self.jump_buffer = 0
        self.jumping = False
        self.prev_feet_y = 0.0
        self._sync_rect()
        # Reset skill state
        self.skill_cooldown = 0
        self.skill_active = False
        self.skill_timer = 0
        self.dash_vx = 0.0
        self.double_jumps_left = 1
        self.star_invincible = 0
        self.riding = None

    def take_damage(self, ignore_star: bool = False) -> bool:
        """Returns True if damage was actually taken."""
        if self.invincible > 0 or (self.star_invincible > 0 and not ignore_star):
            return False
        self.health -= 1
        self.invincible = int(INVINCIBILITY_FRAMES * self._iframes_mult)
        self.state = self.HIT
        self.vy = -8  # knockback up
        return True

    def take_hazard_hit(self, particles, sound_fn) -> bool:
        """Consume star protection or take ordinary terrain damage."""
        if self.invincible > 0:
            return False
        if self.star_invincible > 0:
            self.star_invincible = 0
            self.invincible = 30
            self.vy = -8
            sound_fn("sfx_hurt")
            particles.emit_burst(
                self.center_x, self.center_y, RED,
                count=12, speed=4, size=4, life=24,
            )
            return True
        if self.take_damage():
            sound_fn("sfx_hurt")
            return True
        return False

    def update(self, keys, tilemap, particles, sound_fn,
               keybinds=None, on_hazard_hit=None):
        if self.invincible > 0:
            self.invincible -= 1
        if self.star_invincible > 0:
            self.star_invincible -= 1

        # ---- Skill cooldown tick ----
        if self.skill_cooldown > 0:
            self.skill_cooldown -= 1

        # ---- Dash active override ----
        if self.skill_active and self.skill_type == SKILL_DASH:
            self.vx = self.dash_vx
            self.vy = 0  # no gravity during dash
            self.skill_timer -= 1
            # Trail particles
            particles.emit_trail(self.x, self.center_y, GREEN, count=2)
            if self.skill_timer <= 0:
                self.skill_active = False
                self.dash_vx = 0.0

        # ---- Determine input ----
        def _any(codes):
            return any(keys[code] for code in codes)

        left = _any(action_keys("left", keybinds))
        right = _any(action_keys("right", keybinds))
        down = _any(action_keys("down", keybinds))
        up = _any(action_keys("up", keybinds))
        jump_codes = action_keys("jump", keybinds)
        if keybinds and isinstance(keybinds.get("jump"), int):
            held_codes = jump_codes
        else:
            held_codes = _JUMP_HELD_DEFAULTS
        jump_held = _any(held_codes)

        # ---- Ladder check ----
        center_col = int(self.center_x // TILE_SIZE)
        feet_row = int((self.y + self.h * 0.5) // TILE_SIZE)
        self.on_ladder = tilemap.is_ladder_at(center_col, feet_row) or \
                         tilemap.is_ladder_at(center_col, int(self.feet_y // TILE_SIZE))

        # ---- Climbing ----
        if self.on_ladder and (up or down) and not self.ducking:
            self.climbing = True
        if self.climbing:
            if not self.on_ladder:
                self.climbing = False
            else:
                if up:
                    self.vy = -CLIMB_SPEED
                elif down:
                    self.vy = CLIMB_SPEED
                else:
                    self.vy = 0
                self.state = self.CLIMB
                # Horizontal control on ladder
                if left:
                    self.x -= 2
                    self.facing = -1
                if right:
                    self.x += 2
                    self.facing = 1

        # ---- Ducking ----
        if not self.climbing:
            if down and self.on_ground:
                if not self.ducking:
                    # Adjust y so feet stay at the same position when shrinking
                    self.y += self.h - self.duck_h
                    self.ducking = True
                    self.w = self.duck_w
                    self.h = self.duck_h
            else:
                # Can't unduck if ceiling too low
                if self.ducking:
                    # Check the space where the standing hitbox would be
                    # (feet stay put, so top moves up by stand_h - duck_h)
                    stand_y = self.y + self.h - self.stand_h
                    # Shrink height by 1px so the rect bottom doesn't touch
                    # the ground tile below (which would cause a false
                    # collision and prevent unducking).
                    unduck_rect = self._unduck_rect
                    unduck_rect.x = int(self.x - self.stand_w / 2)
                    unduck_rect.y = int(stand_y)
                    unduck_rect.w = self.stand_w
                    unduck_rect.h = self.stand_h - 1
                    if not tilemap.rect_collides_solid(unduck_rect):
                        # Adjust y so feet stay at the same position when growing
                        self.y = stand_y
                        self.ducking = False
                        self.w = self.stand_w
                        self.h = self.stand_h
                if not self.ducking:
                    self.w = self.stand_w
                    self.h = self.stand_h

        # ---- Horizontal movement ----
        if not self.climbing and not self.ducking and not self.skill_active:
            max_speed = PLAYER_MAX_SPEED * self._speed_mult
            target = 0
            if left:
                target -= max_speed
                self.facing = -1
            if right:
                target += max_speed
                self.facing = 1

            if target != 0:
                # Faster acceleration on ground, slower in air for control
                accel = 0.25 if self.on_ground else 0.15
                self.vx += (target - self.vx) * accel
                if abs(self.vx) < 0.1:
                    self.vx = target
            else:
                # Friction: strong on ground, weak in air
                fric = PLAYER_FRICTION if self.on_ground else 0.95
                self.vx *= fric
                if abs(self.vx) < 0.1:
                    self.vx = 0
        elif self.ducking:
            self.vx *= 0.7
        elif self.climbing:
            self.vx *= 0.5

        # ---- Jump (with coyote time + buffer) ----
        if self.on_ground:
            self.coyote = COYOTE_TIME
        else:
            if self.coyote > 0:
                self.coyote -= 1

        # Jump buffer: consume buffered jump when landing
        if self.jump_buffer > 0:
            self.jump_buffer -= 1
            if self.coyote > 0:
                self.vy = JUMP_VELOCITY
                self.coyote = 0
                self.jumping = True
                self.jump_buffer = 0
                sound_fn("sfx_jump-high" if abs(self.vx) > 3 else "sfx_jump")

        # Variable jump height: if jump released early, cut velocity
        if self.jumping and not jump_held and self.vy < JUMP_CUT_VELOCITY:
            self.vy = JUMP_CUT_VELOCITY
            self.jumping = False

        # ---- Gravity ----
        if not self.climbing and not self.skill_active:
            self.vy += GRAVITY
            if self.vy > MAX_FALL_SPEED:
                self.vy = MAX_FALL_SPEED

        # ---- Riding a moving platform ----
        # Glue the rider to the platform's latest displacement so vertical
        # shuttles carry the player smoothly instead of relying on repeated
        # fall-and-land catches (which jitter).
        if self.riding is not None:
            mp = self.riding
            still_on = (
                self.on_ground
                and self.rect.right > mp.rect.left - 2
                and self.rect.left < mp.rect.right + 2
            )
            if still_on:
                old_x, old_y = self.x, self.y
                self.x += mp.dx
                self.y += mp.dy
                self._sync_rect()
                self._collide_x(tilemap)
                if tilemap.rect_collides_solid(self.rect):
                    # Never let a platform push the player into geometry.
                    self.x, self.y = old_x, old_y
                    self._sync_rect()
                    self.riding = None
            else:
                self.riding = None

        # ---- Move X ----
        self.x += self.vx
        self._sync_rect()
        self._collide_x(tilemap)

        # ---- Move Y ----
        prev_feet = self.feet_y
        self.prev_feet_y = prev_feet
        self.y += self.vy
        self._sync_rect()
        landed = self._collide_y(tilemap, prev_feet, particles, sound_fn)

        # Belts only influence a grounded player and remain weak enough to
        # counter-steer, creating timing pressure without removing control.
        if landed:
            belt_dir = tilemap.conveyor_at_feet(self.rect)
            if belt_dir:
                belt_mult = getattr(tilemap, "conveyor_speed_mult", 1.0)
                self.x += belt_dir * 2.2 * belt_mult
                self._sync_rect()
                self._collide_x(tilemap)

        # ---- Spring check ----
        self._check_springs(tilemap, sound_fn)

        # ---- Hazard check ----
        if tilemap.rect_collides_hazard(self.rect):
            if self.take_hazard_hit(particles, sound_fn):
                self.vx *= -0.5  # bounce back from hazard
                if on_hazard_hit is not None:
                    on_hazard_hit()

        # ---- Water check ----
        in_water = tilemap.rect_collides_water(self.rect)
        if in_water:
            self.vy *= 0.6
            if self.vy > 3:
                self.vy = 3

        # ---- State determination ----
        if self.state != self.HIT or self.invincible == 0:
            if self.climbing:
                self.state = self.CLIMB
            elif self.ducking:
                self.state = self.DUCK
            elif not self.on_ground:
                self.state = self.JUMP
            elif abs(self.vx) > 0.5:
                self.state = self.WALK
            else:
                self.state = self.IDLE

        # Clear hit state after a while
        if self.state == self.HIT and self.invincible < INVINCIBILITY_FRAMES - 30:
            self.state = self.IDLE

        # ---- Animation ----
        self._update_animation()

        # ---- Footstep dust ----
        if self.on_ground and abs(self.vx) > 2:
            self.dust_timer += 1
            if self.dust_timer > 10:
                self.dust_timer = 0
                particles.emit_dust(self.x, self.feet_y)

    def try_jump(self, tilemap, sound_fn):
        """Called on jump key press (event-driven)."""
        if self.climbing:
            self.climbing = False
            self.vy = JUMP_VELOCITY
            self.jumping = True
            self.jump_buffer = 0
            self.riding = None
            sound_fn("sfx_jump")
            return
        if self.coyote > 0:
            mult = self._skill_info.get("jump_vel_mult", 1.0)
            self.vy = JUMP_VELOCITY * mult
            self.coyote = 0
            self.on_ground = False
            self.jumping = True
            self.jump_buffer = 0
            self.riding = None
            sound_fn("sfx_jump-high" if abs(self.vx) > 3 else "sfx_jump")
        elif self.skill_type == SKILL_DOUBLE_JUMP and self.double_jumps_left > 0:
            # Double jump
            self.vy = JUMP_VELOCITY * 0.85
            self.jumping = True
            self.double_jumps_left -= 1
            self.riding = None
            sound_fn("sfx_jump-high")
        else:
            # Buffer the jump press for later (when player lands)
            self.jump_buffer = JUMP_BUFFER

    def _collide_x(self, tilemap):
        # Use a slightly shorter rect (shrink top+bottom by 2px) so that
        # ground/ceiling tiles don't trigger false horizontal collisions.
        r = self.rect
        check_rect = self._col_rect
        check_rect.x = r.x
        check_rect.y = r.y + 2
        check_rect.w = r.w
        check_rect.h = r.h - 4
        hit = tilemap.first_solid_tile(check_rect)
        if hit is not None:
            col = hit[0]
            if self.vx > 0:
                self.x = col * TILE_SIZE - self.w / 2
            elif self.vx < 0:
                self.x = (col + 1) * TILE_SIZE + self.w / 2
            self.vx = 0
            self._sync_rect()

        # Final safety clamp for high-speed movement such as dash or
        # knockback. The virtual wall resolves normal movement, while this
        # guarantees that even a one-frame overshoot cannot leave the map.
        min_x = self.w / 2
        max_x = tilemap.pixel_w - self.w / 2
        if self.x < min_x:
            self.x = min_x
        elif self.x > max_x:
            self.x = max_x
        else:
            return
        self.vx = 0
        self._sync_rect()

    def _collide_y(self, tilemap, prev_feet, particles, sound_fn) -> bool:
        landed = False
        solid_hit = False

        # Solid tiles
        hit = tilemap.first_solid_tile(self.rect, skip_virtual=True)
        if hit is not None:
            row = hit[1]
            if self.vy > 0:
                self.y = row * TILE_SIZE - self.h
                landed = True
            elif self.vy < 0:
                self.y = (row + 1) * TILE_SIZE
            self.vy = 0
            self._sync_rect()
            solid_hit = True

        # One-way platforms (only when falling)
        if not solid_hit and self.vy >= 0:
            top = tilemap.oneway_landing_top(self.rect, prev_feet)
            if top is not None:
                self.y = top - self.h
                self.vy = 0
                landed = True
                self._sync_rect()

        # Moving platforms (one-way)
        if not solid_hit and self.vy >= 0:
            for mp in tilemap.moving_platforms:
                if self.rect.colliderect(mp.rect):
                    if prev_feet <= mp.rect.top + 4:
                        self.y = mp.rect.top - self.h
                        self.vy = 0
                        landed = True
                        self.riding = mp
                        # Move with platform
                        self.x += mp.dx
                        self._sync_rect()
                        break

        if landed:
            was_air = not self.on_ground
            self.on_ground = True
            self.spring_bounce = False  # Reset spring bounce on landing
            self.double_jumps_left = 1  # Reset double jump on landing
            if was_air and self.vy == 0 and abs(self.prev_vy) > 6:
                particles.emit_dust(self.x, self.feet_y)
                sound_fn("sfx_bump")
        else:
            self.on_ground = False

        self.prev_vy = self.vy
        return landed

    def _check_springs(self, tilemap, sound_fn):
        hit = tilemap.first_spring_tile(self.rect)
        if hit is not None:
            col, row = hit
            if self.vy >= 0 and self.feet_y < row * TILE_SIZE + 16:
                self.vy = SPRING_VELOCITY
                self.jumping = False  # Don't let variable-jump cut the spring bounce
                self.on_ground = False
                self.spring_bounce = True
                sound_fn("sfx_magic")
                # Activate spring animation
                tilemap.spring_timers[(col, row)] = 12

    # -----------------------------------------------------------------
    # Skill system
    # -----------------------------------------------------------------
    def try_skill(self, game, tilemap, enemies, particles, sound_fn):
        """Unified skill trigger entry point. Returns True if skill was activated."""
        if self.skill_cooldown > 0 or self.skill_active:
            return False
        if self.skill_type == SKILL_DASH:
            self._activate_dash(particles, sound_fn)
            return True
        elif self.skill_type == SKILL_SLOW_MO:
            self._activate_slow_mo(game, particles, sound_fn)
            return True
        # Double jump is handled in try_jump, not here
        return False

    def _activate_dash(self, particles, sound_fn):
        """Activate the dash skill: quick horizontal burst, invincible during dash."""
        info = self._skill_info
        self.skill_active = True
        self.skill_timer = info.get("duration", 15)
        self.dash_vx = self.facing * info.get("dash_speed", 18.0)
        self.invincible = max(self.invincible, info.get("duration", 15))
        self.skill_cooldown = info.get("cooldown", 720)
        self.on_ground = False
        self.jumping = False
        sound_fn("sfx_throw")
        particles.emit_burst(
            self.x, self.center_y, GREEN,
            count=12, speed=5, size=4, life=20
        )

    def _activate_slow_mo(self, game, particles, sound_fn):
        """Activate the slow-mo skill: slows enemies for a duration."""
        info = self._skill_info
        self.skill_active = True
        self.skill_timer = info.get("duration", 180)
        self.skill_cooldown = info.get("cooldown", 900)
        if hasattr(game, 'slow_mo_timer'):
            game.slow_mo_timer = info.get("duration", 180)
        sound_fn("sfx_magic")
        particles.emit_burst(
            self.x, self.center_y, (160, 80, 220),
            count=20, speed=4, size=5, life=30
        )

    def update_skill(self, tilemap, enemies, particles, sound_fn, defeat_fn=None):
        """Update skill state each frame. Called at end of update().
        Handles dash enemy-killing and slow-mo timer expiry."""
        if self.skill_active and self.skill_type == SKILL_SLOW_MO:
            # Slow-mo just needs timer expiry (handled in update)
            if self.skill_timer <= 0:
                self.skill_active = False
        elif self.skill_active and self.skill_type == SKILL_DASH:
            # Kill enemies in dash path (dashable: incl. spike slimes)
            for enemy in enemies:
                if not enemy.alive:
                    continue
                if self.rect.colliderect(enemy.hitbox) and enemy.dashable:
                    enemy.kill()
                    if defeat_fn:
                        defeat_fn(enemy, "dash")
                    else:
                        particles.emit_burst(
                            enemy.x + enemy.size / 2,
                            enemy.y + enemy.size / 2,
                            WHITE, count=14, speed=4, size=4, life=25
                        )
                        sound_fn("sfx_disappear")

    def activate_star(self, particles, sound_fn):
        """Activate star invincibility power-up."""
        self.star_invincible = STAR_INVINCIBILITY_FRAMES
        sound_fn("sfx_magic")
        particles.emit_burst(
            self.x, self.center_y, GOLD,
            count=20, speed=5, size=5, life=35
        )

    def reset_skill_cooldown(self):
        """Reset skill cooldown (used by charge crystals)."""
        self.skill_cooldown = 0

    def _update_animation(self):
        self.anim_timer += 1
        state = self.state
        frames = self.frames.get(state, self.frames["idle"])
        if not frames:
            frames = self.frames["idle"]

        anim_speed = 8 if state == self.WALK else 12 if state == self.CLIMB else 999
        if len(frames) > 1 and self.anim_timer % anim_speed == 0:
            self.anim_frame = (self.anim_frame + 1) % len(frames)
        elif len(frames) <= 1:
            self.anim_frame = 0

    def draw(self, surf, cam):
        # Flash during invincibility
        if self.invincible > 0 and self.invincible % 6 < 3:
            return

        state = self.state
        frames = self.frames.get(state, self.frames["idle"])
        if not frames:
            frames = self.frames["idle"]
        frame = frames[self.anim_frame % len(frames)]

        if self.facing < 0:
            frame = _get_flipped(frame)

        ox, oy = cam.offset
        # Center sprite horizontally on hitbox, align bottom
        draw_x = self.rect.centerx - frame.get_width() / 2 - ox
        draw_y = self.rect.bottom - frame.get_height() - oy + 2
        surf.blit(frame, (int(draw_x), int(draw_y)))


# ---------------------------------------------------------------------------
# Mini-boss: Block Guardian
# ---------------------------------------------------------------------------
