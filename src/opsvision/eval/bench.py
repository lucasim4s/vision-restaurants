"""Benchmark de configurações de detecção (F1): modelo × tamanho × device × FPS de amostragem.

Mede só o custo da visão (detector + rastreamento) sobre o vídeo, sem banco nem API.
Modo `sustained_minutes`: repete o vídeo por N minutos e registra o FPS por minuto,
para ver se o MacBook Air perde desempenho com o calor (throttling).
"""

from __future__ import annotations

import csv
import itertools
import time
from pathlib import Path
from statistics import mean

import psutil

from opsvision.io.video_source import VideoSource


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))], 1)


def bench_one(make_detector, video: str | Path, target_fps: float, seconds: float | None,
              sustained_minutes: float = 0.0) -> dict:
    detector = make_detector()
    process = psutil.Process()
    latencies: list[float] = []
    per_minute: list[float] = []
    media = 0.0
    frames = 0
    started = time.perf_counter()
    minute_start, minute_frames = started, 0
    deadline = started + sustained_minutes * 60 if sustained_minutes else None
    first = True
    while True:
        for frame in VideoSource(video, target_fps, max_seconds=seconds):
            t0 = time.perf_counter()
            detector.detect(frame.image)
            dt = time.perf_counter() - t0
            if first:            # primeiro quadro inclui aquecimento do modelo
                first = False
                continue
            latencies.append(dt * 1000)
            frames += 1
            minute_frames += 1
            media += 1.0 / target_fps
            now = time.perf_counter()
            if now - minute_start >= 60:
                per_minute.append(round(minute_frames / (now - minute_start), 2))
                minute_start, minute_frames = now, 0
            if deadline and now >= deadline:
                break
        if not deadline or time.perf_counter() >= deadline:
            break
    wall = time.perf_counter() - started
    result = {
        "detector": getattr(detector, "name", "?"), "target_fps": target_fps, "frames": frames,
        "processing_fps": round(frames / wall, 2) if wall else None,
        "realtime_factor": round(media / wall, 2) if wall else None,
        "latency_ms_p50": _pct(latencies, 0.5), "latency_ms_p95": _pct(latencies, 0.95),
        "peak_rss_mb": round(process.memory_info().rss / 1e6, 1),
    }
    if per_minute:
        result["fps_per_minute"] = per_minute
        result["fps_drop_pct"] = round(100 * (1 - per_minute[-1] / per_minute[0]), 1) if per_minute[0] else None
    return result


def run_bench(video: str | Path, models: list[str], sizes: list[int], devices: list[str], fps_list: list[float],
              seconds: float | None, out_csv: str | Path | None, models_dir: str | Path = "models",
              sustained_minutes: float = 0.0, progress=print) -> list[dict]:
    from opsvision.vision.detector import UltralyticsDetector

    results = []
    for model, size, device, fps in itertools.product(models, sizes, devices, fps_list):
        progress(f"→ {model} imgsz={size} device={device} fps={fps}")
        try:
            result = bench_one(lambda: UltralyticsDetector(model, device, size, models_dir=models_dir),
                               video, fps, seconds, sustained_minutes)
        except Exception as error:  # registra a falha e segue para a próxima combinação
            result = {"detector": f"{model}@{device}/{size}", "target_fps": fps, "error": str(error)[:200]}
        progress("   " + ", ".join(f"{k}={v}" for k, v in result.items() if k != "fps_per_minute"))
        results.append(result)
    if out_csv:
        keys = sorted({k for r in results for k in r})
        Path(out_csv).parent.mkdir(parents=True, exist_ok=True)
        with open(out_csv, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=keys)
            writer.writeheader()
            writer.writerows(results)
    ok = [r for r in results if "realtime_factor" in r and r["realtime_factor"]]
    if ok:
        progress(f"Fator de tempo real médio: {mean(r['realtime_factor'] for r in ok):.2f}")
    return results
