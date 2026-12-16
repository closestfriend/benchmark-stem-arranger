#!/bin/bash
# Run every remaining (model x track) cell sequentially; skip finished ones.
# Usage: bash harness/run_all.sh   (log: scores/run_all.log)
set -u
cd "$(dirname "$0")/.."
export UV_PROJECT_ENVIRONMENT="${UV_PROJECT_ENVIRONMENT:-.venv}"
mkdir -p scores
exec >> scores/run_all.log 2>&1

MODELS=$(python3 -c "
import json
cfg=json.load(open('models.json'))
print('\n'.join(m['id'] for m in cfg['models']))")
TRACKS=("track-a" "track-b" "track-c")

slug() { python3 -c "import sys,re; print(re.sub(r'[^a-z0-9]+','-',sys.argv[1].lower()).strip('-'))" "$1"; }
tslug() { python3 -c "import sys; print(sys.argv[1].strip().lower().replace(' ','-'))" "$1"; }

for track in "${TRACKS[@]}"; do
  for model in $MODELS; do
    ws="runs/$(slug "${model%:free}")/$(tslug "$track")"
    # Skip only genuinely complete cells: finished/max_turns AND a non-empty
    # arrangements.py (early fake "finished" transcripts had empty templates).
    if [ -f "$ws/transcript.jsonl" ] && [ -f "$ws/arrangements.py" ] \
       && ! grep -q '"extended": \[\]' "$ws/arrangements.py" \
       && { grep -q '"model_finished"' "$ws/transcript.jsonl" \
            || grep -q '"max_turns"' "$ws/transcript.jsonl"; }; then
      echo "[skip] $model x $track (already finished with artefacts)"; continue
    fi
    echo "[run] $(date +%H:%M:%S) $model x $track"
    uv run python harness/agent_loop.py --model "$model" --track "$track" --force
    echo "[done] exit=$? $model x $track"
  done
done

echo "[score] running deterministic scorer"
uv run python harness/score.py
echo "[all] finished $(date)"
