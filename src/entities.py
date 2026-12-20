"""
entities.py - Shared core entities (Camera, ParticleSystem, Collectible,
MovingPlatform, FirePatch).  Player, enemies and the boss live in player.py /
enemies.py and are re-exported lazily for backwards compatibility.

Collision model:
  * AABB (Axis-Aligned Bounding Box) with separate-axis resolution.
  * Solid tiles block movement on both axes.
  * One-way platforms only block when the entity is falling and its
    previous bottom edge was above the platform top.
  * Springs are solid; landing on one from above launches the entity upward.
"""

import math
import random
from dataclasses import dataclass

import pygame

from . import assets
from .constants import (
    TILE_SIZE, SCREEN_WIDTH, SCREEN_HEIGHT,
    GRAVITY, MAX_FALL_SPEED, JUMP_VELOCITY, JUMP_CUT_VELOCITY,
    PLAYER_FRICTION, PLAYER_MAX_SPEED,
    CLIMB_SPEED, COYOTE_TIME, JUMP_BUFFER, SPRING_VELOCITY,
    INVINCIBILITY_FRAMES, PLAYER_SCALE, ENEMY_SCALE, COLLECTIBLE_SCALE,
    STARTING_HEALTH, MAX_HEALTH,
    SKILL_NONE, SKILL_DASH, SKILL_DOUBLE_JUMP, SKILL_SLOW_MO,
    CHARACTER_SKILLS, STAR_INVINCIBILITY_FRAMES,
        WHITE, RED, GREEN, BLUE, YELLOW, GOLD, PURPLE, ORANGE,
)


# ---------------------------------------------------------------------------
# Camera
# ---------------------------------------------------------------------------
class Camera:
    """Smooth-following camera clamped to level bounds."""

    def __init__(self, level_w: int, level_h: int):
        self.x = 0.0
        self.y = 0.0
        self.level_w = level_w
        self.level_h = level_h
        self.shake_timer = 0
        self.shake_intensity = 0
        self.shake_enabled = True
        self._offset_cache = None

    def update(self, target_x: float, target_y: float):
        # Smooth lerp towards target
        tx = target_x - SCREEN_WIDTH / 2
        ty = target_y - SCREEN_HEIGHT / 2
        self.x += (tx - self.x) * 0.12
        self.y += (ty - self.y) * 0.12
        # Clamp
        lw = self.level_w - SCREEN_WIDTH
        lh = self.level_h - SCREEN_HEIGHT
        if lw < 0:
            lw = 0
        if lh < 0:
            lh = 0
        self.x = 0 if self.x < 0 else (lw if self.x > lw else self.x)
        self.y = 0 if self.y < 0 else (lh if self.y > lh else self.y)
        # Screen shake
        if self.shake_timer > 0:
            self.shake_timer -= 1
        self._offset_cache = None

    def shake(self, intensity: int = 6, duration: int = 12):
        if not self.shake_enabled:
            return
        self.shake_intensity = intensity
        self.shake_timer = duration
        self._offset_cache = None

    def begin_draw(self):
        """Compute the frame's offset once (shake jitter stays consistent)."""
        ox = self.x
        oy = self.y
        if self.shake_timer > 0 and self.shake_enabled:
            si = self.shake_intensity
            ox += random.randint(-si, si)
            oy += random.randint(-si, si)
        self._offset_cache = (ox, oy)

    @property
    def offset(self) -> tuple[float, float]:
        cached = self._offset_cache
        if cached is not None:
            return cached
        ox = self.x
        oy = self.y
        if self.shake_timer > 0 and self.shake_enabled:
            ox += random.randint(-self.shake_intensity, self.shake_intensity)
            oy += random.randint(-self.shake_intensity, self.shake_intensity)
        return (ox, oy)

    def apply(self, rect: pygame.Rect) -> pygame.Rect:
        ox, oy = self.offset
        return rect.move(-ox, -oy)


# ---------------------------------------------------------------------------
# Particles
# ---------------------------------------------------------------------------
_PARTICLE_SPRITE_CACHE: dict[tuple[int, tuple], pygame.Surface] = {}


def _get_particle_sprite(radius: int, color) -> pygame.Surface:
    """Shared circular sprite per (radius, colour); alpha is applied per blit."""
    rgb = (color[0], color[1], color[2])
    key = (radius, rgb)
    sprite = _PARTICLE_SPRITE_CACHE.get(key)
    if sprite is None:
        if len(_PARTICLE_SPRITE_CACHE) > 256:
            _PARTICLE_SPRITE_CACHE.clear()
        sprite = pygame.Surface((radius * 2, radius * 2), pygame.SRCALPHA)
        pygame.draw.circle(sprite, rgb, (radius, radius), radius)
        _PARTICLE_SPRITE_CACHE[key] = sprite
    return sprite


