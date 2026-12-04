#!/usr/bin/env bash
# F0 — tenta rodar o Monitoring-Project (Restaurant CCTV) no Mac e grava um relatório.
# Uso: bash scripts/f0_monitoring_mac.sh [video.mp4]
#
# - Fixado no commit auditado (9c45a62).
# - Roda numa CÓPIA descartável (o projeto grava .db/CSV dentro da própria pasta).
# - O repositório traz ~10 mil recortes de pessoas reais e vídeos de terceiros:
#   uso só local, nunca copiar nada para o vision-restaurants nem redistribuir.
# - Bloqueios (LFS sem cota, dependência que não instala) viram registro no relatório,
#   não remendo no código original.
set -u
REFS="$HOME/dev/refs"
SRC="$REFS/Monitoring-Project"
RUN="$REFS/Monitoring-Project-run"
REPORT="$REFS/f0_monitoring_report.txt"
mkdir -p "$REFS"
exec > >(tee "$REPORT") 2>&1

echo "== Sistema =="; sw_vers; uname -m; date
command -v brew >/dev/null || { echo "Instale o Homebrew primeiro: https://brew.sh"; exit 1; }
command -v uv >/dev/null || brew install uv
command -v git-lfs >/dev/null || brew install git-lfs
uv python install 3.12

echo; echo "== Clone (sem baixar LFS) =="
[ -d "$SRC" ] || GIT_LFS_SKIP_SMUDGE=1 git clone https://github.com/SriDesiyan/Monitoring-Project.git "$SRC"
cd "$SRC" || exit 1
GIT_LFS_SKIP_SMUDGE=1 git checkout --quiet 9c45a62 || { echo "commit 9c45a62 não encontrado"; exit 1; }
git log -1 --format='commit %h %ci'

echo; echo "== LFS: só pesos e 1 vídeo de teste =="
git lfs install --local >/dev/null
if git lfs pull --include="yolov8n.pt,embedding/osnet_x1_0_msmt17.pth,Hotet_Test_A.mp4"; then
  echo "LFS ok"
else
  echo "BLOQUEIO: git lfs pull falhou (cota do autor esgotada?). Pesos serão baixados pela Ultralytics se possível."
fi

echo; echo "== Cópia descartável =="
rm -rf "$RUN"
cp -R "$SRC" "$RUN"
cd "$RUN" || exit 1

echo; echo "== Ambiente =="
uv venv --python 3.12
source .venv/bin/activate
# requirements.txt do projeto está incompleto: faltam mediapipe, sqlalchemy, psutil, gdown, certifi
uv pip install -r requirements.txt mediapipe sqlalchemy psutil gdown certifi \
  || echo "BLOQUEIO: falha ao instalar dependências (ver acima)"
python -c "import torch, ultralytics, cv2; print('torch', torch.__version__, '| mps', torch.backends.mps.is_available(), '| ultralytics', ultralytics.__version__)"
python -c "import mediapipe; print('mediapipe', mediapipe.__version__)" || echo "BLOQUEIO: mediapipe não importa"

VIDEO="${1:-$RUN/Hotet_Test_A.mp4}"
if [ ! -s "$VIDEO" ] || head -c 100 "$VIDEO" | grep -q "git-lfs"; then
  echo; echo "BLOQUEIO: sem vídeo utilizável ($VIDEO é ponteiro LFS ou não existe)."
  echo "Rode de novo passando um vídeo seu: bash scripts/f0_monitoring_mac.sh ~/Movies/teste.mp4"
  echo "Relatório salvo em $REPORT"; exit 0
fi

echo; echo "== Pipeline: 0–120 s, 1 a cada 3 quadros, FSM ligada =="
echo "Atenção: tables.json padrão foi feito para o vídeo do autor; com vídeo próprio, rode antes"
echo "  python analytics/roi/roi_tool.py   (ferramenta interativa de zonas do projeto)"
/usr/bin/time -l python analytics/pipeline.py --video "$VIDEO" --tables analytics/config/tables.json \
  --start 0 --end 120 --frame-step 3 --use-fsm --out outputs/mac_run.mp4 2>&1 \
  | tail -40

echo; echo "== Eventos gravados =="
python - <<'PY'
import sqlite3, os
for db in ("restaurant_analytics.db", "serving_logs.db", "waiter_logs.db"):
    if not os.path.exists(db):
        print(db, "ausente"); continue
    con = sqlite3.connect(db)
    for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        print(db, name, con.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0])
PY
echo "(os .db já vêm com dados antigos do autor; compare com a contagem do clone original)"
echo; echo "Relatório salvo em $REPORT"
