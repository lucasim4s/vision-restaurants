"""Pipeline ponta a ponta com vídeo sintético e detector falso (sem torch, sem rede)."""

from __future__ import annotations

import json

import cv2
import numpy as np
import pytest

from opsvision.pipeline import Analyzer, run_pipeline
from opsvision.storage.db import Database
from opsvision.vision.detector import Detection
from tests.helpers import make_config

VIDEO_FPS = 6
SECONDS = 90


class FakeDetector:
    """Uma pessoa sentada na mesa_1 entre 5 s e 40 s do vídeo.

    O tempo vem da contagem de chamadas: a fonte entrega exatamente `fps_alvo` quadros por segundo.
    """

    name = "fake"

    def __init__(self, target_fps: float):
        self.target_fps = target_fps
        self.calls = 0

    def detect(self, image):
        assert image.shape == (48, 64, 3)
        t = self.calls / self.target_fps
        self.calls += 1
        out = [Detection("cup", (0.15, 0.7, 0.2, 0.75), 0.8)]
        if 5 <= t < 40:
            out.append(Detection("person", (0.1, 0.6, 0.3, 0.95), 0.9, track_id=1))
        return out


@pytest.fixture
def video(tmp_path):
    path = tmp_path / "sintetico.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), VIDEO_FPS, (64, 48))
    for i in range(SECONDS * VIDEO_FPS):
        writer.write(np.full((48, 64, 3), i % 256, np.uint8))
    writer.release()
    return path


def test_run_pipeline_end_to_end(tmp_path, video):
    config = make_config()
    db = Database(tmp_path / "db.sqlite3")
    tracks = tmp_path / "tracks.jsonl"
    run_id, stats = run_pipeline(config, video, db, FakeDetector(config.vision.target_fps), tracks_path=tracks, progress=lambda _: None)

    run = db.get_run(run_id)
    assert run["status"] == "completed"
    assert stats.frames == pytest.approx(SECONDS * config.vision.target_fps, abs=2)
    events = db.events(run_id)
    started = [e for e in events if e["kind"] == "session_started"]
    ended = [e for e in events if e["kind"] == "session_ended"]
    assert len(started) == 1 and started[0]["table_id"] == "mesa_1"
    assert started[0]["t"] == pytest.approx(5, abs=1)
    assert len(ended) == 1 and ended[0]["t"] == pytest.approx(40, abs=1)

    lines = tracks.read_text().splitlines()
    assert len(lines) == stats.frames
    sample = json.loads(lines[int(20 * config.vision.target_fps)])
    assert sample["p"][0][0] == 1 and sample["p"][0][1] == "c" and sample["p"][0][-1] == "mesa_1"
    assert sample["o"][0][0] == "cup"
    assert run["snapshot"]["tables"]


def test_analyzer_commands():
    analyzer = Analyzer(make_config())
    for i in range(40):
        analyzer.observe(i * 0.5, [Detection("person", (0.1, 0.6, 0.3, 0.95), 0.9, track_id=7)])
    events, result = analyzer.apply_command({"kind": "role", "payload": {"kind": "role", "track_id": 7, "role": "staff"}})
    assert result
    events, result = analyzer.apply_command({"kind": "clean", "payload": {"kind": "clean", "table_id": "mesa_9"}})
    assert result  # mesa desconhecida não derruba o pipeline
