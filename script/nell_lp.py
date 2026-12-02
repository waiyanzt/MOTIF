"""MOTIF on the NELL-995 variant family (KC Bishwash's SCR export, acm_nell_variants/README.md).

Variants (FoundationNodeKG/NELL_v{1,2,3}/raw): v1 = facts + train; v2 drops the 221 athleteplayssport edges and v3
the 227 athleteplaysinleague + 277 athletehomestadium edges that the athlete's team already implies
(athlete -> athleteplaysforteam -> team{playssport,playsinleague,homestadium}). Supervision (train_queries), valid,
test, the filter and the 50 fixed negatives are identical in every variant.

Views:
  physical  the variant's own message graph (original arm)
  compiled  the variant's minimal form under the README's rebuild rule: every direct athlete edge that the team path
            reproduces exactly is deleted. All three variants compile to the same graph (asserted; the same check as
            build_nell_scr.py). The closure is NOT used: it would write 12 test answers (3 sport, 9 league) into the
            graph through the team path (ULTRA_pilot/logs/nell_schema_checks.md).

Evaluation (README; ULTRA_pilot/scr_kg_eval.py): filtered ranking over all entities, tail then head direction,
pessimistic ties (rank = 1 + #filtered entities scoring >= the answer), filter = train_queries + valid + test +
filter_extra. Per test query and direction the scores of the true entity + the 50 negatives of test_negatives.tsv
are stored for Kendall-tau, Precision/Recall/F1 (macro over the positive/negative classes, raw score > 0).

Fine-tuning (README protocol): 1 epoch over train_queries, batch 4, lr 5e-4, best validation MRR. MOTIF removes each
batch's target edges in both directions from the message graph (base_nbfnet.remove_easy_edges).

    python script/nell_lp.py eval --variant v1 --run-tag full
    python script/nell_lp.py finetune --variant v1 --seed 1024 --run-tag seeds
    python script/nell_lp.py eval --variant v1 --checkpoint results/motif_finetune_nell_lp_seeds/physical/train_v1/seed1024/best.pth --run-tag seeds
"""
from __future__ import annotations

import argparse
import csv
from collections import defaultdict
import hashlib
from pathlib import Path
import re
import sys
import tempfile
import time

import numpy as np

from eval_lp import build_message_graph, state_hash
from finetune_imdb_lp import save_checkpoint
from lp_data import ROOT, deterministic_kernels, array_hash, file_hash, write_json
from wordnet_lp import score_rows, setup

DATA = ROOT.parent / "acm_nell_variants/kg-datasets/FoundationNodeKG"
VARIANTS = ("v1", "v2", "v3")
SEEDS = (1024, 42, 1337)  # README protocol for NELL-995
TASK = "link_prediction"
NEGATIVES = 50
TEAM = "concept:athleteplaysforteam"
RULES = {"concept:athleteplayssport": "concept:teamplayssport",
         "concept:athleteplaysinleague": "concept:teamplaysinleague",
         "concept:athletehomestadium": "concept:teamhomestadium"}


def read(path):
    with open(path, encoding="utf-8") as f:
        return [tuple(line.rstrip("\n").split("\t")) for line in f if line.strip()]


def minimal(triples):
    """build_nell_scr.minimal: drop direct athlete edges whose team path gives exactly the same single value."""
    def index(rel):
        out = defaultdict(set)
        for h, r, t in triples:
            if r == rel:
                out[h].add(t)
        return out
    teams, drop = index(TEAM), set()
    for rel, team_rel in RULES.items():
        direct, team_value = index(rel), index(team_rel)
        derived = {a: set().union(*(team_value.get(x, set()) for x in ts)) for a, ts in teams.items()}
        drop |= {(a, rel, x) for a, xs in direct.items() for x in xs if xs == {x} and derived.get(a) == {x}}
    return [x for x in triples if x not in drop]


