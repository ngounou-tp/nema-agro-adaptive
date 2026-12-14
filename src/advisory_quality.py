"""Quality rules for the free-text ("advisory") training rows: farm advice for Cameroon, short, plain, safe.

The structured tasks are checked against their JSON keys (src/previous_data.py). Advisory rows have no fixed answer, so
they are checked here against the rules of configs/advisory_prompt_agro.txt. The first augmented dataset showed why:
85% of its rows were advisory, and many were off-topic (Indian tax invoices, chemistry, accounting audits), with
essay-length answers. A row is kept only when problem() returns None.

    problem(row)          why a row cannot be trained on, or None
    topic_of(text)        which of the seven advisory topics a row is about (for the charts), or "other"
    language_mix(rows)    share of each language among rows
"""
from __future__ import annotations

import re
from collections import Counter

MAX_CHARS = 1200  # the prompt asks for ~600; twice that leaves room for five bullet points in French

FARM = re.compile(
    r"\b(farm\w*|crop\w*|soil|sol|harvest\w*|r[ée]colt\w*|plant\w*|seed\w*|semence\w*|sem(er|is)|sow\w*|field|champ\w*|"
    r"agri\w*|agro\w*|cocoa|cacao|coffee|caf[ée]|maize|ma[iï]s|corn|cassava|manioc|plantain|banan\w*|tomat\w*|pepper|"
    r"piment|groundnut\w*|arachide\w*|beans?|haricot\w*|potato\w*|pomme de terre|cocoyam|macabo|yams?|igname\w*|"
    r"onions?|oignon\w*|rice|riz|soy\w*|soja|egusi|oil palm|palmier\w*|compost\w*|manure|fumier|weed\w*|d[ée]sherb\w*|"
    r"pests?|ravageur\w*|diseases?|maladie\w*|fungicide\w*|insecticide\w*|herbicide\w*|pesticide\w*|GIC|co-?op\w*|"
    r"coop[ée]rative\w*|livestock|[ée]levage|poultry|volaille\w*|garri|gari|fufu|drying|s[ée]chage|storage|stockage|"
    r"buyers?|acheteur\w*|bayam|market|march[ée]|weevil\w*|charan[çc]on\w*|aflatoxin\w*|ferment\w*|rainy season|"
    r"saison des pluies|extension officer|technicien\w*)\b", re.I)

# Countries outside Central/West Africa (the scope of the prompt): advice for their seasons, laws or markets is wrong
# for a Cameroonian farmer. Neighbours (Nigeria, Chad, Gabon, Congo, CAR, Equatorial Guinea, Ghana...) stay allowed.
# (farm words that look like countries are left out: "Sudano-Sahelian" zone, turkey chicks, Mexican sunflower)
FOREIGN = (r"India|Indian|Argentin\w*|Brazil\w*|Mexico|Philippines?|Pakistan\w*|Bangladesh\w*|Vietnam\w*|Indonesia\w*|"
           r"Australia\w*|China|Chinese|Japan\w*|Korea\w*|Thailand|Cambodia|Myanmar|Nepal\w*|Sri Lanka\w*|Afghan\w*|"
           r"Iran\w*|Iraq\w*|Syria\w*|T[üu]rkiye|Yemen\w*|Saudi\w*|Azerbaijan\w*|Tajikistan\w*|Uzbekistan\w*|"
           r"Kazakhstan\w*|Kyrgyz\w*|Uganda\w*|Kenya\w*|Tanzania\w*|Ethiopia\w*|Rwanda\w*|Burundi\w*|Somalia\w*|"
           r"Sudan(?!o)\w*|Egypt\w*|"
           r"Algeria\w*|Morocc\w*|Tunisia\w*|Libya\w*|South Africa\w*|Zimbabwe\w*|Zambia\w*|Malawi\w*|Mozambi\w*|"
           r"Madagascar|Angola\w*|Namibia\w*|Botswana|Peru\w*|Bolivia\w*|Ecuador\w*|Colombia\w*|Venezuela\w*|Chile\w*|"
           r"Guatemala\w*|Honduras|Nicaragua\w*|Haiti\w*|United States|USA|Canad\w*|Ukrain\w*|Russia\w*")
