"""Step 6 of the automated release: the live demo (old Step 13).

Creates or updates the Hugging Face Space <hf_user>/nema-agro-demo (Gradio, ZeroGPU), uploads demo/, sets the
BASE_MODEL / AGRO_ADAPTER / WASTE_ADAPTER variables, waits for "Running", calls it once through the API as a
smoke test, then opens it in a headless browser, ticks "Also show the base model's answer", presses Run and saves
the side-by-side screenshot (reports/<p>_demo.png) and a short screen recording (media/demo_clip.webm) for the video.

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
---

Demo of [{adapter}](https://huggingface.co/{adapter}), a LoRA adapter for `{base}` trained with Adaption for the
Adaptive Intelligence Challenge. Pick a task, edit the message (French, English or Pidgin) and compare with the base model.
"""


def space_url(space_id: str) -> str:
    return "https://" + re.sub(r"[^a-z0-9-]", "-", space_id.lower().replace("/", "-")) + ".hf.space"


def deploy(api, space_id, cfg, st):
    hardware_ok = True
    try:
        api.create_repo(space_id, repo_type="space", space_sdk="gradio", space_hardware="zero-a10g",
                        exist_ok=True, private=False)
    except Exception as e:
        print("could not create with ZeroGPU directly:", e)
        api.create_repo(space_id, repo_type="space", space_sdk="gradio", exist_ok=True, private=False)
    try:
        if str(api.get_space_runtime(space_id).hardware or "").lower() not in ("zero-a10g", "zerogpu"):
            api.request_space_hardware(space_id, "zero-a10g")
    except Exception as e:
        hardware_ok = False
        print("ZeroGPU not available for this account:", e)

    folder = Path(tempfile.mkdtemp())
    for f in ("app.py", "requirements.txt", "tasks_agro.json", "tasks_waste.json"):
        shutil.copy(ROOT / "demo" / f, folder / f)
    (folder / "README.md").write_text(SPACE_README.format(adapter=st["adapter"], base=cfg["base_model"]), encoding="utf-8")
    api.add_space_variable(space_id, "BASE_MODEL", cfg["base_model"])
    api.add_space_variable(space_id, "AGRO_ADAPTER", st["adapter"] if st["project"] == "agro" else f"{st['hf_user']}/nema-agro-lora")
    waste = f"{st['hf_user']}/revalo-waste-lora"
    if api.repo_exists(waste):
        api.add_space_variable(space_id, "WASTE_ADAPTER", waste)
    api.upload_folder(folder_path=str(folder), repo_id=space_id, repo_type="space", commit_message="Deploy demo")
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


def smoke_test(space_id, token, p):
    from gradio_client import Client
    tasks = json.loads((ROOT / "demo" / f"tasks_{p}.json").read_text(encoding="utf-8"))
    task = next(iter(tasks))
    c = Client(space_id, token=token)
    adapted, base = c.predict(NAMES[p]["title"], task, tasks[task]["sample_input"], tasks[task]["context"], True,
                              api_name="/run")
    return {"task": task, "input": tasks[task]["sample_input"], "adapted": adapted, "base": base}


def screenshot(url, p):
    from playwright.sync_api import sync_playwright
    media = ROOT / "media"
    media.mkdir(exist_ok=True)
    shot = ROOT / "reports" / f"{p}_demo.png"
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1280, "height": 900}, record_video_dir=str(media / "raw"),
                            record_video_size={"width": 1280, "height": 900})
        page = ctx.new_page()
        page.goto(url, wait_until="networkidle", timeout=180_000)
        page.wait_for_timeout(3000)
        box = page.get_by_label("Also show the base model's answer")
        if not box.is_checked():
            box.check()
        page.get_by_role("button", name="Run").click()
        page.wait_for_function(
            "() => [...document.querySelectorAll('.cm-content')].filter(e => e.innerText.trim().length > 5).length >= 2",
            timeout=300_000)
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
    hardware_ok = deploy(api, space_id, cfg, st)
    stage = wait_running(api, space_id)
    info = {"space": f"https://huggingface.co/spaces/{space_id}", "app_url": url, "stage": stage, "zerogpu": hardware_ok}
    if stage == "RUNNING":
        try:
            info["smoke_test"] = smoke_test(space_id, token, p)
        except Exception as e:
            info["smoke_test_error"] = str(e)[:500]
        try:
            info["screenshot"] = str(screenshot(url, p).relative_to(ROOT))
        except Exception as e:
            info["screenshot_error"] = str(e)[:500]
    (ROOT / "results" / f"{p}_demo.json").write_text(json.dumps(info, indent=2, ensure_ascii=False))

    if stage == "RUNNING":
        msg = f"### Live demo\n\n{info['space']} is running."
        if "screenshot" in info:
            msg += f" Side-by-side screenshot: `{info['screenshot']}`; screen recording: `media/demo_clip.webm`."
        else:
            msg += (" The automatic screenshot failed (" + info.get("screenshot_error", info.get("smoke_test_error", ""))[:200] +
                    "); take it yourself: pick a task, tick *Also show the base model's answer*, press Run.")
    elif not hardware_ok:
        msg = ("### Live demo: no ZeroGPU on this account\n\nThe Space is created but has no GPU, so it cannot load the model. "
               "Two options: (a) huggingface.co -> your Space -> Settings -> Hardware -> pick **ZeroGPU** if offered "
               "(needs a verified email and an account older than 30 days, or PRO), then re-run with stage=demo; "
               "(b) for the video and live judging, open the Kaggle notebook 2 and run part F (temporary gradio.live link).")
    else:
        msg = f"### Live demo\n\nThe Space ended in state **{stage}**. Open {info['space']} -> Logs to read the error."
    gh_summary(msg)


if __name__ == "__main__":
    main()
