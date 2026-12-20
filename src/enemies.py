"""Enemies, hazards and the Block Guardian mini-boss."""

from __future__ import annotations

import math
import random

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

# Enemy
# ---------------------------------------------------------------------------
_FLIP_CACHE: dict[int, pygame.Surface] = {}
_SQUISH_CACHE: dict[tuple, pygame.Surface] = {}
_FROG_SHADOW_CACHE: dict[int, pygame.Surface] = {}
_SHOCKWAVE_CACHE: dict[int, pygame.Surface] = {}


def _get_flipped(frame: pygame.Surface) -> pygame.Surface:
    key = id(frame)
    flipped = _FLIP_CACHE.get(key)
    if flipped is None:
        if len(_FLIP_CACHE) > 512:
            _FLIP_CACHE.clear()
        flipped = pygame.transform.flip(frame, True, False)
        _FLIP_CACHE[key] = flipped
    return flipped


def _get_squished(frame: pygame.Surface, size: int, h: int) -> pygame.Surface:
    key = (id(frame), size, h)
    squished = _SQUISH_CACHE.get(key)
    if squished is None:
        if len(_SQUISH_CACHE) > 256:
            _SQUISH_CACHE.clear()
        squished = pygame.transform.smoothscale(frame, (size, h))
        _SQUISH_CACHE[key] = squished
    return squished


def _get_frog_shadow(alpha: int) -> pygame.Surface:
    shadow = _FROG_SHADOW_CACHE.get(alpha)
    if shadow is None:
        shadow = pygame.Surface((36, 10), pygame.SRCALPHA)
        pygame.draw.ellipse(shadow, (20, 20, 30, alpha), shadow.get_rect())
        _FROG_SHADOW_CACHE[alpha] = shadow
    return shadow


ENEMY_DATA = {
    "e": {"type": "slime",      "sprites": "slime",      "stompable": True,  "speed": 1.5},
    "q": {"type": "bee",        "sprites": "bee",        "stompable": True,  "speed": 2.0},
    "z": {"type": "saw",        "sprites": "saw",        "stompable": False, "speed": 0},
    "Z": {"type": "saw_track",  "sprites": "saw",        "stompable": False, "speed": 1.2},
    "f": {"type": "fish",       "sprites": "fish_blue",  "stompable": True,  "speed": 1.5},
    "w": {"type": "vfish",      "sprites": "fish_purple", "stompable": True, "speed": 1.2},
    "v": {"type": "fly",        "sprites": "fly",        "stompable": True,  "speed": 2.5},
    "n": {"type": "snail",      "sprites": "snail",      "stompable": True,  "speed": 0.8},
    "a": {"type": "fire_slime", "sprites": "slime_fire", "stompable": True,  "speed": 1.7},
    "s": {"type": "spike_slime","sprites": "slime_spike","stompable": False, "speed": 1.25,
          "dashable": True},
    "h": {"type": "frog",       "sprites": "frog",       "stompable": True,  "speed": 2.4},
}


