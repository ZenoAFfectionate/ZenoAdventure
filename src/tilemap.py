"""TileMap: ASCII level parsing, spatial collision queries and tile rendering."""

from __future__ import annotations

import pygame

from . import assets
from .constants import (
    LEVEL_THEMES,
    SCREEN_HEIGHT,
    SCREEN_WIDTH,
    TILE_SIZE,
)
from .entities import Camera, Collectible, MovingPlatform
from .enemies import BlockGuardian, Enemy

# TileMap
# ---------------------------------------------------------------------------
class TileMap:
    """Parses ASCII level data and provides collision / rendering helpers."""

    def __init__(self, level_data: dict):
        self.name = level_data["name"]
        self.theme = level_data["theme"]
        self.raw_map = level_data["map"]
        self.height = len(self.raw_map)
        self.width = max(len(row) for row in self.raw_map)
        self._padded_rows = [row.ljust(self.width) for row in self.raw_map]
        self.pixel_w = self.width * TILE_SIZE
        self.pixel_h = self.height * TILE_SIZE

        # Tile sets
        self.solids: set[tuple[int, int]] = set()
        self.oneways: set[tuple[int, int]] = set()
        self.springs: set[tuple[int, int]] = set()
        self.hazards: set[tuple[int, int]] = set()
        self.water: set[tuple[int, int]] = set()
        self.ladders: set[tuple[int, int]] = set()
        self.conveyors: dict[tuple[int, int], int] = {}
        self.locks: set[tuple[int, int]] = set()
        self.decorations: list[tuple[int, int, str]] = []
        self.torches: list[tuple[int, int]] = []

        # Entities
        self.collectibles: list[Collectible] = []
        self.enemies: list[Enemy] = []
        self.moving_platforms: list[MovingPlatform] = []
        self.boss: BlockGuardian | None = None
        self._boss_anchor: tuple[int, int] | None = None

        # Special positions
        self.player_start = (0, 0)
        self.door_pos = None
        self.key_positions: list[tuple[int, int]] = []
        self.flag_positions: list[tuple[int, int]] = []
        self.checkpoint = None

        # State
        self.locks_open = False
        self.has_key = False
        self.door_open = False
        self.spring_timers: dict[tuple[int, int], int] = {}

        self._parse()
        self._prerender()

    def _parse(self):
        for row_idx, row in enumerate(self.raw_map):
            padded = row.ljust(self.width)
            for col_idx, ch in enumerate(padded):
                if ch == " ":
                    continue
                pos = (col_idx, row_idx)
                if ch in "#=XBQ":
                    self.solids.add(pos)
                elif ch in "-~":
                    self.oneways.add(pos)
                elif ch == "j":
                    self.springs.add(pos)
                    self.solids.add(pos)  # springs are solid
                elif ch in "^L":
                    self.hazards.add(pos)
                elif ch == "W":
                    self.water.add(pos)
                elif ch == "I":
                    self.ladders.add(pos)
                elif ch == "k":
                    self.locks.add(pos)
                elif ch in "oO0bgryH*c":
                    self.collectibles.append(Collectible(col_idx, row_idx, ch))
                elif ch == "u":
                    self.water.add(pos)
                    self.collectibles.append(Collectible(col_idx, row_idx, "b"))
                elif ch in "eqzfvnashwZ":
                    self.enemies.append(Enemy(col_idx, row_idx, ch))
                    if ch in "fw":
                        self.water.add(pos)
                elif ch == "G":
                    self._boss_anchor = (col_idx, row_idx)
                elif ch in "><":
                    self.conveyors[pos] = 1 if ch == ">" else -1
                    self.solids.add(pos)
                elif ch == "M":
                    self.moving_platforms.append(
                        MovingPlatform(col_idx, row_idx, travel=5, speed=1.5)
                    )
                elif ch == "V":
                    # Vertical shuttle; gentle speed so its first appearance
                    # stays readable ( rises from the anchor row ).
                    self.moving_platforms.append(
                        MovingPlatform(col_idx, row_idx, travel=3, speed=0.8,
                                       axis="y")
                    )
                elif ch == "P":
                    self.player_start = (col_idx * TILE_SIZE, row_idx * TILE_SIZE)
                    self.checkpoint = self.player_start
                elif ch == "D":
                    self.door_pos = (col_idx, row_idx)
                elif ch == "K":
                    self.key_positions.append((col_idx, row_idx))
                elif ch == "F":
                    self.flag_positions.append((col_idx, row_idx))
                elif ch == "T":
                    self.torches.append(pos)
                elif ch in "@t+m":
                    self.decorations.append((col_idx, row_idx, ch))

        # If no door, use last solid position as exit (fallback)
        if self.door_pos is None:
            self.door_pos = (self.width - 2, self.height - 3)

        # Fast flat-grid lookup tables (replaces per-query tuple hashing)
        self._build_grids()

        # ------------------------------------------------------------------
        # Snap ground-based items to the nearest ground below.
        # This fixes decorations, flags, keys, locks, doors, and walker
        # enemies that were placed one or more rows too high in the ASCII
        # map, causing them to appear floating in mid-air.
        # ------------------------------------------------------------------
        self.decorations = [
            (col, self._snap_row_to_ground(col, row), ch)
            for (col, row, ch) in self.decorations
        ]
        self.flag_positions = [
            (col, self._snap_row_to_ground(col, row))
            for (col, row) in self.flag_positions
        ]
        self.key_positions = [
            (col, self._snap_row_to_ground(col, row))
            for (col, row) in self.key_positions
        ]
        self.locks = {
            (col, self._snap_row_to_ground(col, row))
            for (col, row) in self.locks
        }
        # Locks may have moved during snapping; refresh the lookup grids.
        self._build_grids()
        if self.door_pos:
            dcol, drow = self.door_pos
            self.door_pos = (dcol, self._snap_row_to_ground(dcol, drow))

        # Snap walker enemies (slime, snail) to ground so they start on it
        for enemy in self.enemies:
            if enemy.etype in ("slime", "snail", "fire_slime", "spike_slime", "frog"):
                new_row = self._snap_row_to_ground(enemy.col, enemy.row)
                enemy.row = new_row
                # Place enemy so feet rest on top of the ground tile
                # (new_row is the walking level; ground is at new_row + 1)
                ground_top = (new_row + 1) * TILE_SIZE
                enemy.y = ground_top - enemy.size
                enemy.start_y = enemy.y
                enemy.fly_base_y = enemy.y
                pad = enemy.size * 0.15
                enemy.hitbox.y = enemy.y + pad

        # Build the block guardian (if any): the arena is the contiguous
        # floor segment beneath its anchor.
        if self._boss_anchor:
            acol, arow = self._boss_anchor
            floor_row = arow + 1
            left = acol
            while left > 0 and self.is_solid_at(left - 1, floor_row):
                left -= 1
            right = acol
            while right < self.width - 1 and self.is_solid_at(right + 1, floor_row):
                right += 1
            self.boss = BlockGuardian(
                acol, arow, left * TILE_SIZE, (right + 1) * TILE_SIZE
            )

    # ---- Solidity queries ----
    _F_ONEWAY = 2
    _F_SPRING = 4
    _F_HAZARD = 8
    _F_WATER = 16
    _F_LADDER = 32

    def _build_grids(self):
        """Build flat byte grids for O(1) collision / feature lookups."""
        w, h = self.width, self.height
        solid = bytearray(w * h)
        feat = bytearray(w * h)
        for (c, r) in self.solids:
            solid[r * w + c] = 1
        if not self.locks_open:
            for (c, r) in self.locks:
                solid[r * w + c] = 1
        for (c, r) in self.oneways:
            feat[r * w + c] |= self._F_ONEWAY
        for (c, r) in self.springs:
            feat[r * w + c] |= self._F_SPRING
        for (c, r) in self.hazards:
            feat[r * w + c] |= self._F_HAZARD
        for (c, r) in self.water:
            feat[r * w + c] |= self._F_WATER
        for (c, r) in self.ladders:
            feat[r * w + c] |= self._F_LADDER
        self._solid_grid = solid
        self._feat_grid = feat
        # Per-column vertical water bounds (for fish patrolling)
        bounds: dict[int, list[int]] = {}
        for (c, r) in self.water:
            b = bounds.get(c)
            if b is None:
                bounds[c] = [r, r]
            else:
                if r < b[0]:
                    b[0] = r
                elif r > b[1]:
                    b[1] = r
        self._water_bounds = {c: (b[0], b[1]) for c, b in bounds.items()}

    def is_solid_at(self, col: int, row: int) -> bool:
        if 0 <= col < self.width and 0 <= row < self.height:
            return self._solid_grid[row * self.width + col] != 0
        return col < 0 or col >= self.width  # side walls solid, top/bottom open

    def water_bounds(self, col: int):
        """Return (min_row, max_row) of water in a column, or None."""
        return self._water_bounds.get(col)

    def is_water_at(self, col: int, row: int) -> bool:
        if 0 <= col < self.width and 0 <= row < self.height:
            return bool(self._feat_grid[row * self.width + col] & self._F_WATER)
        return False

    def has_ground_below(self, col: int, start_row: int, max_depth: int = 5) -> bool:
        """Check if there's any solid or one-way platform within max_depth rows below."""
        end = min(start_row + max_depth, self.height)
        if col < 0 or col >= self.width:
            return start_row < end
        w = self.width
        solid = self._solid_grid
        feat = self._feat_grid
        for r in range(max(0, start_row), end):
            idx = r * w + col
            if solid[idx] or feat[idx] & self._F_ONEWAY:
                return True
        return False

    def _snap_row_to_ground(self, col: int, row: int) -> int:
        """Return the walking-level row just above the nearest ground below (col, row).

        Searches downward from row+1 for the first solid or one-way platform.
        If found at ground_row, returns ground_row - 1 (the row whose bottom
        rests on the ground).  If no ground is found below, returns the
        original row unchanged.
        """
        if col < 0 or col >= self.width:
            return row
        w = self.width
        solid = self._solid_grid
        feat = self._feat_grid
        for r in range(max(0, row + 1), self.height):
            idx = r * w + col
            if solid[idx] or feat[idx] & self._F_ONEWAY:
                return r - 1
        return row

    def is_ladder_at(self, col: int, row: int) -> bool:
        if 0 <= col < self.width and 0 <= row < self.height:
            return bool(self._feat_grid[row * self.width + col] & self._F_LADDER)
        return False

    def rect_collides_solid(self, rect: pygame.Rect) -> bool:
        # Do NOT clamp col range to [0, width-1]: is_solid_at() declares
        # invisible side walls at col < 0 and col >= width.  Clamping
        # would skip those columns and let the player walk off the map.
        TS = TILE_SIZE
        col0 = rect.left // TS
        col1 = rect.right // TS
        if col0 < 0 or col1 >= self.width:
            return True
        row0 = rect.top // TS
        row1 = rect.bottom // TS
        if row0 < 0:
            row0 = 0
        if row1 >= self.height:
            row1 = self.height - 1
        if row0 > row1:
            return False
        solid = self._solid_grid
        w = self.width
        span = col1 - col0 + 1
        for r in range(row0, row1 + 1):
            base = r * w + col0
            if span == 1:
                if solid[base]:
                    return True
            else:
                for idx in range(base, base + span):
                    if solid[idx]:
                        return True
        return False

    def _scan_rect(self, rect: pygame.Rect, col_lo, col_hi, row_lo, row_hi):
        """Yield (col, row, solid, feat) for cells intersecting rect."""
        TS = TILE_SIZE
        col0 = rect.left // TS
        col1 = rect.right // TS
        row0 = rect.top // TS
        row1 = rect.bottom // TS
        if col_lo is not None:
            if col0 < col_lo:
                col0 = col_lo
            if col1 > col_hi:
                col1 = col_hi
        if row_lo is not None:
            if row0 < row_lo:
                row0 = row_lo
            if row1 > row_hi:
                row1 = row_hi
        if col0 > col1 or row0 > row1:
            return
        w = self.width
        h = self.height
        solid_grid = self._solid_grid
        feat_grid = self._feat_grid
        for r in range(row0, row1 + 1):
            base = r * w
            for c in range(col0, col1 + 1):
                if 0 <= c < w and 0 <= r < h:
                    idx = base + c
                    yield c, r, solid_grid[idx], feat_grid[idx]
                else:
                    yield c, r, 1 if (c < 0 or c >= w) else 0, 0

    def get_solid_tiles_in_rect(self, rect: pygame.Rect) -> list[pygame.Rect]:
        result = []
        TS = TILE_SIZE
        for c, r, solid, _feat in self._scan_rect(rect, None, None, None, None):
            if solid:
                # For out-of-bounds columns the tile rect is virtual
                # (placed at the boundary) so collision resolution
                # pushes the player back inside the map.
                result.append(pygame.Rect(c * TS, r * TS, TS, TS))
        return result

    def first_solid_tile(self, rect: pygame.Rect, skip_virtual: bool = False):
        """Return (col, row) of the first solid tile intersecting rect."""
        w = self.width
        for c, r, solid, _feat in self._scan_rect(rect, None, None, None, None):
            if solid:
                if skip_virtual and (c < 0 or c >= w):
                    continue
                return c, r
        return None

    def solid_landing_top(self, rect: pygame.Rect):
        """Top y of the topmost solid tile intersecting rect, or None."""
        for c, r, solid, _feat in self._scan_rect(rect, None, None, 0, self.height - 1):
            if solid:
                return r * TILE_SIZE
        return None

    def get_oneway_tiles_in_rect(self, rect: pygame.Rect) -> list[pygame.Rect]:
        result = []
        TS = TILE_SIZE
        for c, r, _solid, feat in self._scan_rect(
                rect, 0, self.width - 1, 0, self.height - 1):
            if feat & self._F_ONEWAY:
                result.append(pygame.Rect(c * TS, r * TS, TS, TS))
        return result

    def oneway_landing_top(self, rect: pygame.Rect, prev_bottom: float):
        """Top y of the first one-way platform rect can land on, else None."""
        TS = TILE_SIZE
        for c, r, _solid, feat in self._scan_rect(
                rect, 0, self.width - 1, 0, self.height - 1):
            if feat & self._F_ONEWAY:
                top = r * TS
                if prev_bottom <= top + 2:
                    return top
        return None

    def get_spring_tiles_in_rect(self, rect: pygame.Rect) -> list[pygame.Rect]:
        result = []
        TS = TILE_SIZE
        for c, r, _solid, feat in self._scan_rect(
                rect, 0, self.width - 1, 0, self.height - 1):
            if feat & self._F_SPRING:
                result.append(pygame.Rect(c * TS, r * TS, TS, TS))
        return result

    def first_spring_tile(self, rect: pygame.Rect):
        for c, r, _solid, feat in self._scan_rect(
                rect, 0, self.width - 1, 0, self.height - 1):
            if feat & self._F_SPRING:
                return c, r
        return None

    def _rect_has_flag(self, rect: pygame.Rect, flag: int) -> bool:
        TS = TILE_SIZE
        col0 = rect.left // TS
        col1 = rect.right // TS
        row0 = rect.top // TS
        row1 = rect.bottom // TS
        w = self.width
        h = self.height
        if col0 < 0:
            col0 = 0
        if col1 >= w:
            col1 = w - 1
        if row0 < 0:
            row0 = 0
        if row1 >= h:
            row1 = h - 1
        if col0 > col1 or row0 > row1:
            return False
        feat = self._feat_grid
        if col0 == col1:
            c = col0
            for r in range(row0, row1 + 1):
                if feat[r * w + c] & flag:
                    return True
            return False
        for r in range(row0, row1 + 1):
            base = r * w
            for c in range(col0, col1 + 1):
                if feat[base + c] & flag:
                    return True
        return False

    def rect_collides_hazard(self, rect: pygame.Rect) -> bool:
        return self._rect_has_flag(rect, self._F_HAZARD)

    def rect_collides_water(self, rect: pygame.Rect) -> bool:
        return self._rect_has_flag(rect, self._F_WATER)

    def conveyor_at_feet(self, rect: pygame.Rect) -> int:
        """Return belt direction when the actor is standing on a conveyor."""
        if not self.conveyors:
            return 0
        row = (rect.bottom + 2) // TILE_SIZE
        conveyors = self.conveyors
        for col in range(rect.left // TILE_SIZE, rect.right // TILE_SIZE + 1):
            direction = conveyors.get((col, row))
            if direction:
                return direction
        return 0

    # ---- Rendering ----
    def _tile_sprite(self, col: int, row: int, ch: str,
                     top_name: str | None = None,
                     block_name: str | None = None) -> pygame.Surface | None:
        """Return the sprite for a given solid tile, considering theme + neighbours."""
        if top_name is None:
            theme = LEVEL_THEMES.get(self.theme, LEVEL_THEMES["grass"])
            top_name = assets.terrain_top_name(theme["terrain"])
            block_name = assets.terrain_block_name(theme["terrain"])

        if ch == "#" or ch == "=":
            above_empty = (col, row - 1) not in self.solids and (col, row - 1) not in self.locks
            return assets.get_tile_scaled(top_name if above_empty else block_name, TILE_SIZE)
        elif ch == "X":
            return assets.get_tile_scaled("bricks_grey", TILE_SIZE)
        elif ch == "B":
            return assets.get_tile_scaled("bricks_brown", TILE_SIZE)
        elif ch == "Q":
            above_empty = (col, row - 1) not in self.solids and (col, row - 1) not in self.locks
            name = "terrain_sand_block_top" if above_empty else "terrain_sand_block"
            return assets.get_tile_scaled(name, TILE_SIZE)
        elif ch == "j":
            return assets.get_tile_scaled("spring", TILE_SIZE)
        elif ch in "><":
            sprite = assets.get_tile_scaled("conveyor", TILE_SIZE)
            if ch == "<":
                flipped = getattr(self, "_conveyor_flip", None)
                if flipped is None:
                    flipped = pygame.transform.flip(sprite, True, False)
                    self._conveyor_flip = flipped
                return flipped
            return sprite
        return None

    def _prerender(self):
        """Build per-cell sprite tables for static tiles.

        Storing sprites per cell (instead of one full-map SRCALPHA surface)
        avoids allocating 17-22 MB per level and lets draw_static blit only
        the cells that are actually visible.
        """
        theme = LEVEL_THEMES.get(self.theme, LEVEL_THEMES["grass"])
        top_name = assets.terrain_top_name(theme["terrain"])
        block_name = assets.terrain_block_name(theme["terrain"])
        TS = TILE_SIZE
        cells: dict[tuple[int, int], pygame.Surface] = {}
        char_at = self._char_at

        # Solid tiles (skip springs — they're drawn in draw_animated)
        for (col, row) in self.solids:
            if (col, row) in self.springs:
                continue
            ch = char_at(col, row)
            if ch == " ":
                ch = "#"
            sprite = self._tile_sprite(col, row, ch, top_name, block_name)
            if sprite:
                cells[(col, row)] = sprite

        # One-way platforms
        plank = assets.get_tile_scaled("block_planks", TS)
        bridge = assets.get_tile_scaled("bridge_logs", TS)
        for (col, row) in self.oneways:
            cells[(col, row)] = bridge if char_at(col, row) == "~" else plank

        # Ladders
        ladder_top = assets.get_tile_scaled("ladder_top", TS)
        ladder_mid = assets.get_tile_scaled("ladder_middle", TS)
        ladder_bottom = assets.get_tile_scaled("ladder_bottom", TS)
        for (col, row) in self.ladders:
            if (col, row - 1) not in self.ladders:
                cells[(col, row)] = ladder_top
            elif (col, row + 1) not in self.ladders:
                cells[(col, row)] = ladder_bottom
            else:
                cells[(col, row)] = ladder_mid

        # Locks (if not open)
        if not self.locks_open:
            lock_sprite = assets.get_tile_scaled("lock_yellow", TS)
            for pos in self.locks:
                cells[pos] = lock_sprite

        # Decorations
        deco_sprites = {
            "@": assets.get_tile_scaled("bush", TS),
            "+": assets.get_tile_scaled("cactus", TS),
            "m": assets.get_tile_scaled("mushroom_red", TS),
            "t": assets.get_tile_scaled("bush", TS),
        }
        for (col, row, ch) in self.decorations:
            sprite = deco_sprites.get(ch)
            if sprite:
                cells[(col, row)] = sprite

        # Door
        if self.door_pos:
            dcol, drow = self.door_pos
            cells[(dcol, drow)] = assets.get_tile_scaled(
                "door_open" if self.door_open else "door_closed", TS)
            cells[(dcol, drow - 1)] = assets.get_tile_scaled(
                "door_open_top" if self.door_open else "door_closed_top", TS)

        # Flags
        flag_sprite = assets.get_tile_scaled("flag_yellow_a", TS)
        for pos in self.flag_positions:
            cells[pos] = flag_sprite

        # Keys (if not collected)
        if not self.has_key:
            key_sprite = assets.get_tile_scaled("key_yellow", TS)
            for pos in self.key_positions:
                cells[pos] = key_sprite

        static_rows: list[list] = [[] for _ in range(self.height)]
        for (col, row), sprite in cells.items():
            if 0 <= row < self.height:
                static_rows[row].append((col, col * TS, sprite))
        for row_entries in static_rows:
            row_entries.sort(key=lambda e: e[0])
        self._static_rows = static_rows

    def _ensure_anim_cache(self):
        if getattr(self, "_anim_ready", False):
            return
        self._anim_ready = True
        TS = TILE_SIZE
        spr = assets.get_tile_scaled
        self._spr_spring = spr("spring", TS)
        self._spr_spring_out = spr("spring_out", TS)
        self._spr_spike = spr("spikes", TS)
        self._spr_lava_top = spr("lava_top", TS)
        self._spr_lava = spr("lava", TS)
        self._spr_water_top = spr("water_top", TS)
        self._spr_water = spr("water", TS)
        self._spr_torch_frames = (spr("torch_on_a", TS), spr("torch_on_b", TS))
        self._spr_flag_frames = (spr("flag_yellow_a", TS), spr("flag_yellow_b", TS))

        char_at = self._char_at
        anim_rows: list[list] = [[] for _ in range(self.height)]
        for (col, row) in self.hazards:
            ch = char_at(col, row)
            if ch == "^":
                anim_rows[row].append((col, col * TS, self._spr_spike))
            elif ch == "L":
                above = char_at(col, row - 1) != "L"
                anim_rows[row].append(
                    (col, col * TS, self._spr_lava_top if above else self._spr_lava))
        for (col, row) in self.water:
            above = char_at(col, row - 1) != "W"
            anim_rows[row].append(
                (col, col * TS, self._spr_water_top if above else self._spr_water))
        for row_entries in anim_rows:
            row_entries.sort(key=lambda e: e[0])
        self._anim_rows = anim_rows

        dyn_rows: list[list] = [[] for _ in range(self.height)]
        for (col, row) in self.springs:
            dyn_rows[row].append((col, col * TS, 0))
        for (col, row) in self.torches:
            dyn_rows[row].append((col, col * TS, 1))
        for (col, row) in self.flag_positions:
            dyn_rows[row].append((col, col * TS, 2))
        for row_entries in dyn_rows:
            row_entries.sort(key=lambda e: e[0])
        self._dyn_anim_rows = dyn_rows

    def draw_static(self, surf: pygame.Surface, cam: Camera):
        ox, oy = cam.offset
        TS = TILE_SIZE
        rows = self._static_rows
        row_min = int(oy // TS)
        if row_min < 0:
            row_min = 0
        row_max = int((oy + SCREEN_HEIGHT) // TS)
        if row_max >= self.height:
            row_max = self.height - 1
        W = SCREEN_WIDTH
        for r in range(row_min, row_max + 1):
            entries = rows[r]
            if not entries:
                continue
            y = int(r * TS - oy)
            for col, x, sprite in entries:
                sx = int(x - ox)
                if -TS < sx < W:
                    surf.blit(sprite, (sx, y))

    def draw_animated(self, surf: pygame.Surface, cam: Camera, frame: int):
        """Draw animated tiles: springs, hazards, water, torches."""
        if not getattr(self, "_anim_ready", False):
            self._ensure_anim_cache()
        ox, oy = cam.offset
        TS = TILE_SIZE
        row_min = int(oy // TS)
        if row_min < 0:
            row_min = 0
        row_max = int((oy + SCREEN_HEIGHT) // TS)
        if row_max >= self.height:
            row_max = self.height - 1
        col_min = int(ox // TS) - 1
        col_max = int((ox + SCREEN_WIDTH) // TS) + 1

        for r in range(row_min, row_max + 1):
            entries = self._anim_rows[r]
            if not entries:
                continue
            y = int(r * TS - oy)
            for col, x, sprite in entries:
                if col_min <= col <= col_max:
                    surf.blit(sprite, (int(x - ox), y))

        timers = self.spring_timers
        spring_normal = self._spr_spring
        spring_out = self._spr_spring_out
        torch_f = self._spr_torch_frames[(frame // 10) % 2]
        flag_f = self._spr_flag_frames[(frame // 15) % 2]
        for r in range(row_min, row_max + 1):
            entries = self._dyn_anim_rows[r]
            if not entries:
                continue
            y = int(r * TS - oy)
            for col, x, kind in entries:
                if col < col_min or col > col_max:
                    continue
                if kind == 0:
                    sprite = spring_out if timers.get((col, r), 0) > 0 else spring_normal
                elif kind == 1:
                    sprite = torch_f
                else:
                    sprite = flag_f
                surf.blit(sprite, (int(x - ox), y))

    def _char_at(self, col: int, row: int) -> str:
        if 0 <= row < self.height and 0 <= col < self.width:
            return self._padded_rows[row][col]
        return " "

    def _erase_tiles(self, positions):
        """Remove static cells in place (used instead of a full re-render)."""
        rows = getattr(self, "_static_rows", None)
        if rows is None:
            return
        touched: dict[int, set] = {}
        for (col, row) in positions:
            if 0 <= row < self.height:
                touched.setdefault(row, set()).add(col)
        for row, cols in touched.items():
            rows[row] = [e for e in rows[row] if e[0] not in cols]

    def open_locks(self):
        if self.locks_open:
            return
        self.locks_open = True
        # Clear lock solidity in the fast grid (unless a real solid is there).
        w = self.width
        solid = self._solid_grid
        for (col, row) in self.locks:
            if (col, row) not in self.solids:
                solid[row * w + col] = 0
        # Locks and collected keys sit on their own cells; removing just those
        # cells avoids a full-map re-render (which caused a frame hitch).
        self._erase_tiles(self.locks)
        if self.has_key:
            self._erase_tiles(self.key_positions)

    def collect_key(self):
        self.has_key = True
        self.open_locks()

    def open_door(self):
        self.door_open = True
        self._prerender()


# ---------------------------------------------------------------------------
# Game
