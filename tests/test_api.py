"""API local: leitura do banco, edição de zonas, comandos, arquivos e SSE."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from opsvision.api.app import create_app
from opsvision.config import load_config
from opsvision.storage.db import Database
from tests.helpers import make_config

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def env(tmp_path):
    config_path = tmp_path / "camera.yaml"
    shutil.copy(ROOT / "config/cameras/exemplo.yaml", config_path)
    video = tmp_path / "video.mp4"
    video.write_bytes(bytes(range(256)) * 4)
    tracks = tmp_path / "tracks.jsonl"
    tracks.write_text('{"t":0.0,"p":[],"o":[]}\n')
    db = Database(tmp_path / "db.sqlite3")
    config = make_config().model_dump(mode="json")
    done = db.create_run("teste", "video.mp4", config, video_path=str(video), tracks_path=str(tracks))
    db.append_events(done, [
        {"t": 10.0, "kind": "session_started", "table_id": "mesa_1", "confidence": 0.9,
         "details": {"session_id": "s1"}},
        {"t": 70.0, "kind": "session_ended", "table_id": "mesa_1", "confidence": 0.9,
         "details": {"session_id": "s1", "duration_seconds": 60.0}},
    ])
    db.finish_run(done, "completed", 120.0, {"frames": 360})
    live = db.create_run("teste", "ao_vivo.mp4", config)
    client = TestClient(create_app(db.path, config_path))
    return {"client": client, "db": db, "done": done, "live": live, "config_path": config_path}


def test_read_endpoints(env):
    c = env["client"]
    assert c.get("/api/health").json() == {"ok": True}
    assert {r["id"] for r in c.get("/api/runs").json()} == {env["done"], env["live"]}
    state = c.get(f"/api/state?run_id={env['done']}").json()
    assert state["run"]["has_video"] and state["run"]["has_tracks"] and not state["fresh"]
    assert [z["id"] for z in state["zones"] if z["kind"] == "table"] == ["mesa_1", "mesa_2"]
    events = c.get(f"/api/events?run_id={env['done']}&kinds=session_ended").json()
    assert [e["kind"] for e in events] == ["session_ended"]
    metrics = c.get(f"/api/metrics?run_id={env['done']}").json()
    assert metrics["sessoes"]["concluidas"] == 1
    assert metrics["permanencia_segundos"]["mediana"] == 60.0
    assert c.get("/api/state?run_id=naoexiste").status_code == 404


def test_config_roundtrip(env):
    c = env["client"]
    config = c.get("/api/config").json()
    config["zones"][0]["polygon"] = [[0.1, 0.1], [0.3, 0.1], [0.3, 0.3], [0.1, 0.3]]
    assert c.put("/api/config", json=config).status_code == 200
    assert load_config(env["config_path"]).zones[0].polygon[2] == (0.3, 0.3)

    bad = dict(config, zones=[dict(config["zones"][0], polygon=[[0, 0], [1, 1], [0, 1], [1, 0]])])
    response = c.put("/api/config", json=bad)
    assert response.status_code == 422
    assert load_config(env["config_path"]).zones[0].polygon[2] == (0.3, 0.3)  # arquivo intacto


def test_commands(env):
    c = env["client"]
    url = "/api/runs/{}/commands"
    assert c.post(url.format(env["done"]), json={"kind": "clean", "table_id": "mesa_1"}).status_code == 409
    assert c.post(url.format(env["live"]), json={"kind": "clean", "table_id": "mesa_9"}).status_code == 422
    assert c.post(url.format(env["live"]), json={"kind": "role"}).status_code == 422
    assert c.post(url.format(env["live"]), json={"kind": "apagar"}).status_code == 422
    response = c.post(url.format(env["live"]), json={"kind": "clean", "table_id": "mesa_1"})
    assert response.status_code == 202
    command = c.get(f"/api/commands/{response.json()['command_id']}").json()
    assert command["consumed_at"] is None
    assert env["db"].pending_commands(env["live"])[0]["payload"]["table_id"] == "mesa_1"


def test_files_and_dashboard(env):
    c = env["client"]
    video = c.get(f"/api/runs/{env['done']}/video", headers={"Range": "bytes=0-9"})
    assert video.status_code == 206 and len(video.content) == 10  # <video> precisa de Range para buscar
    assert c.get(f"/api/runs/{env['done']}/tracks").text.startswith('{"t"')
    assert c.get(f"/api/runs/{env['live']}/video").status_code == 404
    index = c.get("/")
    assert index.status_code == 200 and "Painel do salão" in index.text
    assert c.get("/static/app.js").status_code == 200
    assert c.get("/static/style.css").status_code == 200


def test_stream_ends_for_finished_run(env):
    c = env["client"]
    with c.stream("GET", f"/api/stream?run_id={env['done']}") as response:
        body = "".join(response.iter_text())
    assert body.count('data: {"state"') == 2  # eventos, depois estado final + end and "event: end" in body
    assert '"session_ended"' in body
