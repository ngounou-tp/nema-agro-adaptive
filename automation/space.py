"""The demo: a Hugging Face Space.

Creates or updates the Hugging Face Space <hf_user>/nema-agro-demo, waits for "Running", calls it once through the API
as a smoke test, then opens it in a headless browser and saves a screenshot (assets/demo.png) and a short screen
recording (media/demo_clip.webm). Two kinds:

* live (benchmark = kaggle, a base that fits ZeroGPU): demo/app.py runs the adapter; BASE_MODEL / AGRO_ADAPTER set.
* replay (benchmark = kaggle-gguf, e.g. Llama-4-Scout, 109B: too big for any free Space): demo/replay_app.py on the
  free CPU shows the answers recorded by the Kaggle benchmark (results/<p>_replay.json, automation/replay.py).

The Space's README names the adapter (`models:`), so the model page on Hugging Face links the demo.

Run: PROJECT=agro python -m automation.space
"""
from __future__ import annotations

import json
import re
import shutil
import tempfile
import time
from pathlib import Path

from automation.common import NAMES, ROOT, env, gh_summary, load_cfg, load_state, project

SPACE_README = """---
title: NEMA-Agro demo
emoji: 🌽
colorFrom: green
colorTo: yellow
sdk: gradio
app_file: app.py
pinned: true
license: apache-2.0
short_description: Cameroon farm and market messages to structured answers
models:
- {adapter}
- {base}
---

{about}
"""

ABOUT_LIVE = ("Demo of [{adapter}](https://huggingface.co/{adapter}), a LoRA adapter for `{base}` trained with Adaption "
              "for the Adaptive Intelligence Challenge. Pick a task, edit the message (French, English or Pidgin) and "
              "compare with the base model.")
ABOUT_REPLAY = ("Demo of [{adapter}](https://huggingface.co/{adapter}), a LoRA adapter for `{base}` trained with Adaption "
                "for the Adaptive Intelligence Challenge. The base model is too big for a free Space, so this demo shows "
                "the answers the models wrote during the benchmark run on Kaggle (nothing is generated here): pick a "
                "task and a test message, and compare the base model, the base model with 3 solved examples and the "
                "adapted model with the expected answer.")


def space_url(space_id: str) -> str:
    return "https://" + re.sub(r"[^a-z0-9-]", "-", space_id.lower().replace("/", "-")) + ".hf.space"


def is_replay(st: dict) -> bool:
    return st.get("benchmark") == "kaggle-gguf"


def space_files(p: str, cfg: dict, st: dict) -> dict[str, Path | str]:
    """Space path -> local file (or text) for this kind of demo."""
    replay = is_replay(st)
    about = (ABOUT_REPLAY if replay else ABOUT_LIVE).format(adapter=st["adapter"], base=cfg["base_model"])
    files: dict[str, Path | str] = {"README.md": SPACE_README.format(adapter=st["adapter"], base=cfg["base_model"],
                                                                     about=about)}
    if replay:
        files["app.py"] = ROOT / "demo" / "replay_app.py"
        files["replay.json"] = ROOT / "results" / f"{p}_replay.json"
    else:
        files |= {f: ROOT / "demo" / f for f in ("app.py", "requirements.txt", f"tasks_{p}.json")}
    return files


def deploy(api, space_id, cfg, st, p="agro"):
    replay = is_replay(st)
    hardware = "cpu-basic" if replay else "zero-a10g"
    hardware_ok = True
    try:
        api.create_repo(space_id, repo_type="space", space_sdk="gradio", space_hardware=hardware,
                        exist_ok=True, private=False)
    except Exception as e:
        print(f"could not create with {hardware} directly:", e)
        api.create_repo(space_id, repo_type="space", space_sdk="gradio", exist_ok=True, private=False)
    try:
        runtime = api.get_space_runtime(space_id)
        current = str(runtime.hardware or runtime.requested_hardware or "").lower()
        # the replay app runs on either; a free account cannot move a ZeroGPU Space to the CPU (402)
        ok = ("cpu-basic", "zero-a10g", "zerogpu") if replay else ("zero-a10g", "zerogpu")
        if current not in ok:
            api.request_space_hardware(space_id, hardware)
    except Exception as e:
        hardware_ok = False
        print(f"{hardware} not available for this account:", e)

    folder = Path(tempfile.mkdtemp())
    for name, src in space_files(p, cfg, st).items():
        if isinstance(src, Path):
            if not src.exists():
                raise SystemExit(f"{src.relative_to(ROOT)} missing: run python -m automation.replay first")
            shutil.copy(src, folder / name)
        else:
            (folder / name).write_text(src, encoding="utf-8")
    if not replay:
        api.add_space_variable(space_id, "BASE_MODEL", cfg["base_model"])
        api.add_space_variable(space_id, "AGRO_ADAPTER", st["adapter"])
    # files of the other kind of demo are removed (an old app.py or requirements.txt would load the wrong thing)
    api.upload_folder(folder_path=str(folder), repo_id=space_id, repo_type="space", commit_message="Deploy demo",
                      delete_patterns=["*.py", "*.json", "requirements.txt"])
    if str(api.get_space_runtime(space_id).stage).endswith("PAUSED"):
        api.restart_space(space_id)  # an earlier release without a demo paused it
    return hardware_ok


