"""Step 7 of the automated release: everything for the submission, the video and LinkedIn (old Steps 13-14 outputs).

Writes, from the real results (nothing invented):
  reports/<p>_submission.md   results table, notebook address, benchmark time, striking pair, the public links, demo
  reports/<p>_linkedin.md     three post drafts with the real numbers (you post them; LinkedIn has no free posting API)
  media/<p>_video.mp4         a 2-minute captioned draft following the playbook's video plan:
                              problem 15 s -> base vs adapted 30 s -> results 30 s -> NEMA integration 30 s -> pipeline + links 15 s
                              Put your own phone recording of the NEMA form in media/nema_form.mp4 and it replaces the
                              integration slide. Add a voice-over in any editor if you want one; the captions work without.

Run: PROJECT=agro python -m automation.promo
"""
from __future__ import annotations

import html
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from automation.common import NAMES, ROOT, fail, gh_summary, load_cfg, load_state, project

CSS = """body{margin:0;width:1280px;height:720px;background:#0f1f17;color:#f3f1e8;font-family:'DejaVu Sans',Arial,sans-serif;
display:flex;flex-direction:column;justify-content:center;padding:0 70px;box-sizing:border-box}
h1{font-size:46px;margin:0 0 18px;color:#e9c46a}h2{font-size:30px;margin:0 0 14px;color:#e9c46a}
p,li{font-size:25px;line-height:1.4}small{font-size:18px;color:#b8c4bb}
pre{white-space:pre-wrap;font-size:17px;background:#183026;padding:14px;border-radius:10px;margin:0;max-height:430px;overflow:hidden}
.cols{display:flex;gap:24px}.col{flex:1}.bad{border-left:6px solid #e76f51}.good{border-left:6px solid #2a9d8f}
table{border-collapse:collapse;font-size:21px}td,th{padding:6px 14px;border-bottom:1px solid #2d4a3c;text-align:left}
.cap{position:absolute;bottom:26px;left:70px;right:70px;font-size:22px;color:#b8c4bb}"""


def page(inner: str, caption: str = "") -> str:
    cap = f'<div class="cap">{html.escape(caption)}</div>' if caption else ""
    return f"<html><head><meta charset='utf-8'><style>{CSS}</style></head><body>{inner}{cap}</body></html>"


def results_rows(review):
    rows = "".join(f"<tr><td>{html.escape(t)}</td><td>{v['base']:.0%}</td><td>{v['base3shot']:.0%}</td>"
                   f"<td><b>{v['adapted']:.0%}</b></td></tr>" for t, v in review["per_task"].items())
    o = review["overall"]
    return (f"<table><tr><th>Task</th><th>Base</th><th>Base 3-shot</th><th>Adapted</th></tr>{rows}"
            f"<tr><td><b>Overall</b></td><td>{o['base']:.0%}</td><td>{o['base3shot']:.0%}</td><td><b>{o['adapted']:.0%}</b></td></tr></table>")


def splits_line(p):
    res = json.loads((ROOT / "results" / f"{p}_results.json").read_text())
    from src.eval.score import PRIMARY
    out = []
    for split in ("test_id", "test_ood", "test_real"):
        vals = {m: [res[m][t][split][PRIMARY[t][0]] for t in res.get(m, {}) if split in res[m][t]] for m in ("base", "adapted")}
        if vals["adapted"]:
            out.append(f"{split}: base {sum(vals['base']) / len(vals['base']):.0%} -> adapted {sum(vals['adapted']) / len(vals['adapted']):.0%}")
    return "  ·  ".join(out)