@dataclass(slots=True)
class Particle:
    x: float
    y: float
    vx: float
    vy: float
    life: int
    max_life: int
    color: tuple
    size: float
    gravity: float = 0.3

    def update(self):
        self.x += self.vx
        self.y += self.vy
        self.vy += self.gravity
        self.vx *= 0.96
        self.life -= 1

    @property
    def alive(self) -> bool:
        return self.life > 0

    def draw(self, surf: pygame.Surface, cam: Camera):
        ox, oy = cam.offset
        alpha = self.life / self.max_life
        r = max(1, int(self.size * alpha))
        a = max(0, int(255 * alpha))
        sprite = _get_particle_sprite(r, self.color)
        sprite.set_alpha(a)
        surf.blit(sprite, (int(self.x - ox - r), int(self.y - oy - r)))


_FLOAT_TEXT_CACHE: dict[tuple, tuple[pygame.Surface, int]] = {}


def _get_float_text_surface(text: str, color) -> tuple[pygame.Surface, int]:
    key = (text, color)
    cached = _FLOAT_TEXT_CACHE.get(key)
    if cached is None:
        if len(_FLOAT_TEXT_CACHE) > 256:
            _FLOAT_TEXT_CACHE.clear()
        font = assets.get_font(18, bold=True)
        surf = font.render(text, True, color)
        cached = (surf, surf.get_width() // 2)
        _FLOAT_TEXT_CACHE[key] = cached
    return cached


class ParticleSystem:
    def __init__(self):
        self.particles: list[Particle] = []
        self.float_texts: list = []

    def emit_burst(self, x, y, color, count=12, speed=4, size=4, life=30, gravity=0.3):
        for _ in range(count):
            ang = random.uniform(0, math.tau)
            spd = random.uniform(speed * 0.3, speed)
            self.particles.append(Particle(
                x=x, y=y,
                vx=math.cos(ang) * spd,
                vy=math.sin(ang) * spd - 1,
                life=life,
                max_life=life,
                color=color,
                size=random.uniform(size * 0.6, size * 1.4),
                gravity=gravity,
            ))

    def emit_dust(self, x, y, count=6):
        for _ in range(count):
            self.particles.append(Particle(
                x=x + random.uniform(-8, 8),
                y=y,
                vx=random.uniform(-2, 2),
                vy=random.uniform(-2, -0.5),
                life=20,
                max_life=20,
                color=(200, 190, 170),
                size=random.uniform(2, 4),
                gravity=0.15,
            ))

    def emit_trail(self, x, y, color, count=3):
        for _ in range(count):
            self.particles.append(Particle(
                x=x + random.uniform(-4, 4),
                y=y + random.uniform(-4, 4),
                vx=random.uniform(-0.5, 0.5),
                vy=random.uniform(-0.5, 0.5),
                life=15,
                max_life=15,
                color=color,
                size=random.uniform(2, 5),
                gravity=0,
            ))

    def emit_float_text(self, x, y, text, color, life=45):
        self.float_texts.append({
            'x': x, 'y': y, 'text': text, 'color': color,
            'life': life, 'max_life': life, 'vy': -1.5,
        })

    def update(self):
        particles = self.particles
        if particles:
            write = 0
            for p in particles:
                if p.life > 0:
                    particles[write] = p
                    write += 1
            if write < len(particles):
                del particles[write:]
            for p in particles:
                p.update()
        # Update floating texts (in-place compaction, no per-frame list copies)
        texts = self.float_texts
        if texts:
            write = 0
            for ft in texts:
                ft['y'] += ft['vy']
                ft['vy'] *= 0.95
                ft['life'] -= 1
                if ft['life'] > 0:
                    texts[write] = ft
                    write += 1
            if write < len(texts):
                del texts[write:]

    def draw(self, surf, cam):
        for p in self.particles:
            p.draw(surf, cam)
        # Draw floating texts
        if not self.float_texts:
            return
        ox, oy = cam.offset
        for ft in self.float_texts:
            alpha = min(255, int(255 * ft['life'] / ft['max_life'] * 1.5))
            txt, half_w = _get_float_text_surface(ft['text'], ft['color'])
            txt.set_alpha(alpha)
            surf.blit(txt, (ft['x'] - ox - half_w, ft['y'] - oy))


# ---------------------------------------------------------------------------
# Collectibles
# ---------------------------------------------------------------------------
COLLECTIBLE_DATA = {
    "o": {"sprite": "coin_bronze",      "score": 1,   "sound": "sfx_coin",   "color": (200, 140, 60)},
    "O": {"sprite": "coin_silver",      "score": 5,   "sound": "sfx_coin",   "color": (200, 200, 210)},
    "0": {"sprite": "coin_gold",        "score": 10,  "sound": "sfx_coin",   "color": GOLD},
    "b": {"sprite": "gem_blue",         "score": 20,  "sound": "sfx_gem",    "color": BLUE},
    "g": {"sprite": "gem_green",        "score": 20,  "sound": "sfx_gem",    "color": GREEN},
    "r": {"sprite": "gem_red",          "score": 20,  "sound": "sfx_gem",    "color": RED},
    "y": {"sprite": "gem_yellow",       "score": 20,  "sound": "sfx_gem",    "color": YELLOW},
    "H": {"sprite": "heart",            "score": 0,   "sound": "sfx_gem",    "color": RED, "heal": 1},
    "*": {"sprite": "star",             "score": 50,  "sound": "sfx_gem",    "color": GOLD},
    "c": {"sprite": "gem_blue",         "score": 15,  "sound": "sfx_gem",    "color": PURPLE},
}


class Collectible:

    _sprite_cache: dict[str, tuple] = {}

    def __init__(self, col: int, row: int, kind: str):
        self.col = col
        self.row = row
        self.kind = kind
        data = COLLECTIBLE_DATA[kind]
        self.sprite_name = data["sprite"]
        self.score = data["score"]
        self.sound_name = data.get("sound", "sfx_coin")
        self.heal = data.get("heal", 0)
        self.color = data["color"]

        cached = Collectible._sprite_cache.get(self.sprite_name)
        if cached is None:
            surf = assets.get_tile(self.sprite_name)
            sprite = pygame.transform.smoothscale(
                surf, (int(surf.get_width() * COLLECTIBLE_SCALE),
                       int(surf.get_height() * COLLECTIBLE_SCALE))
            )
            size = sprite.get_width()
            spin_frames = []
            for i in range(8):
                angle = i * math.pi / 8
                w = max(4, int(size * abs(math.cos(angle))))
                spin_frames.append(pygame.transform.smoothscale(sprite, (w, size)))
            cached = (sprite, size, spin_frames)
            Collectible._sprite_cache[self.sprite_name] = cached
        self.sprite, self.size, self._spin_frames = cached
        self.x = col * TILE_SIZE + (TILE_SIZE - self.size) / 2
        self.y = row * TILE_SIZE + (TILE_SIZE - self.size) / 2
        self.rect = pygame.Rect(self.x, self.y, self.size, self.size)
        self.collected = False
        self.bob = random.uniform(0, math.tau)
        self.spin = 0
        self.draw_y = self.y + math.sin(self.bob) * 4

    def update(self):
        self.bob += 0.06
        self.spin += 0.08
        self.draw_y = self.y + math.sin(self.bob) * 4

    @property
    def draw_rect(self) -> pygame.Rect:
        return pygame.Rect(self.x, self.draw_y, self.size, self.size)

    def draw(self, surf, cam):
        if self.collected:
            return
        # Use pre-cached spin frames
        idx = int(self.spin / (math.pi / 4)) % 8
        frame = self._spin_frames[idx]
        w = frame.get_width()
        ox, oy = cam.offset
        surf.blit(frame, (int(self.x + (self.size - w) / 2 - ox), int(self.draw_y - oy)))


# ---------------------------------------------------------------------------
# Moving Platform
# ---------------------------------------------------------------------------
class MovingPlatform:
    """A one-way platform that shuttles between two points.

    ``axis`` selects the movement direction: ``"x"`` moves right from the
    anchor tile, ``"y"`` moves up from it (the anchor is the lowest point).
    ``dx``/``dy`` expose the displacement applied by the latest update so a
    rider can be carried along; they are zero on frames where the platform
    is frozen (e.g. during the slow-mo skill).
    """

    def __init__(self, col: int, row: int, travel: int = 5, speed: float = 2.0,
                 axis: str = "x"):
        self.axis = axis
        self.start_x = col * TILE_SIZE
        self.start_y = row * TILE_SIZE
        self.x = float(self.start_x)
        self.y = float(self.start_y)
        self.min_x = self.start_x
        self.max_x = self.start_x + travel * TILE_SIZE
        self.min_y = self.start_y - travel * TILE_SIZE
        self.max_y = self.start_y
        self.speed = speed
        self.dir = 1 if axis == "x" else -1  # vertical platforms rise first
        self.dx = 0.0
        self.dy = 0.0
        self.width = TILE_SIZE
        self.height = TILE_SIZE // 2
        self.rect = pygame.Rect(int(self.x), int(self.y), self.width, self.height)
        self.sprite = assets.get_tile_scaled("block_planks", TILE_SIZE)

    def update(self, active: bool = True):
        """Advance the shuttle one frame; frozen platforms report no motion."""
        self.dx = 0.0
        self.dy = 0.0
        if not active:
            return
        if self.axis == "x":
            self.x += self.speed * self.dir
            if self.x >= self.max_x:
                self.x = self.max_x
                self.dir = -1
            elif self.x <= self.min_x:
                self.x = self.min_x
                self.dir = 1
            self.dx = self.x - self.rect.x
            self.rect.x = int(self.x)
        else:
            self.y += self.speed * self.dir
            if self.y >= self.max_y:
                self.y = self.max_y
                self.dir = -1
            elif self.y <= self.min_y:
                self.y = self.min_y
                self.dir = 1
            self.dy = self.y - self.rect.y
            self.rect.y = int(self.y)

    @property
    def vx(self) -> float:
        return self.dx

    def draw(self, surf, cam):
        ox, oy = cam.offset
        surf.blit(self.sprite, (self.rect.x - ox, self.rect.y - oy))


class FirePatch:
    """Short-lived hazard left by a stomped fire slime."""

    def __init__(self, x: float, ground_y: float, duration: int = 90, warning: int = 18):
        self.rect = pygame.Rect(int(x), int(ground_y - 22), TILE_SIZE, 22)
        self.timer = duration
        self.warning = warning
        self.sprite = assets.get_tile_scaled("fireball", 32)

    _glow_cache: dict[tuple, pygame.Surface] = {}

    def _get_glow(self, color, height: int) -> pygame.Surface:
        key = (color, height)
        glow = FirePatch._glow_cache.get(key)
        if glow is None:
            glow = pygame.Surface((self.rect.w, height), pygame.SRCALPHA)
            glow.fill((color[0], color[1], color[2], 255))
            FirePatch._glow_cache[key] = glow
        return glow

    @property
    def dangerous(self) -> bool:
        return self.warning <= 0 and self.timer > 0

    @property
    def alive(self) -> bool:
        return self.timer > 0

    def update(self, slow_warning: bool = False):
        """Tick the patch.

        The burn timer always runs in real time; when ``slow_warning`` is
        set (Purple's time-slow) only the warning countdown is stretched, so
        players get more reaction time without extending the flame itself.
        """
        self.timer -= 1
        if self.warning > 0 and not slow_warning:
            self.warning -= 1

    def draw(self, surf, cam, frame: int):
        ox, oy = cam.offset
        color = ORANGE if self.dangerous else YELLOW
        alpha = 190 if self.dangerous else 80 + (frame % 12) * 8
        height = self.rect.height
        # Extinguish phase: the flame flickers and shrinks away so its end
        # is clearly readable instead of vanishing instantly.
        if self.dangerous and self.timer < 20:
            alpha = 90 + (frame % 6) * 20
            height = max(4, int(self.rect.height * self.timer / 20))
        glow = self._get_glow(color, height)
        glow.set_alpha(min(220, alpha))
        surf.blit(glow, (self.rect.x - ox, self.rect.bottom - height - oy))
        if self.dangerous and self.timer >= 20:
            surf.blit(
                self.sprite,
                (self.rect.centerx - self.sprite.get_width() / 2 - ox,
                 self.rect.bottom - self.sprite.get_height() - oy),
            )




# Backwards-compatible re-exports for the split entity modules.  Imported
# lazily so ``import src.player`` / ``import src.enemies`` does not trip over
# the entities <-> player cycle.
_LAZY_REEXPORTS = {
    "ENEMY_DATA": ".enemies",
    "BlockGuardian": ".enemies",
    "Enemy": ".enemies",
    "ShockWave": ".enemies",
    "_get_flipped": ".enemies",
    "Player": ".player",
}


def __getattr__(name):
    module_name = _LAZY_REEXPORTS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    value = getattr(importlib.import_module(module_name, __package__), name)
    globals()[name] = value
    return value
