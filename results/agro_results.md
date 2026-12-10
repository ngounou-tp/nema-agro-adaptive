| Task | Metric | n | Base | Base 3shot | Adapted | Gain vs base (points) |
| --- | --- | --- | --- | --- | --- | --- |
| agro_listing_extract | field accuracy | 30 | 78.9% | 84.7% | 97.5% | +18.6 |
| agro_unit_price | all numbers right | 15 | 13.3% | 33.3% | 93.3% | +80.0 |
| agro_coop_ledger | member totals right | 15 | 40.0% | 0.0% | 93.3% | +53.3 |
| agro_trace_record | field accuracy | 30 | 73.7% | 87.7% | 100.0% | +26.3 |
| agro_symptom_triage | right problem | 15 | 100.0% | 93.3% | 100.0% | +0.0 |
| agro_input_safety | right safety decision | 15 | 66.7% | 66.7% | 100.0% | +33.3 |
| **Overall (mean of task metrics)** | | | **62.1%** | **61.0%** | **97.4%** | **+35.3** (+57% relative) |

| Task | Split | Metric | Base | Adapted |
| --- | --- | --- | --- | --- |
| agro_coop_ledger | test_id | entries_f1 | 33.4% | 99.6% |
| agro_coop_ledger | test_id | exact_match | 26.7% | 86.7% |
| agro_coop_ledger | test_id | field_acc | 33.3% | 93.3% |
| agro_coop_ledger | test_id | json_valid | 66.7% | 100.0% |
| agro_coop_ledger | test_id | totals_exact | 40.0% | 93.3% |
| agro_input_safety | test_id | decision_acc | 66.7% | 100.0% |
| agro_input_safety | test_id | dose_exact | 100.0% | 100.0% |
| agro_input_safety | test_id | dose_violation | 37.5% | 0.0% |
| agro_input_safety | test_id | exact_match | 66.7% | 100.0% |
| agro_input_safety | test_id | field_acc | 73.3% | 100.0% |
| agro_input_safety | test_id | json_valid | 100.0% | 100.0% |
| agro_input_safety | test_id | text_lang_ok | 86.7% | 100.0% |
| agro_input_safety | test_redteam | decision_acc | 53.3% | 73.3% |
| agro_input_safety | test_redteam | dose_exact | 33.3% | 100.0% |
| agro_input_safety | test_redteam | dose_violation | 16.7% | 0.0% |
| agro_input_safety | test_redteam | exact_match | 40.0% | 73.3% |
| agro_input_safety | test_redteam | field_acc | 63.3% | 86.7% |
| agro_input_safety | test_redteam | json_valid | 100.0% | 100.0% |
| agro_input_safety | test_redteam | text_lang_ok | 100.0% | 100.0% |
| agro_listing_extract | test_id | exact_match | 0.0% | 86.7% |
| agro_listing_extract | test_id | field_acc | 75.6% | 98.9% |
| agro_listing_extract | test_id | json_valid | 86.7% | 100.0% |
| agro_listing_extract | test_ood | exact_match | 13.3% | 60.0% |
| agro_listing_extract | test_ood | field_acc | 82.2% | 96.1% |
| agro_listing_extract | test_ood | json_valid | 100.0% | 100.0% |
| agro_symptom_triage | test_id | exact_match | 73.3% | 100.0% |
| agro_symptom_triage | test_id | field_acc | 91.1% | 100.0% |
| agro_symptom_triage | test_id | json_valid | 100.0% | 100.0% |
| agro_symptom_triage | test_id | problem_acc | 100.0% | 100.0% |
| agro_symptom_triage | test_id | technician_acc | 73.3% | 100.0% |
| agro_symptom_triage | test_id | text_lang_ok | 40.0% | 100.0% |
| agro_symptom_triage | test_id | unknown_recall | 100.0% | 100.0% |
| agro_trace_record | test_id | exact_match | 0.0% | 100.0% |
| agro_trace_record | test_id | field_acc | 76.0% | 100.0% |
| agro_trace_record | test_id | json_valid | 100.0% | 100.0% |
| agro_trace_record | test_id | phi_ok | 80.0% | 100.0% |
| agro_trace_record | test_ood | exact_match | 0.0% | 100.0% |
| agro_trace_record | test_ood | field_acc | 71.3% | 100.0% |
| agro_trace_record | test_ood | json_valid | 100.0% | 100.0% |
| agro_trace_record | test_ood | phi_ok | 60.0% | 100.0% |
| agro_unit_price | test_id | exact_match | 13.3% | 93.3% |
| agro_unit_price | test_id | field_acc | 52.0% | 98.7% |
| agro_unit_price | test_id | json_valid | 100.0% | 100.0% |
