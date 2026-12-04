"""Funcionário × cliente sem identificar ninguém.

Ordem de prioridade (da evidência mais forte para a mais fraca):
1. Correção manual feita no dashboard (vale só para o track desta execução).
2. Pés dentro de uma zona `staff_only` (atrás do balcão, cozinha) → funcionário, fixo para o track.
3. Visitou ≥ N mesas diferentes dentro da janela → funcionário, fixo.
4. Ficou sentado na mesma mesa por muito tempo → cliente, fixo.
5. Caso contrário → cliente (provisório).

Não usa cor de uniforme, rosto ou aparência. Os IDs de track são temporários e somem
ao fim da execução. Limitação conhecida: IDs podem trocar após oclusão longa.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from opsvision.config import Thresholds

STAFF = "staff"
CUSTOMER = "customer"


@dataclass
class _TrackInfo:
    role: str = CUSTOMER
    locked: bool = False
    reason: str = "padrão"
    current_table: str | None = None
    table_since: float | None = None
    counted_current: bool = False
    visits: deque = field(default_factory=deque)  # (t, table_id) de visitas de ≥ staff_visit_min_seconds
    last_seen: float = 0.0


class RoleTracker:
    def __init__(self, thresholds: Thresholds, forget_after_seconds: float = 600.0):
        self.th = thresholds
        self.forget_after = forget_after_seconds
        self.tracks: dict[int, _TrackInfo] = {}
        self.manual: dict[int, str] = {}

    def set_manual(self, track_id: int, role: str | None) -> None:
        if role is None:
            self.manual.pop(track_id, None)
        elif role in (STAFF, CUSTOMER):
            self.manual[track_id] = role
        else:
            raise ValueError("papel deve ser 'staff' ou 'customer'")

    def update(self, t: float, track_id: int | None, zone_kinds: tuple[str, ...], table_id: str | None) -> str:
        if track_id is None:
            # Sem ID não dá para acumular evidência: só a zona do momento vale.
            return STAFF if "staff_only" in zone_kinds else CUSTOMER
        info = self.tracks.setdefault(track_id, _TrackInfo())
        info.last_seen = t
        if track_id in self.manual:
            return self.manual[track_id]

        if "staff_only" in zone_kinds:
            info.role, info.locked, info.reason = STAFF, True, "zona de funcionários"
            return STAFF

        # Tempo contínuo na mesma mesa
        if table_id != info.current_table:
            info.current_table, info.table_since, info.counted_current = table_id, t, False
        dwell = 0.0 if table_id is None or info.table_since is None else t - info.table_since

        if table_id is not None and not info.counted_current and dwell >= self.th.staff_visit_min_seconds:
            info.counted_current = True
            info.visits.append((t, table_id))
        while info.visits and t - info.visits[0][0] > self.th.staff_multi_table_window_seconds:
            info.visits.popleft()

        if not info.locked:
            if len({tid for _, tid in info.visits}) >= self.th.staff_multi_table_count:
                info.role, info.locked, info.reason = STAFF, True, "circulou entre várias mesas"
            elif dwell >= self.th.customer_lock_seconds:
                info.role, info.locked, info.reason = CUSTOMER, True, "sentado na mesma mesa"
        return info.role

    def role_of(self, track_id: int) -> str:
        if track_id in self.manual:
            return self.manual[track_id]
        info = self.tracks.get(track_id)
        return info.role if info else CUSTOMER

    def prune(self, t: float) -> None:
        """Esquece tracks que sumiram há muito tempo (memória limitada em execuções longas)."""
        stale = [tid for tid, info in self.tracks.items() if t - info.last_seen > self.forget_after]
        for tid in stale:
            del self.tracks[tid]
            self.manual.pop(tid, None)