def load_variant(root, variant, view):
    raw = root / f"NELL_{variant}" / "raw"
    split = {s: read(raw / f"{s}.txt") for s in ("train", "train_queries", "valid", "test", "filter_extra")}
    graph = split["train"]
    if view == "compiled":
        graph = minimal(graph)
        reference = minimal(read(root / "NELL_v1" / "raw" / "train.txt"))
        if sorted(graph) != sorted(reference):
            raise ValueError(f"{variant}: compiled graph differs from v1's")
        held = {(h, r) for h, r, _ in split["valid"] + split["test"]}
        if {(h, r) for h, r, _ in set(split["train"]) - set(graph)} & held:
            raise ValueError("Compiling deleted an edge of a held-out query head")
    # Entity/relation ids from the variant-independent files, so every variant and view shares one id space.
    fixed = split["train_queries"] + split["valid"] + split["test"] + split["filter_extra"]
    entities = sorted({e for h, _, t in fixed + read(root / "NELL_v1" / "raw" / "train.txt") for e in (h, t)})
    relations = sorted({r for _, r, _ in fixed})
    ent = {e: i for i, e in enumerate(entities)}
    rel = {r: i for i, r in enumerate(relations)}
    if {r for _, r, _ in graph} != set(relations):
        raise ValueError("Every relation must occur in the message graph")
    held = set(split["valid"]) | set(split["test"])
    if held & set(graph):
        raise ValueError("A valid/test triple is in the message graph")
    ids = lambda rows: np.asarray([(ent[h], rel[r], ent[t]) for h, r, t in rows], dtype=np.int64)  # noqa: E731
    negatives = {}
    for row in read(raw / "test_negatives.tsv"):
        h, r, t, direction, *names = row
        if len(names) != NEGATIVES:
            raise ValueError("Expected 50 negatives per row")
        negatives[(ent[h], rel[r], ent[t], direction)] = [ent[n] for n in names]
    data = {"edges": ids(graph)[:, [0, 2, 1]], "names": relations, "num_entities": len(entities),
            "train": ids(split["train_queries"]), "val": ids(split["valid"]), "test": ids(split["test"]),
            "known": ids(split["train_queries"] + split["valid"] + split["test"] + split["filter_extra"]),
            "negatives": negatives, "raw": raw}
    if len(negatives) != 2 * len(set(split["test"])):
        raise ValueError("test_negatives.tsv must cover every test query in both directions")
    return data


def filters(data):
    known_t, known_h = defaultdict(set), defaultdict(set)
    for h, r, t in data["known"].tolist():
        known_t[(h, r)].add(t)
        known_h[(t, r)].add(h)
    return known_t, known_h


def evaluate(torch, model, graph, data, split, batch_size, device, candidates=False, limit=0):
    """Filtered pessimistic ranks [Q, 2] (tail, head) and, for test, the 51 candidate scores [Q, 2, 51]."""
    model.eval()
    queries = data[split][:limit] if limit else data[split]
    known_t, known_h = filters(data)
    count = data["num_entities"]
    ranks = np.zeros((len(queries), 2))
    cand = np.zeros((len(queries), 2, 1 + NEGATIVES), dtype=np.float32) if candidates else None
    with torch.no_grad():
        for d, side in enumerate(("tail", "head")):
            for start in range(0, len(queries), batch_size):
                chunk = queries[start:start + batch_size]
                scores = score_rows(torch, model, graph, chunk, side, count, device)
                for offset, (h, r, t) in enumerate(chunk.tolist()):
                    row = scores[offset]
                    truth, others = (t, known_t[(h, r)]) if side == "tail" else (h, known_h[(t, r)])
                    if candidates:
                        cand[start + offset, d] = row[[truth] + data["negatives"][(h, r, t, side)]]
                    positive = row[truth]
                    filtered = row.copy()
                    filtered[list(others - {truth})] = -np.inf
                    ranks[start + offset, d] = 1 + (filtered >= positive).sum() - 1
    flat = ranks.reshape(-1)
    metrics = {"mrr": float(np.mean(1 / flat)), **{f"hits@{k}": float(np.mean(flat <= k)) for k in (1, 3, 10)},
               "queries": len(queries), "ranked_directions": len(flat)}
    if candidates:
        metrics.update(macro_binary(cand))
    return metrics, ranks, cand


