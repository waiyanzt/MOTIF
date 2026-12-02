# DBLP Paper--Conference: seed-averaged results

Mean ± population std over training seeds (20241017, 20251017, 1566911444); zero-shot has no training seed (std 0). FT rows use the model trained and tested on the same variant.

## Performance

| Method | Variant | MRR | Hits@1 | Hits@3 | Precision | Recall |
|---|---|---:|---:|---:|---:|---:|
| MOTIF (FT) | v1 | 0.6039 ± 0.0047 | 0.4040 ± 0.0066 | 0.7638 ± 0.0063 | 0.2612 ± 0.0383 | 0.7338 ± 0.0803 |
| MOTIF (FT) | v2 | 0.6033 ± 0.0004 | 0.4049 ± 0.0012 | 0.7602 ± 0.0005 | 0.2675 ± 0.0052 | 0.7129 ± 0.0296 |
| MOTIF (FT) | v3 | 0.6224 ± 0.0006 | 0.4176 ± 0.0026 | 0.8001 ± 0.0031 | 0.3504 ± 0.0341 | 0.5839 ± 0.0749 |

## Invariance

| Method | Comparison | Kendall-τ |
|---|---|---:|
| MOTIF (FT) | v1 vs v2 | 0.8767 ± 0.0116 |
| MOTIF (FT) | v1 vs v3 | 0.8123 ± 0.0231 |
| MOTIF (FT) | v2 vs v3 | 0.7860 ± 0.0100 |
