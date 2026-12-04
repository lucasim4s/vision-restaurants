"""Configuração por câmera: zonas normalizadas, perfil de operação e limiares em segundos.

Nada aqui depende de resolução: coordenadas são frações (0–1) da imagem, então trocar
a resolução da câmera não quebra o mapa (mudar o ângulo, sim — aí é preciso redesenhar).
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from opsvision.zones.geometry import validate_polygon

ZoneKind = Literal["table", "counter", "staff_only", "aisle"]
Profile = Literal["balcao_entrega_mesa", "misto"]


class Zone(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")
    kind: ZoneKind
    polygon: list[tuple[float, float]]
    label: str | None = Field(default=None, max_length=60)
    seats: int | None = Field(default=None, ge=1, le=30)

    @field_validator("polygon")
    @classmethod
    def _valid_polygon(cls, value: list[tuple[float, float]]) -> list[tuple[float, float]]:
        validate_polygon(value)
        return value


class Thresholds(BaseModel):
    """Tempos de confirmação (debounce). Valores iniciais; calibrar com vídeos reais (F3–F5)."""

    model_config = ConfigDict(extra="forbid")

    min_overlap: float = Field(0.15, gt=0, le=1, description="fração da caixa da pessoa dentro da zona da mesa")
    arrival_seconds: float = Field(15.0, gt=0, description="presença contínua de cliente para abrir sessão")
    departure_seconds: float = Field(45.0, gt=0, description="ausência contínua para fechar sessão")
    staff_visit_min_seconds: float = Field(2.0, ge=0, description="tempo mínimo de funcionário na mesa para contar visita")
    staff_visit_gap_seconds: float = Field(5.0, ge=0, description="ausência que encerra uma visita")
    staff_multi_table_count: int = Field(3, ge=2, description="mesas distintas visitadas que caracterizam funcionário")
    staff_multi_table_window_seconds: float = Field(300.0, gt=0)
    customer_lock_seconds: float = Field(120.0, gt=0, description="tempo sentado na mesma mesa que fixa o papel de cliente")
    object_window_seconds: float = Field(20.0, gt=0, description="janela para conferir objetos novos na mesa após uma visita")
    counter_min_dwell_seconds: float = Field(10.0, ge=0, description="permanência mínima no caixa para contar atendimento")
    track_cleaning: bool = True
    wait_alert_seconds: float = Field(300.0, gt=0, description="alerta: mesa ocupada sem 1º atendimento")
    cleaning_alert_seconds: float = Field(300.0, gt=0, description="alerta: mesa esperando limpeza")
    stale_seconds: float = Field(10.0, gt=0, description="buraco no vídeo que zera confirmações pendentes")


class VisionSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str = "yolo26n.pt"
    device: str = "auto"  # auto = mps se disponível, senão cpu
    image_size: int = Field(640, ge=32, multiple_of=32)
    confidence: float = Field(0.30, gt=0, le=1)
    target_fps: float = Field(3.0, gt=0, le=30, description="quadros analisados por segundo de vídeo")
    detect_objects: bool = True


class CameraConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    camera_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")
    profile: Profile = "balcao_entrega_mesa"
    zones: list[Zone]
    thresholds: Thresholds = Thresholds()
    vision: VisionSettings = VisionSettings()

    @model_validator(mode="after")
    def _check_zones(self) -> "CameraConfig":
        ids = [z.id for z in self.zones]
        if len(ids) != len(set(ids)):
            raise ValueError("IDs de zona repetidos")
        if not any(z.kind == "table" for z in self.zones):
            raise ValueError("a configuração precisa de pelo menos uma zona de mesa")
        return self

    @property
    def tables(self) -> list[Zone]:
        return [z for z in self.zones if z.kind == "table"]


def load_config(path: str | os.PathLike) -> CameraConfig:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return CameraConfig.model_validate(data)


def save_config(config: CameraConfig, path: str | os.PathLike) -> None:
    """Grava de forma atômica (arquivo temporário + rename) para não corromper o YAML."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(config.model_dump(mode="json"), sort_keys=False, allow_unicode=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".cfg-", suffix=".yaml")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
