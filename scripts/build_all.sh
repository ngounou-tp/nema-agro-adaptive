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
# train only, new seeds: more exact-label rows for the six tasks, so they stay the core of the training file next to
# the advisory rows (about 16,000 new prompts; repeats, test prompts and held-out towns/templates are skipped)
python -m src.generators.gen_marketplace --n 8000 --seed 17 --out data/build/gen_marketplace_extra.jsonl
python -m src.generators.gen_agro_calc --n 6000 --seed 19 --out data/build/gen_agro_calc_extra2.jsonl
python -m src.generators.gen_agro_knowledge --n 3000 --seed 23 --out data/build/gen_agro_knowledge_extra.jsonl
python -m src.generators.gen_agro_safety_hard --n 1000 --seed 43 --out data/build/gen_agro_safety_hard_extra.jsonl
# about 12,000 more for the tasks with fewer rows (price, ledger, lot record, triage, safety; marketplace has the most):
# with ~3,000 advisory rows (configs/advisory_agro.json, sized to the credits) the file keeps run 2's size
python -m src.generators.gen_agro_calc --n 8000 --seed 37 --out data/build/gen_agro_calc_extra3.jsonl
python -m src.generators.gen_agro_knowledge --n 4500 --seed 41 --out data/build/gen_agro_knowledge_extra2.jsonl
python -m src.build_dataset --project agro > /dev/null
python -c "import json
s = json.load(open('data/build/agro/stats.json'))
print(f\"agro: train {s['train']}, test {s['test']}, leaks {s['leaks']}\")"
python scripts/export_demo_tasks.py --project agro
python scripts/smoke_test.py | tail -1
