"""A clean Hugging Face revision of the released adapter, for AutoScientist's warm start.

The adapter repo (e.g. ngounou-tp/nema-agro-lora) holds more than the adapter: the model card, the benchmark files, the
tokenizer and a config.json of the full base model (Qwen3ForCausalLM). A checkpoint loader that sees config.json next to
a .safetensors file can take the repo for full weights and then miss the full model file: AutoScientist stopped before
the first iteration with "couldn't find a required resource". Warm start therefore trains from a branch that holds only
the two adapter files:

    warm-start-<first 8 characters of the pinned revision>   from the pinned revision, every other file deleted

The published `main` branch is never touched, nothing is uploaded again (the branch shares the adapter's stored
files), and running it twice reuses the branch. Needs HF_TOKEN with write access (the Release workflow's secret).
"""
from __future__ import annotations

from automation.common import env, fail

ADAPTER_FILES = ("adapter_config.json", "adapter_model.safetensors")
KEEP = set(ADAPTER_FILES) | {".gitattributes"}


def branch_name(revision: str) -> str:
    return f"warm-start-{revision[:8]}"


def check(api, repo: str, revision: str) -> list[str]:
    """Read-only (plan): what is wrong with the pinned revision as a warm start; [] when it can be cleaned."""
    try:
        files = set(api.list_repo_files(repo, revision=revision))
    except Exception as e:  # noqa: BLE001 - shown to the user as is
        return [f"cannot read `{repo}` at `{revision[:8]}`: {e}"]
    missing = [f for f in ADAPTER_FILES if f not in files]
    return [f"`{repo}` at `{revision[:8]}` has no `{f}`" for f in missing]


def clean_revision(api, repo: str, revision: str) -> str:
    """The commit of a branch holding only the adapter files of `repo` at `revision` (created when missing)."""
    problems = check(api, repo, revision)
    if problems:
        fail("The warm start cannot use the released adapter: " + "; ".join(problems)
             + ". Fix `warm_start` in configs/train_agro.json (or use the `full` profile).")
    branch = branch_name(revision)
    if branch not in {b.name for b in api.list_repo_refs(repo).branches}:
        api.create_branch(repo, branch=branch, revision=revision)
        print(f"created branch {branch} of {repo} from {revision[:8]}")
    extra = [f for f in api.list_repo_files(repo, revision=branch) if f not in KEEP]
    if extra:
        api.delete_files(repo, delete_patterns=extra, revision=branch,
                         commit_message="warm start: only the adapter files (AutoScientist reads this branch)")
        print(f"removed {len(extra)} files from {branch}: only {', '.join(ADAPTER_FILES)} are left")
    return next(b.target_commit for b in api.list_repo_refs(repo).branches if b.name == branch)


def hub():
    token = env("HF_TOKEN")
    if not token:
        fail("The warm start needs the `HF_TOKEN` secret (write access, the one the Release workflow uses) to prepare "
             "a branch of the adapter holding only its two files.")
    from huggingface_hub import HfApi
    return HfApi(token=token)
