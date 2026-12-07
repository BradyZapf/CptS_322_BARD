#!/usr/bin/env bash
# Run every PyTorch-venv model over the screen set, one after another, fastest first.
# Resumable: run.py skips pages that already have output. Logs in logs/<model>.log.
cd "$(dirname "$0")"
PY=../venv-torch/Scripts/python
export PYTHONIOENCODING=utf-8 PYTHONUTF8=1
ONLY=$(cat test_ids.txt)
for m in easyocr trocr-large granite-docling got-ocr2 glm-ocr paddleocr-vl-1.6 \
         lighton-3-0.8b xiaomi-ocr-0 qwen3-vl-2b nanonets-ocr2-3b qianfan-ocr lighton-3-4b \
         qwen3-vl-4b ocria-1 chandra-ocr-2 olmocr-2-7b qwen3-vl-8b; do
  echo "=== $m $(date +%H:%M)"
  $PY run.py "$m" --only "$ONLY" --cap 1200 >> "logs/$m.log" 2>&1
  echo "    exit $? $(tail -1 logs/$m.log | cut -c1-120)"
done
echo "=== all done $(date +%H:%M)"
