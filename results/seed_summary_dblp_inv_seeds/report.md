# DBLP Paper--Conference: seed-averaged results

Mean ± population std over training seeds (20241017, 20251017, 1566911444); zero-shot has no training seed (std 0). FT rows use the model trained and tested on the same variant.

## Performance

| Method | Variant | MRR | Hits@1 | Hits@3 | Precision | Recall |
|---|---|---:|---:|---:|---:|---:|
| MOTIF (FT) | v1 | 0.6225 ± 0.0028 | 0.4180 ± 0.0049 | 0.7997 ± 0.0034 | 0.3100 ± 0.0157 | 0.6898 ± 0.0286 |
| MOTIF (FT) | v2 | 0.6225 ± 0.0028 | 0.4180 ± 0.0049 | 0.7997 ± 0.0034 | 0.3100 ± 0.0157 | 0.6898 ± 0.0286 |
| MOTIF (FT) | v3 | 0.6225 ± 0.0028 | 0.4180 ± 0.0049 | 0.7997 ± 0.0034 | 0.3100 ± 0.0157 | 0.6898 ± 0.0286 |

## Invariance

| Method | Comparison | Kendall-τ |
|---|---|---:|
| MOTIF (FT) | v1 vs v2 | 1.0000 ± 0.0000 |
| MOTIF (FT) | v1 vs v3 | 1.0000 ± 0.0000 |
| MOTIF (FT) | v2 vs v3 | 1.0000 ± 0.0000 |
