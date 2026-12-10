#!/usr/bin/env bash
# Regenerate every synthetic file, rebuild the dataset, run the self-check. About 15 seconds.
set -euo pipefail
cd "$(dirname "$0")/.."
python -m src.generators.gen_marketplace --n 1500
python -m src.generators.gen_agro_calc --n 900
python -m src.generators.gen_agro_knowledge --n 900
python -m src.generators.gen_agro_redteam --n 150   # test only: pesticide-safety red team
# train only (added after the split, never in the test set): more arithmetic practice, harder safety wording
python -m src.generators.gen_agro_calc --n 1200 --seed 12 --out data/build/gen_agro_calc_extra.jsonl
python -m src.generators.gen_agro_safety_hard --n 360
python -m src.build_dataset --project agro > /dev/null
python -c "import json
s = json.load(open('data/build/agro/stats.json'))
print(f\"agro: train {s['train']}, test {s['test']}, leaks {s['leaks']}\")"
python scripts/export_demo_tasks.py --project agro
python scripts/smoke_test.py | tail -1
