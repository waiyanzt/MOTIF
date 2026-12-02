# IMDb Movie--Year: seed-averaged results

Mean ± population std over training seeds (20241017, 20251017, 1566911444); zero-shot has no training seed (std 0). FT rows use the model trained and tested on the same variant.

## Performance

| Method | Variant | MRR | Hits@1 | Hits@3 | Precision | Recall |
|---|---|---:|---:|---:|---:|---:|
| MOTIF (FT) | v1 | 0.2413 ± 0.0062 | 0.1075 ± 0.0054 | 0.2226 ± 0.0049 | 0.0523 ± 0.0009 | 0.8681 ± 0.0981 |
| MOTIF (FT) | v2 | 0.2413 ± 0.0062 | 0.1075 ± 0.0054 | 0.2226 ± 0.0049 | 0.0523 ± 0.0009 | 0.8681 ± 0.0981 |
| MOTIF (FT) | v3 | 0.2413 ± 0.0062 | 0.1075 ± 0.0054 | 0.2226 ± 0.0049 | 0.0523 ± 0.0009 | 0.8681 ± 0.0981 |
| MOTIF (FT) | v4 | 0.2413 ± 0.0062 | 0.1075 ± 0.0054 | 0.2226 ± 0.0049 | 0.0523 ± 0.0009 | 0.8681 ± 0.0981 |

## Invariance

| Method | Comparison | Kendall-τ |
|---|---|---:|
| MOTIF (FT) | v1 vs v2 | 1.0000 ± 0.0000 |
| MOTIF (FT) | v1 vs v3 | 1.0000 ± 0.0000 |
| MOTIF (FT) | v1 vs v4 | 1.0000 ± 0.0000 |
| MOTIF (FT) | v2 vs v3 | 1.0000 ± 0.0000 |
| MOTIF (FT) | v2 vs v4 | 1.0000 ± 0.0000 |
| MOTIF (FT) | v3 vs v4 | 1.0000 ± 0.0000 |
