"""Orquestração: vídeo → detector → zonas → papéis → motor de eventos → SQLite.

Grava apenas eventos e (opcionalmente) um arquivo `tracks.jsonl` com caixas
normalizadas e IDs temporários, usado pelo dashboard para desenhar o overlay sobre o
vídeo original. Nenhuma imagem é salva.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import psutil

from opsvision.config import CameraConfig
from opsvision.events.engine import EventEngine
from opsvision.events.models import FrameObs, ObjectObs, PersonObs
from opsvision.io.video_source import VideoSource
from opsvision.roles.roles import RoleTracker
from opsvision.storage.db import Database
from opsvision.vision.detector import Detection, Detector
from opsvision.zones.zones import ZoneMap

SNAPSHOT_EVERY_SECONDS = 1.0


@dataclass
class RunStats:
    frames: int = 0
    media_seconds: float = 0.0
    wall_seconds: float = 0.0
    detect_ms: list[float] = field(default_factory=list)
    logic_ms: list[float] = field(default_factory=list)
    peak_rss_mb: float = 0.0
    events: int = 0

    def as_dict(self) -> dict:
        def pct(values: list[float], q: float) -> float | None:
            if not values:
                return None
            ordered = sorted(values)
            return round(ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))], 1)

        return {
            "frames": self.frames, "media_seconds": round(self.media_seconds, 2),
            "wall_seconds": round(self.wall_seconds, 2),
            "processing_fps": round(self.frames / self.wall_seconds, 2) if self.wall_seconds else None,
            "realtime_factor": round(self.media_seconds / self.wall_seconds, 2) if self.wall_seconds else None,
            "detect_ms_p50": pct(self.detect_ms, 0.5), "detect_ms_p95": pct(self.detect_ms, 0.95),
            "logic_ms_p50": pct(self.logic_ms, 0.5), "peak_rss_mb": round(self.peak_rss_mb, 1),
            "events": self.events,
        }


class Analyzer:
    """Converte detecções de um quadro em observações e eventos (sem I/O de vídeo)."""

    def __init__(self, config: CameraConfig):
        self.config = config
        self.zones = ZoneMap(config.zones)
        self.roles = RoleTracker(config.thresholds)
        self.engine = EventEngine(config)

    def observe(self, t: float, detections: list[Detection]) -> tuple[FrameObs, list]:
        people, objects = [], []
        min_overlap = self.config.thresholds.min_overlap
        for d in detections:
            if d.cls == "person":
                table_id, _ = self.zones.assign_table(d.box, min_overlap)
                zone_ids = self.zones.point_zones(d.box)
                kinds = tuple(self.zones.kind(z) for z in zone_ids)
                role = self.roles.update(t, d.track_id, kinds, table_id)
                people.append(PersonObs(d.track_id, d.box, d.confidence, role, table_id, zone_ids))
            else:
                objects.append(ObjectObs(d.cls, d.box, d.confidence, self.zones.table_containing_center(d.box)))
        frame = FrameObs(t, tuple(people), tuple(objects))
        events = self.engine.process(frame)
        if int(t) % 60 == 0:
            self.roles.prune(t)
        return frame, events

    def apply_command(self, command: dict) -> tuple[list, str]:
        kind, payload = command["kind"], command["payload"]
        try:
            if kind == "clean":
                return self.engine.manual_clean(payload["table_id"]), "ok"
            if kind == "role":
                self.roles.set_manual(int(payload["track_id"]), payload.get("role"))
                return [], "ok"
            return [], f"erro: comando desconhecido {kind}"
        except (KeyError, ValueError) as error:
            return [], f"erro: {error}"


def _track_line(frame: FrameObs) -> str:
    r = lambda v: round(v, 4)  # noqa: E731
    return json.dumps({
        "t": round(frame.t, 3),
        "p": [[p.track_id, "s" if p.role == "staff" else "c", *map(r, p.box), p.table_id] for p in frame.people],
        "o": [[o.cls, *map(r, o.box)] for o in frame.objects],
    }, separators=(",", ":"))


def run_pipeline(config: CameraConfig, video: str | Path, db: Database, detector: Detector, *,
                 tracks_path: str | Path | None = None, start_seconds: float = 0.0,
                 max_seconds: float | None = None, media_start: str | None = None,
                 progress: Callable[[str], None] = print) -> tuple[str, RunStats]:
    video = Path(video)
    source = VideoSource(video, config.vision.target_fps, start_seconds, max_seconds)
    analyzer = Analyzer(config)
    run_id = db.create_run(config.camera_id, video.name, config.model_dump(mode="json"),
                           video_path=str(video.resolve()), media_start=media_start,
                           tracks_path=str(Path(tracks_path).resolve()) if tracks_path else None)
    stats = RunStats()
    process = psutil.Process()
    tracks_file = open(tracks_path, "w", encoding="utf-8") if tracks_path else None
    progress(f"Execução {run_id}: {video.name} ({source.width}x{source.height}, {source.fps:.1f} fps), "
             f"analisando {config.vision.target_fps} quadros/s com {getattr(detector, 'name', 'detector')}")
    started = time.perf_counter()
    last_snapshot = 0.0
    status = "completed"
    t = 0.0
    try:
        for frame in source:
            t = frame.t
            t0 = time.perf_counter()
            detections = detector.detect(frame.image)
            t1 = time.perf_counter()
            obs, events = analyzer.observe(frame.t, detections)
            stats.logic_ms.append((time.perf_counter() - t1) * 1000)
            stats.detect_ms.append((t1 - t0) * 1000)
            stats.frames += 1
            stats.media_seconds = frame.t - source.start_seconds
            if tracks_file:
                tracks_file.write(_track_line(obs) + "\n")
            if events:
                stats.events += db.append_events(run_id, [e.as_dict() for e in events])
            now = time.perf_counter()
            if now - last_snapshot >= SNAPSHOT_EVERY_SECONDS:
                last_snapshot = now
                for command in db.pending_commands(run_id):
                    extra, result = analyzer.apply_command(command)
                    stats.events += db.append_events(run_id, [e.as_dict() for e in extra])
                    db.consume_command(command["id"], result)
                stats.peak_rss_mb = max(stats.peak_rss_mb, process.memory_info().rss / 1e6)
                db.save_snapshot(run_id, analyzer.engine.snapshot(), frame.t)
                if stats.frames % 50 == 0 or stats.frames == 1:
                    progress(f"  t={frame.t:7.1f}s  quadros={stats.frames}  pessoas={len(obs.people)}  "
                             f"eventos={stats.events}")
    except KeyboardInterrupt:
        status = "stopped"
        progress("Interrompido pelo usuário.")
    except Exception:
        status = "failed"
        raise
    finally:
        final = analyzer.engine.finish()
        stats.events += db.append_events(run_id, [e.as_dict() for e in final])
        stats.wall_seconds = time.perf_counter() - started
        stats.peak_rss_mb = max(stats.peak_rss_mb, process.memory_info().rss / 1e6)
        db.save_snapshot(run_id, analyzer.engine.snapshot(), t)
        db.finish_run(run_id, status, stats.media_seconds, stats.as_dict())
        if tracks_file:
            tracks_file.close()
    return run_id, stats
