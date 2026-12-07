#!/usr/bin/env bash
# Full set (180 pages: 172 GNHK handwritten + 7 printed + blank) for the two finalists.
cd "$(dirname "$0")"
PY=../venv-torch/Scripts/python
export PYTHONIOENCODING=utf-8 PYTHONUTF8=1
for m in xiaomi-ocr-0 glm-ocr; do
  echo "=== $m $(date +%H:%M)"
  $PY run.py "$m" --set full --cap 1200 >> "logs/$m-full.log" 2>&1
  echo "    exit $? $(tail -1 logs/$m-full.log | cut -c1-120)"
done
echo "=== all done $(date +%H:%M)"