def wait_running(api, space_id, minutes=40):
    t0, last = time.time(), ""
    while time.time() - t0 < minutes * 60:
        stage = str(api.get_space_runtime(space_id).stage).split(".")[-1]
        if stage != last:
            print(f"[{int(time.time() - t0)}s] Space: {stage}", flush=True)
            last = stage
        if stage == "RUNNING":
            return "RUNNING"
        if "ERROR" in stage or stage in ("NO_APP_FILE", "CONFIG_ERROR", "PAUSED"):
            return stage
        time.sleep(30)
    return "TIMEOUT"


def smoke_test(space_id, token, p, replay=False):
    from gradio_client import Client
    if replay:
        ex = json.loads((ROOT / "results" / f"{p}_replay.json").read_text(encoding="utf-8"))["examples"][0]
        out = Client(space_id, token=token).predict(ex["id"], api_name="/show")
        return {"task": ex["task"], "input": out[0], "adapted": out[-2], "base": out[2]}
    tasks = json.loads((ROOT / "demo" / f"tasks_{p}.json").read_text(encoding="utf-8"))
    task = next(iter(tasks))
    c = Client(space_id, token=token)
    adapted, base = c.predict(NAMES[p]["title"], task, tasks[task]["sample_input"], tasks[task]["context"], True,
                              api_name="/run")
    return {"task": task, "input": tasks[task]["sample_input"], "adapted": adapted, "base": base}


def screenshot(url, p, replay=False):
    from playwright.sync_api import sync_playwright
    media = ROOT / "media"
    media.mkdir(exist_ok=True)
    shot = ROOT / "assets" / "demo.png"
    shot.parent.mkdir(exist_ok=True)
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1280, "height": 900}, record_video_dir=str(media / "raw"),
                            record_video_size={"width": 1280, "height": 900})
        page = ctx.new_page()
        page.goto(url, wait_until="networkidle", timeout=180_000)
        page.wait_for_timeout(3000)
        if not replay:  # the replay page shows its first example on load
            box = page.get_by_label("Also show the base model's answer")
            if not box.is_checked():
                box.check()
            page.get_by_role("button", name="Run").click()
        page.wait_for_function(
            f"() => [...document.querySelectorAll('.cm-content')].filter(e => e.innerText.trim().length > 5).length "
            f">= {4 if replay else 2}", timeout=300_000)
        page.wait_for_timeout(1500)
        page.screenshot(path=str(shot), full_page=True)
        ctx.close()
        b.close()
    vids = sorted((media / "raw").glob("*.webm"))
    if vids:
        shutil.move(str(vids[-1]), media / "demo_clip.webm")
    shutil.rmtree(media / "raw", ignore_errors=True)
    return shot


def main():
    p = project()
    cfg, st = load_cfg(p), load_state()
    token = env("HF_TOKEN")
    from huggingface_hub import HfApi
    api = HfApi(token=token)
    space_id = f"{st['hf_user']}/{NAMES[p]['space']}"
    url = space_url(space_id)
    replay = is_replay(st)
    hardware_ok = deploy(api, space_id, cfg, st, p)
    stage = wait_running(api, space_id)
    info = {"space": f"https://huggingface.co/spaces/{space_id}", "app_url": url, "stage": stage,
            "kind": "replay of the benchmark answers" if replay else "live", "hardware_ok": hardware_ok}
    if stage == "RUNNING":
        try:
            info["smoke_test"] = smoke_test(space_id, token, p, replay)
        except Exception as e:
            info["smoke_test_error"] = str(e)[:500]
        try:
            info["screenshot"] = str(screenshot(url, p, replay).relative_to(ROOT))
        except Exception as e:
            info["screenshot_error"] = str(e)[:500]
    (ROOT / "results" / f"{p}_demo.json").write_text(json.dumps(info, indent=2, ensure_ascii=False))

    if stage == "RUNNING" and replay:
        msg = (f"### Demo (recorded benchmark answers)\n\n{info['space']} is running on the free CPU: the base model is "
               "too big for a free Space, so it shows the answers written during the Kaggle benchmark.")
    elif stage == "RUNNING":
        msg = f"### Live demo\n\n{info['space']} is running."
        if "screenshot" in info:
            msg += f" Side-by-side screenshot: `{info['screenshot']}`; screen recording: `media/demo_clip.webm`."
        else:
            msg += (" The automatic screenshot failed (" + info.get("screenshot_error", info.get("smoke_test_error", ""))[:200] +
                    "); take it yourself: pick a task, tick *Also show the base model's answer*, press Run.")
    elif not hardware_ok and not replay:
        msg = ("### Live demo: no ZeroGPU on this account\n\nThe Space is created but has no GPU, so it cannot load the model. "
               "Two options: (a) huggingface.co -> your Space -> Settings -> Hardware -> pick **ZeroGPU** if offered "
               "(needs a verified email and an account older than 30 days, or PRO), then re-run with stage=demo; "
               "(b) run demo/app.py on any machine with a GPU (python demo/app.py, it prints a temporary public link).")
    else:
        msg = f"### Live demo\n\nThe Space ended in state **{stage}**. Open {info['space']} -> Logs to read the error."
    gh_summary(msg)


if __name__ == "__main__":
    main()
