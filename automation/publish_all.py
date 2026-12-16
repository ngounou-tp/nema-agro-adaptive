"""Publishing: the four public pages (Hugging Face and Kaggle, model and dataset).

Hugging Face: dataset repo (created public) + model card/prompts/results added to the adapter repo (public).
Kaggle: dataset and model created or updated PUBLIC, with title, subtitle, description (= the card), licence and
keywords already set, so there is nothing to finish in the browser. The same release/ folder goes to both sites.
Writes results/<p>_links.json and checks each page answers without being logged in.

Run: PROJECT=agro python -m automation.publish_all
"""
from __future__ import annotations

import json
import shutil
import tempfile
import time
import urllib.request
from pathlib import Path

from automation.common import NAMES, ROOT, env, fail, gh_summary, load_cfg, load_state, project

KAGGLE_MODEL_LICENCE = {"apache-2.0": "Apache 2.0", "mit": "MIT"}
OTHER_LICENCE = "Other (specified in description)"
# the names Kaggle Models accepts from a user (github.com/Kaggle/kaggle-cli docs/models_metadata.md, plus the "Other"
# that community Llama fine-tunes use); anything else is refused with "Specify an existing license". The "Llama N
# Community License" names exist only on Meta's own pages.
KAGGLE_LICENCES = {
    "Apache 2.0", "Attribution 3.0 IGO (CC BY 3.0 IGO)", "Attribution 3.0 Unported (CC BY 3.0)",
    "Attribution 4.0 International (CC BY 4.0)", "Attribution-NoDerivatives 4.0 International (CC BY-ND 4.0)",
    "Attribution-NonCommercial 4.0 International (CC BY-NC 4.0)",
    "Attribution-NonCommercial-NoDerivatives 4.0 International (CC BY-NC-ND 4.0)",
    "Attribution-NonCommercial-ShareAlike 3.0 IGO (CC BY-NC-SA 3.0 IGO)", "BSD-3-Clause", "CC BY-NC-SA 4.0",
    "CC BY-SA 3.0", "CC BY-SA 4.0", "CC0: Public Domain", "Community Data License Agreement - Permissive - Version 1.0",
    "Community Data License Agreement - Sharing - Version 1.0", "GNU Affero General Public License 3.0",
    "GNU Free Documentation License 1.3", "GNU Lesser General Public License 3.0", "GPL 2", "GPL 3", "MIT",
    "ODC Attribution License (ODC-By)", "ODC Public Domain Dedication and Licence (PDDL)", OTHER_LICENCE}


def kaggle_model_licence(cfg: dict) -> str:
    """Translate the Hugging Face-style SPDX id to Kaggle Models' display name. A licence without a Kaggle name
    (license: other, e.g. Llama 4) needs `kaggle_license` in the config: it is never published as Apache 2.0.
    Checked before anything is published (a refused name used to fail after Hugging Face was updated)."""
    if cfg.get("kaggle_license"):
        if cfg["kaggle_license"] not in KAGGLE_LICENCES:
            fail(f"Kaggle Models does not accept the licence name `{cfg['kaggle_license']}` (configs/project_<p>.json "
                 f"`kaggle_license`). Use one of its names, or `{OTHER_LICENCE}` with `license_title` and "
                 "`license_link` set: the description then states the licence.")
        return cfg["kaggle_license"]
    lic = str(cfg.get("license", "")).lower()
    if lic not in KAGGLE_MODEL_LICENCE:
        fail(f"The model licence `{lic}` has no Kaggle name: set `kaggle_license` in configs/project_<p>.json "
             f"(as Kaggle lists it, or `{OTHER_LICENCE}`).")
    return KAGGLE_MODEL_LICENCE[lic]


def model_description(card: str, cfg: dict) -> str:
    """The Kaggle model description: the card, headed by the real licence when Kaggle only shows "Other"."""
    text = body(card)
    if kaggle_model_licence(cfg) != OTHER_LICENCE:
        return text
    title = cfg.get("license_title") or cfg.get("license_name") or "see the model card"
    link = f" ({cfg['license_link']})" if cfg.get("license_link") else ""
    note = cfg.get("license_notice", "")
    return f"## Licence\n\n**{title}**{link}. {note}".rstrip() + f"\n\n{text}"


