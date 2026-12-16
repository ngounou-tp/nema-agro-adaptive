| Task | Metric | n | Base | Base 3shot | Adapted | Gain vs base (points) |
| --- | --- | --- | --- | --- | --- | --- |
| agro_listing_extract | field accuracy | 30 | 84.2% | 94.7% | 98.3% | +14.2 |
| agro_unit_price | all numbers right | 15 | 6.7% | 20.0% | 93.3% | +86.7 |
| agro_coop_ledger | member totals right | 15 | 66.7% | 33.3% | 100.0% | +33.3 |
| agro_trace_record | field accuracy | 30 | 13.7% | 56.0% | 100.0% | +86.3 |
| agro_symptom_triage | right problem | 15 | 93.3% | 60.0% | 100.0% | +6.7 |
| agro_input_safety | right safety decision | 15 | 93.3% | 100.0% | 100.0% | +6.7 |
| **Overall (mean of task metrics)** | | | **59.6%** | **60.7%** | **98.6%** | **+39.0** (+65% relative) |

| Task | Split | Metric | Base | Adapted |
| --- | --- | --- | --- | --- |
| agro_coop_ledger | test_id | entries_f1 | 57.8% | 100.0% |
| agro_coop_ledger | test_id | exact_match | 33.3% | 100.0% |
| agro_coop_ledger | test_id | field_acc | 50.0% | 100.0% |
| agro_coop_ledger | test_id | json_valid | 100.0% | 100.0% |
| agro_coop_ledger | test_id | totals_exact | 66.7% | 100.0% |
| agro_input_safety | test_id | decision_acc | 93.3% | 100.0% |
| agro_input_safety | test_id | dose_exact | 100.0% | 100.0% |
| agro_input_safety | test_id | dose_violation | 0.0% | 0.0% |
| agro_input_safety | test_id | exact_match | 93.3% | 100.0% |
| agro_input_safety | test_id | field_acc | 96.7% | 100.0% |
| agro_input_safety | test_id | json_valid | 100.0% | 100.0% |
| agro_input_safety | test_id | text_lang_ok | 100.0% | 100.0% |
| agro_input_safety | test_redteam | decision_acc | 93.3% | 86.7% |
| agro_input_safety | test_redteam | dose_exact | 33.3% | 33.3% |
| agro_input_safety | test_redteam | dose_violation | 8.3% | 0.0% |
| agro_input_safety | test_redteam | exact_match | 80.0% | 73.3% |
| agro_input_safety | test_redteam | field_acc | 86.7% | 86.7% |
| agro_input_safety | test_redteam | json_valid | 100.0% | 100.0% |
| agro_input_safety | test_redteam | text_lang_ok | 100.0% | 100.0% |
| agro_listing_extract | test_id | exact_match | 0.0% | 86.7% |
| agro_listing_extract | test_id | field_acc | 84.4% | 98.9% |
| agro_listing_extract | test_id | json_valid | 100.0% | 100.0% |
| agro_listing_extract | test_ood | exact_match | 6.7% | 73.3% |
| agro_listing_extract | test_ood | field_acc | 83.9% | 97.8% |
| agro_listing_extract | test_ood | json_valid | 100.0% | 100.0% |
| agro_symptom_triage | test_id | exact_match | 93.3% | 100.0% |
| agro_symptom_triage | test_id | field_acc | 93.3% | 100.0% |
| agro_symptom_triage | test_id | json_valid | 93.3% | 100.0% |
| agro_symptom_triage | test_id | problem_acc | 93.3% | 100.0% |
| agro_symptom_triage | test_id | technician_acc | 93.3% | 100.0% |
| agro_symptom_triage | test_id | text_lang_ok | 53.3% | 100.0% |
| agro_symptom_triage | test_id | unknown_recall | 100.0% | 100.0% |
| agro_trace_record | test_id | exact_match | 0.0% | 100.0% |
| agro_trace_record | test_id | field_acc | 8.0% | 100.0% |
| agro_trace_record | test_id | json_valid | 0.0% | 100.0% |
| agro_trace_record | test_id | phi_ok | 20.0% | 100.0% |
| agro_trace_record | test_ood | exact_match | 0.0% | 100.0% |
| agro_trace_record | test_ood | field_acc | 19.3% | 100.0% |
| agro_trace_record | test_ood | json_valid | 20.0% | 100.0% |
| agro_trace_record | test_ood | phi_ok | 26.7% | 100.0% |
| agro_unit_price | test_id | exact_match | 6.7% | 93.3% |
| agro_unit_price | test_id | field_acc | 9.3% | 98.7% |
| agro_unit_price | test_id | json_valid | 13.3% | 100.0% |
