# One-button release (playbook Steps 11-14)

`.github/workflows/release.yml` does Steps 11 to 14 for you: the benchmark on a free Kaggle GPU, the review,
the cards, the four public pages, the live demo, the submission pack, LinkedIn drafts and a draft video.
You never open the Kaggle notebook.

## Once: four secrets (5 minutes)

GitHub repo -> **Settings -> Secrets and variables -> Actions -> New repository secret**:

| Secret | Where to get it |
| --- | --- |
| `HF_TOKEN` | huggingface.co -> Settings -> Access Tokens -> New token, type **Write** |
| `KAGGLE_API_TOKEN` | the token from kaggle.com -> Settings -> API -> Create New Token (starts with `KGAT_`). The Kaggle username is read from the token, so `KAGGLE_USERNAME` is optional. An older kaggle.json key also works: `KAGGLE_USERNAME` = its `username`, `KAGGLE_KEY` = its `key`. The run checks them first and says which one to fix |
| `ADAPTION_API_KEY` | Adaption dashboard -> API keys. Optional but recommended: the workflow then reads the base model, the win rate, the LoRA settings and your Adaptive Data history itself, copies the weights to Hugging Face if they are not there, and publishes the data AutoScientist really trained on |

Your Kaggle account must be phone-verified (GPU + Internet).

## Each release

**Actions -> Release -> Run workflow** (`stage = all`, `project = agro`). Type the win rate only if you did not add
`ADAPTION_API_KEY`. That's it: about 2-4 hours, mostly Kaggle GPU time. The run's summary page tells you what happened.

If the run stops at **"Your part"**, it lists the lines of `configs/project_agro.json` that only you can write
(what you did with Forge / Invent / Visualize, and each Forge document with its licence; delete the rows of tools you
did not use). Edit them on github.com, commit, and run again with `stage = publish` (10 minutes, no GPU). You can
do this while the GPU is still running: the publish step reads the latest version of the file.

## What each stage does

| Job | Old playbook step | Script |
| --- | --- | --- |
| Resolve settings | Step 11 items 2-3, Step 12 item 2 | `automation/resolve.py`: users, base model id (checked on the Hub), adapter copied from Adaption if missing and made public, win rate, dataset licence = strictest source licence |
| Benchmark | Step 11 items 1-7 | `automation/kaggle_eval.py`: writes and starts a **public** Kaggle notebook on a T4 at the exact commit; 5-per-task trial to time the GPU, then the largest size (40/25/15) that fits `gpu_budget_min`; halves the batch size on out-of-memory |
| Review | Step 11 item 8, Step 12 check table | `automation/review.py`: scorer self-test, table recomputed from the raw answers, adapted must beat Base and Base 3-shot, per-task regressions, broken-JSON rate, dose violations; `reports/<p>_review.md` shows 10 answers per task side by side |
| Cards | Step 12 items 1-5 | `automation/cards.py`: fills notebook address, benchmark time, examples per task, measured weak spots; checks the card header, splits, reproduce commands, limitations, sources, prompts.md |
| Publish | Step 12 items 6-8 | `automation/publish_all.py`: Hugging Face model + dataset public; Kaggle model + dataset created **public** with title, subtitle, description and licence set; checks each link logged-out |
| Demo | Step 13 | `automation/space.py`: Space with ZeroGPU, variables, waits for Running, API smoke test, headless-browser screenshot of the side-by-side answers + screen recording |
| Promo | Step 14 (material) | `automation/promo.py`: `reports/<p>_submission.md`, `reports/<p>_linkedin.md`, 2-minute captioned draft video in the run's artifacts |

Results, review, submission pack and posts are committed to `results/` and `reports/`; the video is in the run's
**Artifacts** (bottom of the run page). Put a phone recording of the NEMA offer form in `media/nema_form.mp4`
(locally, then run `PROJECT=agro python -m automation.promo`) to replace the integration slide.

## Still by hand (cannot be automated)

- Writing what you did in Adaption (Forge/Invent/Visualize rows) and each Forge document's licence, once.
- Posting on LinkedIn (no free posting API) and uploading the video to YouTube as unlisted.
- ZeroGPU: if your account is not eligible, the run says so; use the Kaggle notebook 2 part F link for live judging.
