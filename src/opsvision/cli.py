"""Linha de comando: `opsvision <comando>`. Use `opsvision <comando> -h` para as opções."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

DEFAULT_DB = "data/opsvision.sqlite3"


def _json(data) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False)


def _safe_cell(value) -> str:
    """Evita que planilhas executem fórmulas vindas dos dados (ideia do DineAssist)."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


def cmd_run(args) -> int:
    from opsvision.config import load_config
    from opsvision.pipeline import run_pipeline
    from opsvision.storage.db import Database
    from opsvision.vision.detector import build_detector

    config = load_config(args.config)
    if args.fps:
        config.vision.target_fps = args.fps
    detector = build_detector(config.vision, models_dir=args.models_dir, device=args.device,
                              model=args.model, image_size=args.image_size)
    tracks = None
    if not args.no_tracks:
        tracks = Path(args.tracks_dir) / f"{Path(args.video).stem}.{config.camera_id}.tracks.jsonl"
        tracks.parent.mkdir(parents=True, exist_ok=True)
    db = Database(args.db)
    run_id, stats = run_pipeline(config, args.video, db, detector, tracks_path=tracks, start_seconds=args.start,
                                 max_seconds=args.max_seconds, media_start=args.media_start)
    print("Resumo de desempenho:")
    print(_json(stats.as_dict()))
    print(f"Execução salva: {run_id} em {args.db}. Veja com: opsvision report --run {run_id}")
    return 0


def cmd_report(args) -> int:
    from opsvision.metrics.compute import compute_metrics
    from opsvision.storage.db import Database

    db = Database(args.db)
    run = db.get_run(args.run)
    if run is None:
        print("Nenhuma execução encontrada.", file=sys.stderr)
        return 1
    events = db.events(run["id"], limit=10_000_000)
    tables = [z["id"] for z in run["config"]["zones"] if z["kind"] == "table"]
    metrics = compute_metrics(events, tables, run["media_seconds"] or 0, run.get("media_start"))
    print(f"Execução {run['id']} — {run['source_name']} — status {run['status']}")
    print(_json(metrics))
    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["id", "t_segundos", "tipo", "mesa", "confianca", "detalhes"])
            for e in events:
                writer.writerow([e["id"], e["t"], _safe_cell(e["kind"]), _safe_cell(e["table_id"]), e["confidence"],
                                 _safe_cell(json.dumps(e["details"], ensure_ascii=False))])
        print(f"Eventos exportados: {args.csv}")
    return 0


def cmd_compare(args) -> int:
    from opsvision.eval.compare import compare, load_truth
    from opsvision.storage.db import Database

    db = Database(args.db)
    run = db.get_run(args.run)
    if run is None:
        print("Nenhuma execução encontrada.", file=sys.stderr)
        return 1
    tables = [z["id"] for z in run["config"]["zones"] if z["kind"] == "table"]
    report = compare(db.events(run["id"], limit=10_000_000), load_truth(args.truth), tables,
                     run["media_seconds"] or 0, args.tolerance, args.min_confidence)
    print(_json(report))
    return 0


def cmd_bench(args) -> int:
    from opsvision.eval.bench import run_bench

    run_bench(args.video, args.models.split(","), [int(s) for s in args.sizes.split(",")], args.devices.split(","),
              [float(f) for f in args.fps.split(",")], args.seconds, args.out, args.models_dir, args.sustained_minutes)
    return 0


def cmd_serve(args) -> int:
    import uvicorn

    from opsvision.api.app import create_app

    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print("AVISO: a API não tem login. Expor fora do 127.0.0.1 deixa qualquer um na rede ver e alterar dados.",
              file=sys.stderr)
    app = create_app(args.db, args.config)
    print(f"Dashboard: http://{args.host}:{args.port}")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


def cmd_import_dineassist(args) -> int:
    """Converte o tables.json do DineAssist (pixels) para o nosso YAML (coordenadas normalizadas)."""
    from opsvision.config import CameraConfig, save_config

    data = json.loads(Path(args.zones).read_text(encoding="utf-8"))
    w, h = data["frame_size"]["width"], data["frame_size"]["height"]
    zones = []
    for table in data["tables"]:
        points = [(round(x / w, 4), round(y / h, 4)) for x, y in table["polygon"]]
        dedup = [p for i, p in enumerate(points) if p not in points[:i]]
        zones.append({"id": table["id"], "kind": "table", "polygon": dedup})
    config = CameraConfig.model_validate({"camera_id": args.camera_id, "profile": args.profile, "zones": zones})
    save_config(config, args.out)
    print(f"{len(zones)} mesas convertidas → {args.out}")
    return 0


