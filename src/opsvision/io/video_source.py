"""Leitura de vídeo com amostragem por FPS-alvo.

Eventos de restaurante duram minutos: analisar 2–5 quadros por segundo basta e reduz
5–12× o custo em relação a 24–30 FPS (importante no MacBook Air, sem ventoinha).
Os quadros pulados usam `grab()` (sem converter a imagem), que é bem mais barato.
O tempo de cada quadro é o tempo do VÍDEO, então processamento lento não distorce timers.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import cv2
import numpy as np


@dataclass(frozen=True)
class Frame:
    index: int
    t: float
    image: np.ndarray


class VideoSource:
    def __init__(self, path: str | Path, target_fps: float = 3.0, start_seconds: float = 0.0,
                 max_seconds: float | None = None):
        self.path = Path(path)
        if not self.path.is_file():
            raise FileNotFoundError(f"vídeo não encontrado: {self.path}")
        if target_fps <= 0:
            raise ValueError("target_fps deve ser maior que zero")
        self.target_fps = target_fps
        self.start_seconds = max(0.0, start_seconds)
        self.max_seconds = max_seconds
        cap = cv2.VideoCapture(str(self.path))
        if not cap.isOpened():
            raise ValueError(f"não foi possível abrir o vídeo: {self.path}")
        fps = cap.get(cv2.CAP_PROP_FPS)
        self.fps = fps if math.isfinite(fps) and fps > 0 else 25.0
        self.width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        self.height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        count = cap.get(cv2.CAP_PROP_FRAME_COUNT)
        self.frame_count = int(count) if math.isfinite(count) and count > 0 else None
        cap.release()

    @property
    def duration(self) -> float | None:
        return self.frame_count / self.fps if self.frame_count else None

    def __iter__(self) -> Iterator[Frame]:
        cap = cv2.VideoCapture(str(self.path))
        try:
            index = 0
            if self.start_seconds > 0:
                index = int(self.start_seconds * self.fps)
                cap.set(cv2.CAP_PROP_POS_FRAMES, index)
            interval = 1.0 / self.target_fps
            next_t = index / self.fps
            end_t = None if self.max_seconds is None else next_t + self.max_seconds
            while True:
                t = index / self.fps
                if end_t is not None and t > end_t:
                    break
                if t + 1e-9 >= next_t:
                    ok, image = cap.read()
                    if not ok:
                        break
                    yield Frame(index, t, image)
                    while next_t <= t + 1e-9:
                        next_t += interval
                elif not cap.grab():
                    break
                index += 1
        finally:
            cap.release()
