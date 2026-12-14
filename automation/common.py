"""Shared helpers for the automated release (GitHub Actions). See the README, section "Reproduce"."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "results" / "release_state.json"   # what the run resolved (users, repos, kernel...)

NAMES = {  # per project: HF/Kaggle slugs and display names
    "agro": {"slug": "nema-agro", "title": "NEMA-Agro", "space": "nema-agro-demo", "gguf": "nema-agro-gguf"},
}


def project() -> str:
    p = os.environ.get("PROJECT", "agro").strip() or "agro"
    if p not in NAMES:
        sys.exit(f"PROJECT must be one of {', '.join(NAMES)}, got {p!r}")
    return p


def cfg_path(p: str) -> Path:
    return ROOT / "configs" / f"project_{p}.json"


def load_cfg(p: str) -> dict:
    return json.loads(cfg_path(p).read_text(encoding="utf-8"))


def save_cfg(p: str, cfg: dict) -> None:
    cfg_path(p).write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_state() -> dict:
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def save_state(state: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n")


def is_placeholder(v) -> bool:
    s = json.dumps(v) if not isinstance(v, str) else v
    return (not s.strip()) or "REPLACE" in s or "PASTE" in s


def env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def gh_output(**kv) -> None:
    """Expose values to later workflow steps."""
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            for k, v in kv.items():
                f.write(f"{k}={v}\n")


def gh_summary(md: str) -> None:
    """Write to the run's summary page (what you see when you open the run on github.com)."""
    out = os.environ.get("GITHUB_STEP_SUMMARY")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(md.rstrip() + "\n\n")
    print(md)


def fail(msg: str) -> None:
    """Stop with a message written for a human: what is wrong and what to do."""
    gh_summary(f"### Stopped\n\n{msg}")
    print(f"::error::{msg.splitlines()[0]}")
    sys.exit(1)


def deadline(wait_min: float) -> float:
    """When a wait must hand over to a new run: `wait_min` from now, but never past 330 minutes after the job started
    (JOB_STARTED, epoch seconds, set by the workflow), so two waits in one job still end before GitHub's limit."""
    end = time.time() + wait_min * 60
    started = env("JOB_STARTED")
    return min(end, float(started) + 330 * 60) if started else end


def human_duration(seconds: float) -> str:
    m = round(seconds / 60)
    return f"{m} minutes" if m < 90 else f"{m // 60} h {m % 60:02d} min"
