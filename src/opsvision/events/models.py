"""Estruturas de dados que trafegam entre visão, motor de eventos e armazenamento."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

Box = tuple[float, float, float, float]

# Tipos de evento (estáveis: são gravados no banco e usados nas métricas)
SESSION_STARTED = "session_started"        # mesa passou a ocupada (t = início real da presença)
SESSION_ENDED = "session_ended"            # clientes saíram (t = início real da ausência)
STAFF_VISIT = "staff_visit"                # funcionário esteve na mesa (t = início; details.duration)
FIRST_SERVICE = "first_service"            # 1ª visita de funcionário após a mesa ser ocupada
DELIVERY = "delivery"                      # entrega estimada de comida/bebida
TABLE_CLEANED = "table_cleaned"            # mesa liberada após limpeza (estimada ou manual)
COUNTER_VISIT = "counter_visit"            # cliente esteve no caixa/balcão (t = início; details.duration)
ALERT = "alert"                            # espera excessiva
SOURCE_GAP = "source_gap"                  # buraco no vídeo: confirmações pendentes zeradas
TABLE_INITIALIZED = "table_initialized"    # estado inicial observado após o aquecimento

EVENT_KINDS = (SESSION_STARTED, SESSION_ENDED, STAFF_VISIT, FIRST_SERVICE, DELIVERY, TABLE_CLEANED,
               COUNTER_VISIT, ALERT, SOURCE_GAP, TABLE_INITIALIZED)


@dataclass(frozen=True)
class PersonObs:
    track_id: int | None
    box: Box
    confidence: float
    role: str                     # "customer" | "staff"
    table_id: str | None          # mesa atribuída por sobreposição
    zones: tuple[str, ...] = ()   # zonas não-mesa que contêm o pé (caixa, área de funcionários…)


@dataclass(frozen=True)
class ObjectObs:
    cls: str
    box: Box
    confidence: float
    table_id: str | None


@dataclass(frozen=True)
class FrameObs:
    t: float                                  # segundos de mídia (relógio do vídeo)
    people: tuple[PersonObs, ...] = ()
    objects: tuple[ObjectObs, ...] = ()


@dataclass
class Event:
    t: float
    kind: str
    table_id: str | None = None
    confidence: float = 1.0
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"t": round(self.t, 3), "kind": self.kind, "table_id": self.table_id,
                "confidence": round(self.confidence, 3), "details": self.details}
