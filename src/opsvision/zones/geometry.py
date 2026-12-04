"""Geometria de polígonos em coordenadas normalizadas (0–1).

Validação adaptada de DineAssist (scripts/map_tables.py, MIT, © 2026 Akash Challa
and the DineAssist team): mesma lógica de orientação/interseção, com tolerância
para pontos flutuantes. Ver THIRD_PARTY_NOTICES.md.
"""

from __future__ import annotations

Point = tuple[float, float]

_EPS = 1e-9
MIN_AREA = 1e-4  # 0,01% da imagem: evita zonas degeneradas


def orientation(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_segment(p: Point, q: Point, r: Point) -> bool:
    return (min(p[0], r[0]) - _EPS <= q[0] <= max(p[0], r[0]) + _EPS
            and min(p[1], r[1]) - _EPS <= q[1] <= max(p[1], r[1]) + _EPS)


def segments_intersect(a: Point, b: Point, c: Point, d: Point) -> bool:
    o1, o2 = orientation(a, b, c), orientation(a, b, d)
    o3, o4 = orientation(c, d, a), orientation(c, d, b)
    if o1 * o2 < -_EPS and o3 * o4 < -_EPS:
        return True
    return ((abs(o1) <= _EPS and _on_segment(a, c, b))
            or (abs(o2) <= _EPS and _on_segment(a, d, b))
            or (abs(o3) <= _EPS and _on_segment(c, a, d))
            or (abs(o4) <= _EPS and _on_segment(c, b, d)))


def polygon_area(points: list[Point]) -> float:
    total = 0.0
    for i, (x1, y1) in enumerate(points):
        x2, y2 = points[(i + 1) % len(points)]
        total += x1 * y2 - x2 * y1
    return abs(total) / 2


def validate_polygon(points: list[Point]) -> None:
    """Rejeita contornos incompletos, repetidos, cruzados ou minúsculos."""
    count = len(points)
    if count < 3:
        raise ValueError("o polígono precisa de pelo menos 3 vértices")
    for x, y in points:
        if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
            raise ValueError("vértices devem estar normalizados entre 0 e 1")
    if len({(round(x, 9), round(y, 9)) for x, y in points}) != count:
        raise ValueError("há vértices repetidos")
    for i in range(count):
        for j in range(i + 1, count):
            if j == i + 1 or (i == 0 and j == count - 1):
                continue
            if segments_intersect(points[i], points[(i + 1) % count],
                                  points[j], points[(j + 1) % count]):
                raise ValueError("arestas se cruzam; desenhe os vértices em ordem")
    if polygon_area(points) < MIN_AREA:
        raise ValueError("zona pequena demais")


def point_in_polygon(point: Point, polygon: list[Point]) -> bool:
    """Ray casting: True se o ponto está dentro (ou na borda) do polígono."""
    x, y = point
    inside = False
    n = len(polygon)
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]
        if abs(orientation((x1, y1), (x2, y2), (x, y))) <= _EPS and _on_segment((x1, y1), (x, y), (x2, y2)):
            return True
        if (y1 > y) != (y2 > y):
            x_cross = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < x_cross:
                inside = not inside
    return inside


def centroid(points: list[Point]) -> Point:
    return (sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points))
