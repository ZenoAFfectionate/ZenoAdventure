"""Error handling, legacy cleanup, module structure and headless smoke tests
(P4-12 / P4-15 / P4-16)."""

import logging
import subprocess
import sys
from pathlib import Path

import pygame
import pytest

from src import entities, ui
from src.game import Game

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _game(tmp_path, name="save.json"):
    return Game(progress_path=str(tmp_path / name))


# ---------------------------------------------------------------------------
# 12. Module split guard
# ---------------------------------------------------------------------------

def test_game_module_split_targets():
    assert len((PROJECT_ROOT / "src" / "game.py").read_text().splitlines()) <= 800
    for filename in ("tilemap.py", "player.py", "enemies.py", "ui.py",
                     "gameplay.py"):
        path = PROJECT_ROOT / "src" / filename
        assert path.is_file()
        assert len(path.read_text().splitlines()) > 50


def test_game_inherits_split_mixins_and_reexports_tilemap():
    from src.game import TileMap
    from src.gameplay import GameplayMixin
    from src.tilemap import TileMap as SplitTileMap
    from src.ui import GameUI

    assert issubclass(Game, GameplayMixin)
    assert issubclass(Game, GameUI)
    assert TileMap is SplitTileMap
    assert Game._update is GameplayMixin._update
    assert Game._update_playing is GameplayMixin._update_playing
    assert Game._draw_background is GameUI._draw_background
    assert Game._draw_playing is GameUI._draw_playing
    assert Game._fixed_step.__module__ == "src.game"


def test_entities_reexports_are_identity():
    from src.enemies import ENEMY_DATA, BlockGuardian, Enemy, ShockWave, _get_flipped
    from src.player import Player

    assert entities.Player is Player
    assert entities.Enemy is Enemy
    assert entities.BlockGuardian is BlockGuardian
    assert entities.ShockWave is ShockWave
    assert entities.ENEMY_DATA is ENEMY_DATA
    assert entities._get_flipped is _get_flipped
    with pytest.raises(AttributeError):
        _ = entities.DoesNotExist


