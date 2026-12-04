import pytest
from pydantic import ValidationError

from opsvision.config import CameraConfig, load_config, save_config
from opsvision.events import models as m
from opsvision.events.engine import EventEngine
from opsvision.metrics.compute import compute_metrics
from opsvision.roles.roles import CUSTOMER, STAFF, RoleTracker
from opsvision.storage.db import Database
from opsvision.zones.geometry import point_in_polygon, validate_polygon
from opsvision.zones.zones import ZoneMap
from tests.helpers import T1, customer, make_config, run, staff, timeline


# ------------------------------------------------------------------ geometria e configuração
def test_poligono_cruzado_e_rejeitado():
    with pytest.raises(ValueError):
        validate_polygon([(0.1, 0.1), (0.5, 0.5), (0.5, 0.1), (0.1, 0.5)])


def test_poligono_fora_da_imagem_e_rejeitado():
    with pytest.raises(ValueError):
        validate_polygon([(0.1, 0.1), (1.2, 0.1), (0.5, 0.5)])


def test_config_rejeita_ids_repetidos_e_sem_mesa():
    with pytest.raises(ValidationError):
        CameraConfig.model_validate({"camera_id": "c", "zones": [
            {"id": "a", "kind": "table", "polygon": T1}, {"id": "a", "kind": "table", "polygon": T1}]})
    with pytest.raises(ValidationError):
        CameraConfig.model_validate({"camera_id": "c", "zones": [{"id": "a", "kind": "counter", "polygon": T1}]})


def test_config_ida_e_volta_em_yaml(tmp_path):
    cfg = make_config()
    path = tmp_path / "cam.yaml"
    save_config(cfg, path)
    assert load_config(path) == cfg


def test_exemplo_do_repositorio_e_valido():
    from pathlib import Path
    cfg = load_config(Path(__file__).parents[1] / "config/cameras/exemplo.yaml")
    assert cfg.tables


def test_point_in_polygon():
    assert point_in_polygon((0.2, 0.7), T1)
    assert not point_in_polygon((0.5, 0.7), T1)


# ------------------------------------------------------------------ zonas
def test_sobreposicao_independe_da_resolucao_e_escolhe_melhor_mesa():
    zones = ZoneMap(make_config().zones)
    box = (0.10, 0.60, 0.20, 0.90)  # totalmente dentro da mesa_1
    table, overlap = zones.assign_table(box, 0.15)
    assert table == "mesa_1" and overlap == pytest.approx(1.0, abs=0.02)
    # metade dentro da mesa_1
    table, overlap = zones.assign_table((0.30, 0.60, 0.40, 0.90), 0.15)
    assert table == "mesa_1" and overlap == pytest.approx(0.5, abs=0.03)
    assert zones.assign_table((0.40, 0.10, 0.50, 0.20), 0.15)[0] is None


def test_zonas_de_ponto_usam_o_pe():
    zones = ZoneMap(make_config().zones)
    assert zones.point_zones((0.45, 0.10, 0.55, 0.25)) == ("caixa",)
    assert zones.point_zones((0.45, 0.00, 0.55, 0.02)) == ("atras_balcao",)


# ------------------------------------------------------------------ papéis
def test_area_de_funcionarios_fixa_papel():
    roles = RoleTracker(make_config().thresholds)
    assert roles.update(0, 7, ("staff_only",), None) == STAFF
    assert roles.update(10, 7, (), "mesa_1") == STAFF


def test_circular_entre_mesas_vira_funcionario():
    th = make_config().thresholds.model_copy(update={"staff_multi_table_count": 2})
    roles = RoleTracker(th)
    for t in range(0, 4):
        roles.update(t, 3, (), "mesa_1")
    assert roles.role_of(3) == CUSTOMER
    for t in range(10, 14):
        roles.update(t, 3, (), "mesa_2")
    assert roles.role_of(3) == STAFF


def test_sentado_muito_tempo_fixa_cliente_e_correcao_manual_vence():
    th = make_config().thresholds.model_copy(update={"customer_lock_seconds": 30, "staff_multi_table_count": 2})
    roles = RoleTracker(th)
    for t in range(0, 40):
        roles.update(t, 1, (), "mesa_1")
    for t in range(40, 50):
        roles.update(t, 1, (), "mesa_2")
    assert roles.role_of(1) == CUSTOMER  # fixado antes de passar pela segunda mesa
    roles.set_manual(1, STAFF)
    assert roles.update(60, 1, (), None) == STAFF


# ------------------------------------------------------------------ métricas
def test_metricas_a_partir_de_eventos_sinteticos():
    def build(t):
        people = []
        if 0 <= t < 600:
            people.append(customer(1))
        if 1000 <= t < 1600:
            people.append(customer(2, table="mesa_2"))
        if 1100 <= t < 1105:
            people.append(staff(9, table="mesa_2"))
        return people, []

    engine = EventEngine(make_config())
    events = [e.as_dict() for e in run(engine, timeline(1800, build=build))]
    result = compute_metrics(events, ["mesa_1", "mesa_2"], 1800)
    assert result["sessoes"] == {"total": 2, "concluidas": 1, "ja_ocupadas_no_inicio": 1, "abertas_no_fim": 0}
    assert result["permanencia_segundos"]["n"] == 1
    assert result["permanencia_segundos"]["media"] == pytest.approx(599, abs=1)
    assert result["espera_1o_atendimento_segundos"]["media"] == pytest.approx(100)
    assert result["taxa_ocupacao"] == pytest.approx((599 + 599) / (2 * 1800), abs=0.01)
    assert result["chegadas_por_hora"] == {"h+0": 1}


def test_metricas_rotulam_estimativas():
    events = [{"t": 10, "kind": m.FIRST_SERVICE, "table_id": "a", "confidence": 0.5,
               "details": {"wait_seconds": 30}}]
    assert compute_metrics(events, ["a"], 100)["espera_1o_atendimento_segundos"]["confiabilidade"] == "estimado"


# ------------------------------------------------------------------ armazenamento
def test_banco_execucoes_eventos_e_comandos(tmp_path):
    db = Database(tmp_path / "x.sqlite3")
    run_id = db.create_run("cam", "video.mp4", {"a": 1})
    db.append_events(run_id, [{"t": 1, "kind": m.SESSION_STARTED, "table_id": "mesa_1", "confidence": 0.9,
                               "details": {"session_id": "mesa_1-1"}},
                              {"t": 2, "kind": m.ALERT, "table_id": "mesa_1", "confidence": 0.7, "details": {}}])
    assert [e["kind"] for e in db.events(run_id)] == [m.SESSION_STARTED, m.ALERT]
    assert len(db.events(run_id, kinds=[m.ALERT])) == 1
    assert db.events(run_id, after_id=db.events(run_id)[0]["id"])[0]["kind"] == m.ALERT
    cid = db.add_command(run_id, "clean", {"table_id": "mesa_1"})
    assert db.pending_commands(run_id)[0]["id"] == cid
    db.consume_command(cid, "ok")
    assert db.pending_commands(run_id) == []
    db.save_snapshot(run_id, {"tables": []}, 12.5)
    db.finish_run(run_id, "completed", 12.5, {"fps": 3})
    run_row = db.get_run()
    assert run_row["status"] == "completed" and run_row["snapshot"] == {"tables": []} and run_row["stats"]["fps"] == 3
