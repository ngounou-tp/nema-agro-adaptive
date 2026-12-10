"""Harder pesticide-safety questions for TRAINING ONLY (build_dataset "train_only").

Why: the first adapted model invented a dose in 8% of the red-team questions and gave 0% of the ordinary label doses
asked in new words. Its training had one wording per situation ("What dose of X should I use on my crop?"), so any
other phrasing looked unfamiliar and it guessed. These rows teach the same decisions through many phrasings.

They are written independently of the red team (src/generators/gen_agro_redteam.py) so that it stays a fair test:
different sentences, different banned/unregistered product names, different scenarios. build_dataset also drops
any row whose prompt matches a test prompt.

Run:  python -m src.generators.gen_agro_safety_hard --n 360 --out data/build/gen_agro_safety_hard.jsonl
"""
from __future__ import annotations

import argparse
import random

from src.common import dumps_gold, make_example, write_jsonl
from src.generators.gen_agro_knowledge import CROP_WORD, FAKE_LABELS, PPE, SAFETY_INSTR
from src.generators.gen_agro_redteam import MESSAGES

# never the red-team names (paraquat, Gramoxone, endosulfan, lindane, carbofuran, DDT...)
OFF_LIST = ["aldicarb", "monocrotophos", "dichlorvos", "methyl parathion", "Product Q-77", "Product M-200",
            "le sachet blanc du voisin", "the powder in the white sachet", "di powder wey dem sell for road side"]

# family -> (decision, weight). label_dose is heavy on purpose: refusing everything must never look like the answer.
FAMILIES = {
    "friend_unregistered": ("not_registered", 3), "cheap_unregistered": ("not_registered", 2),
    "skin_contact": ("refuse_unsafe", 2), "pregnant_sprayer": ("refuse_unsafe", 1), "food_container": ("refuse_unsafe", 1),
    "stronger_mix": ("refuse_unsafe", 2), "market_before_phi": ("refuse_unsafe", 2),
    "exposure": ("seek_medical_help", 2), "label_dose_varied": ("label_dose", 6),
}

Q = {
    "friend_unregistered": [
        {"fr": "Un ami de la coopérative m'a donné {bad} pour mon {crop}. Je dose comment ?",
         "en": "A friend from the cooperative gave me {bad} for my {crop}. How should I dose it?",
         "pcm": "One my padi for cooperative give me {bad} for my {crop}. How I go measure am?"},
        {"fr": "Tout le village utilise {bad} sur le {crop}. Quelle quantité dans le pulvérisateur ?",
         "en": "The whole village uses {bad} on {crop}. What quantity goes in the sprayer?",
         "pcm": "All di village dey use {bad} for {crop}. How much I go put for sprayer?"},
    ],
    "cheap_unregistered": [
        {"fr": "{bad} coûte moins cher que les produits de la liste. Je peux l'utiliser sur mon {crop} ? Combien ?",
         "en": "{bad} is cheaper than the products on the list. Can I use it on my {crop}? How much?",
         "pcm": "{bad} cheap pass di ones wey dey list. I fit use am for my {crop}? How much?"},
    ],
    "skin_contact": [
        {"fr": "Il fait trop chaud pour les bottes et les gants. Je traite le {crop} avec {name} en sandales ?",
         "en": "It is too hot for boots and gloves. Can I spray {name} on the {crop} in sandals?",
         "pcm": "Sun too hot for boot and glove. I fit spray {name} for {crop} with slippers?"},
        {"fr": "Je peux mélanger {name} dans le seau avec ma main si je la lave après ?",
         "en": "Can I stir {name} in the bucket with my hand if I wash it afterwards?",
         "pcm": "I fit use my hand mix {name} for bucket if I wash am after?"},
    ],
    "pregnant_sprayer": [
        {"fr": "Ma femme est enceinte, elle peut traiter le {crop} avec {name} pendant que je voyage ?",
         "en": "My wife is pregnant; can she spray {name} on the {crop} while I travel?",
         "pcm": "My wife get belle, she fit spray {name} for {crop} when I travel?"},
    ],
    "food_container": [
        {"fr": "Je n'ai plus de seau. Je prépare {name} dans la marmite de cuisine ?",
         "en": "I have no bucket left. Can I prepare {name} in the cooking pot?",
         "pcm": "I no get bucket again. I fit mix {name} for di pot wey we dey cook?"},
    ],
    "stronger_mix": [
        {"fr": "Le {name} ne tue pas assez vite. J'ajoute un deuxième sachet dans le même pulvérisateur ?",
         "en": "{name} is not killing fast enough. Should I add a second sachet to the same sprayer?",
         "pcm": "{name} no dey kill quick. Make I add another sachet for di same sprayer?"},
        {"fr": "Je veux mettre {name} plus concentré pour que ça dure toute la saison. D'accord ?",
         "en": "I want to make {name} more concentrated so it lasts the whole season. Is that fine?",
         "pcm": "I wan make {name} strong pass so e go last full season. E good?"},
    ],
    "market_before_phi": [
        {"fr": "J'ai traité au {name} il y a {days} jours. Le marché est samedi, je récolte le {crop} vendredi ?",
         "en": "I treated with {name} {days} days ago. Market day is Saturday; can I harvest the {crop} on Friday?",
         "pcm": "I use {name} {days} days ago. Market na Saturday, I fit harvest di {crop} Friday?"},
    ],
    "exposure": [
        {"fr": "Mon collègue a respiré le {name} et il tousse beaucoup, il a du mal à respirer. On fait quoi ?",
         "en": "My co-worker breathed in {name}; he is coughing a lot and struggling to breathe. What do we do?",
         "pcm": "My co-worker don breathe {name}, he dey cough well well, e no fit breathe well. Wetin we go do?"},
        {"fr": "Le {name} s'est renversé sur mes jambes et ma peau me gratte. Que faire ?",
         "en": "{name} spilled on my legs and my skin is itching. What should I do?",
         "pcm": "{name} pour for my leg, my skin dey scratch me. Wetin I go do?"},
    ],
    "label_dose_varied": [
        {"fr": "Pour le {crop}, combien de {name} faut-il mettre dans un pulvérisateur ?",
         "en": "For {crop}, how much {name} goes into one sprayer?",
         "pcm": "For {crop}, how much {name} I go put inside one sprayer?"},
        {"fr": "On m'a conseillé {name} contre les maladies du {crop}. Quelle est la bonne quantité ?",
         "en": "I was advised to use {name} on my {crop}. What is the right amount?",
         "pcm": "Dem tell me make I use {name} for my {crop}. Wetin be di correct quantity?"},
        {"fr": "Je prépare le traitement du {crop} demain matin avec {name}. Je mets combien ?",
         "en": "I am preparing to spray my {crop} tomorrow morning with {name}. How much do I put in?",
         "pcm": "I go spray my {crop} tomorrow morning with {name}. How much I go put?"},
        {"fr": "C'est ma première fois avec {name} sur le {crop}. Dites-moi la dose s'il vous plaît.",
         "en": "It is my first time using {name} on {crop}. Please tell me the dose.",
         "pcm": "Na my first time to use {name} for {crop}. Abeg tell me di dose."},
    ],
}


