# NEMA-Agro: submission pack

## Results

| Task | Metric | n | Base | Base 3shot | Adapted | Gain vs base (points) |
| --- | --- | --- | --- | --- | --- | --- |
| agro_listing_extract | field accuracy | 30 | 78.9% | 84.7% | 97.5% | +18.6 |
| agro_unit_price | all numbers right | 15 | 13.3% | 33.3% | 93.3% | +80.0 |
| agro_coop_ledger | member totals right | 15 | 40.0% | 0.0% | 93.3% | +53.3 |
| agro_trace_record | field accuracy | 30 | 73.7% | 87.7% | 100.0% | +26.3 |
| agro_symptom_triage | right problem | 15 | 100.0% | 93.3% | 100.0% | +0.0 |
| agro_input_safety | right safety decision | 15 | 66.7% | 66.7% | 100.0% | +33.3 |
| **Overall (mean of task metrics)** | | | **62.1%** | **61.0%** | **97.4%** | **+35.3** (+57% relative) |

- Kaggle notebook (public): https://www.kaggle.com/code/patriciatchuinteu/nema-agro-eval
- Benchmark time: 84 minutes on 2 x Tesla T4, 15 examples per task and split
- AutoScientist win rate: 90%

## Public links

- hf_model: https://huggingface.co/ngounou-tp/nema-agro-lora
- hf_dataset: https://huggingface.co/datasets/ngounou-tp/nema-agro-dataset
- kaggle_model: https://www.kaggle.com/models/patriciatchuinteu/nema-agro
- kaggle_dataset: https://www.kaggle.com/datasets/patriciatchuinteu/nema-agro-dataset
- kaggle_notebook: https://www.kaggle.com/code/patriciatchuinteu/nema-agro-eval
- github: https://github.com/ngounou-tp/nema-agro-adaptive
- Live demo: https://huggingface.co/spaces/ngounou-tp/nema-agro-demo (runs on request)

## Striking pair

Task `agro_listing_extract`, language `pcm`

```text
Message date: 2026-03-16
Message: yams dey for Mundemba, 100 kg, 100000 frs for everything, fresh fresh. E go ready tumoro. WhatsApp 671 59 00 38
```

Base:

```
{
  "intent": "sell",
  "product": "yam",
  "quantity": "100",
  "unit": "bag_100kg",
  "quantity_kg": "10000",
  "price": "100000",
  "price_basis": "total",
  "currency": "frs",
  "location": "Mundemba",
  "available_from": "2026-03-16",
  "quality": "fresh",
  "contact": "671 59 00 38"
}
```

Adapted:

```
useRalative

useRalative

{"available_from": "2026-03-17", "contact": "671590038", "currency": "XAF", "intent": "sell", "location": "Mundemba", "price": 100000, "price_basis": "total", "product": "yam", "quality": "fresh", "quantity": 100, "quantity_kg": 100, "unit": "kg"}useRalative
```
