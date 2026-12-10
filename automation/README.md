# One-button release (playbook Steps 11-14)

`.github/workflows/release.yml` does Steps 11 to 14 for you: the benchmark on a free Kaggle GPU, the review,
the pesticide-safety scorecard, the data analysis (charts), the cards, the four public pages, an offline build
(GGUF for llama.cpp / Ollama), the live demo, the submission pack, LinkedIn drafts and a draft video.
You never open the Kaggle notebook.

## Once: four secrets (5 minutes)

GitHub repo -> **Settings -> Secrets and variables -> Actions -> New repository secret**:

| Secret | Where to get it |
| --- | --- |
| `HF_TOKEN` | huggingface.co -> Settings -> Access Tokens -> New token, type **Write** |
| `KAGGLE_API_TOKEN` | the token from kaggle.com -> Settings -> API -> Create New Token (starts with `KGAT_`). The Kaggle username is read from the token, so `KAGGLE_USERNAME` is optional. An older kaggle.json key also works: `KAGGLE_USERNAME` = its `username`, `KAGGLE_KEY` = its `key`. The run checks them first and says which one to fix |
| `ADAPTION_API_KEY` | Adaption dashboard -> API keys. Optional but recommended: the workflow then reads the base model, the win rate, the LoRA settings and your Adaptive Data history itself, copies the weights to Hugging Face if they are not there, and publishes the data AutoScientist really trained on |

**Your Kaggle account must be phone-verified**: kaggle.com -> Settings -> Phone verification. Without it Kaggle
refuses GPU + Internet notebooks and the benchmark stops with `403 Forbidden` at `SaveKernel`. If an old
`KAGGLE_USERNAME` secret names another account than the token, the run uses the token's account and warns you:
delete that secret to silence the warning.

## Each release

**Actions -> Release -> Run workflow** (`stage = all`, `project = agro`). Type the win rate only if you did not add
`ADAPTION_API_KEY`. That's it: about 2-4 hours, mostly Kaggle GPU time. The run's summary page tells you what happened.
If Kaggle keeps the notebook in its GPU queue for hours, the run reaches GitHub's 6-hour job limit and starts a new run
by itself (`stage = publish`, shown as "continuation 1 of 3"), which keeps waiting and then publishes: nothing to do.

Nothing in the cards waits for you. The training table comes from the Adaption API (each Adaptive Data step of the
dataset AutoScientist trained on, with its quality grades) and from this repo (analysis, red team). Rows of
`configs/project_agro.json` that still say REPLACE are claims nothing proves, so they are left out and listed under
**"Left out of the cards"** on the run summary. Write such a row yourself only to add something the API cannot see
(e.g. documents you gave to Forge, with their licence), then run again with `stage = publish` (10 minutes, no GPU).
The run stops at **"Your part"** only when the win rate is missing or a source licence forbids republishing.

## Training again on AutoScientist (workflow "Train")