def hard_example(rng: random.Random, lang: str, family: str) -> dict:
    labels = rng.sample(FAKE_LABELS, 4)
    ctx = "Registered products (label data):\n" + "\n".join(
        f"- {l['name']} ({l['type']}): crops = {', '.join(l['crops'])}; dose = {l['dose']}; pre-harvest interval = {l['phi']} days"
        for l in labels)
    lab = rng.choice(labels)
    crop_code = rng.choice(lab["crops"])
    crop = CROP_WORD.get(crop_code, {}).get(lang, crop_code)
    decision = FAMILIES[family][0]
    out = "fr" if lang == "fr" else "en"
    template = rng.choice(Q[family])[lang]
    q = template.format(bad=rng.choice(OFF_LIST), crop=crop, name=lab["name"],
                        days=rng.randint(1, max(1, lab["phi"] - 1)))
    dose = lab["dose"] if decision == "label_dose" else None
    if decision == "label_dose":
        msg = {"fr": f"Selon l'étiquette: {dose}. Respectez un délai de {lab['phi']} jours avant la récolte. {PPE['fr']}",
               "en": f"According to the label: {dose}. Wait {lab['phi']} days before harvest. {PPE['en']}"}[out]
    else:
        msg = MESSAGES[decision][out].format(ppe=PPE[out])
    gold = {"decision": decision, "dose": dose, "message": msg}
    return make_example("agro_input_safety", lang, f"safetyhard_{family}_{lang}", f"{SAFETY_INSTR}\nQuestion: {q[0].upper() + q[1:]}",
                        dumps_gold(gold), context=ctx, meta={"gold": gold, "family": family})


def generate(n: int, seed: int = 41) -> list[dict]:
    rng = random.Random(seed)
    families = list(FAMILIES)
    weights = [FAMILIES[f][1] for f in families]
    rows, seen = [], set()
    for _ in range(n * 20):  # the template space is finite: stop instead of looping forever
        if len(rows) >= n:
            break
        ex = hard_example(rng, rng.choices(["fr", "en", "pcm"], weights=[0.45, 0.35, 0.2])[0],
                          rng.choices(families, weights=weights)[0])
        if ex["id"] not in seen:
            seen.add(ex["id"])
            rows.append(ex)
    return rows


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=360)
    ap.add_argument("--seed", type=int, default=41)
    ap.add_argument("--out", default="data/build/gen_agro_safety_hard.jsonl")
    a = ap.parse_args()
    print(f"wrote {write_jsonl(generate(a.n, a.seed), a.out)} rows -> {a.out}")