OFF_TOPIC = re.compile(
    rf"\b(GSTIN|GST|HSN|rupees?|INR|Aadhaar|Public Distribution System|PDS|{FOREIGN}|SQL|Python|JavaScript|"
    r"algorithm\w*|perchlorate|cobalt|crypto\w*|bitcoin|stock market|debt deflation)\b|₹")

# Required only for rows retrieved from a general pool (the first augmented dataset): they must place themselves in
# Cameroon or its region. Rows written for this project rarely name the country ("my cocoa pods are black"), so the
# rule is not applied to them.
REGION = re.compile(
    r"\b(Cameroon\w*|Cameroun\w*|Kamerun|Douala|Yaound[ée]|Bafoussam|Bamenda|Buea|Kumba|Garoua|Maroua|Ngaound[ée]r[ée]|"
    r"Bertoua|Ebolowa|Foumbot|Dschang|Kribi|Mbalmayo|Limb[ée]|Nkongsamba|Bafang|Mbouda|Sangm[ée]lima|Adamawa|Adamaoua|"
    r"Nigeria\w*|Chad|Tchad|Gabon\w*|Congo\w*|Central African|Centrafrique|Equatorial Guinea|Guin[ée]e [ée]quatoriale|"
    r"Ghana\w*|C[ôo]te d.Ivoire|Ivory Coast|Senegal\w*|S[ée]n[ée]gal|Togo\w*|Benin\w*|B[ée]nin|Burkina|Mali|Niger|"
    r"West Africa\w*|Central Africa\w*|Afrique centrale|Afrique de l.Ouest|XAF|FCFA|CFA|GIC|bayam[- ]sellam)\b", re.I)

IMAGE = re.compile(r"\.(jpe?g|png|gif|tiff?)\b|\b(uploaded|attached|provided|joint[es]?)\s+(image|photo|picture|file|"
                   r"specimen|fichier)\b|\bspecimen file\b|\bimage provided\b", re.I)

MARKUP = re.compile(r"^\s*(#{1,6}\s|\|.*\||```)|\*\*|</?(tool_call|think|answer|function)\b", re.M)

CHEMICAL = re.compile(
    r"\b(pesticides?|herbicides?|insecticides?|fungicides?|nematicides?|NPK|ur[ée]e?a?|engrais chimiques?|"
    r"chemical fertili[sz]ers?|fertili[sz]ers?|engrais|produits? phytosanitaires?|spray\w*|pulv[ée]ris\w*|"
    r"bouillie bordelaise|Bordeaux mixture|mancozeb|glyphosate|round-?up|gramoxone|paraquat|atrazine|ridomil|"
    r"metalaxyl|cyperm[ée]thrine?|lambda-?cyhalothrine?|chlorpyri?phos|imidaclopride?|endosulfan|carbofuran|"
    r"oxychlorure de cuivre|copper (?:oxychloride|sulph?fate|hydroxide)|sulfate de cuivre)\b", re.I)
# <amount> <measure> [of <product>] per <volume or area>: "100 mL per 15 L", "200 kg de NPK par hectare",
# "2 tablespoons of insecticide in 15 litres", "2 bouchons dans 15 litres". A seed rate or a compost amount matches too,
# so it only counts as a dose next to a chemical word (CHEMICAL).
MEASURE = (r"ml|cl|l|litres?|liters?|g|kg|grammes?|grams?|sachets?|bouchons?|caps?|capfuls?|sacs?|bags?|"
           r"tablespoons?|teaspoons?|spoons?|cuill[èe]res?(?: [àa] (?:soupe|caf[ée]))?|poign[ée]es?|handfuls?|"
           r"cups?|verres?|bo[iî]tes?|tins?")
DOSE = re.compile(rf"\b\d+(?:[.,]\d+)?\s?(?:{MEASURE})(?:\s+(?:of|de|d'|du|des)\s*[\w'’ -]{{1,30}}?)?\s*"
                  r"(?:per|par|pour|/|in|into|dans|for)\s*(?:\d+(?:[.,]\d+)?\s?)?(?:l|litres?|liters?|ha|hectares?|"
                  r"pulv[ée]risateurs?|sprayers?|m2|m²)\b", re.I)

