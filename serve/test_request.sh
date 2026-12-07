#!/usr/bin/env bash
# Quick check once the server runs. Model name = the adapter name given in --lora-modules.
# The prompt is built exactly as in training (Context block, instruction, input) from demo/tasks_agro.json.
set -euo pipefail
cd "$(dirname "$0")/.."
TASK="${TASK:-agro_listing_extract}"
python - "$TASK" <<'PY' | curl -s http://localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer $VLLM_API_KEY" -H "Content-Type: application/json" -d @-
import json, sys
t = json.load(open("demo/tasks_agro.json", encoding="utf-8"))[sys.argv[1]]
prompt = f"{t['instruction']}\n{t['sample_input']}"
if t["context"].strip():
    prompt = f"Context:\n{t['context'].strip()}\n\n{prompt}"
print(json.dumps({"model": "nema-agro", "temperature": 0, "max_tokens": 300,
                  "messages": [{"role": "user", "content": prompt}]}))
PY