def macro_binary(cand):
    """README: Precision/Recall/F1 macro over the 51 candidates (true = positive), positive when raw score > 0."""
    labels = np.zeros(cand.shape, dtype=bool)
    labels[..., 0] = True
    predicted = cand > 0
    out = {}
    for name, cls in (("pos", True), ("neg", False)):
        tp = int(((predicted == cls) & (labels == cls)).sum())
        fp = int(((predicted == cls) & (labels != cls)).sum())
        fn = int(((predicted != cls) & (labels == cls)).sum())
        p = tp / (tp + fp) if tp + fp else 0.0
        r = tp / (tp + fn) if tp + fn else 0.0
        out[name] = (p, r, 2 * p * r / (p + r) if p + r else 0.0)
    return {k: float(np.mean([out["pos"][i], out["neg"][i]])) for i, k in enumerate(("precision", "recall", "f1"))}


def run_eval(args):
    torch, device, model, fine_tuning = setup(args)
    data = load_variant(args.data, args.variant, args.view)
    stage = "finetuned" if fine_tuning else "zeroshot"
    if fine_tuning:
        trained = fine_tuning["training_contract"]
        if trained["dataset"] != "nell" or trained["view"] != args.view:
            raise ValueError("Checkpoint is not a NELL fine-tune of this view")
    seed_tag = f"_s{fine_tuning['training_contract']['seed']}" if fine_tuning else ""
    train_tag = f"_train_{fine_tuning['training_contract']['train_variant']}" if fine_tuning else ""
    output = (args.output / f"motif_{stage}_nell_lp_{args.run_tag}{train_tag}{seed_tag}" / TASK / args.view /
              args.variant)
    if output.exists():
        raise FileExistsError(f"Run exists: {output}; choose a new --run-tag")
    model.requires_grad_(False)
    before = state_hash(model)
    torch.cuda.reset_peak_memory_stats(device)
    started = time.perf_counter()
    graph = build_message_graph(data["edges"], data["names"], data["num_entities"], device)
    lift_seconds = time.perf_counter() - started
    metrics, ranks, cand = evaluate(torch, model, graph, data, "test", args.batch_size, device, candidates=True,
                                    limit=args.limit)
    if state_hash(model) != before:
        raise RuntimeError("Checkpoint state changed during frozen inference")
    record = {"model": "MOTIF", "dataset": "nell", "task": TASK, "variant": args.variant, "view": args.view,
              "evaluation_stage": stage, **metrics, "checkpoint_sha256": file_hash(args.checkpoint),
              "config_sha256": file_hash(args.config), "graph_sha256": array_hash(data["edges"]),
              "graph_edges_with_inverses": graph.num_edges, "graph_relations": len(data["names"]),
              "num_entities": data["num_entities"], "negatives_sha256": file_hash(data["raw"] / "test_negatives.tsv"),
              "lift_hyperedges": graph.relation_hypergraph.num_edges, "lift_seconds": lift_seconds,
              "total_seconds": time.perf_counter() - started, "peak_gpu_bytes": torch.cuda.max_memory_allocated(device),
              "protocol": "scr_kg_eval_filtered_full_ranking_tail_then_head_pessimistic_ties",
              "limit": args.limit, "gpu": torch.cuda.get_device_name(device),
              "deterministic_kernels": deterministic_kernels(), "parameters_sha256": before,
              "seed": fine_tuning["training_contract"]["seed"] if fine_tuning else None}
    if fine_tuning:
        record["fine_tuning"] = {k: v for k, v in fine_tuning.items() if k != "training_contract"}
        record["training_contract"] = fine_tuning["training_contract"]
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="motif-nell-", dir=output.parent) as temp:
        staged = Path(temp) / "run"
        staged.mkdir()
        np.savez_compressed(staged / "scores.npz", ranks=ranks, queries=data["test"][:args.limit or None],
                            cand_scores=cand)
        record["scores_sha256"] = file_hash(staged / "scores.npz")
        write_json(staged / "metrics.json", record)
        staged.rename(output)
    print(f"Saved {output}: MRR={metrics['mrr']:.4f} Hits@1={metrics['hits@1']:.4f} Hits@3={metrics['hits@3']:.4f} "
          f"Hits@10={metrics['hits@10']:.4f}")