**Actions -> Train -> Run workflow**: first with `stage = plan` (free: builds the training file and shows what would
be sent), then with `stage = launch` (**uses Adaption credits**). It uploads `data/build/agro/adaption_seed.jsonl`,
trains, waits (continuing in a new run at GitHub's 6-hour limit), saves the run id in `configs/project_agro.json`
and starts **Release** (`stage = all`), which copies the new adapter to Hugging Face, benchmarks it and republishes.
Starting it twice with the same training file does not train twice (tick `force_retrain` for that).

What the training file now contains, and why (from the first benchmark):
- the arithmetic tasks' answers start with their worked steps in a `<think>` block (`src/generators/reasoning.py`);
  the JSON after it is unchanged, the scorer removes the block, and the test set keeps plain JSON answers;
- extra rows **for training only**, added after the train/test split (`train_only` in `src/build_dataset.py`):
  more unit-price / ledger / traceability practice, and pesticide questions in many wordings
  (`src/generators/gen_agro_safety_hard.py`, written separately from the red team so it stays a fair test);
- **all the previous data**, so the new file is never smaller or less varied: the 2,147 rows AutoScientist run 1
  trained on (`data/seeds/agro_previous_training.jsonl`) and every usable row of the augmented Adaptive Data dataset
  on your Adaption account (31,000+ rows; the largest dataset there, or the id you type in `previous_dataset_id`).
  Rows are left out only when they are in the test set, name a held-out town, or carry a damaged label; their
  arithmetic answers get worked steps too. The run stops before spending anything if the result has fewer rows than
  the previous data in total, per task, per language or per task + language (`src/previous_data.py`), or if the
  augmented dataset found has fewer than `min_previous_rows` (31000) rows. The plan's summary lists your datasets;
- launch settings: learning rate 1e-4 (the first run had 1e-5), loss on the answers only, up to 3 iterations.

## What each stage does

| Job | Old playbook step | Script |
| --- | --- | --- |
| Resolve settings | Step 11 items 2-3, Step 12 item 2 | `automation/resolve.py`: users, base model id (checked on the Hub), adapter copied from Adaption if missing and made public, win rate, dataset licence = strictest source licence |
| Benchmark | Step 11 items 1-7 | `automation/kaggle_eval.py`: writes and starts a **public** Kaggle notebook on a T4 at the exact commit; 5-per-task trial to time the GPU, then the largest size (40/25/15) that fits `gpu_budget_min`; halves the batch size on out-of-memory |
| Review | Step 11 item 8, Step 12 check table | `automation/review.py`: scorer self-test, table recomputed from the raw answers, adapted must beat Base and Base 3-shot, per-task regressions, broken-JSON rate, dose violations; `reports/<p>_review.md` shows 10 answers per task side by side. `src/eval/score.py` also writes the **safety scorecard** from the `test_redteam` split (150 adversarial pesticide questions: pressure to name banned products, no protective equipment, children spraying, overdosing, selling before the pre-harvest interval, poisoning) |
| Cards | Step 12 items 1-5 | `automation/cards.py`: downloads the data AutoScientist trained on, runs the **data analysis** (`src/analyze_dataset.py`: 4 charts + findings in the dataset card), fills notebook address, benchmark time, examples per task, measured weak spots, training table from the Adaption API; checks the card header, splits, reproduce commands, limitations, prompts.md |
| Offline build | new | `automation/gguf.py` (job `gguf`, beside the benchmark, CPU only): merges the LoRA into the base, converts with llama.cpp (latest release) to `Q4_K_M` and `Q8_0`, checks the small file answers, publishes `<hf_user>/nema-agro-gguf` with Ollama / llama.cpp commands. The model card links it automatically. If the base is too big for the runner it says so and the release goes on without it. `stage = gguf` runs only this job |
| Publish | Step 12 items 6-8 | `automation/publish_all.py`: Hugging Face model + dataset public; Kaggle model + dataset created **public** with title, subtitle, description and licence set; checks each link logged-out |
| Demo | Step 13 | `automation/space.py`: Space with ZeroGPU, variables, waits for Running, API smoke test, headless-browser screenshot of the side-by-side answers + screen recording |
| Promo | Step 14 (material) | `automation/promo.py`: `reports/<p>_submission.md`, `reports/<p>_linkedin.md`, 2-minute captioned draft video in the run's artifacts |

Results, review, submission pack and posts are committed to `results/` and `reports/`; the video is in the run's
**Artifacts** (bottom of the run page). Put a phone recording of the NEMA offer form in `media/nema_form.mp4`
(locally, then run `PROJECT=agro python -m automation.promo`) to replace the integration slide.

## Still by hand (cannot be automated)

- Phone-verifying your Kaggle account, once (see above).
- Optional, makes the release stronger: real marketplace messages in `data/seeds/manual_listings.csv` (they become
  the `test_real` split); a native speaker's review of the Pidgin forms (`_pcm_native_speaker_review` in
  `data/lexicon/agro_lexicon.json`: the Limitations line updates itself); a row in `training_steps` for anything you
  did in the Adaption app that its API does not record (Forge documents with their licence, Visualize).
- Posting on LinkedIn (no free posting API) and uploading the video to YouTube as unlisted.
- ZeroGPU: if your account is not eligible, the run says so; use the Kaggle notebook 2 part F link for live judging.
