#!/bin/bash
# NELL-995 variants (v1 original, v2 -athleteplayssport, v3 -athleteplaysinleague/-athletehomestadium), script/nell_lp.py.
#   Zero-shot, one task per variant (VIEW=compiled for the invariant arm's frozen run):
#     sbatch --array=0-2 --export=ALL,MODE=eval,RUN_TAG=full slurm/nell.sbatch
#   Fine-tune then evaluate, one task per (variant, README seed); task i -> variant i/3, seed i%3:
#     sbatch --array=0-8 --export=ALL,MODE=finetune,RUN_TAG=seeds slurm/nell.sbatch
#     sbatch --array=0-8 --export=ALL,MODE=finetune,VIEW=compiled,RUN_TAG=inv_seeds slurm/nell.sbatch
#   Cross-variant test of the trained checkpoints (train vX, test the other two variants; no new training):
#     sbatch --array=0-8 --export=ALL,MODE=xeval,RUN_TAG=seeds slurm/nell.sbatch
#   Smoke tests: ARGS="--limit 16" (eval) or ARGS="--steps 20 --validate-every 10 --val-limit 16" (finetune).
#SBATCH -J motif-nell
#SBATCH -A eecs
#SBATCH -p dgx2
#SBATCH --constraint=v100
#SBATCH --gres=gpu:1
#SBATCH -c 8
#SBATCH --mem=64G
#SBATCH -t 08:00:00
#SBATCH -o logs/%x-%A_%a.out
#SBATCH --mail-type=NONE

set -euo pipefail
: "${MODE:?set MODE=eval or MODE=finetune}"
VARIANTS=(v1 v2 v3)
SEEDS=(1024 42 1337)  # acm_nell_variants/README.md protocol for NELL-995
VIEW=${VIEW:-physical}
RUN_TAG=${RUN_TAG:-seeds}
read -r -a EXTRA <<< "${ARGS:-}"
source slurm/env.sh

if [[ $MODE == eval ]]; then
  VARIANT=${VARIANTS[$SLURM_ARRAY_TASK_ID]}
  echo "zero-shot variant=$VARIANT view=$VIEW tag=$RUN_TAG"
  python -u script/nell_lp.py eval --variant "$VARIANT" --view "$VIEW" --run-tag "$RUN_TAG" "${EXTRA[@]}"
  exit
fi

VARIANT=${VARIANTS[$((SLURM_ARRAY_TASK_ID / 3))]}
SEED=${SEEDS[$((SLURM_ARRAY_TASK_ID % 3))]}
if [[ $MODE == xeval ]]; then
  CKPT=results/motif_finetune_nell_lp_${RUN_TAG}/${VIEW}/train_${VARIANT}/seed${SEED}/best.pth
  for TEST in "${VARIANTS[@]}"; do
    [[ $TEST == "$VARIANT" ]] && continue
    echo "cross-variant train=$VARIANT test=$TEST view=$VIEW seed=$SEED tag=$RUN_TAG"
    python -u script/nell_lp.py eval --variant "$TEST" --view "$VIEW" --checkpoint "$CKPT" --run-tag "$RUN_TAG" "${EXTRA[@]}"
  done
  exit
fi
echo "fine-tune variant=$VARIANT view=$VIEW seed=$SEED tag=$RUN_TAG"
python -u script/nell_lp.py finetune --variant "$VARIANT" --view "$VIEW" --seed "$SEED" --run-tag "$RUN_TAG" "${EXTRA[@]}"
CKPT=results/motif_finetune_nell_lp_${RUN_TAG}/${VIEW}/train_${VARIANT}/seed${SEED}/best.pth
LIMIT=()
[[ " ${EXTRA[*]} " == *" --val-limit 16 "* ]] && LIMIT=(--limit 16)  # Smoke runs evaluate a small slice too.
python -u script/nell_lp.py eval --variant "$VARIANT" --view "$VIEW" --checkpoint "$CKPT" --run-tag "$RUN_TAG" "${LIMIT[@]}"
