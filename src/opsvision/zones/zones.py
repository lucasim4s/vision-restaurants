"""Atribuição de pessoas e objetos às zonas.

- Mesas: fração da caixa da pessoa que cai dentro do polígono (pessoa sentada fica
  sobre a cadeira, então o pé não serve). Ideia adaptada de DineAssist
  (TableZones.match, MIT). Como a razão de áreas não muda com escala de eixos, a
  máscara é rasterizada numa grade fixa em coordenadas normalizadas — independe da
  resolução do vídeo.
- Caixa, área de funcionários, corredor: ponto do pé (centro da base da caixa).
"""

from __future__ import annotations

import math

import cv2
import numpy as np

from opsvision.config import Zone
from opsvision.zones.geometry import centroid, point_in_polygon

Box = tuple[float, float, float, float]  # x1, y1, x2, y2 normalizados

GRID = 512


class ZoneMap:
    def __init__(self, zones: list[Zone], grid: int = GRID):
        self.grid = grid
        self.zones = {z.id: z for z in zones}
        self.table_ids = [z.id for z in zones if z.kind == "table"]
        self._masks: dict[str, np.ndarray] = {}
        self._integrals: dict[str, np.ndarray] = {}
        for zone in zones:
            if zone.kind != "table":
                continue
            mask = np.zeros((grid, grid), dtype=np.uint8)
            pts = np.array([[round(x * (grid - 1)), round(y * (grid - 1))] for x, y in zone.polygon], dtype=np.int32)
            cv2.fillPoly(mask, [pts], 1)
            self._masks[zone.id] = mask
            # Imagem integral: soma de qualquer retângulo em O(1)
            self._integrals[zone.id] = cv2.integral(mask)

    def _cells(self, box: Box) -> tuple[int, int, int, int] | None:
        if len(box) != 4 or not all(math.isfinite(v) for v in box):
            return None
        g = self.grid
        x1 = max(0, min(g, math.floor(box[0] * g)))
        y1 = max(0, min(g, math.floor(box[1] * g)))
        x2 = max(0, min(g, math.ceil(box[2] * g)))
        y2 = max(0, min(g, math.ceil(box[3] * g)))
        if x2 <= x1 or y2 <= y1:
            return None
        return x1, y1, x2, y2

    def table_overlaps(self, box: Box) -> dict[str, float]:
        cells = self._cells(box)
        if cells is None:
            return {}
        x1, y1, x2, y2 = cells
        area = (x2 - x1) * (y2 - y1)
        result = {}
        for table_id, ii in self._integrals.items():
            inside = ii[y2, x2] - ii[y1, x2] - ii[y2, x1] + ii[y1, x1]
            if inside:
                result[table_id] = float(inside) / area
        return result

    def assign_table(self, box: Box, min_overlap: float) -> tuple[str | None, float]:
        """No máximo uma mesa por pessoa: a de maior sobreposição (empate: a primeira configurada)."""
        best_id, best = None, 0.0
        overlaps = self.table_overlaps(box)
        for table_id in self.table_ids:
            value = overlaps.get(table_id, 0.0)
            if value > best:
                best_id, best = table_id, value
        return (best_id if best >= min_overlap else None), best

    def table_containing_center(self, box: Box) -> str | None:
        """Para objetos (copo, lanche): mesa cujo polígono contém o centro do objeto."""
        center = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
        for table_id in self.table_ids:
            if point_in_polygon(center, self.zones[table_id].polygon):
                return table_id
        return None

    def point_zones(self, box: Box) -> tuple[str, ...]:
        """Zonas não-mesa que contêm o ponto do pé."""
        foot = ((box[0] + box[2]) / 2, box[3])
        return tuple(z.id for z in self.zones.values()
                     if z.kind != "table" and point_in_polygon(foot, z.polygon))

    def kind(self, zone_id: str) -> str:
        return self.zones[zone_id].kind

    def centroid(self, zone_id: str) -> tuple[float, float]:
        return centroid(self.zones[zone_id].polygon)
