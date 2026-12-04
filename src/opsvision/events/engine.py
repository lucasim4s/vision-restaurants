"""Motor de eventos: transforma observações por quadro em eventos operacionais.

Diferenças propositais em relação aos projetos de referência:
- Não linear: entrega não depende de "pedido detectado"; podem ocorrer várias visitas
  e entregas por sessão.
- Sem inventar horários: uma mesa já ocupada quando o vídeo começa gera uma sessão
  marcada como `censored` (início desconhecido), excluída das médias de duração.
- Início/fim de sessão são datados retroativamente para o momento em que a presença
  (ou ausência) começou, não para o momento em que foi confirmada.
- Todo evento carrega `confidence` e `details` com a evidência usada.

O motor não sabe nada de vídeo, YOLO ou banco: recebe `FrameObs` e devolve `Event`s.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from statistics import median

from opsvision.config import CameraConfig
from opsvision.events import models as m

FOOD_AND_DRINK = frozenset({
    "bottle", "wine glass", "cup", "bowl", "banana", "apple", "sandwich", "orange",
    "broccoli", "carrot", "hot dog", "pizza", "donut", "cake",
})
PRESENCE_DROPOUT_SECONDS = 3.0   # falhas curtas de detecção não zeram a chegada
ORDER_LOOKBACK_SECONDS = 1800.0  # caixa → mesa: pedido vale por até 30 min


@dataclass
class _Session:
    id: str
    start: float
    censored: bool
    tracks: set = field(default_factory=set)
    first_service: float | None = None
    ordered_at: float | None = None
    visits: int = 0
    deliveries: int = 0
    wait_alerted: bool = False


@dataclass
class _Visit:
    start: float
    last: float
    state_at_start: str
    objects_before: float
    customers_seen: bool


@dataclass
class _Check:
    due: float
    kind: str            # "delivery" | "cleaning"
    table_id: str
    visit: _Visit
    end: float
    session: _Session | None
    first_visit: bool


@dataclass
class _Table:
    id: str
    first_t: float | None = None
    state: str = "unknown"
    state_since: float = 0.0
    presence_start: float | None = None
    last_customer_t: float | None = None
    absence_start: float | None = None
    session: _Session | None = None
    n_sessions: int = 0
    last_session_end: float | None = None
    cleaning_alerted: bool = False
    visit: _Visit | None = None
    objects: deque = field(default_factory=deque)  # (t, contagem de comida/bebida)
    customers: int = 0
    staff: int = 0


class EventEngine:
    def __init__(self, config: CameraConfig):
        self.cfg = config
        self.th = config.thresholds
        self.profile = config.profile
        self.tables = {z.id: _Table(z.id) for z in config.tables}
        self.counter_ids = [z.id for z in config.zones if z.kind == "counter"]
        self.last_t: float | None = None
        self._checks: list[_Check] = []
        self._counter_open: dict[tuple[str, int], list[float]] = {}  # (zona, track) -> [início, último]
        self._counter_last_end: dict[int, float] = {}                # track -> fim da última ida ao caixa
        self._counter_now: dict[str, int] = {cid: 0 for cid in self.counter_ids}

    # ------------------------------------------------------------------ entrada
    def process(self, frame: m.FrameObs) -> list[m.Event]:
        t = frame.t
        events: list[m.Event] = []
        if self.last_t is not None and t < self.last_t:
            raise ValueError("o tempo do vídeo não pode voltar; inicie uma nova execução")
        if self.last_t is not None and t - self.last_t > self.th.stale_seconds:
            events.append(m.Event(t, m.SOURCE_GAP, None, 1.0, {"gap_seconds": round(t - self.last_t, 2)}))
            for table in self.tables.values():
                table.presence_start = table.absence_start = None
        self.last_t = t

        customers: dict[str, list[m.PersonObs]] = {tid: [] for tid in self.tables}
        staff: dict[str, int] = {tid: 0 for tid in self.tables}
        for person in frame.people:
            if person.table_id in self.tables:
                if person.role == "staff":
                    staff[person.table_id] += 1
                else:
                    customers[person.table_id].append(person)
        objects: dict[str, int] = {tid: 0 for tid in self.tables}
        for obj in frame.objects:
            if obj.table_id in self.tables and obj.cls in FOOD_AND_DRINK:
                objects[obj.table_id] += 1

        for table in self.tables.values():
            events += self._update_table(table, t, customers[table.id], staff[table.id], objects[table.id])
        events += self._update_counters(t, frame.people)
        events += self._resolve_checks(t)
        events += self._alerts(t)
        return events

    def finish(self) -> list[m.Event]:
        """Fim do vídeo: fecha visitas abertas e resolve verificações pendentes.

        Sessões ainda abertas NÃO são encerradas (não sabemos quando terminariam);
        as métricas as tratam como abertas até o fim da observação.
        """
        if self.last_t is None:
            return []
        t = self.last_t
        events: list[m.Event] = []
        for table in self.tables.values():
            if table.visit is not None:
                events += self._close_visit(table, table.visit, t)
                table.visit = None
        for key in list(self._counter_open):
            events += self._close_counter(key, t)
        events += self._resolve_checks(float("inf"))
        return events

    def manual_clean(self, table_id: str) -> list[m.Event]:
        table = self.tables.get(table_id)
        if table is None:
            raise KeyError(table_id)
        if table.state != "needs_cleaning" or self.last_t is None:
            raise ValueError("só uma mesa aguardando limpeza pode ser confirmada como limpa")
        return self._mark_clean(table, self.last_t, 1.0, {"source": "manual"})

    # ------------------------------------------------------------------ mesas
    def _set_state(self, table: _Table, state: str, t: float) -> None:
        table.state, table.state_since = state, t

    def _update_table(self, table: _Table, t: float, customers: list[m.PersonObs], staff: int, n_objects: int) -> list[m.Event]:
        events: list[m.Event] = []
        if table.first_t is None:
            table.first_t = t
            table.state_since = t
        table.customers, table.staff = len(customers), staff
        table.objects.append((t, n_objects))
        while table.objects and t - table.objects[0][0] > 300:
            table.objects.popleft()

        if customers:
            table.last_customer_t = t
            table.absence_start = None
            if table.session is not None:
                table.session.tracks.update(p.track_id for p in customers if p.track_id is not None)
            if table.state != "occupied":
                if table.presence_start is None:
                    table.presence_start = t
                if t - table.presence_start >= self.th.arrival_seconds:
                    events += self._start_session(table, t, customers)
        else:
            if table.presence_start is not None and (table.last_customer_t is None
                                                     or t - table.last_customer_t > PRESENCE_DROPOUT_SECONDS):
                table.presence_start = None
            if table.state == "occupied":
                if table.absence_start is None:
                    table.absence_start = table.last_customer_t if table.last_customer_t is not None else t
                if t - table.absence_start >= self.th.departure_seconds:
                    events += self._end_session(table, t)
            elif table.state == "unknown" and t - table.first_t >= self.th.arrival_seconds \
                    and table.presence_start is None:
                self._set_state(table, "free", t)
                events.append(m.Event(t, m.TABLE_INITIALIZED, table.id, 0.9, {"state": "free"}))

        events += self._update_visit(table, t, staff, bool(customers))
        return events

    def _start_session(self, table: _Table, t: float, customers: list[m.PersonObs]) -> list[m.Event]:
        start = table.presence_start if table.presence_start is not None else t
        censored = table.state == "unknown" and table.first_t is not None and start <= table.first_t + 1e-6
        details = {"session_id": f"{table.id}-{table.n_sessions + 1}", "people": len(customers),
                   "censored": censored, "confirmed_at": round(t, 3)}
        if table.state == "needs_cleaning":
            details["cleaning_not_observed"] = True
        table.n_sessions += 1
        session = _Session(details["session_id"], start, censored,
                           tracks={p.track_id for p in customers if p.track_id is not None})
        # Pedido no caixa antes de sentar (mesmo track visto no caixa)
        orders = [self._counter_last_end[tid] for tid in session.tracks
                  if tid in self._counter_last_end and 0 <= start - self._counter_last_end[tid] <= ORDER_LOOKBACK_SECONDS]
        if orders:
            session.ordered_at = max(orders)
            details["ordered_at"] = round(session.ordered_at, 3)
        table.session = session
        table.presence_start = None
        table.cleaning_alerted = False
        self._set_state(table, "occupied", start)
        return [m.Event(start, m.SESSION_STARTED, table.id, 0.6 if censored else 0.9, details)]

    def _end_session(self, table: _Table, t: float) -> list[m.Event]:
        session = table.session
        end = table.absence_start if table.absence_start is not None else t
        details = {"session_id": session.id if session else None,
                   "duration_seconds": None if session is None or session.censored else round(end - session.start, 3),
                   "censored": bool(session and session.censored),
                   "visits": session.visits if session else 0,
                   "deliveries": session.deliveries if session else 0,
                   "confirmed_at": round(t, 3)}
        table.session = None
        table.absence_start = None
        table.last_session_end = end
        self._set_state(table, "needs_cleaning" if self.th.track_cleaning else "free", end)
        return [m.Event(end, m.SESSION_ENDED, table.id, 0.85, details)]

    # ------------------------------------------------------------------ visitas de funcionário
    def _median_objects(self, table: _Table, t0: float, t1: float) -> float:
        values = [c for tt, c in table.objects if t0 <= tt <= t1]
        return float(median(values)) if values else 0.0

    def _update_visit(self, table: _Table, t: float, staff: int, has_customers: bool) -> list[m.Event]:
        if staff:
            if table.visit is None:
                table.visit = _Visit(t, t, table.state, self._median_objects(table, t - 5, t), has_customers)
            else:
                table.visit.last = t
                table.visit.customers_seen |= has_customers
            return []
        if table.visit is not None and t - table.visit.last > self.th.staff_visit_gap_seconds:
            visit, table.visit = table.visit, None
            return self._close_visit(table, visit, visit.last)
        return []

    def _close_visit(self, table: _Table, visit: _Visit, end: float) -> list[m.Event]:
        duration = end - visit.start
        if duration < self.th.staff_visit_min_seconds:
            return []
        events = [m.Event(visit.start, m.STAFF_VISIT, table.id, 0.75,
                          {"duration_seconds": round(duration, 3), "table_state": table.state})]
        session = table.session
        if table.state == "occupied" and session is not None:
            session.visits += 1
            first = session.first_service is None
            if first:
                session.first_service = visit.start
                wait = None if session.censored else round(visit.start - session.start, 3)
                events.append(m.Event(visit.start, m.FIRST_SERVICE, table.id, 0.7,
                                      {"session_id": session.id, "wait_seconds": wait}))
            self._checks.append(_Check(end + self.th.object_window_seconds, "delivery", table.id, visit, end, session, first))
        elif table.state == "needs_cleaning" and not visit.customers_seen:
            self._checks.append(_Check(end + self.th.object_window_seconds, "cleaning", table.id, visit, end, None, False))
        return events

    def _resolve_checks(self, t: float) -> list[m.Event]:
        events: list[m.Event] = []
        due = [c for c in self._checks if c.due <= t]
        self._checks = [c for c in self._checks if c.due > t]
        for check in sorted(due, key=lambda c: c.due):
            table = self.tables[check.table_id]
            after = self._median_objects(table, check.end, check.end + self.th.object_window_seconds)
            before = check.visit.objects_before
            if check.kind == "delivery":
                events += self._decide_delivery(table, check, before, after)
            elif table.state == "needs_cleaning":
                if before > 0 and after >= before:
                    continue  # objetos continuam na mesa: não foi limpeza
                confidence = 0.8 if before > 0 else 0.5
                events += self._mark_clean(table, check.end, confidence,
                                           {"source": "staff_visit", "objects_before": before, "objects_after": after})
        return events

    def _decide_delivery(self, table: _Table, check: _Check, before: float, after: float) -> list[m.Event]:
        increased = after > before
        if self.profile == "balcao_entrega_mesa":
            if not (check.first_visit or increased):
                return []
            confidence = 0.85 if increased else 0.6
            rule = "1ª visita após sentar" + (" + objeto novo na mesa" if increased else "")
        else:  # misto: visita pode ser pedido ou conversa; só objeto novo indica entrega
            if not increased:
                return []
            confidence, rule = 0.75, "objeto novo na mesa após visita"
        session = check.session
        details = {"session_id": session.id if session else None, "rule": rule,
                   "objects_before": before, "objects_after": after}
        if session is not None:
            session.deliveries += 1
            if not session.censored:
                details["seat_to_delivery_seconds"] = round(check.visit.start - session.start, 3)
            if session.ordered_at is not None:
                details["order_to_delivery_seconds"] = round(check.visit.start - session.ordered_at, 3)
        return [m.Event(check.visit.start, m.DELIVERY, table.id, confidence, details)]

    def _mark_clean(self, table: _Table, t: float, confidence: float, details: dict) -> list[m.Event]:
        if table.last_session_end is not None:
            details = {**details, "cleaning_seconds": round(t - table.last_session_end, 3)}
        self._set_state(table, "free", t)
        table.cleaning_alerted = False
        return [m.Event(t, m.TABLE_CLEANED, table.id, confidence, details)]

    # ------------------------------------------------------------------ caixa / balcão
    def _update_counters(self, t: float, people: tuple[m.PersonObs, ...]) -> list[m.Event]:
        if not self.counter_ids:
            return []
        seen = set()
        counts = {cid: 0 for cid in self.counter_ids}
        for person in people:
            if person.role == "staff":
                continue
            for zone_id in person.zones:
                if zone_id in counts:
                    counts[zone_id] += 1
                    if person.track_id is not None:
                        key = (zone_id, person.track_id)
                        seen.add(key)
                        span = self._counter_open.setdefault(key, [t, t])
                        span[1] = t
        self._counter_now = counts
        events: list[m.Event] = []
        for key in list(self._counter_open):
            if key not in seen and t - self._counter_open[key][1] > self.th.staff_visit_gap_seconds:
                events += self._close_counter(key, t)
        return events

    def _close_counter(self, key: tuple[str, int], t: float) -> list[m.Event]:
        start, last = self._counter_open.pop(key)
        duration = last - start
        if duration < self.th.counter_min_dwell_seconds:
            return []
        zone_id, track_id = key
        self._counter_last_end[track_id] = last
        # Sentou antes e foi pedir depois (comum no balcão do Local B)
        for table in self.tables.values():
            if table.session and track_id in table.session.tracks and table.session.ordered_at is None:
                table.session.ordered_at = last
        return [m.Event(start, m.COUNTER_VISIT, None, 0.7,
                        {"zone_id": zone_id, "duration_seconds": round(duration, 3)})]

    # ------------------------------------------------------------------ alertas
    def _alerts(self, t: float) -> list[m.Event]:
        events: list[m.Event] = []
        for table in self.tables.values():
            session = table.session
            if (table.state == "occupied" and session and not session.censored and session.first_service is None
                    and not session.wait_alerted and t - session.start >= self.th.wait_alert_seconds):
                session.wait_alerted = True
                events.append(m.Event(t, m.ALERT, table.id, 0.7, {
                    "type": "aguardando_atendimento", "session_id": session.id,
                    "waiting_seconds": round(t - session.start, 1)}))
            if (table.state == "needs_cleaning" and not table.cleaning_alerted
                    and t - table.state_since >= self.th.cleaning_alert_seconds):
                table.cleaning_alerted = True
                events.append(m.Event(t, m.ALERT, table.id, 0.6, {
                    "type": "aguardando_limpeza", "waiting_seconds": round(t - table.state_since, 1)}))
        return events

    # ------------------------------------------------------------------ estado para o dashboard
    def snapshot(self) -> dict:
        t = self.last_t or 0.0
        tables = []
        for table in self.tables.values():
            session = table.session
            tables.append({
                "id": table.id, "state": table.state,
                "state_seconds": round(max(0.0, t - table.state_since), 1),
                "customers": table.customers, "staff": table.staff,
                "session_id": session.id if session else None,
                "seated_seconds": None if session is None or session.censored else round(t - session.start, 1),
                "censored": bool(session and session.censored),
                "first_service": session.first_service is not None if session else None,
                "waiting_service_seconds": (round(t - session.start, 1) if session and not session.censored
                                            and session.first_service is None else None),
                "deliveries": session.deliveries if session else 0,
            })
        return {"t": round(t, 3), "tables": tables, "counters": dict(self._counter_now)}
