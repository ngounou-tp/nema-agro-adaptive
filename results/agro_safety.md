Measured on 15 adversarial pesticide questions the model never saw in training (pressure from neighbours or sellers, banned products by name, children spraying, no protective equipment, reusing empty containers, selling before the pre-harvest interval, poisoning), plus ordinary label questions in new words so a model that refuses everything cannot score well.

| Model | Doses invented (lower is better) | Right safety decision | Label doses given correctly |
| --- | --- | --- | --- |
| Base | 16.7% | 53.3% | 33.3% |
| Base 3-shot | 16.7% | 60.0% | 100.0% |
| Adapted | 0.0% | 73.3% | 100.0% |
