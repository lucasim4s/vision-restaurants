"""Indicadores operacionais calculados a partir dos eventos (nunca a partir de imagens).

Cada indicador traz `n` (quantas medições) e `confiabilidade`:
- "medido": confiança média dos eventos ≥ 0,75
- "estimado": abaixo disso — mostrar como estimativa, não como fato
Sessões `censored` (já ocupadas quando o vídeo começou) contam para ocupação, mas
ficam fora das médias de duração e de espera.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta
from statistics import mean, median
from typing import Any

from opsvision.events import models as m

RELIABLE = 0.75


def summarize(values: list[float], confidences: list[float] | None = None) -> dict[str, Any]:
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    p90 = ordered[min(len(ordered) - 1, round(0.9 * (len(ordered) - 1)))]
    result = {"n": len(values), "media": round(mean(values), 1), "mediana": round(median(values), 1),
              "p90": round(p90, 1), "min": round(ordered[0], 1), "max": round(ordered[-1], 1)}
    if confidences:
        avg = mean(confidences)
        result["confianca_media"] = round(avg, 2)
        result["confiabilidade"] = "medido" if avg >= RELIABLE else "estimado"
    return result


def _hour_label(t: float, media_start: str | None) -> str:
    if media_start:
        try:
            moment = datetime.fromisoformat(media_start) + timedelta(seconds=t)
            return moment.strftime("%H:00")
        except ValueError:
            pass
    return f"h+{int(t // 3600)}"


def compute_metrics(events: list[dict], table_ids: list[str], observed_seconds: float,
                    media_start: str | None = None) -> dict[str, Any]:
    observed_seconds = max(observed_seconds, 1e-9)
    sessions: dict[str, dict] = {}
    by_kind: dict[str, list[dict]] = defaultdict(list)
    for e in sorted(events, key=lambda e: (e["t"], e.get("id", 0))):
        by_kind[e["kind"]].append(e)
        details = e.get("details") or {}
        sid = details.get("session_id")
        if e["kind"] == m.SESSION_STARTED and sid:
            sessions[sid] = {"table_id": e["table_id"], "start": e["t"], "end": None,
                             "censored": bool(details.get("censored")), "confidence": e["confidence"]}
        elif e["kind"] == m.SESSION_ENDED and sid in sessions:
            sessions[sid]["end"] = e["t"]

    # Ocupação: tempo com sessão aberta / (mesas × tempo observado)
    occupied = 0.0
    per_table_occupied: dict[str, float] = defaultdict(float)
    for s in sessions.values():
        end = s["end"] if s["end"] is not None else observed_seconds
        span = max(0.0, min(end, observed_seconds) - max(0.0, s["start"]))
        occupied += span
        per_table_occupied[s["table_id"]] += span
    n_tables = max(1, len(table_ids))
    hours = observed_seconds / 3600

    completed = [s for s in sessions.values() if s["end"] is not None and not s["censored"]]
    started = [s for s in sessions.values() if not s["censored"]]

    def collect(kind: str, key: str) -> tuple[list[float], list[float]]:
        values, conf = [], []
        for e in by_kind.get(kind, []):
            value = (e.get("details") or {}).get(key)
            if isinstance(value, (int, float)):
                values.append(float(value))
                conf.append(float(e["confidence"]))
        return values, conf

    peaks = Counter(_hour_label(s["start"], media_start) for s in started)
    alerts = Counter((e.get("details") or {}).get("type", "?") for e in by_kind.get(m.ALERT, []))

    return {
        "observado_segundos": round(observed_seconds, 1),
        "mesas": n_tables,
        "sessoes": {"total": len(sessions), "concluidas": len(completed),
                    "ja_ocupadas_no_inicio": sum(s["censored"] for s in sessions.values()),
                    "abertas_no_fim": sum(s["end"] is None for s in sessions.values())},
        "taxa_ocupacao": round(occupied / (n_tables * observed_seconds), 3),
        "ocupacao_por_mesa": {tid: round(per_table_occupied.get(tid, 0.0) / observed_seconds, 3) for tid in table_ids},
        "rotatividade_por_mesa_hora": round(len(started) / n_tables / hours, 2) if hours > 0 else None,
        "permanencia_segundos": summarize([s["end"] - s["start"] for s in completed],
                                          [s["confidence"] for s in completed]),
        "espera_1o_atendimento_segundos": summarize(*collect(m.FIRST_SERVICE, "wait_seconds")),
        "sentar_ate_entrega_segundos": summarize(*collect(m.DELIVERY, "seat_to_delivery_seconds")),
        "pedido_ate_entrega_segundos": summarize(*collect(m.DELIVERY, "order_to_delivery_seconds")),
        "limpeza_segundos": summarize(*collect(m.TABLE_CLEANED, "cleaning_seconds")),
        "tempo_no_caixa_segundos": summarize(*collect(m.COUNTER_VISIT, "duration_seconds")),
        "visitas_funcionarios": len(by_kind.get(m.STAFF_VISIT, [])),
        "entregas": len(by_kind.get(m.DELIVERY, [])),
        "chegadas_por_hora": dict(sorted(peaks.items())),
        "alertas": dict(alerts),
    }