class Enemy:
    def __init__(self, col: int, row: int, kind: str):
        self.col = col
        self.row = row
        self.kind = kind
        data = ENEMY_DATA[kind]
        self.etype = data["type"]
        self.stompable = data["stompable"]
        # Dash/star can destroy armoured-but-not-indestructible enemies
        # (spike slime yes, saws never).
        self.dashable = data.get("dashable", self.stompable)
        self.base_speed = data["speed"]
        self.sprites = assets.load_enemy_set(ENEMY_SCALE).get(data["sprites"], {})

        # Use first frame to determine size
        first = self.sprites.get("walk", self.sprites.get("fly", self.sprites.get("spin", [None])))[0]
        self.size = first.get_width() if first else TILE_SIZE
        self.x = col * TILE_SIZE + (TILE_SIZE - self.size) / 2
        self.y = row * TILE_SIZE + (TILE_SIZE - self.size) / 2
        self.start_x = self.x
        self.start_y = self.y

        self.vx = -self.base_speed if self.etype != "saw" else 0
        self.vy = 0.0
        self.dir = -1  # facing left initially
        self.alive = True
        self.dead_timer = 0

        # Hitbox (slightly smaller than sprite)
        pad = self.size * 0.15
        self.pad = pad
        self.hitbox = pygame.Rect(
            self.x + pad, self.y + pad,
            self.size - pad * 2, self.size - pad * 2
        )
        self._check_rect = pygame.Rect(
            self.x + pad, self.y,
            self.size - pad * 2, self.size
        )
        self._frames = None

        # Animation
        self.anim_timer = 0
        self.anim_frame = 0

        # Type-specific patrol flavour:
        #   bee  — wide horizontal sweeps with a gentle bob
        #   fly  — tight horizontal range with tall vertical swoops
        self.fly_base_y = self.y
        self.fly_phase = random.uniform(0, math.tau)
        if self.etype == "bee":
            self.fly_amp = random.uniform(15, 25)
            self.patrol_range = 6 * TILE_SIZE
        elif self.etype == "fly":
            self.fly_amp = random.uniform(60, 90)
            self.patrol_range = 2 * TILE_SIZE
        else:
            self.fly_amp = random.uniform(30, 60)
            self.patrol_range = 6 * TILE_SIZE  # patrol distance

        # Saw track (moving saw): sinusoidal travel around the anchor
        self.track_len = 2 * TILE_SIZE
        self.track_phase = random.uniform(0, math.tau)

        # Kicked-shell bookkeeping (snail)
        self.kicked = False

        # Snail shell state
        self.in_shell = False
        self.shell_timer = 0

    def _anim_frames(self) -> list:
        if self.etype in ("slime", "fire_slime", "spike_slime"):
            return self.sprites.get("walk", self.sprites.get("rest", []))
        if self.etype == "bee":
            return self.sprites.get("fly", self.sprites.get("rest", []))
        if self.etype in ("saw", "saw_track"):
            return self.sprites.get("spin", self.sprites.get("rest", []))
        if self.etype in ("fish", "vfish"):
            return self.sprites.get("swim", self.sprites.get("rest", []))
        if self.etype == "fly":
            return self.sprites.get("fly", self.sprites.get("rest", []))
        if self.etype == "snail":
            if self.in_shell:
                return self.sprites.get("shell", self.sprites.get("rest", []))
            return self.sprites.get("walk", self.sprites.get("rest", []))
        if self.etype == "frog":
            if self.vy < -1:
                return self.sprites.get("jump", self.sprites.get("rest", []))
            return self.sprites.get("idle", self.sprites.get("rest", []))
        return self.sprites.get("rest", [])

    def _update_animation(self):
        self.anim_timer += 1
        frames = self._anim_frames()
        self._frames = frames
        if len(frames) > 1 and self.anim_timer % 12 == 0:
            self.anim_frame = (self.anim_frame + 1) % len(frames)

    def update(self, tilemap):
        if not self.alive:
            self.dead_timer += 1
            return

        self._update_animation()

        if self.etype in ("slime", "snail", "fire_slime", "spike_slime"):
            self._update_walker(tilemap)
        elif self.etype == "frog":
            self._update_frog(tilemap)
        elif self.etype == "bee" or self.etype == "fly":
            self._update_flyer()
        elif self.etype == "saw":
            self._update_saw()
        elif self.etype == "saw_track":
            self._update_saw_track()
        elif self.etype == "fish":
            self._update_fish(tilemap)
        elif self.etype == "vfish":
            self._update_vfish(tilemap)

        # Update hitbox
        pad = self.pad
        self.hitbox.x = self.x + pad
        self.hitbox.y = self.y + pad

        # Snail shell recovery
        if self.in_shell:
            self.shell_timer -= 1
            if self.shell_timer <= 0:
                self.in_shell = False
                # Restore walking speed — vx decayed to ~0 during shell
                self.vx = -self.base_speed if self.dir < 0 else self.base_speed

    def _update_walker(self, tilemap):
        # ---- Gravity: keep walkers grounded ----
        self.vy += GRAVITY
        if self.vy > MAX_FALL_SPEED:
            self.vy = MAX_FALL_SPEED
        prev_bottom = self.y + self.size
        self.y += self.vy

        pad = self.pad
        # Full-height rect for ground detection — bottom extends to enemy's
        # feet (self.y + self.size) so collision is detected immediately on
        # contact, not pad-pixels late (which causes sinking & one-way tunneling).
        check_rect = self._check_rect
        check_rect.x = self.x + pad
        check_rect.y = self.y
        check_rect.w = self.size - pad * 2
        check_rect.h = self.size

        landed = False
        # Solid ground collision (landing on top of solid tiles)
        if self.vy > 0:
            top = tilemap.solid_landing_top(check_rect)
            if top is not None:
                self.y = top - self.size
                self.vy = 0
                landed = True
        # One-way platform collision (only when falling from above)
        if not landed and self.vy >= 0:
            top = tilemap.oneway_landing_top(check_rect, prev_bottom)
            if top is not None:
                self.y = top - self.size
                self.vy = 0

        # ---- In-shell snail: decelerate, limited movement ----
        if self.in_shell:
            # Kicked shells travel further (gentler decay) but stay capped.
            decay = 0.96 if self.kicked else 0.8
            self.vx *= decay
            if abs(self.vx) < 0.05:
                self.vx = 0
                self.kicked = False
            else:
                self.x += self.vx
                # Wall collision for in-shell snail (hitbox reused as scratch)
                hb = self.hitbox
                hb.x = self.x + pad
                hb.y = self.y + pad
                if tilemap.rect_collides_solid(hb):
                    self.x -= self.vx
                    self.vx = -self.vx
            self.hitbox.x = self.x + pad
            self.hitbox.y = self.y + pad
            return

        # ---- Horizontal movement ----
        self.x += self.vx
        hb = self.hitbox
        hb.x = self.x + pad
        hb.y = self.y + pad

        # Turn at walls
        if tilemap.rect_collides_solid(hb):
            self.x -= self.vx
            self.vx = -self.vx
            self.dir = -self.dir

        # Turn at edges (check if there's ground ahead of the leading foot)
        # When moving right, check near the right edge of the sprite
        # When moving left, check near the left edge of the sprite
        turn = False
        if self.vx > 0:
            ahead_x = self.x + self.size * 0.85
        else:
            ahead_x = self.x + self.size * 0.15
        foot_y = self.y + self.size
        check_col = int(ahead_x // TILE_SIZE)
        check_row = int(foot_y // TILE_SIZE)
        # Check for ground at the SAME level as the current platform only.
        # Using max_depth=1 prevents walkers from walking off high platforms
        # just because there's ground far below.
        has_ground = tilemap.has_ground_below(check_col, check_row, max_depth=1)
        if not has_ground:
            turn = True

        # Clamp patrol range
        if abs(self.x - self.start_x) > self.patrol_range:
            turn = True

        # Only flip once even if both conditions are true (avoids double-flip
        # cancel-out where enemy walks off the edge at patrol boundary)
        if turn:
            self.vx = -self.vx
            self.dir = -self.dir

    def _update_flyer(self):
        self.x += self.vx
        self.fly_phase += 0.04
        self.y = self.fly_base_y + math.sin(self.fly_phase) * self.fly_amp
        # Turn at patrol range
        if self.x > self.start_x + self.patrol_range:
            self.vx = -abs(self.vx)
            self.dir = -1
        elif self.x < self.start_x - self.patrol_range:
            self.vx = abs(self.vx)
            self.dir = 1

    def _update_saw(self):
        # Stationary rotating saw
        pass

    def _update_saw_track(self):
        """Saw gliding along a short horizontal track (endpoints previewed).

        Sinusoidal motion keeps it predictable: players read the track and
        time their crossing.
        """
        self.track_phase += self.base_speed * 0.02
        self.x = self.start_x + math.sin(self.track_phase) * self.track_len
        self.dir = 1 if math.cos(self.track_phase) >= 0 else -1

    def _update_vfish(self, tilemap):
        """Vertical fish: patrols its water column up and down."""
        col = int((self.x + self.size / 2) // TILE_SIZE)
        bounds = tilemap.water_bounds(col)
        if bounds is None:
            return  # never swim out of water
        top = bounds[0] * TILE_SIZE
        bottom = (bounds[1] + 1) * TILE_SIZE - self.size
        self.fly_phase += self.base_speed * 0.02
        center = (top + bottom) / 2
        amp = max(0.0, (bottom - top) / 2 - 4)
        self.y = center + math.sin(self.fly_phase) * amp
        self.dir = 1 if math.cos(self.fly_phase) >= 0 else -1
        # Gentle horizontal sway, clamped inside the water column
        self.x = self.start_x + math.sin(self.fly_phase * 0.5) * 10

    def _update_frog(self, tilemap):
        """Pause, then leap in a readable arc so players can anticipate it."""
        if not hasattr(self, "jump_wait"):
            self.jump_wait = 50
        self.vy = min(MAX_FALL_SPEED, self.vy + GRAVITY)
        prev_bottom = self.y + self.size
        self.y += self.vy
        pad = self.pad
        body = self._check_rect
        body.x = self.x + pad
        body.y = self.y
        body.w = self.size - pad * 2
        body.h = self.size
        landed = False
        if self.vy >= 0:
            top = tilemap.solid_landing_top(body)
            if top is not None:
                self.y = top - self.size
                self.vy = 0
                landed = True
            else:
                top = tilemap.oneway_landing_top(body, prev_bottom)
                if top is not None:
                    self.y = top - self.size
                    self.vy = 0
                    landed = True
        if landed:
            self.jump_wait -= 1
            if self.jump_wait <= 0:
                self.vy = -11.5
                self.vx = self.dir * self.base_speed
                self.jump_wait = 65
        else:
            self.x += self.vx
        if abs(self.x - self.start_x) > self.patrol_range:
            self.dir *= -1
            self.vx = self.dir * self.base_speed

    def _update_fish(self, tilemap):
        self.fly_phase += 0.03
        col = int((self.x + self.size / 2) // TILE_SIZE)
        bounds = tilemap.water_bounds(col)
        target_y = self.fly_base_y + math.sin(self.fly_phase) * 20
        if bounds is not None:
            top = bounds[0] * TILE_SIZE
            bottom = (bounds[1] + 1) * TILE_SIZE - self.size
            self.y = max(top, min(target_y, bottom))
        else:
            self.y = target_y

        next_x = self.x + self.vx
        next_col = int((next_x + self.size / 2) // TILE_SIZE)
        next_row = int((self.y + self.size / 2) // TILE_SIZE)
        if not tilemap.is_water_at(next_col, next_row):
            self.vx = -self.vx
            self.dir = -self.dir
        else:
            self.x = next_x
        if self.x > self.start_x + self.patrol_range:
            self.vx = -abs(self.vx)
            self.dir = -1
        elif self.x < self.start_x - self.patrol_range:
            self.vx = abs(self.vx)
            self.dir = 1

    def stomp(self):
        """Called when the player stomps this enemy from above."""
        if not self.stompable:
            return False
        if self.etype == "snail":
            if not self.in_shell:
                self.in_shell = True
                self.shell_timer = 180  # 3 seconds in shell
                self.vx *= 0.3
                self.kicked = False
                return True  # bounced but not killed
            else:
                self.alive = False
                return True
        self.alive = False
        return True

    def kick(self, direction: int) -> bool:
        """Kick a stationary shelled snail; speed capped, chain hits limited."""
        if self.etype == "snail" and self.in_shell and abs(self.vx) < 1.5:
            self.vx = (1 if direction > 0 else -1) * 6.0
            self.kicked = True
            return True
        return False

    def kill(self):
        self.alive = False

    @property
    def rect(self) -> pygame.Rect:
        return pygame.Rect(int(self.x), int(self.y), self.size, self.size)

    def _get_frame(self):
        """Get current animation frame, flipped if needed (cached)."""
        frames = self._frames
        if frames is None:
            frames = self._anim_frames()
            self._frames = frames
        elif self.etype == "snail":
            want = self.sprites.get(
                "shell" if self.in_shell else "walk",
                self.sprites.get("rest", []))
            if want is not frames:
                frames = want
                self._frames = frames
        elif self.etype == "frog":
            want = self.sprites.get(
                "jump" if self.vy < -1 else "idle",
                self.sprites.get("rest", []))
            if want is not frames:
                frames = want
                self._frames = frames
        if not frames:
            return None
        frame = frames[self.anim_frame % len(frames)]
        if self.dir < 0:
            frame = _get_flipped(frame)
        return frame

    def draw(self, surf, cam):
        if not self.alive and self.dead_timer > 20:
            return
        frame = self._get_frame()
        if frame is None:
            return
        ox, oy = cam.offset

        if not self.alive:
            # Squish effect
            t = self.dead_timer / 20
            h = max(4, int(self.size * (1 - t)))
            frame = _get_squished(frame, self.size, h)
            surf.blit(frame, (int(self.x - ox), int(self.y + (self.size - h) - oy)))
            return

        # Saw track: preview the travel path so the hazard is readable.
        if self.etype == "saw_track":
            track = getattr(self, "_track_sprite", None)
            if track is None:
                track = pygame.Surface((int(self.track_len * 2) + 8, 9), pygame.SRCALPHA)
                track_col = (150, 150, 160)
                tw = track.get_width()
                pygame.draw.line(track, track_col, (4, 4), (tw - 4, 4), 2)
                pygame.draw.circle(track, track_col, (4, 4), 4)
                pygame.draw.circle(track, track_col, (tw - 4, 4), 4)
                self._track_sprite = track
            x0 = int(self.start_x - self.track_len + self.size / 2 - ox)
            y = int(self.y + self.size / 2 - oy)
            surf.blit(track, (x0 - 4, y - 4))

        # Frog: telegraphed leap — landing shadow grows as takeoff nears,
        # and the body squashes just before the jump.
        if self.etype == "frog" and self.vy == 0:
            wait = getattr(self, "jump_wait", 99)
            if wait < 25:
                flight = 2 * 11.5 / GRAVITY
                dx = self.dir * self.base_speed * flight
                offset = (self.x + dx) - self.start_x
                offset = max(-self.patrol_range, min(self.patrol_range, offset))
                lx = self.start_x + offset + self.size / 2
                ground_y = int(self.y + self.size - 4 - oy)
                alpha = min(110, 30 + (25 - wait) * 5)
                surf.blit(_get_frog_shadow(alpha),
                          (int(lx - 18 - ox), ground_y))
            if wait < 10:
                frame = _get_squished(
                    frame, self.size, max(4, int(self.size * 0.85)))
                surf.blit(frame, (int(self.x - ox),
                                  int(self.y + self.size - frame.get_height() - oy)))
                return

        surf.blit(frame, (int(self.x - ox), int(self.y - oy)))


# ---------------------------------------------------------------------------
# Player
# ---------------------------------------------------------------------------

# Mini-boss: Block Guardian
# ---------------------------------------------------------------------------
class ShockWave:
    """Ground-hugging wave the guardian emits on landing.  Jumpable."""

    SPEED = 4.5
    HEIGHT = 18
    WIDTH = 14

    def __init__(self, x: float, floor_top: float, direction: int, max_travel: float):
        self.x = x
        self.y = floor_top - self.HEIGHT
        self.dir = direction
        self.travel_left = max_travel

    @property
    def rect(self) -> pygame.Rect:
        return pygame.Rect(int(self.x - self.WIDTH / 2), int(self.y),
                           self.WIDTH, self.HEIGHT)

    @property
    def alive(self) -> bool:
        return self.travel_left > 0

    def update(self):
        self.x += self.dir * self.SPEED
        self.travel_left -= self.SPEED

    def draw(self, surf, cam, frame: int):
        ox, oy = cam.offset
        r = self.rect
        alpha = min(230, 160 + (frame % 8) * 10)
        wave = _SHOCKWAVE_CACHE.get(alpha)
        if wave is None:
            wave = pygame.Surface((self.WIDTH, self.HEIGHT), pygame.SRCALPHA)
            wave.fill((240, 170, 60, alpha))
            _SHOCKWAVE_CACHE[alpha] = wave
        surf.blit(wave, (int(r.x - ox), int(r.y - oy)))


class BlockGuardian:
    """Three-phase mini-boss guarding the Sky Temple exit.

    Cycle: WARNING (0.75 s landing marker) -> FALLING (drops from the sky)
    -> CHARGE (0.25 s flash) -> SHOCKWAVE (two jumpable ground waves)
    -> VULNERABLE (2.5 s stomp window).  Three stomps win and open the door.

    Fair-play rules: the guardian only wakes once the player has landed
    inside the arena, it only hurts with telegraphed attacks (the fall and
    the shockwaves), and it is harmless to touch while VULNERABLE, so every
    character can win without taking damage.  Skills never skip the fight;
    slow-mo stretches every timer; pausing freezes the boss because
    update() simply isn't called then.
    """

    HIDDEN = "hidden"
    WARNING = "warning"
    FALLING = "falling"
    CHARGE = "charge"
    SHOCKWAVE = "shockwave"
    VULNERABLE = "vulnerable"
    SQUASHED = "squashed"
    DEFEATED = "defeated"

    WARNING_TIME = 45       # >= 0.5 s readable telegraph (0.75 s)
    CHARGE_TIME = 15        # extra tell before the shockwave fires
    VULNERABLE_TIME = 150   # 2.5 s stomp window
    SQUASHED_TIME = 25
    MAX_HITS = 3

    def __init__(self, col: int, row: int, arena_left: float, arena_right: float):
        self.size = TILE_SIZE
        self.arena_left = arena_left
        self.arena_right = arena_right
        self.floor_top = (row + 1) * TILE_SIZE
        self.anchor_x = col * TILE_SIZE
        self.trigger_x = arena_left - TILE_SIZE  # wakes as the player enters

        def sprite(name: str) -> pygame.Surface:
            return pygame.transform.smoothscale(
                assets.get_enemy(name), (self.size, self.size))

        self.sprite_idle = sprite("block_idle")
        self.sprite_fall = sprite("block_fall")
        self.sprite_rest = sprite("block_rest")
        # Pre-render costly transient visuals once.
        self._flat_sprite = pygame.transform.smoothscale(
            self.sprite_rest, (self.size, max(6, self.size // 4)))
        self._flash_sprite = self.sprite_idle.copy()
        self._flash_sprite.fill((255, 255, 255, 90),
                                special_flags=pygame.BLEND_RGBA_ADD)
        self._column_sprite = pygame.Surface(
            (6, max(1, int(self.floor_top))), pygame.SRCALPHA)
        self._column_sprite.fill((220, 60, 60, 255))
        self._marker_cache: dict[int, pygame.Surface] = {}
        self.reset()

    # ---- state helpers ----
    def reset(self):
        """Fresh fight (also used when the player respawns)."""
        self.state = self.HIDDEN
        self.hits = self.MAX_HITS
        self.timer = 0
        self.x = float(self.anchor_x)
        self.y = float(self.floor_top - self.size)
        self.vy = 0.0
        self.target_x = float(self.anchor_x)
        self.waves: list[ShockWave] = []
        self.fade = 255

    @property
    def activated(self) -> bool:
        return self.state != self.HIDDEN

    @property
    def defeated(self) -> bool:
        return self.state == self.DEFEATED

    @property
    def center_x(self) -> float:
        return self.x + self.size / 2

    @property
    def rect(self) -> pygame.Rect:
        return pygame.Rect(int(self.x), int(self.y), self.size, self.size)

    def wave_threat(self, px: float) -> bool:
        """True when a live wave is close enough to force a jump at ``px``."""
        return any(w.alive and abs(w.x - px) < 70 for w in self.waves)

    def _start_warning(self, player):
        self.state = self.WARNING
        self.timer = self.WARNING_TIME
        self.target_x = max(self.arena_left + TILE_SIZE,
                            min(player.center_x,
                                self.arena_right - TILE_SIZE * 2))

    # ---- frame update ----
    def update(self, player, particles, sound_fn, camera=None):
        if self.state == self.HIDDEN:
            # Wake only once the player has landed inside the arena, so the
            # first landing marker is always dodgeable.
            if player.center_x > self.trigger_x and player.on_ground:
                self._start_warning(player)
                sound_fn("sfx_magic")
            return
        if self.state == self.DEFEATED:
            self.fade = max(0, self.fade - 4)
            return

        if self.state == self.WARNING:
            self.timer -= 1
            if self.timer <= 0:
                self.state = self.FALLING
                self.x = float(self.target_x)
                self.y = float(-self.size)
                self.vy = 2.0
        elif self.state == self.FALLING:
            self.vy = min(14.0, self.vy + GRAVITY)
            self.y += self.vy
            if self.y >= self.floor_top - self.size:
                self.y = float(self.floor_top - self.size)
                self.state = self.CHARGE
                self.timer = self.CHARGE_TIME
                sound_fn("sfx_bump")
                if camera:
                    camera.shake(8, 18)
                particles.emit_burst(self.center_x, self.floor_top,
                                     (200, 200, 210), count=16, speed=5,
                                     size=5, life=25)
        elif self.state == self.CHARGE:
            self.timer -= 1
            if self.timer <= 0:
                self.state = self.SHOCKWAVE
                self.waves = [
                    ShockWave(self.center_x, self.floor_top, -1, 5 * TILE_SIZE),
                    ShockWave(self.center_x, self.floor_top, 1, 5 * TILE_SIZE),
                ]
                sound_fn("sfx_throw")
        elif self.state == self.SHOCKWAVE:
            for wave in self.waves:
                wave.update()
            self.waves = [w for w in self.waves if w.alive]
            if not self.waves:
                self.state = self.VULNERABLE
                self.timer = self.VULNERABLE_TIME
        elif self.state == self.VULNERABLE:
            self.timer -= 1
            if self.timer <= 0:
                self._start_warning(player)
                sound_fn("sfx_magic")
        elif self.state == self.SQUASHED:
            self.timer -= 1
            if self.timer <= 0:
                if self.hits <= 0:
                    self.state = self.DEFEATED
                    sound_fn("sfx_disappear")
                    particles.emit_burst(self.center_x, self.y, GOLD,
                                         count=30, speed=6, size=6, life=40)
                else:
                    self._start_warning(player)
                    sound_fn("sfx_magic")

        # ---- Player contact ----
        # Only telegraphed attacks hurt: the falling body and the waves.
        # While VULNERABLE the guardian is harmless and stompable.
        if self.state in (self.FALLING, self.CHARGE, self.SHOCKWAVE,
                          self.VULNERABLE):
            if player.rect.colliderect(self.rect):
                stomp = (player.vy > 0 and
                         player.prev_feet_y <= self.rect.top + 12)
                if stomp and self.state == self.VULNERABLE:
                    self.hits -= 1
                    self.state = self.SQUASHED
                    self.timer = self.SQUASHED_TIME
                    player.vy = JUMP_VELOCITY * 0.7
                    player.jumping = True
                    player.on_ground = False
                    sound_fn("sfx_bump")
                    particles.emit_burst(self.center_x, self.y, YELLOW,
                                         count=18, speed=5, size=5, life=30)
                    if camera:
                        camera.shake(5, 10)
                elif self.state != self.VULNERABLE and player.take_damage():
                    dx = player.center_x - self.center_x
                    player.vx = 6 if dx > 0 else -6
                    sound_fn("sfx_hurt")
                    if camera:
                        camera.shake(8, 15)

        # Waves burn on touch (jump over them)
        for wave in self.waves:
            if wave.alive and player.rect.colliderect(wave.rect):
                if player.take_damage():
                    sound_fn("sfx_hurt")
                    if camera:
                        camera.shake(6, 12)

    # ---- drawing ----
    def draw(self, surf, cam, frame: int):
        if self.state == self.HIDDEN:
            return
        ox, oy = cam.offset

        if self.state == self.WARNING:
            # Growing landing marker plus a faint drop column.
            cx = self.target_x + TILE_SIZE / 2
            t = 1.0 - self.timer / self.WARNING_TIME
            w_f = 20 + 44 * t
            w = int(w_f)
            column = self._column_sprite
            column.set_alpha(40 + int(50 * t))
            surf.blit(column, (int(cx - 3 - ox), int(-oy)))
            marker = self._marker_cache.get(w)
            if marker is None:
                marker = pygame.Surface((max(1, w), 12), pygame.SRCALPHA)
                pygame.draw.ellipse(marker, (220, 60, 60, 255),
                                    marker.get_rect())
                self._marker_cache[w] = marker
            marker.set_alpha(120 + int(80 * t))
            surf.blit(marker, (int(cx - w_f / 2 - ox), int(self.floor_top - 8 - oy)))
        elif self.state == self.DEFEATED:
            flat = self._flat_sprite
            flat.set_alpha(self.fade)
            surf.blit(flat, (int(self.x - ox),
                             int(self.floor_top - flat.get_height() - oy)))
        else:
            sprite = self.sprite_fall if self.state == self.FALLING \
                else self.sprite_rest if self.state in (self.VULNERABLE,
                                                        self.SQUASHED) \
                else self.sprite_idle
            if self.state == self.SQUASHED:
                sprite = _get_squished(sprite, self.size,
                                       max(6, self.size // 2))
                surf.blit(sprite, (int(self.x - ox),
                                   int(self.floor_top - sprite.get_height() - oy)))
            else:
                if self.state == self.CHARGE and frame % 6 < 3:
                    sprite = self._flash_sprite
                surf.blit(sprite, (int(self.x - ox), int(self.y - oy)))
            # Remaining-hit pips above the guardian
            if self.state in (self.CHARGE, self.SHOCKWAVE, self.VULNERABLE):
                for i in range(self.MAX_HITS):
                    color = RED if i < self.hits else (70, 70, 80)
                    pygame.draw.rect(
                        surf, color,
                        (int(self.center_x - 24 + i * 18 - ox),
                         int(self.y - 16 - oy), 12, 8))

        for wave in self.waves:
            wave.draw(surf, cam, frame)