def slides(p, cfg, review, links, demo):
    name = NAMES[p]["title"]
    pair = review.get("striking_pair") or {}
    s = {}
    s["1_problem"] = page(f"<h1>{name}</h1><p>In Cameroon, farm produce is sold through messy WhatsApp messages in "
                          "French, English and Pidgin: quantities in bags and basins, prices per unit or per kg, dates like "
                          "\"next Tuesday\".</p><p>Small open models get these wrong. We adapted one with Adaption.</p>",
                          "The problem: unstructured offers in three languages")
    s["2_pair"] = page(f"<h2>Same message, two models</h2><pre>{html.escape(pair.get('message', ''))[:600]}</pre><br>"
                       f"<div class='cols'><div class='col'><small>Base {html.escape(cfg['base_model'])}</small>"
                       f"<pre class='bad'>{html.escape(pair.get('base', ''))[:700]}</pre></div><div class='col'><small>{name} (adapted)</small>"
                       f"<pre class='good'>{html.escape(pair.get('adapted', ''))[:700]}</pre></div></div>",
                       "Base model vs the adapted model, same prompt, greedy decoding")
    s["3_results"] = page(f"<h2>Held-out benchmark ({cfg.get('bench_name', '')})</h2>{results_rows(review)}"
                          f"<p><small>{html.escape(splits_line(p))}</small></p>",
                          "Test set frozen before training; test_ood = templates, towns, items never seen in training")
    s["4_nema"] = page("<h2>Inside NEMA</h2><p>Paste a message in the NEMA marketplace: the model returns JSON, "
                       "the offer form fills itself, the user checks and confirms.</p><pre>POST /api/ai/listing/parse\n"
                       "→ {product, quantity, unit, quantity_kg, price, location, available_from, contact}\n"
                       "→ pre-filled offer form → user confirms</pre>", "Integration: Laravel + Flutter clients in the repo")
    tools = " → ".join(r[0] for r in cfg.get("training_steps", []))
    link_list = "".join(f"<li><small>{html.escape(u)}</small></li>" for u in links.values())
    s["5_links"] = page(f"<h2>How it was built</h2><p>{html.escape(tools)}</p><ul>{link_list}"
                        f"{'<li><small>' + html.escape(demo.get('space', '')) + '</small></li>' if demo.get('space') else ''}</ul>",
                        "Open weights, open data, reproducible benchmark")
    return s


def render_slides(s: dict, out: Path):
    from playwright.sync_api import sync_playwright
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        pg = b.new_page(viewport={"width": 1280, "height": 720})
        for k, h in s.items():
            pg.set_content(h)
            pg.screenshot(path=str(out / f"{k}.png"))
        b.close()


def make_video(p, png: Path):
    if not shutil.which("ffmpeg"):
        print("ffmpeg not found: video skipped")
        return None
    tmp = Path(tempfile.mkdtemp())
    norm = "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2,fps=30,format=yuv420p"
    parts = []

    def still(name, secs):
        o = tmp / f"{len(parts):02d}.mp4"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-t", str(secs), "-i", str(png / f"{name}.png"),
                        "-f", "lavfi", "-t", str(secs), "-i", "anullsrc=r=44100:cl=stereo", "-vf", norm, "-c:v", "libx264",
                        "-preset", "veryfast", "-c:a", "aac", "-shortest", str(o)], check=True)
        parts.append(o)

    def clip(src: Path, secs):
        o = tmp / f"{len(parts):02d}.mp4"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
                        "-t", str(secs), "-vf", norm + ",tpad=stop_mode=clone:stop_duration=60", "-map", "0:v", "-map", "1:a",
                        "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", str(o)], check=True)
        parts.append(o)

    still("1_problem", 15)
    demo = ROOT / "media" / "demo_clip.webm"
    if demo.exists():
        clip(demo, 15)
        still("2_pair", 15)
    else:
        still("2_pair", 30)
    still("3_results", 30)
    own = ROOT / "media" / "nema_form.mp4"
    clip(own, 30) if own.exists() else still("4_nema", 30)
    still("5_links", 15)
    lst = tmp / "list.txt"
    lst.write_text("".join(f"file '{x}'\n" for x in parts))
    out = ROOT / "media" / f"{p}_video.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(out)],
                   check=True)
    return out


def linkedin(p, cfg, review, links, demo):
    o = review["overall"]
    name = NAMES[p]["title"]
    gain = 100 * (o["adapted"] - o["base"])
    pair = review.get("striking_pair") or {}
    tags = "#AdaptiveIntelligence #Adaption #AgriTech #Cameroon #OpenSource #LLM"
    return f"""# LinkedIn drafts for {name} (edit freely, add one real screenshot, never a key or private data)

## Post 1: the problem and the data

In Cameroon, a lot of farm produce is bought and sold through WhatsApp messages like this one:

"{pair.get('message', '').splitlines()[-1] if pair else ''}"

Bags, basins, prices per unit or per kg, French, English and Pidgin in the same chat. For the Adaptive Intelligence Challenge by Adaption I am teaching a small open model to turn these messages into clean, structured offers for NEMA, our agricultural marketplace.

Step one was the data: generators with exact labels, real WFP market prices for Cameroon, and a test set frozen before any training.

{tags}

## Post 2: the results

Results are in. On a held-out benchmark ({cfg.get('bench_name', '')}), the adapted model scores {o['adapted']:.0%} against {o['base']:.0%} for the base model ({gain:+.0f} points) and {o['base3shot']:.0%} for the base model given 3 solved examples.

Trained with Adaption's Adaptive Data and AutoScientist (win rate {cfg.get('autoscientist_winrate', '')} against the base). The benchmark notebook is public and reproducible: {links.get('kaggle_notebook', '')}

{tags}

## Post 3: try it

{name} is public:
- Model: {links.get('hf_model', '')}
- Dataset: {links.get('hf_dataset', '')}
- Live demo: {demo.get('space', 'link in the comments')}

Paste a message in French, English or Pidgin and compare with the base model side by side. Next: plugging it into the NEMA offer form so sellers only have to confirm.

{tags}
"""


