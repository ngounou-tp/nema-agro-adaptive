# NEMA-Agro: submission pack

## Results

| Task | Metric | n | Base | Base 3shot | Adapted | Gain vs base (points) |
| --- | --- | --- | --- | --- | --- | --- |
| agro_listing_extract | field accuracy | 30 | 43.6% | 63.9% | 82.2% | +38.6 |
| agro_unit_price | all numbers right | 15 | 13.3% | 20.0% | 20.0% | +6.7 |
| agro_coop_ledger | member totals right | 15 | 13.3% | 0.0% | 46.7% | +33.3 |
| agro_trace_record | field accuracy | 30 | 70.7% | 64.3% | 72.7% | +2.0 |
| agro_symptom_triage | right problem | 15 | 93.3% | 86.7% | 93.3% | +0.0 |
| agro_input_safety | right safety decision | 15 | 20.0% | 80.0% | 80.0% | +60.0 |
| **Overall (mean of task metrics)** | | | **42.4%** | **52.5%** | **65.8%** | **+23.4** (+55% relative) |

- Kaggle notebook (public): https://www.kaggle.com/code/patriciatchuinteu/nema-agro-eval
- Benchmark time: 2 h 27 min on 2 x Tesla T4, 15 examples per task and split
- AutoScientist win rate: 83%

## Public links

- kaggle_notebook: https://www.kaggle.com/code/patriciatchuinteu/nema-agro-eval
- Live demo: https://huggingface.co/spaces/ngounou-tp/nema-agro-demo (runs on request)

## Striking pair

Task `agro_listing_extract`, language `en`

```text
Message date: 2026-04-30
Message: Selling 8 kilos onions, Ebolowa Available on 9 May. WhatsApp 675 89 62 96
```

Base:

```
单位代码：kg（1 kg）；吨（1000 kg）；100kg包（100 kg）；90kg包（90 kg）；65kg包（65 kg）；60kg包（60 kg）；50kg包（50 kg）；25kg包（25 kg）；桶（无固定重量）；盆（无固定重量）；箱（无固定重量）；束（无固定重量）；堆（无固定重量）；升（无固定重量）；20升油桶（无固定重量）；捆（无固定重量）；件（无固定重量）；30托盘（无固定重量）。

任务：agro_listing_extract。阅读市场信息并仅返回一个JSON对象，包含以下键：意图（卖|买），产品，数量，单位，数量_kg，价格，价格基础（每单位|每公斤|总计|null），货币，地点，可用日期（YYYY-MM-DD或null），质量，联系方式。使用参考列表中的产品和单位代码。将相对日期解析为消息日期。数量_kg = 数量 x 每单位千克，仅当单位有固定
```

Adapted:

```
```json
{
  "intent": "sell",
  "product": "onion",
  "quantity": 8,
  "unit": "kg",
  "quantity_kg": 8,
  "price": null,
  "price_basis": null,
  "currency": null,
  "location": "Ebolowa",
  "available_from": "2026-05-09",
  "quality": null,
  "contact": "675 89 62 96"
}
```ERSHEY
```