@pytest.mark.parametrize(
    "module",
    ["src.player", "src.enemies", "src.tilemap", "src.game",
     "src.gameplay", "src.ui", "src.entities"],
)
def test_modules_import_independently(module):
    """A fresh interpreter must import each split module without cycles."""
    proc = subprocess.run(
        [sys.executable, "-c", f"import {module}"],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr


# ---------------------------------------------------------------------------
# 15. Background rendering error handling
# ---------------------------------------------------------------------------

def test_debug_mode_parsing(monkeypatch):
    for value, expected in [
        ("1", True), ("true", True), ("YES", True), ("on", True),
        ("0", False), ("", False), ("off", False),
    ]:
        monkeypatch.setenv("ZENO_DEBUG", value)
        assert ui._debug_mode() is expected
    monkeypatch.delenv("ZENO_DEBUG", raising=False)
    assert ui._debug_mode() is False


@pytest.mark.parametrize(
    "exc_factory",
    [
        lambda: __import__("pygame").error("pygame failure"),
        lambda: OSError("disk"),
        lambda: ValueError("bad surface"),
    ],
)
def test_background_layer_errors_logged_once(
    tmp_path, monkeypatch, caplog, exc_factory
):
    game = _game(tmp_path)
    game.start_level(0)

    def boom(*args, **kwargs):
        raise exc_factory()

    monkeypatch.setattr(game, "_blit_parallax", boom)
    monkeypatch.delenv("ZENO_DEBUG", raising=False)
    with caplog.at_level(logging.WARNING, logger="src.ui"):
        game._safe_draw_bg_layer("background_color_trees", 0.0)
        game._safe_draw_bg_layer("background_color_trees", 0.0)

    warnings = [
        rec for rec in caplog.records
        if "Background layer" in rec.getMessage()
    ]
    assert len(warnings) == 1
    assert warnings[0].levelno == logging.WARNING


def test_background_unexpected_errors_propagate(tmp_path, monkeypatch):
    game = _game(tmp_path)
    game.start_level(0)

    def boom(*args, **kwargs):
        raise RuntimeError("not a rendering error")

    monkeypatch.setattr(game, "_blit_parallax", boom)
    with pytest.raises(RuntimeError):
        game._safe_draw_bg_layer("background_color_trees", 0.0)


def test_background_errors_reraised_in_debug_mode(tmp_path, monkeypatch):
    game = _game(tmp_path)
    game.start_level(0)

    def boom(*args, **kwargs):
        raise __import__("pygame").error("debug failure")

    monkeypatch.setattr(game, "_blit_parallax", boom)
    monkeypatch.setenv("ZENO_DEBUG", "1")
    with pytest.raises(__import__("pygame").error):
        game._safe_draw_bg_layer("background_color_trees", 0.0)
    with pytest.raises(pygame.error):
        game._draw_background(game.camera)


def test_background_error_dedup_separates_layer_and_error_type(
    tmp_path, monkeypatch, caplog
):
    game = _game(tmp_path)
    game.start_level(0)
    errors = iter([
        OSError("same"),
        OSError("same"),
        OSError("different"),
        ValueError("same"),
        OSError("same"),
    ])

    def boom(*args, **kwargs):
        raise next(errors)

    monkeypatch.setattr(game, "_blit_parallax", boom)
    monkeypatch.delenv("ZENO_DEBUG", raising=False)
    with caplog.at_level(logging.WARNING, logger="src.ui"):
        game._safe_draw_bg_layer("background_color_hills", 0.0)  # logged (1)
        game._safe_draw_bg_layer("background_color_hills", 0.0)  # duplicate
        game._safe_draw_bg_layer("background_color_hills", 0.0)  # msg (2)
        game._safe_draw_bg_layer("background_color_hills", 0.0)  # type (3)
        game._safe_draw_bg_layer("background_color_trees", 0.0)  # layer (4)

    warnings = [
        rec for rec in caplog.records
        if "Background layer" in rec.getMessage()
    ]
    assert len(warnings) == 4


def test_draw_background_recovers_after_transient_layer_error(
    tmp_path, monkeypatch, caplog
):
    game = _game(tmp_path)
    game.start_level(0)
    monkeypatch.delenv("ZENO_DEBUG", raising=False)
    calls = []
    real_blit = game._blit_parallax

    def flaky(surface, ox):
        calls.append(ox)
        if len(calls) == 1:
            raise pygame.error("transient")
        return real_blit(surface, ox)

    monkeypatch.setattr(game, "_blit_parallax", flaky)
    with caplog.at_level(logging.WARNING, logger="src.ui"):
        game._draw_background(game.camera)
        game._draw_background(game.camera)

    warnings = [
        rec for rec in caplog.records
        if "Background layer" in rec.getMessage()
    ]
    assert len(warnings) == 1
    assert len(calls) >= 2


def test_draw_background_survives_layer_failure(tmp_path, monkeypatch, caplog):
    game = _game(tmp_path)
    game.start_level(0)
    monkeypatch.delenv("ZENO_DEBUG", raising=False)
    calls = []
    real_blit = game._blit_parallax

    def flaky(surface, ox):
        calls.append(ox)
        raise OSError("layer unavailable")

    monkeypatch.setattr(game, "_blit_parallax", flaky)
    with caplog.at_level(logging.WARNING, logger="src.ui"):
        game._draw_background(game.camera)
    assert calls
    assert not any("Traceback" in rec.getMessage() for rec in caplog.records)
    # Restore and make sure the normal draw still works afterwards.
    monkeypatch.setattr(game, "_blit_parallax", real_blit)
    game.state = game.S_PLAYING
    game._draw()


# ---------------------------------------------------------------------------
# 16. Headless smoke across every screen
# ---------------------------------------------------------------------------

def test_headless_smoke_every_screen(tmp_path):
    game = _game(tmp_path)
    for state in (
        game.S_MENU,
        game.S_CHARSELECT,
        game.S_LEVEL_SELECT,
        game.S_CONTROLS,
    ):
        game.state = state
        game._draw()

    game.character_color = "green"
    game.start_level(0)
    game.state = game.S_PLAYING
    game.show_key_msg = 10
    game.door_sealed_msg = 5
    game._show_hint("Smoke hint")
    game._unlock_achievement("combo_master")
    for _ in range(5):
        game._update_playing()
        game._draw()

    game.state = game.S_PAUSED
    game._paused_frame = None
    game._draw()
    game._draw()

    game.state = game.S_PLAYING
    game.complete_level()
    assert game.state == game.S_LEVEL_COMPLETE
    game._draw()

    game.state = game.S_GAME_OVER
    game.game_over_reason = "TEST"
    game._draw()

    victory = _game(tmp_path, "victory.json")
    victory.character_color = "beige"
    victory.difficulty = "hard"
    victory.start_level(4)
    victory.complete_level()
    assert victory.state == victory.S_VICTORY
    victory._draw()


def test_headless_smoke_boss_level_rendering(tmp_path):
    game = _game(tmp_path)
    game.start_level(4)
    game.state = game.S_PLAYING
    for _ in range(30):
        game._advance_time(1 / 60)
        game._draw()
    assert game.tilemap.boss is not None


def test_sky_and_background_caches_are_bounded(tmp_path):
    game = _game(tmp_path)
    for idx in range(5):
        game.start_level(idx)
        game.state = game.S_PLAYING
        game._draw()
    assert len(game._sky_cache) <= len(ui.LEVEL_THEMES) + 2
    assert len(game._text_cache) <= 512
    assert len(game._hud_msg_cache) <= 64


def test_text_and_hud_caches_clear_when_reaching_cap(tmp_path):
    game = _game(tmp_path)
    for idx in range(512):
        game._text_cache[(idx, "placeholder", 0)] = pygame.Surface((1, 1))
    surf = game._text(game.font_small, "cache-check", (255, 255, 255))
    assert isinstance(surf, pygame.Surface)
    assert len(game._text_cache) == 1
    assert (id(game.font_small), "cache-check", (255, 255, 255)) in game._text_cache

    for idx in range(64):
        game._hud_msg_cache[(idx, "placeholder", 0)] = pygame.Surface((1, 1))
    hud_surf = game._hud_msg_surface(game.font_small, "hud-check", (255, 255, 255))
    assert isinstance(hud_surf, pygame.Surface)
    assert len(game._hud_msg_cache) == 1
    assert (id(game.font_small), "hud-check", (255, 255, 255)) in game._hud_msg_cache
