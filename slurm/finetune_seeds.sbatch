#!/bin/bash
# Fine-tuning matrix for the lab's three training seeds, one array task per seed.
#   sbatch slurm/finetune_seeds.sbatch                      # IMDb movie_year
#   sbatch --export=ALL,DATASET=dblp slurm/finetune_seeds.sbatch
#   sbatch --export=ALL,TASK=movie_director,DATA=rai-datasets/preprocessed/IMDB_movie_director slurm/finetune_seeds.sbatch
#   sbatch -p dgx2 --constraint=v100 slurm/finetune_seeds.sbatch   # any GPU; arch is detected in env.sh
#   sbatch --export=ALL,DATASET=dblp,VIEW=compiled,RUN_TAG=inv_seeds slurm/finetune_seeds.sbatch   # invariant arm
#   sbatch --export=ALL,DATASET=dblp,STEPS=7086,RUN_TAG=budget_e3 slurm/finetune_seeds.sbatch      # fine-tuning budget sweep
# Keep all seeds of one table on the same GPU type (the CMPNN baselines ran on V100).
# Then build the seed-averaged tables with script/report_seeds.py (see docs/SEED_TABLES.md).
#SBATCH -J motif-ft-seeds
#SBATCH -A eecs
#SBATCH -p dgxh
#SBATCH --gres=gpu:1
#SBATCH -c 8
#SBATCH --mem=32G
#SBATCH -t 06:00:00  # IMDb/DBLP matrices take <20 min; short limits avoid the per-user CPU-minutes cap
#SBATCH --array=0-2
#SBATCH -o logs/%x-%A_%a.out
#SBATCH --mail-type=END,FAIL
#SBATCH --mail-user=tinw@oregonstate.edu

set -euo pipefail
SEEDS=(1566911444 20241017 20251017)  # SCR METRICS.md seeds, shared with the CMPNN results
SEED=${SEEDS[$SLURM_ARRAY_TASK_ID]}
DATASET=${DATASET:-imdb}
RUN_TAG=${RUN_TAG:-seeds}
STEPS=${STEPS:-1000}  # Budget sweep: only the step count changes (constant LR, same batch size and validation interval).
EXTRA=()
[[ -n ${TASK:-} ]] && EXTRA+=(--task "$TASK")
[[ -n ${DATA:-} ]] && EXTRA+=(--data "$DATA")
[[ -n ${VIEW:-} ]] && EXTRA+=(--view "$VIEW")  # VIEW=compiled: invariant arm (the lab's semantic program)
[[ -n ${MASK:-} ]] && EXTRA+=(--compiled-mask "$MASK")  # DBLP compiled only: lab or leave_one_out
source slurm/env.sh
echo "dataset=$DATASET task=${TASK:-default} seed=$SEED tag=$RUN_TAG steps=$STEPS"

if [[ ${SMOKE:-0} == 1 ]]; then  # Two updates on v1: checks the training path before the full array.
  python -u script/finetune_${DATASET}_lp.py "${EXTRA[@]}" --train-variant v1 --seed "$SEED" \
    --steps 2 --validate-every 2 --val-limit 16 --run-tag "smoke_${SLURM_JOB_ID}"
  exit
fi

python -u script/run_finetune_matrix.py "${EXTRA[@]}" \
  --dataset "$DATASET" --seed "$SEED" --run-tag "$RUN_TAG" \
  --steps "$STEPS" --validate-every 100 --resume
