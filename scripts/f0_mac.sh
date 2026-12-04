#!/usr/bin/env bash
# F0 — roda o DineAssist no Mac (CPU e MPS) e grava um relatório em ~/dev/refs/f0_report.txt
# Uso: bash scripts/f0_mac.sh
# Fixado no commit auditado (e37bf78) para os números serem comparáveis.
set -u
REFS="$HOME/dev/refs"
REPORT="$REFS/f0_report.txt"
mkdir -p "$REFS"
exec > >(tee "$REPORT") 2>&1

echo "== Sistema =="; sw_vers; uname -m; sysctl -n machdep.cpu.brand_string; date

command -v brew >/dev/null || { echo "Instale o Homebrew primeiro: https://brew.sh"; exit 1; }
command -v uv >/dev/null || brew install uv
command -v git-lfs >/dev/null || brew install git-lfs
uv python install 3.12

echo; echo "== DineAssist: clone =="
[ -d "$REFS/DineAssist" ] || git clone https://github.com/Akashchalla/DineAssist.git "$REFS/DineAssist"
cd "$REFS/DineAssist" || exit 1
git checkout --quiet e37bf78 || { echo "commit e37bf78 não encontrado"; exit 1; }
git log -1 --format='commit %h %ci'

echo; echo "== DineAssist: ambiente =="
[ -d .venv ] || uv venv --python 3.12
source .venv/bin/activate
uv pip install -r requirements.txt
python -c "import torch, ultralytics, cv2; print('torch', torch.__version__, '| mps', torch.backends.mps.is_available(), '| ultralytics', ultralytics.__version__, '| opencv', cv2.__version__)"

echo; echo "== DineAssist: testes =="
python -m unittest discover -s tests 2>&1 | tail -5

# Aquece: baixa o modelo uma vez, fora da medição
python scripts/detect_people.py --headless --max-frames 5 >/dev/null 2>&1

for dev in cpu mps; do
  for size in 640 960; do
    echo; echo "== Detector: device=$dev imgsz=$size (240 frames) =="
    /usr/bin/time -l python scripts/detect_people.py --headless --device "$dev" --image-size "$size" \
      --report "$REFS/dine_${dev}_${size}.json" 2>&1 \
      | grep -E "Finished|real|maximum resident|Detection stopped|Error"
    python - "$REFS/dine_${dev}_${size}.json" <<'PY'
import json, sys
try:
    r = json.load(open(sys.argv[1]))
    print("frames:", r["frames_processed"], "| pico de pessoas:", r["peak_people_in_one_frame"],
          "| frames com match por mesa:", r["frames_with_person_match"])
except Exception as e:
    print("sem relatório:", e)
PY
  done
done

echo; echo "Relatório salvo em $REPORT"
