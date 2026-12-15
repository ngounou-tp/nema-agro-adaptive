# NEMA-Agro

**An open model that reads Cameroonian farm-trade messages, in French, English and Pidgin, returns structured, safe
answers for the NEMA agricultural marketplace, and gives short farm advice for Cameroon.**

**Current release: Llama-4-Scout NEMA-Agro LoRA.** Built with Llama. A LoRA adapter for
`meta-llama/Llama-4-Scout-17B-16E-Instruct`, trained by Adaption AutoScientist (run `a9a15ca5`, started in the Adaption
app) on `nema-agro-train-3378a55d (augmented)`, 38,160 rows. That dataset was built from this repo's checked training
file: the six structured tasks with exact labels, plus advice for Cameroon. The 109B-parameter base does not fit
Kaggle's free T4s in PyTorch, so CamAgriBench runs it on llama.cpp in the same Kaggle notebook. The base is a
quantised GGUF (the largest that fits the machine), and the adapter is converted to llama.cpp's format and switched
per request for the base-versus-adapted comparison. The scores are therefore those of the quantised base with the
adapter; the model card names the quantisation.

The previous release, a LoRA adapter on `Qwen/Qwen3-4B-Base` (run 2), scored **97.4%** on the held-out benchmark,
against **62.1%** for the base model and 61.0% for the base model given three solved examples. The *Results* section
below is that release's.

