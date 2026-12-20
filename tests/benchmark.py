"""
benchmark.py - Lightweight rendering/update performance guard.

Run directly:

    SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy python3 tests/benchmark.py
    python3 tests/benchmark.py --check      # exit non-zero on regression

The same ``run_benchmarks`` helper backs ``tests/test_benchmark.py``.  Scenes
mirror the P4 baseline numbers measured on the reference machine:

  * level draw+update : ~1.0 ms/frame
  * menu draw         : ~0.66 ms/frame
  * paused draw       : ~0.59 ms/frame
  * stress            : ~2.5 ms/frame

Thresholds are deliberately generous (~4-5x the baseline) so the guard catches
gross regressions without flaking on noisy CI machines.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time

if __name__ == "__main__":
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame

# Baseline reference numbers (ms per frame) from the P4 measurement machine.
BASELINES_MS = {
    "level_update_draw": 1.0,
    "menu_draw": 0.66,
    "paused_draw": 0.59,
    "stress_update_draw": 2.5,
}

# Hard guard thresholds: a regression here is a real performance problem.
THRESHOLDS_MS = {
    "level_update_draw": 5.0,
    "menu_draw": 4.0,
    "paused_draw": 4.0,
    "stress_update_draw": 12.0,
}


def _make_game(tmp_dir: str):
    from src.game import Game

    return Game(progress_path=os.path.join(tmp_dir, "save.json"))


def _measure(fn, frames: int, warmup: int = 15) -> float:
    for _ in range(warmup):
        fn()
    start = time.perf_counter()
    for _ in range(frames):
        fn()
    elapsed = time.perf_counter() - start
    return elapsed * 1000.0 / frames


def _prepare_stress(game) -> None:
    from src.entities import FirePatch

    game.start_level(4)  # Sky Temple: boss + hazards + moving platforms
    boss = game.tilemap.boss
    if boss is not None:
        # Put the player near the arena so camera wrap/parallax is exercised.
        game.player.x = boss.center_x
        game.player.y = boss.floor_top - 80
        game.player._sync_rect()
    for i in range(4):
        game.fire_patches.append(FirePatch(600 + i * 96, 600))


def run_benchmarks(frames: int = 300) -> dict[str, float]:
    """Time each scene and return ``metric -> ms/frame``."""
    results: dict[str, float] = {}
    with tempfile.TemporaryDirectory() as tmp_dir:
        game = _make_game(tmp_dir)

        # Menu scene
        game.state = game.S_MENU
        game.menu_index = 0
        results["menu_draw"] = _measure(game._draw, frames)

        # Playing scene: level update + draw at fixed 60 Hz
        game.start_level(0)
        game.state = game.S_PLAYING

        def _level_step():
            game._update_playing()
            game._draw()

        results["level_update_draw"] = _measure(_level_step, frames)

        # Paused scene (uses cached frame after the first draw)
        game.state = game.S_PAUSED
        game._paused_frame = None
        results["paused_draw"] = _measure(game._draw, frames)

        # Stress scene: boss level + fire patches + heavy particles
        _prepare_stress(game)
        game.state = game.S_PLAYING

        def _stress_step():
            game._update_playing()
            game.particles.emit_burst(
                game.player.center_x, game.player.center_y,
                (255, 200, 80), count=8, speed=3, size=3, life=40,
            )
            game._draw()

        results["stress_update_draw"] = _measure(_stress_step, frames)

    return results


def format_report(results: dict[str, float]) -> str:
    lines = [
        "scene                      ms/frame   baseline   threshold",
        "------------------------------------------------------------",
    ]
    for name, ms in results.items():
        base = BASELINES_MS.get(name, 0.0)
        limit = THRESHOLDS_MS.get(name, float("inf"))
        lines.append(f"{name:<26} {ms:8.3f}   {base:8.2f}   {limit:8.1f}")
    return "\n".join(lines)


def _rss_mb() -> float:
    try:
        import resource

        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
    except Exception:
        return 0.0


def run_soak(seconds: float, sample_interval: float = 5.0) -> dict:
    """Run a long-play loop and report memory/latency stability.

    Intended for manual soak runs (e.g. ``--soak-seconds 1800`` for 30 min).
    """
    with tempfile.TemporaryDirectory() as tmp_dir:
        game = _make_game(tmp_dir)
        game.difficulty = "normal"
        game.start_level(0)
        game.state = game.S_PLAYING
        start = time.perf_counter()
        next_sample = start + sample_interval
        rss_start = _rss_mb()
        latencies: list[float] = []
        max_particles = 0
        frames = 0
        while True:
            now = time.perf_counter()
            if now - start >= seconds:
                break
            t0 = time.perf_counter()
            game._update_playing()
            game.particles.emit_burst(
                game.player.center_x, game.player.center_y,
                (255, 210, 90), count=4, speed=2, size=3, life=40,
            )
            game._draw()
            latencies.append((time.perf_counter() - t0) * 1000.0)
            frames += 1
            max_particles = max(max_particles, len(game.particles.particles))
            if time.perf_counter() >= next_sample:
                next_sample += sample_interval
        total_elapsed = max(time.perf_counter() - start, 1e-9)
        rss_end = _rss_mb()

    half = max(len(latencies) // 2, 1)
    first = latencies[:half]
    second = latencies[half:] or first
    return {
        "seconds": total_elapsed,
        "frames": frames,
        "fps": frames / total_elapsed,
        "mean_ms": sum(latencies) / max(len(latencies), 1),
        "first_half_ms": sum(first) / len(first),
        "second_half_ms": sum(second) / len(second),
        "max_particles": max_particles,
        "rss_start_mb": rss_start,
        "rss_end_mb": rss_end,
        "rss_growth_mb": rss_end - rss_start,
    }


def format_soak(report: dict) -> str:
    return (
        f"soak {report['seconds']:.1f}s | {report['frames']} frames | "
        f"{report['fps']:.1f} fps | mean {report['mean_ms']:.3f} ms | "
        f"first {report['first_half_ms']:.3f} ms / second "
        f"{report['second_half_ms']:.3f} ms | "
        f"max particles {report['max_particles']} | "
        f"RSS {report['rss_start_mb']:.1f} -> {report['rss_end_mb']:.1f} MB "
        f"(+{report['rss_growth_mb']:.1f} MB)"
    )


def main(argv: list[str]) -> int:
    frames = 300
    check = "--check" in argv
    if "--frames" in argv:
        frames = int(argv[argv.index("--frames") + 1])
    soak_seconds = 0.0
    if "--soak-seconds" in argv:
        soak_seconds = float(argv[argv.index("--soak-seconds") + 1])
    pygame.init()
    results = run_benchmarks(frames=frames)
    print(format_report(results))
    if check:
        failed = [
            name for name, ms in results.items()
            if ms > THRESHOLDS_MS.get(name, float("inf"))
        ]
        if failed:
            print("PERF REGRESSION:", ", ".join(failed))
            return 1
    if soak_seconds > 0:
        print(format_soak(run_soak(soak_seconds)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
