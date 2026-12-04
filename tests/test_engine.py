import pytest

from opsvision.events import models as m
from opsvision.events.engine import EventEngine
from tests.helpers import customer, food, kinds, make_config, run, staff, timeline


def test_flicker_curto_nao_abre_sessao():
    # Cliente aparece 5 s (passante) — abaixo dos 10 s de chegada
    frames = timeline(60, build=lambda t: ([customer(1)] if 20 <= t < 25 else [], []))
    events = run(EventEngine(make_config()), frames)
    assert kinds(events, m.SESSION_STARTED) == []
    assert kinds(events, m.TABLE_INITIALIZED)[0].details["state"] == "free"


def test_sessao_com_falhas_de_deteccao_e_horarios_retroativos():
    # Presente de 20 a 300 s, com falhas de 2 s a cada 30 s (oclusão curta)
    def build(t):
        present = 20 <= t < 300 and not (t % 30 in (0, 1))
        return ([customer(1)] if present else [], [])

    events = run(EventEngine(make_config()), timeline(400, build=build))
    started, ended = kinds(events, m.SESSION_STARTED), kinds(events, m.SESSION_ENDED)
    assert len(started) == 1 and len(ended) == 1
    assert started[0].t == pytest.approx(20)           # datado no início real, não na confirmação
    assert ended[0].t == pytest.approx(299)            # último quadro com cliente
    assert ended[0].details["duration_seconds"] == pytest.approx(279)


def test_mesa_ja_ocupada_no_inicio_vira_sessao_censurada():
    frames = timeline(100, build=lambda t: ([customer(1)] if t < 60 else [], []))
    events = run(EventEngine(make_config()), frames)
    start = kinds(events, m.SESSION_STARTED)[0]
    assert start.details["censored"] is True
    assert kinds(events, m.SESSION_ENDED)[0].details["duration_seconds"] is None


def test_balcao_primeira_visita_e_entrega_mesmo_sem_objeto():
    def build(t):
        people = [customer(1)] if 10 <= t < 400 else []
        if 100 <= t < 106:
            people.append(staff(9))
        return people, []

    events = run(EventEngine(make_config("balcao_entrega_mesa")), timeline(420, build=build))
    first = kinds(events, m.FIRST_SERVICE)
    assert len(first) == 1 and first[0].details["wait_seconds"] == pytest.approx(90)
    delivery = kinds(events, m.DELIVERY)
    assert len(delivery) == 1
    assert delivery[0].confidence == pytest.approx(0.6)
    assert delivery[0].details["seat_to_delivery_seconds"] == pytest.approx(90)


def test_objeto_novo_na_mesa_aumenta_confianca_da_entrega():
    def build(t):
        people = [customer(1)] if 10 <= t < 400 else []
        if 100 <= t < 106:
            people.append(staff(9))
        objects = [food()] if 106 <= t < 300 else []
        return people, objects

    events = run(EventEngine(make_config("balcao_entrega_mesa")), timeline(420, build=build))
    delivery = kinds(events, m.DELIVERY)
    assert len(delivery) == 1 and delivery[0].confidence == pytest.approx(0.85)


def test_misto_visita_sem_objeto_nao_e_entrega():
    def build(t):
        people = [customer(1)] if 10 <= t < 400 else []
        if 60 <= t < 70:          # garçom anota o pedido
            people.append(staff(9))
        if 200 <= t < 205:        # garçom traz o lanche
            people.append(staff(9))
        objects = [food()] if 205 <= t < 380 else []
        return people, objects

    events = run(EventEngine(make_config("misto")), timeline(420, build=build))
    assert len(kinds(events, m.STAFF_VISIT)) == 2
    deliveries = kinds(events, m.DELIVERY)
    assert len(deliveries) == 1 and deliveries[0].t == pytest.approx(200)


def test_limpeza_por_visita_de_funcionario_com_objetos_retirados():
    def build(t):
        people = [customer(1)] if 10 <= t < 100 else []
        if 200 <= t < 215:
            people.append(staff(9))
        objects = [food(), food(cls="cup")] if 40 <= t < 210 else []
        return people, objects

    events = run(EventEngine(make_config()), timeline(300, build=build))
    cleaned = kinds(events, m.TABLE_CLEANED)
    assert len(cleaned) == 1
    assert cleaned[0].confidence == pytest.approx(0.8)
    assert cleaned[0].details["cleaning_seconds"] == pytest.approx(214 - 99)


def test_visita_com_objetos_ainda_na_mesa_nao_conta_como_limpeza():
    def build(t):
        people = [customer(1)] if 10 <= t < 100 else []
        if 200 <= t < 215:
            people.append(staff(9))
        return people, [food()] if t >= 40 else []

    events = run(EventEngine(make_config()), timeline(300, build=build))
    assert kinds(events, m.TABLE_CLEANED) == []


def test_alerta_de_espera_dispara_uma_vez():
    frames = timeline(400, build=lambda t: ([customer(1)] if t >= 20 else [], []))
    alerts = kinds(run(EventEngine(make_config()), frames), m.ALERT)
    assert len(alerts) == 1 and alerts[0].details["type"] == "aguardando_atendimento"


def test_pedido_no_caixa_ligado_a_mesa_pelo_mesmo_track():
    def build(t):
        people = []
        if 10 <= t < 40:
            people.append(customer(5, table=None, zones=("caixa",)))
        if 45 <= t < 500:
            people.append(customer(5))
        if 200 <= t < 205:
            people.append(staff(9))
        return people, []

    events = run(EventEngine(make_config()), timeline(520, build=build))
    assert kinds(events, m.COUNTER_VISIT)[0].details["duration_seconds"] == pytest.approx(29)
    delivery = kinds(events, m.DELIVERY)[0]
    assert delivery.details["order_to_delivery_seconds"] == pytest.approx(200 - 39)


def test_buraco_no_video_nao_gera_saida_falsa():
    frames = [f for f in timeline(300, build=lambda t: ([customer(1)], [])) if not (100 < f.t < 160)]
    events = run(EventEngine(make_config()), frames)
    assert kinds(events, m.SOURCE_GAP)
    assert kinds(events, m.SESSION_ENDED) == []


def test_limpeza_manual():
    engine = EventEngine(make_config())
    run(engine, timeline(200, build=lambda t: ([customer(1)] if 10 <= t < 50 else [], [])))
    assert engine.tables["mesa_1"].state == "needs_cleaning"
    events = engine.manual_clean("mesa_1")
    assert events[0].kind == m.TABLE_CLEANED and events[0].details["source"] == "manual"
    with pytest.raises(ValueError):
        engine.manual_clean("mesa_1")


def test_tempo_nao_pode_voltar():
    engine = EventEngine(make_config())
    engine.process(m.FrameObs(10.0))
    with pytest.raises(ValueError):
        engine.process(m.FrameObs(5.0))
