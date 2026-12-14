#!/bin/bash
# 按文件顺序跑后端测试，输出每个文件的退出码与耗时，便于定位慢用例。
cd "$(cd "$(dirname "$0")/.." && pwd)/backend" || exit 1
OUT="../var/logs/per-file.log"
: > "$OUT"
for f in tests/test_*.py; do
  name=$(basename "$f" .py)
  start=$(date +%s)
  ../.venv/bin/python -m pytest -q "$f" > "../var/logs/$name.log" 2>&1
  code=$?
  end=$(date +%s)
  line=$(grep -E "[0-9]+ (passed|failed|error)" "../var/logs/$name.log" | tail -1)
  printf '%s exit=%s %ss :: %s\n' "$f" "$code" "$((end-start))" "$line" >> "$OUT"
done
printf 'ALLDONE\n' >> "$OUT"
