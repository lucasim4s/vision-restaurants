"""Detecção + rastreamento atrás de uma interface simples.

`Detector` é um Protocol: o resto do sistema não sabe que modelo está por trás. Isso
permite trocar o Ultralytics (AGPL-3.0) por uma alternativa Apache-2.0 depois da F1
sem mexer em zonas, motor ou API.

Só pessoas recebem ID de rastreamento relevante; objetos (copo, lanche…) são usados
apenas como contagem por mesa. Nada de rosto, Re-ID ou aparência.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np

Box = tuple[float, float, float, float]

# Classes COCO de comida/louça (lista inspirada no Monitoring-Project, MIT).
OBJECT_CLASSES = ("bottle", "wine glass", "cup", "fork", "knife", "spoon", "bowl", "banana", "apple",
                  "sandwich", "orange", "broccoli", "carrot", "hot dog", "pizza", "donut", "cake")


@dataclass(frozen=True)
class Detection:
    cls: str
    box: Box               # normalizada 0–1
    confidence: float
    track_id: int | None = None


class Detector(Protocol):
    name: str

    def detect(self, image: np.ndarray) -> list[Detection]: ...


def resolve_device(preference: str = "auto") -> str:
    if preference != "auto":
        return preference
    try:
        import torch
        if torch.backends.mps.is_available():
            return "mps"
    except Exception:  # torch ausente ou sem MPS
        pass
    return "cpu"


class UltralyticsDetector:
    """YOLO (Ultralytics) + ByteTrack. Aceita .pt (CPU/MPS) ou .mlpackage (Core ML, só macOS)."""

    def __init__(self, model: str = "yolo26n.pt", device: str = "auto", image_size: int = 640,
                 confidence: float = 0.30, detect_objects: bool = True, models_dir: str | Path = "models"):
        models_dir = Path(models_dir)
        models_dir.mkdir(parents=True, exist_ok=True)
        runtime = models_dir / ".runtime"
        runtime.mkdir(exist_ok=True)
        os.environ.setdefault("YOLO_CONFIG_DIR", str(runtime))
        from ultralytics import YOLO  # import tardio: testes e API não precisam de torch

        path = Path(model)
        if not path.is_absolute() and not path.exists():
            path = models_dir / model
        self.is_coreml = path.suffix == ".mlpackage"
        self.device = None if self.is_coreml else resolve_device(device)
        cwd = os.getcwd()
        try:
            os.chdir(models_dir)  # download automático do peso cai em models/
            self.model = YOLO(str(path.resolve() if path.exists() else path.name))
        finally:
            os.chdir(cwd)
        names = self.model.names
        self.names = names
        wanted = {"person"} | (set(OBJECT_CLASSES) if detect_objects else set())
        self.class_ids = [i for i, n in names.items() if n in wanted]
        if not any(names[i] == "person" for i in self.class_ids):
            raise ValueError("o modelo precisa ter a classe 'person' (use um modelo COCO, ex.: yolo26n.pt)")
        self.image_size = image_size
        self.confidence = confidence
        self.name = f"{path.name}@{self.device or 'coreml'}/{image_size}"

    def detect(self, image: np.ndarray) -> list[Detection]:
        h, w = image.shape[:2]
        kwargs = dict(persist=True, tracker="bytetrack.yaml", classes=self.class_ids, conf=self.confidence,
                      imgsz=self.image_size, verbose=False)
        if self.device:
            kwargs["device"] = self.device
        result = self.model.track(image, **kwargs)[0]
        boxes = result.boxes
        if boxes is None or len(boxes) == 0:
            return []
        xyxy = boxes.xyxy.cpu().numpy()
        cls = boxes.cls.int().cpu().tolist()
        conf = boxes.conf.cpu().tolist()
        ids = boxes.id.int().cpu().tolist() if boxes.id is not None else [None] * len(cls)
        out = []
        for (x1, y1, x2, y2), c, p, tid in zip(xyxy, cls, conf, ids):
            box = (max(0.0, float(x1) / w), max(0.0, float(y1) / h),
                   min(1.0, float(x2) / w), min(1.0, float(y2) / h))
            name = self.names[c]
            out.append(Detection(name, box, float(p), tid if name == "person" else None))
        return out


def build_detector(vision, models_dir: str | Path = "models", **overrides) -> UltralyticsDetector:
    params = dict(model=vision.model, device=vision.device, image_size=vision.image_size,
                  confidence=vision.confidence, detect_objects=vision.detect_objects)
    params.update({k: v for k, v in overrides.items() if v is not None})
    return UltralyticsDetector(models_dir=models_dir, **params)