def missing_results(p: str) -> list[str]:
    results = ROOT / "results"
    return [n for n in (f"{p}_review.json", f"{p}_meta.json", f"{p}_results.md") if not (results / n).exists()]


def recover_results(p: str) -> list[str]:
    """Benchmark results absent from this checkout: download them from the finished Kaggle notebook and review them
    (the same two steps as the publish job). Returns what is still missing."""
    if not missing_results(p):
        return []
    print("benchmark results not in the repo: downloading them from the Kaggle notebook")
    from automation import kaggle_eval, review
    try:
        kaggle_eval.fetch()
        review.main()
    except SystemExit:  # fetch/review already explained the problem on the run summary
        pass
    return missing_results(p)


def main():
    p = project()
    cfg, st = load_cfg(p), load_state()
    results = ROOT / "results"
    missing = recover_results(p)
    if missing:
        fail("Promotion material needs the benchmark results, but these files are missing: " + ", ".join(missing) +
             ", and the Kaggle notebook could not provide them (see above). When the benchmark has finished, run the "
             "Release workflow with stage = publish.")
    review = json.loads((results / f"{p}_review.json").read_text())
    meta = json.loads((results / f"{p}_meta.json").read_text())
    lf, df = ROOT / "results" / f"{p}_links.json", ROOT / "results" / f"{p}_demo.json"
    links = json.loads(lf.read_text()) if lf.exists() else {"kaggle_notebook": st.get("notebook_url", "")}
    demo = json.loads(df.read_text()) if df.exists() else {}
    rep = ROOT / "reports"
    rep.mkdir(exist_ok=True)
    pair = review.get("striking_pair") or {}
    table = (results / f"{p}_results.md").read_text().split("\n\n")[0]
    sub = [f"# {NAMES[p]['title']}: submission pack", "", "## Results", "", table, "",
           f"- Kaggle notebook (public): {links.get('kaggle_notebook', st.get('notebook_url', ''))}",
           f"- Benchmark time: {meta['eval_time']} on {meta['gpu_count']} x {meta['gpu']}, {meta['per_bucket']} examples per task and split",
           f"- AutoScientist win rate: {cfg.get('autoscientist_winrate', '')}", "", "## Public links", ""]
    sub += [f"- {k}: {v}" for k, v in links.items()]
    if demo:
        sub += [f"- Live demo: {demo.get('space', '')} ({'running' if demo.get('stage') == 'RUNNING' else 'runs on request'})"]
    if pair:
        sub += ["", "## Striking pair", "", f"Task `{pair['task']}`, language `{pair['lang']}`", "", "```text", pair["message"], "```",
                "", "Base:", "", "```", pair["base"][:1200], "```", "", "Adapted:", "", "```", pair["adapted"][:1200], "```"]
    (rep / f"{p}_submission.md").write_text("\n".join(sub) + "\n", encoding="utf-8")
    (rep / f"{p}_linkedin.md").write_text(linkedin(p, cfg, review, links, demo), encoding="utf-8")

    video = None
    try:
        png = ROOT / "media" / "slides"
        render_slides(slides(p, cfg, review, links, demo), png)
        video = make_video(p, png)
    except Exception as e:
        print("video draft skipped:", e)
    gh_summary("### Submission material\n\n"
               f"- `reports/{p}_submission.md`: everything the submission form asks for\n"
               f"- `reports/{p}_linkedin.md`: three post drafts with your real numbers\n"
               + (f"- `media/{p}_video.mp4`: 2-minute captioned draft video (download from the run's artifacts)\n" if video else ""))


if __name__ == "__main__":
    main()