def body(card: str) -> str:
    """Card without its YAML header (Kaggle descriptions are plain Markdown)."""
    if card.startswith("---"):
        card = card.split("---", 2)[2]
    return card.strip()


def kaggle_description(card: str, hf_dataset_repo: str, data_licence: str) -> str:
    """Kaggle cannot show the card's relative chart links or YAML license header."""
    content = body(card).replace("](analysis/", f"](https://huggingface.co/datasets/{hf_dataset_repo}/resolve/main/analysis/")
    return f"## Licence\n\nThis dataset is licensed under **{data_licence}**.\n\n{content}"


def kaggle_files(src: Path, dest: Path) -> None:
    """Kaggle skips sub-folders: copy the files, with the charts flattened to analysis_<name>.png."""
    for f in src.iterdir():
        if f.is_file():
            shutil.copy(f, dest / f.name)
        elif f.is_dir():
            for g in f.iterdir():
                if g.is_file():
                    shutil.copy(g, dest / f"{f.name}_{g.name}")


def fit(text: str, lo: int, hi: int) -> str:
    text = " ".join(text.split())
    if len(text) > hi:
        text = text[: hi - 1].rsplit(" ", 1)[0] + "…"
    return text if len(text) >= lo else (text + " - Adaptive Intelligence Challenge")[:hi]


def publish_hf(p, cfg, rel, token):
    from huggingface_hub import HfApi
    api = HfApi(token=token)
    api.create_repo(cfg["hf_dataset_repo"], repo_type="dataset", exist_ok=True, private=False)
    # files of an earlier release that this one does not produce are removed (charts of an older file)
    api.upload_folder(folder_path=str(rel / "dataset"), repo_id=cfg["hf_dataset_repo"], repo_type="dataset",
                      commit_message="Release: dataset + card", delete_patterns=["analysis/*"])
    api.update_repo_settings(cfg["hf_dataset_repo"], repo_type="dataset", private=False)
    # the benchmark files of an earlier model are removed when this release has none (or replaced when it has)
    api.upload_folder(folder_path=str(rel / "model"), repo_id=cfg["hf_model_repo"],
                      commit_message="Release: model card, prompts, benchmark results", delete_patterns=[f"{p}_*"])
    api.update_repo_settings(cfg["hf_model_repo"], private=False)
    return (f"https://huggingface.co/{cfg['hf_model_repo']}", f"https://huggingface.co/datasets/{cfg['hf_dataset_repo']}")


def pause_space(p, cfg, token) -> None:
    """A release without a live demo (a base too big for the Space) pauses the Space: it would serve the previous
    model. Paused, not deleted: the next release with a demo starts it again."""
    from huggingface_hub import HfApi
    space = f"{cfg.get('hf_user') or HfApi(token=token).whoami()['name']}/{NAMES[p]['space']}"
    try:
        HfApi(token=token).pause_space(space)
        gh_summary(f"Live demo `{space}` paused: this release has no demo, and it served the previous model.")
    except Exception as e:  # noqa: BLE001 - no Space yet
        print(f"could not pause {space}: {e}")


def kaggle_api():
    from automation.kaggle_auth import kaggle_api as checked_api
    return checked_api()


def exists(get) -> bool:
    try:
        get()
        return True
    except Exception:
        return False


def wait_until(check, tries: int = 6, delay: float = 20) -> bool:
    """Poll `check` (Kaggle needs a moment before a new dataset answers)."""
    for i in range(tries):
        if check():
            return True
        if i < tries - 1:
            time.sleep(delay)
    return False


def own_dataset_titled(a, title: str) -> str:
    """owner/slug of your Kaggle dataset with exactly this title, or ""."""
    try:
        for d in a.dataset_list(mine=True, search=title) or []:
            if d is not None and (getattr(d, "title", "") or "").strip() == title:
                return getattr(d, "ref", "") or ""
    except Exception as e:
        print("could not list your Kaggle datasets:", e)
    return ""