def cmd_export_coreml(args) -> int:
    """Exporta o modelo para Core ML (roda no Neural Engine do Mac). Só funciona no macOS."""
    from ultralytics import YOLO

    model = YOLO(str(Path(args.models_dir) / args.model) if (Path(args.models_dir) / args.model).exists()
                 else args.model)
    path = model.export(format="coreml", imgsz=args.image_size, half=args.half)
    print(f"Exportado: {path}. Use no YAML: vision.model: {Path(path).name}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="opsvision", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("run", help="analisa um vídeo e grava os eventos")
    p.add_argument("--config", required=True, help="YAML da câmera (zonas, perfil, limiares)")
    p.add_argument("--video", required=True)
    p.add_argument("--db", default=DEFAULT_DB)
    p.add_argument("--models-dir", default="models")
    p.add_argument("--tracks-dir", default="data/runs", help="onde salvar o tracks.jsonl do overlay")
    p.add_argument("--no-tracks", action="store_true", help="não salvar caixas para o overlay")
    p.add_argument("--device", help="cpu, mps ou auto (padrão: o do YAML)")
    p.add_argument("--model", help="ex.: yolo26s.pt ou yolo26n.mlpackage")
    p.add_argument("--image-size", type=int)
    p.add_argument("--fps", type=float, help="quadros analisados por segundo de vídeo")
    p.add_argument("--start", type=float, default=0.0, help="começar em N segundos do vídeo")
    p.add_argument("--max-seconds", type=float, help="analisar só N segundos")
    p.add_argument("--media-start", help="data/hora ISO em que o vídeo começou (para picos por hora)")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("report", help="indicadores de uma execução")
    p.add_argument("--db", default=DEFAULT_DB)
    p.add_argument("--run", help="ID da execução (padrão: a mais recente)")
    p.add_argument("--csv", help="exportar eventos para CSV")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("compare", help="compara eventos com ground truth (CSV)")
    p.add_argument("--db", default=DEFAULT_DB)
    p.add_argument("--run")
    p.add_argument("--truth", required=True)
    p.add_argument("--tolerance", type=float, default=10.0)
    p.add_argument("--min-confidence", type=float, default=0.0)
    p.set_defaults(func=cmd_compare)

    p = sub.add_parser("bench", help="benchmark de desempenho do detector (F1)")
    p.add_argument("--video", required=True)
    p.add_argument("--models", default="yolo26n.pt")
    p.add_argument("--sizes", default="640")
    p.add_argument("--devices", default="cpu")
    p.add_argument("--fps", default="3")
    p.add_argument("--seconds", type=float, default=60)
    p.add_argument("--sustained-minutes", type=float, default=0.0, help="repetir o vídeo por N minutos (teste de calor)")
    p.add_argument("--models-dir", default="models")
    p.add_argument("--out", default="data/bench.csv")
    p.set_defaults(func=cmd_bench)

    p = sub.add_parser("serve", help="sobe a API e o dashboard local")
    p.add_argument("--db", default=DEFAULT_DB)
    p.add_argument("--config", required=True, help="YAML da câmera (o editor de zonas grava nele)")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("import-dineassist", help="converte zonas do DineAssist para YAML normalizado")
    p.add_argument("--zones", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--camera-id", default="dineassist")
    p.add_argument("--profile", default="misto", choices=["balcao_entrega_mesa", "misto"])
    p.set_defaults(func=cmd_import_dineassist)

    p = sub.add_parser("export-coreml", help="exporta o YOLO para Core ML (macOS)")
    p.add_argument("--model", default="yolo26n.pt")
    p.add_argument("--models-dir", default="models")
    p.add_argument("--image-size", type=int, default=640)
    p.add_argument("--half", action="store_true", help="FP16 (menor e mais rápido; conferir precisão)")
    p.set_defaults(func=cmd_export_coreml)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
