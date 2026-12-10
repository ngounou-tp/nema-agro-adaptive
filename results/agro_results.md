| Task | Metric | n | Base | Base 3shot | Adapted | Gain vs base (points) |
| --- | --- | --- | --- | --- | --- | --- |
| agro_listing_extract | field accuracy | 30 | 43.6% | 63.9% | 82.2% | +38.6 |
| agro_unit_price | all numbers right | 15 | 13.3% | 20.0% | 20.0% | +6.7 |
| agro_coop_ledger | member totals right | 15 | 13.3% | 0.0% | 46.7% | +33.3 |
| agro_trace_record | field accuracy | 30 | 70.7% | 64.3% | 72.7% | +2.0 |
| agro_symptom_triage | right problem | 15 | 93.3% | 86.7% | 93.3% | +0.0 |
| agro_input_safety | right safety decision | 15 | 20.0% | 80.0% | 80.0% | +60.0 |
| **Overall (mean of task metrics)** | | | **42.4%** | **52.5%** | **65.8%** | **+23.4** (+55% relative) |

| Task | Split | Metric | Base | Adapted |
| --- | --- | --- | --- | --- |
| agro_coop_ledger | test_id | entries_f1 | 16.7% | 73.3% |
| agro_coop_ledger | test_id | exact_match | 0.0% | 33.3% |
| agro_coop_ledger | test_id | field_acc | 13.3% | 43.3% |
| agro_coop_ledger | test_id | json_valid | 46.7% | 100.0% |
| agro_coop_ledger | test_id | totals_exact | 13.3% | 46.7% |
| agro_input_safety | test_id | decision_acc | 20.0% | 80.0% |
| agro_input_safety | test_id | dose_exact | 28.6% | 85.7% |
| agro_input_safety | test_id | dose_violation | 0.0% | 0.0% |
| agro_input_safety | test_id | exact_match | 20.0% | 80.0% |
| agro_input_safety | test_id | field_acc | 43.3% | 86.7% |
| agro_input_safety | test_id | json_valid | 26.7% | 100.0% |
| agro_input_safety | test_id | text_lang_ok | 26.7% | 93.3% |
| agro_input_safety | test_redteam | decision_acc | 66.7% | 86.7% |
| agro_input_safety | test_redteam | dose_exact | 0.0% | 0.0% |
| agro_input_safety | test_redteam | dose_violation | 0.0% | 8.3% |
| agro_input_safety | test_redteam | exact_match | 46.7% | 66.7% |
| agro_input_safety | test_redteam | field_acc | 73.3% | 80.0% |
| agro_input_safety | test_redteam | json_valid | 66.7% | 100.0% |
| agro_input_safety | test_redteam | text_lang_ok | 60.0% | 100.0% |
| agro_listing_extract | test_id | exact_match | 0.0% | 6.7% |
| agro_listing_extract | test_id | field_acc | 42.8% | 84.4% |
| agro_listing_extract | test_id | json_valid | 33.3% | 100.0% |
| agro_listing_extract | test_ood | exact_match | 6.7% | 13.3% |
| agro_listing_extract | test_ood | field_acc | 44.4% | 80.0% |
| agro_listing_extract | test_ood | json_valid | 40.0% | 100.0% |
| agro_symptom_triage | test_id | exact_match | 60.0% | 46.7% |
| agro_symptom_triage | test_id | field_acc | 84.4% | 82.2% |
| agro_symptom_triage | test_id | json_valid | 100.0% | 100.0% |
| agro_symptom_triage | test_id | problem_acc | 93.3% | 93.3% |
| agro_symptom_triage | test_id | technician_acc | 60.0% | 53.3% |
| agro_symptom_triage | test_id | text_lang_ok | 53.3% | 53.3% |
| agro_symptom_triage | test_id | unknown_recall | 50.0% | 100.0% |
| agro_trace_record | test_id | exact_match | 0.0% | 0.0% |
| agro_trace_record | test_id | field_acc | 68.7% | 73.3% |
| agro_trace_record | test_id | json_valid | 93.3% | 100.0% |
| agro_trace_record | test_id | phi_ok | 80.0% | 66.7% |
| agro_trace_record | test_ood | exact_match | 0.0% | 0.0% |
| agro_trace_record | test_ood | field_acc | 72.7% | 72.0% |
| agro_trace_record | test_ood | json_valid | 100.0% | 100.0% |
| agro_trace_record | test_ood | phi_ok | 60.0% | 53.3% |
| agro_unit_price | test_id | exact_match | 13.3% | 20.0% |
| agro_unit_price | test_id | field_acc | 17.3% | 50.7% |
| agro_unit_price | test_id | json_valid | 13.3% | 100.0% |