def check_resp(r, what):
    err = getattr(r, "error", None) or (r.get("error") if isinstance(r, dict) else None)
    if err:
        raise RuntimeError(f"{what}: {err}")


def publish_kaggle_dataset(a, p, cfg, rel):
    handle = cfg["kaggle_dataset_handle"]
    names = NAMES[p]
    folder = Path(tempfile.mkdtemp())
    kaggle_files(rel / "dataset", folder)
    card = (rel / "dataset" / "README.md").read_text(encoding="utf-8")
    meta = {"id": handle, "title": fit(f"{names['title']} dataset (fr / en / Pidgin)", 6, 50),
            "subtitle": fit(cfg["one_line"], 20, 80),
            "description": kaggle_description(card, cfg["hf_dataset_repo"], cfg.get("data_license", "CC-BY-4.0")),
            # Kaggle's API has rejected valid SPDX license identifiers in this
            # field.  "other" is an explicitly supported Kaggle dataset value;
            # the precise license is stated at the top of the public card.
            "isPrivate": False, "licenses": [{"name": "other"}],
            "keywords": ["agriculture", "africa", "nlp", "text generation"]}
    found = exists(lambda: a.dataset_status(handle))
    if not found:  # same title under another address of yours (an earlier release): update that one
        handle = own_dataset_titled(a, meta["title"]) or handle
        found = handle != meta["id"]
        if found:
            print(f"::warning::Your Kaggle dataset titled {meta['title']!r} is at {handle} (not {meta['id']}): updating it")
            meta["id"] = handle
    for lic in ("other",):
        meta["licenses"] = [{"name": lic}]
        (folder / "dataset-metadata.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False))
        try:
            if found:
                check_resp(a.dataset_create_version(str(folder), "Adaptive Intelligence Challenge release", quiet=True), "dataset version")
            else:
                check_resp(a.dataset_create_new(str(folder), public=True, quiet=True), "dataset create")
            break
        except (Exception, SystemExit) as e:
            # a create that timed out (HTTP 499/5xx) is often done anyway: then a retry only hits "title already in use"
            if not found and wait_until(lambda: exists(lambda: a.dataset_status(handle))):
                print(f"Kaggle answered {e} but the dataset {handle} was created; continuing")
                break
            if "already in use" in str(e).lower():
                fail(f"Kaggle says the title {meta['title']!r} is taken, but no dataset of yours with it answers at "
                     f"{handle}. Open kaggle.com -> your profile -> Datasets: if it is there under another name, delete "
                     "it (or rename it), then run again with stage = publish.")
            raise
    # title/subtitle/description/visibility also on updates (create_version does not touch them)
    for _ in range(10):
        try:
            a.dataset_metadata_update(handle, str(folder))
            break
        except Exception as e:  # the dataset is still being processed right after creation
            print("waiting for Kaggle to process the dataset:", e)
            time.sleep(30)
    return f"https://www.kaggle.com/datasets/{handle}"


def publish_kaggle_model(a, p, cfg, rel, token):
    owner, slug, framework, instance = cfg["kaggle_model_handle"].split("/")
    names = NAMES[p]
    licence = kaggle_model_licence(cfg)
    card = (rel / "model" / "README.md").read_text(encoding="utf-8")
    mfolder = Path(tempfile.mkdtemp())
    (mfolder / "model-metadata.json").write_text(json.dumps({
        "ownerSlug": owner, "slug": slug, "title": cfg.get("model_name") or f"{names['title']} LoRA", "subtitle": fit(cfg["one_line"], 20, 80),
        # Kaggle validates the parent model's license separately from its variation.
        "licenseName": licence, "isPrivate": False, "description": model_description(card, cfg)}, indent=2,
        ensure_ascii=False))
    if exists(lambda: a.model_get(f"{owner}/{slug}")):
        check_resp(a.model_update(str(mfolder)), "model update")
    else:
        check_resp(a.model_create_new(str(mfolder)), "model create")

    from huggingface_hub import snapshot_download
    ifolder = Path(tempfile.mkdtemp())
    snapshot_download(cfg["hf_model_repo"], local_dir=ifolder, token=token)
    shutil.rmtree(ifolder / ".cache", ignore_errors=True)
    for f in (rel / "model").iterdir():
        shutil.copy(f, ifolder / f.name)
    usage = card.split("## How to use", 1)[1].split("\n## ", 1)[0].strip() if "## How to use" in card else ""
    (ifolder / "model-instance-metadata.json").write_text(json.dumps({
        "ownerSlug": owner, "modelSlug": slug, "instanceSlug": instance, "framework": framework,
        "overview": f"LoRA adapter for {cfg['base_model']}. {cfg['one_line']}"
                    + (f" Licence: {cfg.get('license_title', '')} {cfg.get('license_link', '')}".rstrip()
                       if licence == OTHER_LICENCE else ""), "usage": usage,
        "licenseName": licence, "fineTunable": True,
        "trainingData": [f"https://www.kaggle.com/datasets/{cfg['kaggle_dataset_handle']}"],
        "modelInstanceType": "ExternalVariant", "externalBaseModelUrl": f"https://huggingface.co/{cfg['base_model']}"},
        indent=2, ensure_ascii=False))
    if exists(lambda: a.model_instance_get(cfg["kaggle_model_handle"])):
        # a new version only replaces the files: the description, base model and licence are updated first
        check_resp(a.model_instance_update(str(ifolder)), "model instance update")
        check_resp(a.model_instance_version_create(cfg["kaggle_model_handle"], str(ifolder),
                                                   "Adaptive Intelligence Challenge release", quiet=True, dir_mode="zip"),
                   "model version")
    else:
        check_resp(a.model_instance_create(str(ifolder), quiet=True, dir_mode="zip"), "model instance create")
    return f"https://www.kaggle.com/models/{owner}/{slug}"


def visible(url: str) -> bool:
    """True when the page answers to a logged-out visitor (what a judge sees)."""
    for _ in range(6):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(20)
    return False


def main():
    p = project()
    cfg, st = load_cfg(p), load_state()
    rel = ROOT / "release" / p
    token = env("HF_TOKEN")
    check = json.loads((ROOT / "results" / f"{p}_cards_check.json").read_text())
    if check["todos"] or check["bad"] or check["leftover"]:
        fail("The cards are not complete; see the previous step. Nothing was published.")
    measured = env("BENCHMARK", "kaggle") != "none"  # none: nothing was benchmarked, an older review does not count
    review = json.loads((ROOT / "results" / f"{p}_review.json").read_text()) if measured else {"gate_passed": True}
    if not review["gate_passed"] and env("FORCE_PUBLISH") != "true":
        fail("The automatic benchmark checks did not pass (see results/" + p + "_review.md), so nothing was published. "
             "If you have read the review and still want to publish, run again with **force_publish** ticked.")
    kaggle_model_licence(cfg)  # a licence name Kaggle refuses stops here, before any page is changed

    hf_model, hf_data = publish_hf(p, cfg, rel, token)
    if not env("BENCHMARK", "kaggle").startswith("kaggle"):  # kaggle-gguf: the demo job deploys the replay demo
        pause_space(p, cfg, token)
    a = kaggle_api()
    kg_data = publish_kaggle_dataset(a, p, cfg, rel)
    kg_model = publish_kaggle_model(a, p, cfg, rel, token)
    links = {"hf_model": hf_model, "hf_dataset": hf_data, "kaggle_model": kg_model, "kaggle_dataset": kg_data,
             "kaggle_notebook": st.get("notebook_url", cfg.get("kaggle_notebook_url")), "github": cfg["github_repo"]}
    (ROOT / "results" / f"{p}_links.json").write_text(json.dumps(links, indent=2))
    rows = [f"| {k} | {u} | {'✅' if visible(u) else '⏳ not visible logged-out yet (Kaggle can take a few minutes to process)'} |"
            for k, u in links.items()]
    gh_summary("### Published\n\n| Page | Link | Public check |\n|---|---|---|\n" + "\n".join(rows))


if __name__ == "__main__":
    main()
