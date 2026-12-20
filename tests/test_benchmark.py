"""Performance regression guard + short soak checks (P4-17)."""

import pytest

from tests import benchmark as bench
from tests.benchmark import (
    BASELINES_MS,
    THRESHOLDS_MS,
    format_report,
    format_soak,
    run_benchmarks,
    run_soak,
)


def test_benchmark_thresholds_cover_all_scenes():
    assert set(BASELINES_MS) == {
        "level_update_draw", "menu_draw", "paused_draw", "stress_update_draw"
    }
    assert set(THRESHOLDS_MS) == set(BASELINES_MS)
    for name, baseline in BASELINES_MS.items():
        assert THRESHOLDS_MS[name] >= baseline * 4


def test_benchmark_scenes_stay_below_regression_guard():
    results = run_benchmarks(frames=120)
    assert set(results) == set(BASELINES_MS)
    for name, ms in results.items():
        assert ms < THRESHOLDS_MS[name], (
            f"{name} regressed to {ms:.2f} ms/frame\n{format_report(results)}"
        )


def test_short_soak_keeps_state_bounded_and_stable():
    report = run_soak(seconds=0.4, sample_interval=0.2)
    assert report["frames"] > 0
    assert report["seconds"] >= 0.4
    assert report["fps"] == pytest.approx(
        report["frames"] / report["seconds"]
    )
    assert report["max_particles"] < 400
    assert report["rss_growth_mb"] == pytest.approx(
        report["rss_end_mb"] - report["rss_start_mb"]
    )
    assert report["rss_growth_mb"] < 50.0
    assert report["mean_ms"] > 0
    assert report["first_half_ms"] > 0
    assert report["second_half_ms"] > 0
    # Second half must not degrade catastrophically compared to the first.
    assert report["second_half_ms"] <= max(
        report["first_half_ms"] * 4.0, report["first_half_ms"] + 5.0
    )


def test_measure_runs_warmup_and_measured_frames():
    calls = []

    def work():
        calls.append(1)

    ms = bench._measure(work, frames=4, warmup=3)
    assert len(calls) == 7
    assert ms >= 0.0


def test_report_and_soak_formatting_include_all_metrics():
    results = {name: 0.5 for name in BASELINES_MS}
    text = format_report(results)
    for name in BASELINES_MS:
        assert name in text
    assert "baseline" in text and "threshold" in text

    report = {
        "seconds": 12.5,
        "frames": 750,
        "fps": 60.0,
        "mean_ms": 0.42,
        "first_half_ms": 0.40,
        "second_half_ms": 0.44,
        "max_particles": 42,
        "rss_start_mb": 10.0,
        "rss_end_mb": 12.5,
        "rss_growth_mb": 2.5,
    }
    soak_text = format_soak(report)
    assert "soak 12.5s" in soak_text
    assert "750 frames" in soak_text
    assert "max particles 42" in soak_text
    assert "RSS 10.0 -> 12.5 MB (+2.5 MB)" in soak_text


def test_main_check_exit_codes_and_soak_mode(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(bench.pygame, "init", lambda: None)
    monkeypatch.setattr(
        bench, "run_benchmarks",
        lambda frames=300: {name: 0.1 for name in BASELINES_MS},
    )
    monkeypatch.setattr(
        bench, "run_soak",
        lambda seconds: (
            calls.append(seconds) or {
                "seconds": seconds, "frames": 60, "fps": 60.0,
                "mean_ms": 0.5, "first_half_ms": 0.4,
                "second_half_ms": 0.6, "max_particles": 10,
                "rss_start_mb": 1.0, "rss_end_mb": 1.0,
                "rss_growth_mb": 0.0,
            }
        ),
    )

    assert bench.main(["--check", "--frames", "5", "--soak-seconds", "7"]) == 0
    captured = capsys.readouterr().out
    assert "level_update_draw" in captured
    assert "soak 7.0s" in captured
    assert calls == [7.0]

    monkeypatch.setattr(
        bench, "run_benchmarks",
        lambda frames=300: {name: 999.0 for name in BASELINES_MS},
    )
    assert bench.main(["--check"]) == 1
    assert "PERF REGRESSION" in capsys.readouterr().out
