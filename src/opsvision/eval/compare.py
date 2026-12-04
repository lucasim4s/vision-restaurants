"""Compara eventos detectados com o ground truth anotado à mão (CSV).

Formato do CSV (ver docs/ROTEIRO_GRAVACAO.md):

    tipo,mesa,inicio,fim
    sessao,mesa_1,00:20,05:10
    visita,mesa_1,01:30,
    entrega,mesa_1,01:30,
    limpeza,mesa_1,06:40,
    caixa,,00:05,

- `inicio`/`fim` em segundos (75.5) ou mm:ss / hh:mm:ss, no relógio do vídeo.
- `sessao` usa início e fim; os outros tipos usam só `inicio` (o momento do evento).
"""

from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path
from statistics import mean

from opsvision.events import models as m

TYPE_TO_KIND = {
    "visita": m.STAFF_VISIT,
    "entrega": m.DELIVERY,
    "limpeza": m.TABLE_CLEANED,
    "caixa": m.COUNTER_VISIT,
    "atendimento": m.FIRST_SERVICE,
}


def parse_time(text: str) -> float | None:
    text = (text or "").strip()
    if not text:
        return None
    if ":" in text:
        parts = [float(p) for p in text.split(":")]
        value = 0.0
        for part in parts:
            value = value * 60 + part
        return value
    return float(text)


def load_truth(path: str | Path) -> list[dict]:
    rows = []
    with open(path, newline="", encoding="utf-8") as handle:
        for i, row in enumerate(csv.DictReader(handle), start=2):
            tipo = (row.get("tipo") or "").strip().lower()
            if not tipo or tipo.startswith("#"):
                continue
            if tipo != "sessao" and tipo not in TYPE_TO_KIND:
                raise ValueError(f"linha {i}: tipo desconhecido '{tipo}'")
            start = parse_time(row.get("inicio", ""))
            if start is None:
                raise ValueError(f"linha {i}: 'inicio' é obrigatório")
            rows.append({"tipo": tipo, "mesa": (row.get("mesa") or "").strip() or None,
                         "inicio": start, "fim": parse_time(row.get("fim", ""))})
    return rows


def _match(truth: list[tuple[str | None, float]], pred: list[tuple[str | None, float]], tolerance: float):
    """Pareamento guloso 1-para-1 pelo menor erro de tempo, mesma mesa, dentro da tolerância."""
    candidates = sorted(
        (abs(tt - pt), i, j)
        for i, (tm, tt) in enumerate(truth)
        for j, (pm, pt) in enumerate(pred)
        if (tm is None or pm is None or tm == pm) and abs(tt - pt) <= tolerance
    )
    used_t, used_p, pairs = set(), set(), []
    for err, i, j in candidates:
        if i not in used_t and j not in used_p:
            used_t.add(i)
            used_p.add(j)
            pairs.append((i, j, err))
    return pairs


def _score(n_truth: int, n_pred: int, errors: list[float]) -> dict:
    tp = len(errors)
    ordered = sorted(errors)
    return {
        "verdade": n_truth, "detectado": n_pred, "acertos": tp,
        "precisao": round(tp / n_pred, 3) if n_pred else None,
        "recall": round(tp / n_truth, 3) if n_truth else None,
        "erro_medio_s": round(mean(errors), 2) if errors else None,
        "erro_p90_s": round(ordered[min(len(ordered) - 1, round(0.9 * (len(ordered) - 1)))], 2) if errors else None,
    }


def compare(events: list[dict], truth: list[dict], table_ids: list[str], observed_seconds: float,
            tolerance: float = 10.0, min_confidence: float = 0.0) -> dict:
    events = [e for e in events if e["confidence"] >= min_confidence]
    report: dict = {"tolerancia_s": tolerance, "por_tipo": {}}

    # Sessões: início, fim e concordância por segundo
    t_sessions = [r for r in truth if r["tipo"] == "sessao"]
    p_sessions: dict[str, dict] = {}
    for e in sorted(events, key=lambda e: e["t"]):
        sid = (e.get("details") or {}).get("session_id")
        if e["kind"] == m.SESSION_STARTED and sid:
            p_sessions[sid] = {"mesa": e["table_id"], "inicio": e["t"], "fim": None}
        elif e["kind"] == m.SESSION_ENDED and sid in p_sessions:
            p_sessions[sid]["fim"] = e["t"]
    preds = list(p_sessions.values())
    pairs = _match([(r["mesa"], r["inicio"]) for r in t_sessions], [(p["mesa"], p["inicio"]) for p in preds], tolerance)
    report["por_tipo"]["sessao_inicio"] = _score(len(t_sessions), len(preds), [e for _, _, e in pairs])
    end_errors = [abs(t_sessions[i]["fim"] - preds[j]["fim"]) for i, j, _ in pairs
                  if t_sessions[i]["fim"] is not None and preds[j]["fim"] is not None]
    report["por_tipo"]["sessao_fim"] = {"pares": len(end_errors),
                                        "erro_medio_s": round(mean(end_errors), 2) if end_errors else None}

    seconds = int(observed_seconds)
    if seconds > 0 and table_ids:
        agree = total = 0
        for table in table_ids:
            truth_iv = [(r["inicio"], r["fim"] if r["fim"] is not None else observed_seconds)
                        for r in t_sessions if r["mesa"] == table]
            pred_iv = [(p["inicio"], p["fim"] if p["fim"] is not None else observed_seconds)
                       for p in preds if p["mesa"] == table]
            for s in range(seconds):
                x = s + 0.5
                a = any(lo <= x < hi for lo, hi in truth_iv)
                b = any(lo <= x < hi for lo, hi in pred_iv)
                agree += a == b
                total += 1
        report["concordancia_ocupacao"] = round(agree / total, 4)

    # Eventos pontuais
    by_type = defaultdict(list)
    for r in truth:
        if r["tipo"] != "sessao":
            by_type[r["tipo"]].append(r)
    for tipo, kind in TYPE_TO_KIND.items():
        t_rows = by_type.get(tipo, [])
        p_rows = [e for e in events if e["kind"] == kind]
        if not t_rows and not p_rows:
            continue
        pairs = _match([(r["mesa"], r["inicio"]) for r in t_rows], [(e["table_id"], e["t"]) for e in p_rows], tolerance)
        report["por_tipo"][tipo] = _score(len(t_rows), len(p_rows), [e for _, _, e in pairs])
    return report
