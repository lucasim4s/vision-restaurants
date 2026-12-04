"""API local (FastAPI) + dashboard estático.

Lê o mesmo SQLite que o processo de visão escreve. Ações manuais (confirmar limpeza,
corrigir papel de um track) viram "comandos" no banco, que o pipeline aplica em até ~1 s.
Sem login: feita para rodar só em 127.0.0.1.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from opsvision.config import CameraConfig, load_config, save_config
from opsvision.metrics.compute import compute_metrics
from opsvision.storage.db import Database

WEB_DIR = Path(__file__).resolve().parents[1] / "web"
FRESH_SECONDS = 5.0


class Command(BaseModel):
    kind: Literal["clean", "role"]
    table_id: str | None = Field(default=None, max_length=40)
    track_id: int | None = Field(default=None, ge=0)
    role: Literal["staff", "customer"] | None = None


def create_app(db_path: str | Path, config_path: str | Path) -> FastAPI:
    db = Database(db_path)
    config_path = Path(config_path)
    app = FastAPI(title="opsvision", docs_url="/api/docs", openapi_url="/api/openapi.json")

    def get_run(run_id: str | None) -> dict:
        run = db.get_run(None if run_id in (None, "", "latest") else run_id)
        if run is None:
            raise HTTPException(404, "nenhuma execução encontrada")
        return run

    def tables_of(run: dict) -> list[str]:
        return [z["id"] for z in run["config"]["zones"] if z["kind"] == "table"]

    def state_payload(run: dict) -> dict:
        fresh = (run["status"] == "running" and run.get("snapshot_at") is not None
                 and time.time() - run["snapshot_at"] <= FRESH_SECONDS)
        light = {k: run[k] for k in ("id", "camera_id", "source_name", "started_at", "status", "media_seconds",
                                     "media_start", "stats")}
        light["has_video"] = bool(run.get("video_path")) and Path(run["video_path"]).is_file()
        light["has_tracks"] = bool(run.get("tracks_path")) and Path(run["tracks_path"]).is_file()
        return {"run": light, "fresh": fresh, "snapshot": run.get("snapshot"),
                "zones": run["config"]["zones"], "profile": run["config"].get("profile")}

    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.get("/api/runs")
    def runs(limit: int = Query(50, ge=1, le=500)):
        return db.list_runs(limit)

    @app.get("/api/state")
    def state(run_id: str | None = None):
        return state_payload(get_run(run_id))

    @app.get("/api/events")
    def events(run_id: str | None = None, after_id: int = Query(0, ge=0), limit: int = Query(500, ge=1, le=5000),
               kinds: str | None = None):
        run = get_run(run_id)
        return db.events(run["id"], after_id, limit, kinds.split(",") if kinds else None)

    @app.get("/api/metrics")
    def metrics(run_id: str | None = None):
        run = get_run(run_id)
        return compute_metrics(db.events(run["id"], limit=10_000_000), tables_of(run),
                               run["media_seconds"] or 0, run.get("media_start"))

    @app.get("/api/config")
    def get_config():
        if not config_path.is_file():
            raise HTTPException(404, "arquivo de configuração não encontrado")
        return load_config(config_path).model_dump(mode="json")

    @app.put("/api/config")
    def put_config(body: dict):
        try:
            config = CameraConfig.model_validate(body)
        except ValidationError as error:
            raise HTTPException(422, json.loads(error.json(include_url=False, include_context=False)))
        save_config(config, config_path)
        return {"saved": True, "note": "as zonas novas valem a partir da próxima execução (opsvision run)"}

    @app.post("/api/runs/{run_id}/commands", status_code=202)
    def command(run_id: str, body: Command):
        run = get_run(run_id)
        if run["status"] != "running":
            raise HTTPException(409, "a execução não está rodando; comandos só valem durante a análise")
        if body.kind == "clean" and body.table_id not in tables_of(run):
            raise HTTPException(422, "mesa desconhecida")
        if body.kind == "role" and body.track_id is None:
            raise HTTPException(422, "informe track_id")
        command_id = db.add_command(run["id"], body.kind, body.model_dump(exclude_none=True))
        return {"command_id": command_id}

    @app.get("/api/commands/{command_id}")
    def command_status(command_id: int):
        found = db.get_command(command_id)
        if found is None:
            raise HTTPException(404, "comando não encontrado")
        return found

    @app.get("/api/runs/{run_id}/tracks")
    def tracks(run_id: str):
        run = get_run(run_id)
        path = run.get("tracks_path")
        if not path or not Path(path).is_file():
            raise HTTPException(404, "esta execução não salvou o arquivo de caixas (tracks)")
        return FileResponse(path, media_type="application/x-ndjson")

    @app.get("/api/runs/{run_id}/video")
    def video(run_id: str):
        run = get_run(run_id)
        path = run.get("video_path")
        if not path or not Path(path).is_file():
            raise HTTPException(404, "vídeo não encontrado neste computador")
        return FileResponse(path)

    @app.get("/api/stream")
    async def stream(run_id: str | None = None, after_id: int = Query(0, ge=0)):
        """Server-Sent Events: estado + eventos novos (após `after_id`) a cada segundo."""
        run = get_run(run_id)

        async def generator():
            last_id = after_id
            while True:
                current = db.get_run(run["id"])
                new = db.events(run["id"], last_id, 500)
                if new:
                    last_id = new[-1]["id"]
                payload = {"state": state_payload(current), "events": new}
                yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                if current["status"] != "running" and not new:
                    yield "event: end\ndata: {}\n\n"
                    return
                await asyncio.sleep(1.0)

        return StreamingResponse(generator(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store"})

    @app.get("/")
    def index():
        return FileResponse(WEB_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
    return app