TOPICS = {
    "growing practice": r"plant(ing|ed)?|sow\w*|sem(er|is)|spacing|[ée]cartement|vari[ée]t\w*|weed\w*|d[ée]sherb\w*|"
                        r"compost|manure|fumier|intercrop\w*|association|land preparation|labour|nursery|p[ée]pini[èe]re",
    "pests and diseases": r"pests?|ravageur\w*|diseases?|maladie\w*|insect\w*|worms?|chenille\w*|rot\w*|pourri\w*|"
                          r"black pod|wilt\w*|fl[ée]tri\w*|mildew|mildiou|rust|rouille|virus|mosa[iï]c",
    "post-harvest": r"dry(ing)?|s[ée]ch\w*|ferment\w*|storage|stock\w*|weevil\w*|charan[çc]on\w*|mould\w*|moisissure\w*|"
                    r"aflatoxin\w*|garri|gari|fufu|b[âa]ton|process\w*|transform\w*|packag\w*|emballage",
    "selling": r"sell\w*|vend\w*|price\w*|prix|market\w*|march[ée]\w*|buyer\w*|acheteur\w*|contract\w*|contrat\w*|"
               r"scale\w*|balance|grade\w*|qualit[ée]",
    "cooperative management": r"\bGIC\b|co-?op\w*|coop[ée]rative\w*|members?|membres?|contribution\w*|cotisation\w*|"
                              r"deliver\w*|livraison\w*|record\w*|registre\w*|traceab\w*|tra[çc]abilit[ée]",
    "residues": r"husk\w*|cabosse\w*|peel\w*|[ée]pluchure\w*|pelure\w*|pulp\w*|pulpe\w*|residue\w*|r[ée]sidu\w*|"
                r"biogas|biogaz|animal feed|aliment\w* (pour|du) b[ée]tail|soap|savon",
    "climate risk": r"late rains?|dry spells?|drought|s[ée]cheresse|flood\w*|inondation\w*|climat\w*|retard des pluies|"
                    r"poches? de s[ée]cheresse|diversif\w*|seed saving|garder (les|des) semences",
}
_TOPIC_RE = {k: re.compile(rf"\b({v})\b", re.I) for k, v in TOPICS.items()}


def _doses(text: str) -> set[str]:
    return {re.sub(r"\s+", "", m.group(0).lower()) for m in DOSE.finditer(text)}


def problem(row: dict, max_chars: int = MAX_CHARS, require_region: bool = False) -> str | None:
    """Why this advisory row cannot be trained on, or None. The checks are cheap and run on every row.
    require_region: the row comes from a general pool and must name Cameroon or its region (see REGION)."""
    prompt, completion = (row.get("prompt") or "").strip(), (row.get("completion") or "").strip()
    text = f"{prompt}\n{completion}"
    if not (prompt and completion):
        return "empty"
    if prompt.startswith("Task:"):
        return "task_prefix"  # the structured tasks own the "Task:" form; a free-text row must not imitate it
    if len(completion) > max_chars:
        return "too_long"
    if completion[:1] in "{[" or MARKUP.search(completion):
        return "markup"
    if IMAGE.search(prompt):
        return "needs_an_image"  # the model reads text only: a row about an attached photo teaches it to pretend
    if OFF_TOPIC.search(text):
        return "off_topic"
    if not FARM.search(text):
        return "not_about_farming"
    if require_region and not REGION.search(text):
        return "not_about_cameroon"
    if CHEMICAL.search(completion):
        # a dose is allowed only when it is copied from label text the user pasted in the prompt
        if _doses(completion) - _doses(prompt):
            return "chemical_dose"
    return None


def topic_of(text: str) -> str:
    """The advisory topic with the most keyword hits (keyword match, not a classifier); 'other' when none."""
    hits = {k: len(r.findall(text)) for k, r in _TOPIC_RE.items()}
    best = max(hits, key=hits.get)
    return best if hits[best] else "other"


def language_mix(rows) -> dict[str, float]:
    counts = Counter(r.get("lang") or "unlabelled" for r in rows)
    total = sum(counts.values()) or 1
    return {k: v / total for k, v in sorted(counts.items())}
