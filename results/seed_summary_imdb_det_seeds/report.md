# IMDb Movie--Year: seed-averaged results

Mean ± population std over training seeds (20241017, 20251017, 1566911444); zero-shot has no training seed (std 0). FT rows use the model trained and tested on the same variant.

## Performance

| Method | Variant | MRR | Hits@1 | Hits@3 | Precision | Recall |
|---|---|---:|---:|---:|---:|---:|
| MOTIF (FT) | v1 | 0.2179 ± 0.0253 | 0.0879 ± 0.0147 | 0.1906 ± 0.0392 | 0.3727 ± 0.4435 | 0.2462 ± 0.1724 |
| MOTIF (FT) | v2 | 0.1935 ± 0.0053 | 0.0715 ± 0.0110 | 0.1635 ± 0.0025 | 0.3767 ± 0.4408 | 0.0372 ± 0.0275 |
| MOTIF (FT) | v3 | 0.2054 ± 0.0057 | 0.0775 ± 0.0069 | 0.1755 ± 0.0072 | 0.0513 ± 0.0021 | 0.6123 ± 0.4267 |
| MOTIF (FT) | v4 | 0.2229 ± 0.0044 | 0.0967 ± 0.0044 | 0.2018 ± 0.0065 | 0.0547 ± 0.0036 | 0.5228 ± 0.3375 |

## Invariance

| Method | Comparison | Kendall-τ |
|---|---|---:|
| MOTIF (FT) | v1 vs v2 | 0.2261 ± 0.3172 |
| MOTIF (FT) | v1 vs v3 | 0.2559 ± 0.3062 |
| MOTIF (FT) | v1 vs v4 | 0.3078 ± 0.1713 |
| MOTIF (FT) | v2 vs v3 | 0.4160 ± 0.1204 |
| MOTIF (FT) | v2 vs v4 | 0.2965 ± 0.2823 |
| MOTIF (FT) | v3 vs v4 | 0.2584 ± 0.2115 |
