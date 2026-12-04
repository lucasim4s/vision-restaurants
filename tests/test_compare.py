"""Comparação com ground truth."""

from __future__ import annotations

import pytest

from opsvision.eval.compare import compare, load_truth, parse_time


def ev(t, kind, table="mesa_1", conf=0.9, **details):
    return {"t": t, "kind": kind, "table_id": table, "confidence": conf, "details": details}


def test_parse_time():
    assert parse_time("75.5") == 75.5
    assert parse_time("01:15") == 75
    assert parse_time("1:00:05") == 3605
    assert parse_time("") is None


def test_load_truth(tmp_path):
    path = tmp_path / "gt.csv"
    path.write_text("tipo,mesa,inicio,fim\nsessao,mesa_1,00:10,01:10\n# comentário,,,\nentrega,mesa_1,30,\n")
    rows = load_truth(path)
    assert rows == [{"tipo": "sessao", "mesa": "mesa_1", "inicio": 10, "fim": 70},
                    {"tipo": "entrega", "mesa": "mesa_1", "inicio": 30, "fim": None}]
    path.write_text("tipo,mesa,inicio,fim\npedido,mesa_1,10,\n")
    with pytest.raises(ValueError, match="tipo desconhecido"):
        load_truth(path)


def test_compare_scores():
    truth = [
        {"tipo": "sessao", "mesa": "mesa_1", "inicio": 10, "fim": 70},
        {"tipo": "entrega", "mesa": "mesa_1", "inicio": 30, "fim": None},
        {"tipo": "entrega", "mesa": "mesa_1", "inicio": 50, "fim": None},
    ]
    events = [
        ev(12, "session_started", session_id="a"), ev(66, "session_ended", session_id="a"),
        ev(33, "delivery"), ev(90, "delivery", conf=0.6),
    ]
    report = compare(events, truth, ["mesa_1"], 100)
    assert report["por_tipo"]["sessao_inicio"]["precisao"] == 1.0
    assert report["por_tipo"]["sessao_fim"]["erro_medio_s"] == 4.0
    entrega = report["por_tipo"]["entrega"]
    assert entrega["precisao"] == 0.5 and entrega["recall"] == 0.5 and entrega["erro_medio_s"] == 3.0
    assert report["concordancia_ocupacao"] == pytest.approx(0.94, abs=0.01)

    strict = compare(events, truth, ["mesa_1"], 100, min_confidence=0.75)
    assert strict["por_tipo"]["entrega"]["precisao"] == 1.0
