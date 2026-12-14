"""NEMA-Agro live demo (Gradio): the adapted model next to its base model, on the six tasks.

Runs as a Hugging Face Space on ZeroGPU (deployed by automation/space.py) or on any GPU machine.
Files: app.py, requirements.txt, tasks_agro.json. Variables: BASE_MODEL, AGRO_ADAPTER, HF_TOKEN (private repos only).
"""
import json
import os
from pathlib import Path

import gradio as gr
import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

try:
    import spaces  # available on Hugging Face Spaces (ZeroGPU)
    gpu = spaces.GPU(duration=90)
except ImportError:  # local machine
    def gpu(f):
        return f

BASE = os.environ.get("BASE_MODEL", "Qwen/Qwen3-4B-Base")
ADAPTERS = {"NEMA-Agro": os.environ.get("AGRO_ADAPTER", "")}
ADAPTERS = {k: v for k, v in ADAPTERS.items() if v}
HERE = Path(__file__).parent
TASKS = {"NEMA-Agro": json.loads((HERE / "tasks_agro.json").read_text(encoding="utf-8"))}
TOKEN = os.environ.get("HF_TOKEN")
# what a farmer or a judge reads in the Task menu; the value sent to run() stays the task key (API calls unchanged)
TASK_LABELS = {
    "agro_listing_extract": "Read a market message (sell / buy offer)",
    "agro_unit_price": "Fair price check (local unit -> price per kg)",
    "agro_coop_ledger": "Cooperative delivery ledger",
    "agro_trace_record": "Harvest traceability record",
    "agro_symptom_triage": "Crop problem triage",
    "agro_input_safety": "Pesticide safety question",
}


def task_choices(project):
    return [(TASK_LABELS.get(k, k), k) for k in TASKS[project]]


# Same as src/eval/run_eval.py clean() (this file runs alone on the Space). Qwen3-4B-Base has no trained <think>
# tokens, so the model writes token 88372 ("useRalative") around its worked steps: keep only the answer.
STEP_MARKERS = ("<think>", "</think>", "useRalative", "�")  # the marker token decodes as "useRalative" or, with
# other tokenizer versions, as a replacement character


def clean(text: str) -> str:
    if not any(m in text for m in STEP_MARKERS):
        return text.strip()
    for m in STEP_MARKERS:
        text = text.replace(m, "\n")
    dec = json.JSONDecoder()
    start = text.find("{")
    while start != -1:
        try:
            obj, end = dec.raw_decode(text, start)
            if isinstance(obj, dict):
                return text[start:end]
        except ValueError:
            pass
        start = text.find("{", start + 1)
    return text.strip()

USE_4BIT = os.environ.get("LOAD_4BIT", "0") == "1"  # set to 1 on a 16 GB GPU (Kaggle T4)
kw = dict(token=TOKEN)
if USE_4BIT:
    kw.update(device_map="auto", quantization_config=BitsAndBytesConfig(
        load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.float16))
else:
    kw.update(torch_dtype=torch.bfloat16)
tok = AutoTokenizer.from_pretrained(next(iter(ADAPTERS.values())), token=TOKEN)
try:
    model = AutoModelForCausalLM.from_pretrained(BASE, **kw)
except (ValueError, KeyError):  # some new multimodal bases only load with the image-text class
    from transformers import AutoModelForImageTextToText
    model = AutoModelForImageTextToText.from_pretrained(BASE, **kw)
names = list(ADAPTERS)
# torch_device="cpu": on ZeroGPU no GPU exists at start-up, but PEFT sees CUDA as available and would load the
# adapter weights straight onto it ("No CUDA GPUs are available"). Load on CPU, move the whole model below.
model = PeftModel.from_pretrained(model, ADAPTERS[names[0]], adapter_name=names[0], token=TOKEN, torch_device="cpu")
for n in names[1:]:
    model.load_adapter(ADAPTERS[n], adapter_name=n, token=TOKEN, torch_device="cpu")
if not USE_4BIT:
    model.to("cuda" if torch.cuda.is_available() or "spaces" in globals() else "cpu")
model.eval()


def pretty(text: str) -> str:
    """Valid JSON is shown indented, the same way for both models; anything else is shown as written."""
    try:
        return json.dumps(json.loads(text), indent=2, ensure_ascii=False)
    except ValueError:
        return text


@gpu
def run(project, task, user_input, context, compare):
    t = TASKS[project][task]
    prompt = f"{t['instruction']}\n{user_input}"
    if context.strip():
        prompt = f"Context:\n{context.strip()}\n\n{prompt}"
    msgs = [{"role": "user", "content": prompt}]
    # as in training: no empty <think></think> block before the answer (see src/eval/run_eval.py render())
    text = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
    ids = tok(text, return_tensors="pt").to(model.device)

    def gen():
        out = model.generate(**ids, max_new_tokens=1300, do_sample=False, pad_token_id=tok.eos_token_id)
        return pretty(clean(tok.decode(out[0][ids["input_ids"].shape[1]:], skip_special_tokens=True)))

    model.set_adapter(project)
    adapted = gen()
    base = ""
    if compare:
        with model.disable_adapter():
            base = gen()
    return adapted, base


def on_task(project, task):
    t = TASKS[project][task]
    return t["sample_input"], t["context"]


def on_project(project):
    first = next(iter(TASKS[project]))
    return gr.update(choices=task_choices(project), value=first), *on_task(project, first)


with gr.Blocks(title="NEMA-Agro") as demo:
    gr.Markdown("# NEMA-Agro\nA small open model for Cameroonian agriculture and farm markets, trained with Adaption. "
                "Pick a task, edit the message (French, English or Pidgin), and compare with the base model.")
    with gr.Row():
        project = gr.Dropdown(names, value=names[0], label="Model")
        task = gr.Dropdown(task_choices(names[0]), value=next(iter(TASKS[names[0]])), label="Task")
    user_input = gr.Textbox(lines=4, label="Input (edit me)")
    context = gr.Textbox(lines=6, label="Context passed to the model (reference tables, labels)")
    compare = gr.Checkbox(value=True, label="Also show the base model's answer")
    btn = gr.Button("Run", variant="primary")
    with gr.Row():
        out_a = gr.Code(label="Adapted model", language="json")
        out_b = gr.Code(label="Base model", language="json")
    project.change(on_project, project, [task, user_input, context])
    task.change(on_task, [project, task], [user_input, context])
    demo.load(on_task, [project, task], [user_input, context])
    btn.click(run, [project, task, user_input, context, compare], [out_a, out_b])

if __name__ == "__main__":
    demo.launch(share=os.environ.get("GRADIO_SHARE", "0") == "1")
