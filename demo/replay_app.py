"""NEMA-Agro demo for a model too big for a free Space: the answers recorded during the Kaggle benchmark.

Llama-4-Scout (109B parameters) does not fit a free Hugging Face Space, so this demo generates nothing: for each test
message it shows what the base model, the base model with 3 solved examples and the adapted model wrote during the
benchmark run, the expected answer, and whether each answer scored. Deployed as app.py by automation/space.py, with
replay.json (built by automation/replay.py). Runs on the free CPU or on ZeroGPU (without using the GPU).
"""
from __future__ import annotations

import json
from pathlib import Path

try:  # a ZeroGPU Space stops at startup ("No @spaces.GPU function detected") without one GPU function, and a free
    # account cannot move a ZeroGPU Space to the CPU: this one is registered and never called (no GPU time used)
    import spaces

    @spaces.GPU(duration=1)
    def zerogpu_placeholder():
        return None
except ImportError:  # local machine or CPU Space
    spaces = None

HERE = Path(__file__).parent
TASK_LABELS = {
    "agro_listing_extract": "Read a market message (sell / buy offer)",
    "agro_unit_price": "Fair price check (local unit -> price per kg)",
    "agro_coop_ledger": "Cooperative delivery ledger",
    "agro_trace_record": "Harvest traceability record",
    "agro_symptom_triage": "Crop problem triage",
    "agro_input_safety": "Pesticide safety question",
}
SYSTEMS = (("base", "Base model"), ("base3shot", "Base + 3 solved examples"), ("adapted", "Adapted (NEMA-Agro LoRA)"))
LANGS = {"fr": "French", "en": "English", "pcm": "Pidgin"}


def load(path: Path = HERE / "replay.json") -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def pretty(text: str) -> str:
    """Valid JSON indented, anything else as the model wrote it."""
    try:
        return json.dumps(json.loads(text), ensure_ascii=False, indent=2)
    except (ValueError, TypeError):
        return text or "(empty answer)"


def mark(score: float) -> str:
    return "right" if score >= 1 else "wrong" if score <= 0 else f"{score:.0%} of fields right"


def tasks(data: dict) -> list[tuple[str, str]]:
    seen = []
    for ex in data["examples"]:
        if ex["task"] not in seen:
            seen.append(ex["task"])
    return [(TASK_LABELS.get(t, t), t) for t in seen]


def examples(data: dict, task: str) -> list[tuple[str, str]]:
    rows = [ex for ex in data["examples"] if ex["task"] == task]
    return [(f"{i}. {LANGS.get(ex['lang'], ex['lang'])} · adapted {mark(ex['scores']['adapted'])}, "
             f"base {mark(ex['scores']['base'])}", ex["id"]) for i, ex in enumerate(rows, 1)]


def tally(data: dict, task: str) -> str:
    rows = [ex for ex in data["examples"] if ex["task"] == task]
    if not rows:
        return ""
    metric = rows[0]["metric"].replace("_", " ")
    parts = [f"**{label}** {sum(ex['scores'][s] for ex in rows) / len(rows):.0%}" for s, label in SYSTEMS]
    return f"{len(rows)} recorded examples, {metric}: " + " · ".join(parts)


def show(data: dict, example_id: str) -> list[str]:
    """message, expected answer, then for each system: its answer and its verdict."""
    ex = next(e for e in data["examples"] if e["id"] == example_id)
    out = [ex["message"], pretty(ex["reference"])]
    for s, label in SYSTEMS:
        out += [pretty(ex["answers"][s]), f"**{label}**: {mark(ex['scores'][s])}"]
    return out


def ui(data: dict):
    import gradio as gr
    first_task = tasks(data)[0][1]
    first = examples(data, first_task)
    with gr.Blocks(title="NEMA-Agro demo") as demo:
        gr.Markdown(
            "# NEMA-Agro: Cameroon farm and market messages to structured answers\n"
            f"Adapter `{data['adapter']}` on `{data['base']}`. **Recorded answers, not generated now:** the base model "
            "has 109B parameters, too big for a free Space, so this page shows what each model wrote during the "
            f"benchmark run on Kaggle ({data['engine']}; {data['gpu']}). Greedy decoding, the same message for all three.")
        with gr.Row():
            task = gr.Dropdown(tasks(data), value=first_task, label="Task")
            pick = gr.Dropdown(first, value=first[0][1] if first else None, label="Test message")
        score = gr.Markdown(tally(data, first_task))
        with gr.Row():
            message = gr.Textbox(label="Message the models received", lines=8, interactive=False)
            reference = gr.Code(label="Expected answer", language="json", interactive=False)
        fields = []
        with gr.Row():
            for _, label in SYSTEMS:
                with gr.Column():
                    verdict = gr.Markdown()
                    answer = gr.Code(label=label, language="json", interactive=False)
                    fields += [answer, verdict]
        outputs = [message, reference] + fields

        def on_task(t):
            opts = examples(data, t)
            return gr.update(choices=opts, value=opts[0][1] if opts else None), tally(data, t)

        task.change(on_task, task, [pick, score])
        pick.change(lambda i: show(data, i) if i else [""] * len(outputs), pick, outputs, api_name="show")
        demo.load(lambda i: show(data, i) if i else [""] * len(outputs), pick, outputs)
    return demo


if __name__ == "__main__":
    ui(load()).launch()
