| threshold | population | old | base quantile | recalibrated |
|---|---|---|---|---|
| `SKILL_THRESHOLD` | skill_vs_text | 0.55 | 92.2% | **0.60** |
| `proj_skill_floor` | skill_vs_text | 0.25 | 9.8% | **0.34** |
| `MATCH_THRESHOLD` | skill_vs_skill | 0.70 | 100.0% | **0.80** |
| `cert_skill_floor` | skill_vs_skill | 0.30 | 92.4% | **0.53** |
| `EDU_THRESHOLD` | edu_vs_text | 0.60 | 82.2% | **0.60** |
| `CONFIDENCE_THRESHOLD` | catanchor_vs_jd | 0.25 | 15.1% | **0.21** |
| `resp_anchor_gate` | respanchor_vs_text | 0.35 | 52.6% | **0.28** |
| `cert_qual_gate` | respanchor_vs_text | 0.42 | 76.2% | **0.34** |
| `proj_resp_gate` | respanchor_vs_text | 0.45 | 85.4% | **0.37** |
| `exp_pair_gate` | respanchor_vs_text | 0.50 | 94.2% | **0.42** |
| `exp_anchor_gate` | expanchor_vs_text | 0.30 | 50.3% | **0.26** |

| hard negative | base | fine-tuned |
|---|---|---|
| Java / JavaScript | 0.6766 | 0.7359 |
| R / Ruby | 0.4300 | 0.5755 |
| C# / C++ | 0.7393 | 0.7849 |
| AWS / Azure | 0.4871 | 0.6936 |
| Angular / React | 0.2825 | 0.5516 |
| MySQL / MongoDB | 0.4454 | 0.6372 |
| TypeScript / Java | 0.3833 | 0.5980 |
| PHP / Python | 0.5022 | 0.5839 |