def run_finetune(args):
    torch, device, model, fine_tuning = setup(args)
    if fine_tuning:
        raise ValueError("Start each experiment from the released pretrained checkpoint")
    from motif import tasks

    data = load_variant(args.data, args.variant, args.view)
    run_dir = (args.output / f"motif_finetune_nell_lp_{args.run_tag}" / args.view / f"train_{args.variant}" /
               f"seed{args.seed}")
    if run_dir.exists():
        raise FileExistsError(f"Run already exists: {run_dir}; choose a fresh --run-tag")
    native_builder = tasks.build_relation_hypergraph

    def build_lift(graph, *builder_args, **builder_kwargs):  # Same scalar-count fix as wordnet_lp.run_finetune.
        graph = native_builder(graph, *builder_args, **builder_kwargs)
        graph.relation_hypergraph.num_nodes = int(graph.relation_hypergraph.num_nodes)
        return graph

    tasks.build_relation_hypergraph = build_lift
    steps = args.steps or -(-len(data["train"]) // args.batch_size)  # default: one epoch over train_queries
    parameters = [p for p in model.parameters() if p.requires_grad]
    optimizer = torch.optim.Adam(parameters, lr=args.lr)
    initial_hash = state_hash(model)
    torch.cuda.reset_peak_memory_stats(device)
    started = time.perf_counter()
    graph = build_message_graph(data["edges"], data["names"], data["num_entities"], device)
    targets = data["train"][:, [0, 2, 1]]  # (h, t, r)
    contract = {
        "dataset": "nell", "task": TASK, "train_variant": args.variant, "view": args.view, "seed": args.seed,
        "initial_checkpoint_sha256": file_hash(args.checkpoint), "config_sha256": file_hash(args.config),
        "train_graph_sha256": array_hash(data["edges"]), "train_queries_sha256": array_hash(data["train"]),
        "training_targets": "official_train_queries", "edge_removal": "exact_batch_triple_and_motif_inverse",
        "negatives": f"{args.num_negative}_strict", "steps": steps, "epochs": steps * args.batch_size / len(targets),
        "batch_size": args.batch_size, "lr": args.lr, "adversarial_temperature": args.adversarial_temperature,
        "max_grad_norm": args.max_grad_norm, "validate_every": args.validate_every, "val_limit": args.val_limit,
        "selection_metric": "filtered_validation_mrr_both_directions_pessimistic",
        "precision": "float32_tf32_disabled", "gpu": torch.cuda.get_device_name(device),
        "deterministic_kernels": deterministic_kernels(),
        "model_source": {p.relative_to(ROOT).as_posix(): file_hash(p) for p in sorted((ROOT / "motif").rglob("*.py"))},
        "training_source": {p.name: file_hash(p) for p in (Path(__file__), ROOT / "script/eval_lp.py",
                                                           ROOT / "script/wordnet_lp.py")},
    }
    run_dir.mkdir(parents=True)
    write_json(run_dir / "training_config.json", contract)

    def validation():
        return evaluate(torch, model, graph, data, "val", args.eval_batch_size, device, limit=args.val_limit)[0]

    initial = validation()
    print(f"Initial validation MRR={initial['mrr']:.4f}", flush=True)
    best, best_step = float("-inf"), None
    rng = np.random.default_rng(args.seed)
    order, position = rng.permutation(len(targets)), 0
    schedule_hash = hashlib.sha256()
    with (run_dir / "history.csv").open("w", newline="", encoding="utf-8") as history:
        writer = csv.DictWriter(history, fieldnames=("step", "loss", "grad_norm_before_clip", "validation_mrr",
                                                     "validation_hits@1", "seconds"))
        writer.writeheader()
        for step in range(1, steps + 1):
            if position >= len(order):
                order, position = rng.permutation(len(targets)), 0
            indices = order[position:position + args.batch_size]  # the last batch of an epoch may be short
            position += args.batch_size
            schedule_hash.update(indices.tobytes())
            model.train()
            batch = torch.as_tensor(targets[indices], device=device)
            batch = tasks.negative_sampling(graph, batch, args.num_negative, strict=True)
            optimizer.zero_grad(set_to_none=True)
            scores = model(graph, batch)
            labels = torch.zeros_like(scores)
            labels[:, 0] = 1
            losses = torch.nn.functional.binary_cross_entropy_with_logits(scores, labels, reduction="none")
            weights = torch.ones_like(scores)
            with torch.no_grad():
                weights[:, 1:] = torch.softmax(scores[:, 1:] / args.adversarial_temperature, dim=-1)
            loss = ((losses * weights).sum(-1) / weights.sum(-1)).mean()
            if not bool(torch.isfinite(loss)):
                raise RuntimeError(f"Nonfinite training loss at step {step}")
            loss.backward()
            norm = torch.nn.utils.clip_grad_norm_(parameters, args.max_grad_norm, error_if_nonfinite=True)
            optimizer.step()
            record = {"step": step, "loss": float(loss.item()), "grad_norm_before_clip": float(norm.item()),
                      "seconds": time.perf_counter() - started}
            if step % args.validate_every == 0 or step == steps:
                result = validation()
                record.update({"validation_mrr": result["mrr"], "validation_hits@1": result["hits@1"]})
                if result["mrr"] > best:
                    best, best_step = result["mrr"], step
                    save_checkpoint(torch, run_dir / "best.pth", model, {
                        "training_contract": contract, "selected_step": step, "validation_mrr": best,
                        "initial_parameters_sha256": initial_hash, "parameters_sha256": state_hash(model)})
                print(f"Step {step}/{steps}: loss={record['loss']:.4f}, validation MRR={result['mrr']:.4f}, "
                      f"best step={best_step}, {record['seconds']:.0f}s", flush=True)
            elif step == 1 or step % args.log_every == 0:
                print(f"Step {step}/{steps}: loss={record['loss']:.4f}, {record['seconds']:.0f}s", flush=True)
            writer.writerow(record)
            history.flush()
    if state_hash(model) == initial_hash:
        raise RuntimeError("Model parameters did not change during fine-tuning")
    write_json(run_dir / "training_summary.json", {
        "training_contract": contract, "initial_validation": initial, "best_step": best_step,
        "best_validation_mrr": best, "completed_steps": steps, "schedule_sha256": schedule_hash.hexdigest(),
        "total_seconds": time.perf_counter() - started, "peak_gpu_bytes": torch.cuda.max_memory_allocated(device),
        "final_parameters_sha256": state_hash(model), "best_checkpoint": "best.pth"})
    print(f"Saved fine-tuned checkpoint: {run_dir / 'best.pth'}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=("eval", "finetune"))
    parser.add_argument("--variant", choices=VARIANTS, required=True)
    parser.add_argument("--view", choices=("physical", "compiled"), default="physical")
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--checkpoint", type=Path, default=ROOT / "ckpts/motif_3g.pth")
    parser.add_argument("--config", type=Path, default=ROOT / "config/transductive/MOTIF_inference.yaml")
    parser.add_argument("--output", type=Path, default=ROOT / "results")
    parser.add_argument("--device", default="cuda:0")
    parser.add_argument("--run-tag", default="full")
    parser.add_argument("--batch-size", type=int, default=4, help="eval: queries per forward; finetune: triples per step")
    parser.add_argument("--eval-batch-size", type=int, default=4)
    parser.add_argument("--limit", type=int, default=0, help="eval: first N test triples (smoke tests only)")
    parser.add_argument("--seed", type=int, default=SEEDS[0])
    parser.add_argument("--steps", type=int, default=0, help="0 = one epoch over train_queries (README protocol)")
    parser.add_argument("--num-negative", type=int, default=256)
    parser.add_argument("--lr", type=float, default=5e-4)
    parser.add_argument("--adversarial-temperature", type=float, default=1.0)
    parser.add_argument("--max-grad-norm", type=float, default=1.0)
    parser.add_argument("--validate-every", type=int, default=1000)
    parser.add_argument("--val-limit", type=int, default=0, help="finetune: first N validation triples (0 = all 543)")
    parser.add_argument("--log-every", type=int, default=100)
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.run_tag):
        parser.error("Invalid run tag")
    if min(args.batch_size, args.eval_batch_size, args.validate_every, args.num_negative) < 1 or args.steps < 0:
        parser.error("Batch sizes, validation interval and negatives must be positive")
    for name in ("data", "checkpoint", "config", "output"):
        setattr(args, name, getattr(args, name).resolve())
    (run_eval if args.mode == "eval" else run_finetune)(args)


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    main()
