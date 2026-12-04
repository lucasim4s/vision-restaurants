"""Construtores de configuração e de sequências sintéticas de observação."""

from __future__ import annotations

from opsvision.config import CameraConfig
from opsvision.events.models import FrameObs, ObjectObs, PersonObs

T1 = [(0.05, 0.55), (0.35, 0.55), (0.35, 0.95), (0.05, 0.95)]
T2 = [(0.55, 0.55), (0.85, 0.55), (0.85, 0.95), (0.55, 0.95)]
COUNTER = [(0.40, 0.05), (0.70, 0.05), (0.70, 0.30), (0.40, 0.30)]
BEHIND = [(0.40, 0.00), (0.70, 0.00), (0.70, 0.04), (0.40, 0.04)]


def make_config(profile: str = "balcao_entrega_mesa", **thresholds) -> CameraConfig:
    base = {"arrival_seconds": 10, "departure_seconds": 30, "staff_visit_min_seconds": 2,
            "staff_visit_gap_seconds": 4, "object_window_seconds": 10, "counter_min_dwell_seconds": 5,
            "wait_alert_seconds": 120, "cleaning_alert_seconds": 120, "stale_seconds": 10}
    base.update(thresholds)
    return CameraConfig.model_validate({
        "camera_id": "teste", "profile": profile,
        "zones": [
            {"id": "mesa_1", "kind": "table", "polygon": T1},
            {"id": "mesa_2", "kind": "table", "polygon": T2},
            {"id": "caixa", "kind": "counter", "polygon": COUNTER},
            {"id": "atras_balcao", "kind": "staff_only", "polygon": BEHIND},
        ],
        "thresholds": base,
    })


def customer(track: int, table: str | None = "mesa_1", zones: tuple[str, ...] = ()) -> PersonObs:
    return PersonObs(track, (0.1, 0.6, 0.2, 0.9), 0.9, "customer", table, zones)


def staff(track: int, table: str | None = "mesa_1") -> PersonObs:
    return PersonObs(track, (0.1, 0.5, 0.2, 0.9), 0.9, "staff", table, ())


def food(table: str = "mesa_1", cls: str = "hot dog") -> ObjectObs:
    return ObjectObs(cls, (0.15, 0.7, 0.2, 0.75), 0.8, table)


def timeline(duration: float, step: float = 1.0, build=lambda t: ((), ())):
    """Gera FrameObs de 0 a duration; build(t) -> (pessoas, objetos)."""
    frames = []
    n = int(duration / step)
    for i in range(n + 1):
        t = round(i * step, 6)
        people, objects = build(t)
        frames.append(FrameObs(t, tuple(people), tuple(objects)))
    return frames


def run(engine, frames):
    events = []
    for frame in frames:
        events += engine.process(frame)
    events += engine.finish()
    return events


def kinds(events, kind):
    return [e for e in events if e.kind == kind]
