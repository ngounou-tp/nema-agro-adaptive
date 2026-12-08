#!/usr/bin/env bash
# Regenerate every synthetic file, rebuild the dataset, run the self-check. About 15 seconds.
set -euo pipefail
cd "$(dirname "$0")/.."
python -m src.generators.gen_marketplace --n 1500
python -m src.generators.gen_agro_calc --n 900
python -m src.generators.gen_agro_knowledge --n 900
python -m src.generators.gen_agro_redteam --n 150   # test only: pesticide-safety red team
python -m src.build_dataset --project agro > /dev/null
python -c "import json
s = json.load(open('data/build/agro/stats.json'))
print(f\"agro: train {s['train']}, test {s['test']}, leaks {s['leaks']}\")"
python scripts/export_demo_tasks.py --project agro
python scripts/smoke_test.py | tail -1