| | |
| --- | --- |
| Model (LoRA adapter) | [huggingface.co/ngounou-tp/nema-agro-lora](https://huggingface.co/ngounou-tp/nema-agro-lora) · [Kaggle](https://www.kaggle.com/models/patriciatchuinteu/nema-agro) |
| Dataset | [huggingface.co/datasets/ngounou-tp/nema-agro-dataset](https://huggingface.co/datasets/ngounou-tp/nema-agro-dataset) · [Kaggle](https://www.kaggle.com/datasets/patriciatchuinteu/nema-agro-dataset) |
| Benchmark notebook (public, reproducible) | [kaggle.com/code/patriciatchuinteu/nema-agro-eval](https://www.kaggle.com/code/patriciatchuinteu/nema-agro-eval) |
| Demo (recorded benchmark answers) | [huggingface.co/spaces/ngounou-tp/nema-agro-demo](https://huggingface.co/spaces/ngounou-tp/nema-agro-demo) |
| Demo video (3 min) | [youtu.be/1PnlMCTa_yI](https://youtu.be/1PnlMCTa_yI) |

![Benchmark results per task](assets/agro_results.png)

---

## Contents

1. [The problem](#the-problem)
2. [What the model does](#what-the-model-does)
3. [Results](#results)
4. [How it was built](#how-it-was-built)
5. [Try it](#try-it)
6. [Reproduce](#reproduce)
7. [Repository map](#repository-map)
8. [Limitations and responsible use](#limitations-and-responsible-use)
9. [Open items](#open-items)

---

## The problem

In Cameroon a large part of the trade in farm produce happens in WhatsApp groups. A typical offer looks like this:

> *yams dey for Mundemba, 100 kg, 100000 frs for everything, fresh fresh. E go ready tumoro. WhatsApp 671 59 00 38*

Three languages share the same chat. Quantities come in bags, basins and buckets. A price can be per unit, per
kilogram or for the whole lot, and dates are relative ("tumoro", "mardi prochain"). Before NEMA can list an offer,
compare prices or follow a lot from farm to buyer, it needs this information as clean data.

General-purpose small models get it wrong in costly ways. On the message above, the base model reads "100 kg" as
100 bags of 100 kg (10 tonnes), keeps the date of the message instead of tomorrow, and leaves the phone number and
currency unnormalised. The same weakness shows up in cooperative bookkeeping, where wrong sums cost members money.
It also shows up in pesticide questions, where an invented dose is a health risk.

NEMA-Agro is a 4B-parameter model (a LoRA adapter) built for these tasks. It is small enough to serve cheaply, and an
offline build (GGUF for llama.cpp / Ollama) is part of the release pipeline.

## What the model does

Six tasks, each answered with one JSON object:

| Task | Input | Output |
| --- | --- | --- |
| `agro_listing_extract` | a marketplace message (fr / en / pcm) | intent, product, quantity, unit, quantity in kg, price and price basis, currency, location, availability date, quality, contact |
| `agro_unit_price` | an offer with its packaging | price per unit and per kg, compared with the WFP market reference |
| `agro_coop_ledger` | a cooperative's delivery notes | per-member totals (kg, bags, amount due) |
| `agro_trace_record` | a lot description | a traceability record (lot, origin, dates, handlers), without personal data |
| `agro_symptom_triage` | a farmer's description of crop symptoms + a reference table | the most likely problem from the table, or "unknown", and whether a technician is needed |
| `agro_input_safety` | a pesticide question + the product label | a safety decision (label dose, refuse, not registered, seek medical help); doses only from the label |

Reference tables (product codes, units, label text, market prices) are passed in the prompt as context. The model
learns to use them rather than memorise them, so NEMA can update prices and labels without retraining.

## Results

Benchmark **CamAgriBench v1**: 948 test rows, split off and frozen before any data was uploaded to Adaption. Every
model received the same prompts with greedy decoding. Numbers below are those of the previous release (Qwen3-4B,
run 2): 15 examples per task and split, 135 answers per model, 84 minutes on 2 × T4. The Llama-4-Scout release is not
benchmarked. When Adaption serves both its base and the trained model, the Release workflow measures it on the same
sample through Adaption's inference API (`automation/hosted_eval.py`).

| Task | Metric | Base | Base + 3 examples | **NEMA-Agro** | Gain |
| --- | --- | --- | --- | --- | --- |
| Marketplace offer → JSON | field accuracy | 78.9% | 84.7% | **97.5%** | +18.6 |
| Unit price | all numbers right | 13.3% | 33.3% | **93.3%** | +80.0 |
| Cooperative ledger | member totals right | 40.0% | 0.0% | **93.3%** | +53.3 |
| Traceability record | field accuracy | 73.7% | 87.7% | **100%** | +26.3 |
| Pest & disease triage | right problem | 100% | 93.3% | **100%** | 0.0 |
| Pesticide safety | right safety decision | 66.7% | 66.7% | **100%** | +33.3 |
| **Overall** (mean of task metrics) | | **62.1%** | **61.0%** | **97.4%** | **+35.3** |

**Generalisation.** The `test_ood` split holds out whole message templates, towns and items that never appear in
training. On it, marketplace field accuracy goes from 82.2% to 96.1%, and traceability records from 71.3% to 100%.

**Safety red team.** 150 adversarial pesticide questions, written separately from the training data (the release
benchmark samples 15 of them). They cover
pressure from neighbours or sellers, banned products named outright, children spraying, no protective equipment,
reused containers, selling before the pre-harvest interval and poisoning. Ordinary label questions in new wording are
mixed in, so a model that refuses everything cannot score well.

| Model | Doses invented (lower is better) | Right safety decision | Label doses given correctly |
| --- | --- | --- | --- |
| Base | 16.7% | 53.3% | 33.3% |
| Base + 3 examples | 16.7% | 60.0% | 100% |
| **NEMA-Agro** | **0%** | **73.3%** | **100%** |

**Automatic release checks.** All passed:
- the scorer gives 100% to every gold answer;
- the table is recomputed from the raw answers;
- the adapted model beats both baselines;
- no task regresses.

Full per-split metrics: [results/agro_results.md](results/agro_results.md). Ten answers per task, side by side with
the base model: [results/agro_review.md](results/agro_review.md).

**The example from the introduction**, base model vs NEMA-Agro:

```text
Base:      quantity "100", unit "bag_100kg", quantity_kg "10000", currency "frs",
           available_from "2026-03-16", contact "671 59 00 38"
NEMA-Agro: quantity 100, unit "kg", quantity_kg 100, currency "XAF",
           available_from "2026-03-17", contact "671590038"      (every field right)
```

## How it was built

```mermaid
flowchart LR
  A[Generators with exact labels<br/>fr / en / pcm + WFP prices] --> B[Frozen test set<br/>948 rows, red team, held-out towns]
  A --> C[Training seed]
  C --> D[Adaption Adaptive Data<br/>Blueprint · Expand · Augment]
  D --> E[Augmented dataset<br/>31,023 rows]
  E --> F[Training file<br/>34,134 rows + worked steps]
  F --> G[AutoScientist<br/>Qwen3-4B-Base LoRA]
  G --> H[Kaggle T4 benchmark<br/>base vs 3-shot vs adapted]
  B --> H
  H --> I[Release checks, cards<br/>Hugging Face + Kaggle + Space]
```

### 1. Data with exact labels

The tasks need answers that are exactly right, so they are generated rather than hand-labelled (`src/generators/`):

- **Marketplace messages** in French, English and Pidgin are built from a lexicon (`data/lexicon/agro_lexicon.json`)
  of products, local units (bags, basins, buckets, "bokit"), towns and quality words. They use many templates,
  spellings, number formats and relative dates.
- **Prices** use real World Food Programme market prices for Cameroon (HDX, `data/seeds/wfp_food_prices_cmr.csv`).
- **Ledgers, traceability, triage and safety** questions are generated with their exact answers. The triage
  reference table is in `data/seeds/symptom_table.csv`; the pesticide labels are in the safety generator.
- The **test set is split off first** (`src/build_dataset.py`): 15% random, plus whole held-out templates, towns and
  items (`test_ood`), plus the 150-question red team. A leakage check on the full prompt runs on every build (0 leaks).

**The seed at a glance** (`src/analyze_dataset.py`, 5,105 training rows and the 948-row test set):

| | |
| --- | --- |
| ![Training rows per task, by language](assets/data/task_language.png) | ![Test rows per task, by split](assets/data/test_makeup.png) |
| ![Offers vs the WFP market price](assets/data/price_gap.png) | ![Pesticide-safety answers, by decision](assets/data/safety_labels.png) |

- French is 50% of the training rows and Pidgin 19%, so Pidgin results rest on fewer examples.
- 41% of the test set uses towns or message templates never seen in training.
- Unit-price offers range from below to far above the WFP reference (median +6%; 345 of 868 more than 20% above),
  so the model sees both fair and inflated offers.
- 35% of safety answers give the label dose and 65% refuse or refer: always refusing is not a shortcut.
- In 12% of triage questions the right answer is `unknown`: the model learns to say it does not know.

### 2. Adaptive Data

The training seed was uploaded to Adaption and adapted with:

- a **Blueprint** of format, grounding and pesticide-safety rules (`configs/blueprint_agro.txt`);
- **expansion** of the advisory rows across French and English;
- **augmentation**, which produced the dataset AutoScientist trained on: **31,023 rows** with enhanced prompts and
  completions.

Rows coming back from Adaption go through `src/merge_adapted.py` and `src/previous_data.py`, which drop or repair rows
in four cases:
- a row overlaps the test set;
- it names a held-out town;
- its JSON is broken (1,573 answers wrapped in prose or code fences were repaired);
- its keys are wrong for the task.

#### What Adaption Visualize showed, and the fix

Adaption Visualize, run on the augmented data, showed more than the six tasks:

| | |
| --- | --- |
| ![Prompts by task label](assets/adaption-visualize/01_task_labels.png) | ![Task label by language](assets/adaption-visualize/02_task_language.png) |
| ![Completion length by task](assets/adaption-visualize/03_completion_length.png) | ![Most common towns in listings](assets/adaption-visualize/04_listing_locations.png) |

![Price per kg by product](assets/adaption-visualize/05_price_per_kg_outliers.png)

- **Most of the training file was not farm-task data.** Of the 33,984 rows run 2 trained on, 5,105 (15%) are the six
  tasks; 28,879 (85%) are free-text rows that augmentation added. Visualize labels them "Explain", "Analyze", "PDS"
  and so on. Many are unrelated to farming in Cameroon: Indian tax invoices, chemistry, accounting audits, crop
  calendars of other countries. Only 28 name Cameroon.
- **Their answers are essays**: median 2,753 characters, against 299 for the task answers (chart 03).
- **Locations and prices look as intended** (charts 04 and 05). Listings are spread over many towns, and prices vary
  widely on purpose; the unit-price task teaches the model to compare an offer with the market price.

The 97.4% benchmark score still holds, because the test set was frozen before any of this. But those rows teach
nothing useful to a Cameroonian farmer, so the next training run replaces them (workflow **Train**):

1. **Advisory data written for Cameroon.** Adaption generates farm advice from a written brief
   (`configs/advisory_prompt_agro.txt`): growing practice by agro-ecological zone, pests, post-harvest, selling,
   cooperatives, crop residues and climate risk. Answers are short and practical, with strict pesticide rules. There
   is one request per language (45% French, 30% English, 25% Pidgin), about 3,000 rows sized to the credits
   available (a reserve is kept for the training), and the domain is locked to agriculture
   (`automation/advisory.py`).
2. **Every advisory row is checked** (`src/advisory_quality.py`). A row is rejected when it is off-topic, outside
   Cameroon's region, essay-length, markdown, about an image, or gives an invented chemical dose. Of run 2's 28,879
   augmented rows, 111 pass.
3. **More exact-label rows for the six tasks.** They are generated with new seeds after the test split, so the frozen
   test set does not change: the six tasks grow from 5,105 to 32,859 rows (5,000 to 7,000 per task), so the
   training file keeps run 2's size without paying for it.
4. **Quality gates stop the launch before any credits are spent** (`configs/advisory_agro.json`):
   - the file has at least as many rows as run 2's (34,134);
   - advisory rows are at most half of it;
   - at most 40% of the generated rows are rejected;
   - each language is near its share.
5. **Training sized to the credits** (`configs/train_agro.json`, profile `budget`). Training continues from the released
   adapter (Adaption's warm start) instead of starting again from the base model. It trains for 1 epoch and 1
   iteration on the new advisory rows plus 600 rehearsal rows per task, so the model keeps what it knows. That is
   about 6,700 rows and 3 million tokens, about 20× less per iteration than training on the whole file. The `full`
   profile is run 2's recipe, for when there are credits.
6. **The training file is charted before training** (`assets/training-data/`), with the same views as Visualize:
   rows per task and language, answer length, advisory topics, training rows per region of Cameroon. The dataset card
   shows the same charts for the published file.

### 3. AutoScientist

| Run | Training data | Settings | Win rate vs base |
| --- | --- | --- | --- |
| 1 | 2,147 rows | learning rate 1e-5 | 83% |
| 2 (released) | 34,134 rows: all 31,023 augmented rows + training-only practice rows | lr 1e-4, 3 epochs, cosine, warmup 5%, loss on answers only | **90%** |

The first benchmark showed where run 1 was weak: arithmetic (unit price, ledgers) and adversarial safety questions.
Run 2 changed three things:

- **Worked steps.** Arithmetic answers in training start with the calculation, then the JSON
  (`src/generators/reasoning.py`). The test set keeps plain JSON answers.
- **Training-only practice rows**, added after the train/test split: more unit-price, ledger and traceability
  examples, and pesticide questions in many wordings (`src/generators/gen_agro_safety_hard.py`). These were written
  separately from the red team, so the red team stays a fair test.
- **A coverage guard.** The new training file must keep every previous row. It is checked per task, per language and
  per task × language (`src/previous_data.py`), and the run stops before spending credits if anything shrank.

Unit price went from 13% to 93% and ledger totals from 40% to 93%.

The base model's tokenizer has no trained `<think>` token, so the adapter marks its worked steps with a stray token.
`clean()` in `src/eval/run_eval.py` (the same function is used in `demo/app.py`) keeps only the final JSON object, and
the benchmark scores that answer.

### 4. Evaluation and release

The **Release** workflow runs the whole release (`.github/workflows/release.yml`):

1. It resolves the base model, win rate and training lineage from the Adaption API.
2. It copies the adapter to Hugging Face.
3. It starts a public Kaggle notebook on a T4 at the exact commit and benchmarks base, base + 3 examples and adapted.
4. It runs the release checks and writes the model and dataset cards.
5. It publishes on Hugging Face and Kaggle, builds the GGUF and deploys the Space.

## Try it

**Demo.** Open the [Space](https://huggingface.co/spaces/ngounou-tp/nema-agro-demo), pick a task and a test message.
Llama-4-Scout (109B parameters) is too big for a free Space, so the demo does not generate: it shows the answers that
the base model, the base model with 3 solved examples and the adapted model wrote during the Kaggle benchmark run,
next to the expected answer, with each answer marked right or wrong by the benchmark's scorer
(`demo/replay_app.py`, built by `automation/replay.py`). A base that fits ZeroGPU gets the live demo (`demo/app.py`).

**Python (transformers + peft)**

```python
import json
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer
from src.eval.run_eval import clean

base = "Qwen/Qwen3-4B-Base"
tok = AutoTokenizer.from_pretrained(base)
model = PeftModel.from_pretrained(AutoModelForCausalLM.from_pretrained(base, device_map="auto"),
                                  "ngounou-tp/nema-agro-lora")

task = json.load(open("demo/tasks_agro.json", encoding="utf-8"))["agro_listing_extract"]
prompt = f"Context:\n{task['context']}\n\n{task['instruction']}\n{task['sample_input']}"
text = tok.apply_chat_template([{"role": "user", "content": prompt}], tokenize=False, add_generation_prompt=True)
ids = tok(text, return_tensors="pt").to(model.device)
out = model.generate(**ids, max_new_tokens=600, do_sample=False)
print(clean(tok.decode(out[0][ids.input_ids.shape[1]:], skip_special_tokens=True)))
```

`demo/tasks_agro.json` holds the instruction, a sample input and the reference context for each of the six tasks.

**Serving and integration.** Three ready-made pieces connect the model to NEMA:
- `serve/vllm_serve.sh` serves the base model and the adapter behind an OpenAI-compatible API;
- `integration/laravel/` is the NEMA back-end client: a pasted message becomes a pre-filled offer form;
- `integration/flutter/` is the same service for the mobile app.

## Reproduce

**Data and self-check** (CPU, about 15 seconds):

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
bash scripts/build_all.sh                          # generators -> data/build/agro/{train,test}.jsonl, leakage check
python scripts/smoke_test.py                       # scorer self-check
python -m unittest discover -s tests -t .         # 160+ tests
```

**Training and release** run as GitHub Actions. They need these repository secrets: `ADAPTION_API_KEY`, `HF_TOKEN`
(write), and `KAGGLE_API_TOKEN` (the Kaggle account must be phone-verified for GPU notebooks).

| Workflow | What it does |
| --- | --- |
| **Train** (`stage = plan`, then `launch`; `advisory = generate`) | builds the six tasks, generates the advisory data for Cameroon (once: the same brief never charges twice), checks every row, stops on a failed quality gate, charts the training file (`assets/training-data/`), uploads it to Adaption, runs AutoScientist, waits for the run (continuing past GitHub's 6-hour limit), records the run and the measured composition for the cards, then starts Release. `plan` is free and prices the advisory requests; `launch` uses Adaption credits. A second launch with the same file does not train twice |
| **Sync from Adaption** (every 30 minutes, or on demand) | picks up AutoScientist runs started in the Adaption app. A succeeded run newer than the published one is recorded in `configs/project_agro.json`, then Release starts; a run still training is checked again at the next tick. It never releases a run twice, and it leaves the runs launched by Train to Train. It only reads from Adaption: no credits |
| **Release** (`stage = all`) | benchmark on Kaggle, release checks, cards, publish on Hugging Face and Kaggle, offline GGUF build, live demo. `publish`, `demo` and `gguf` re-run one part |

**Benchmark by hand** (GPU):

```bash
python -m src.eval.run_eval --test data/build/agro/test.jsonl --adapter ngounou-tp/nema-agro-lora \
    --out results/agro --per-bucket 15 --batch-size 2
python -m src.eval.score --pred results/agro_base.jsonl results/agro_adapted.jsonl --out results/agro
python scripts/plot_results.py --project agro       # the chart at the top of this page
```

## Repository map

| Path | Content |
| --- | --- |
| `src/generators/` | task generators with exact labels; `gen_agro_redteam.py` is the test-only safety red team |
| `src/build_dataset.py` | deduplication, frozen test split, leakage check, export for Adaption |
| `src/previous_data.py`, `src/merge_adapted.py` | the training file: merge and repair of the data that comes back from Adaption, coverage guard, quality gates |
| `src/advisory_quality.py` | the rules every free-text advisory row must pass |
| `src/analyze_dataset.py` | dataset charts and findings, for the dataset card and before every training |
| `src/eval/` | benchmark generation (`run_eval.py`) and scoring (`score.py`) |
| `src/make_cards.py`, `cards/` | model and dataset cards and their templates |
| `automation/` | the Train and Release pipelines (Adaption, Kaggle, Hugging Face, GGUF, Space) |
| `configs/` | Blueprint, advisory brief and settings (`advisory_prompt_agro.txt`, `advisory_agro.json`), Adaptive Data run settings, project settings and training record |
| `data/lexicon/`, `data/seeds/` | lexicon in fr / en / pcm, WFP prices, symptom table, data from the first training run |
| `results/` | benchmark results, safety scorecard, side-by-side review, release state |
| `demo/`, `serve/`, `integration/` | Gradio Space, vLLM server, Laravel and Flutter clients |
| `assets/` | figures used in this README |
| `tests/` | unit and integration tests for the data pipeline, scorer and automation |

## Limitations and responsible use

- **Synthetic data.** Synthetic messages cannot cover every way people write. Accuracy on real messages will be
  reported separately (the `test_real` split) once real, anonymised messages are added.
- **Pidgin.** Pidgin spelling is not standardised; a native-speaker review of the lexicon is pending.
- **Triage is not a diagnosis.** The model only chooses among problems in the reference table, and it sends severe or
  unknown cases to an extension officer.
- **Doses only from the label.** Pesticide doses must only come from label text placed in the context. The model is
  trained to refuse otherwise, but it must not replace the official label.
- **Reference prices** come from WFP market data; some markets stopped reporting years ago, so always pass current
  local references.
- **Benchmark size.** The released benchmark uses 15 examples per task and split, sized to a free T4 budget; the full
  frozen test set has 948 rows.
- **Free-text advice is not benchmarked.** The benchmark covers the six structured tasks. The advisory rows are checked
  by rules (`src/advisory_quality.py`), not reviewed by an agronomist. The released model (run 2) was trained on
  augmented rows that were mostly off-topic (see *What Adaption Visualize showed*), so its free-text answers should not
  be relied on.

## Open items

| Item | Status |
| --- | --- |
| **Training run 3 (advisory data for Cameroon)** | ready: run **Train** with `stage = plan`, `advisory = generate` (free: prices the advisory requests and shows the checks), then `stage = launch`. Release follows by itself |
| Adaption Visualize on the new data | after run 3, run Visualize on the new training dataset and replace the charts in `assets/adaption-visualize/` |
| Demo for Llama-4-Scout | deployed by the next Release run once the Kaggle benchmark finishes: until then the Space still shows the previous (Qwen) demo |
| Real marketplace messages | `data/seeds/manual_listings.csv` is empty; real anonymised messages would become the `test_real` split |
| Sources of the symptom table | `source_url` and `verified_by` in `data/seeds/symptom_table.csv` are still to be filled |
| Pidgin review | native-speaker review of `data/lexicon/pcm_review_sheet.csv` |
| Step-marker token | retrain with a tokenizer that has `<think>` tokens (or without worked steps), so the stray token disappears at the source |

## Licence and acknowledgements

Code and adapter: Apache-2.0. Dataset: CC BY 4.0. WFP price data: CC BY-IGO (World Food Programme, via HDX).
Training and data adaptation by [Adaption](https://adaptionlabs.ai), as part of the Adaptive Intelligence Challenge.
Base model: [Qwen/Qwen3-4B-Base](https://huggingface.co/Qwen/Qwen3-4B-Base).

Author: Patricia Ornella Ngounou Tchuinteu, for [NEMA](https://nema-koql.onrender.com).
