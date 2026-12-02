# DBLP Paper--Conference: seed-averaged results

Mean ± population std over training seeds (20241017, 20251017, 1566911444); zero-shot has no training seed (std 0). FT rows use the model trained and tested on the same variant.

## Performance

| Method | Variant | MRR | Hits@1 | Hits@3 | Precision | Recall |
|---|---|---:|---:|---:|---:|---:|
| MOTIF (FT) | v1 | 0.6208 ± 0.0027 | 0.4191 ± 0.0021 | 0.7943 ± 0.0072 | 0.3534 ± 0.0279 | 0.5686 ± 0.0751 |
| MOTIF (FT) | v2 | 0.6208 ± 0.0027 | 0.4191 ± 0.0021 | 0.7943 ± 0.0072 | 0.3534 ± 0.0279 | 0.5686 ± 0.0751 |
| MOTIF (FT) | v3 | 0.6208 ± 0.0027 | 0.4191 ± 0.0021 | 0.7943 ± 0.0072 | 0.3534 ± 0.0279 | 0.5686 ± 0.0751 |

## Invariance

| Method | Comparison | Kendall-τ |
|---|---|---:|
| MOTIF (FT) | v1 vs v2 | 1.0000 ± 0.0000 |
| MOTIF (FT) | v1 vs v3 | 1.0000 ± 0.0000 |
| MOTIF (FT) | v2 vs v3 | 1.0000 ± 0.0000 |
