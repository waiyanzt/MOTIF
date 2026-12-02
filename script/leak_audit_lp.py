"""Train/test shortcut audit for MOTIF fine-tuning, after SCR's validate_cmpnn_invariance.py step 7.

For each split, the fraction of queries whose true tail is reachable from the head in two hops on the
(undirected) message graph. Training queries are counted after the fine-tuning mask: the query edge in
both directions and, on the DBLP compiled view, the head's own paper_to_area edge (LabelDerivedMask in
finetune_dblp_lp.py). A training fraction far above the held-out one means a training-only shortcut.

    python script/leak_audit_lp.py --dataset dblp --view compiled
    python script/leak_audit_lp.py --dataset imdb --task movie_year --view compiled
"""
from __future__ import annotations

import argparse
from types import SimpleNamespace

import numpy as np
from scipy import sparse

from eval_lp import load_inputs
from lp_data import PREPROCESSED_ROOT, TASK_VARIANTS, DBLP_TASK_VARIANTS

DERIVED = {("dblp", "compiled"): "paper_to_area"}


def audit(args, variant):
    out = {}
    for split in ("train", "val", "test"):
        selected = SimpleNamespace(dataset=args.dataset, task=args.task, data=args.data, variant=variant,
                                   view=args.view, split=split, limit=0, seed=0)
        meta, edges, positives, _, _, _ = load_inputs(selected)
        n = int(meta["num_nodes"])
        a = sparse.coo_matrix((np.ones(len(edges)), (edges[:, 0], edges[:, 1])), shape=(n, n)).tocsr()
        a = a + a.T
        h, t = positives[:, 0], positives[:, 1]
        two = np.asarray((a @ a)[h, t]).ravel()
        if split == "train":
            # paths through the masked query edge itself have k = h or k = t and need a self-loop: none here
            name = DERIVED.get((args.dataset, args.view))
            if name:
                derived = edges[edges[:, 2] == meta["relation_names"].index(name)]
                by_head = dict(zip(derived[:, 0].tolist(), derived[:, 1].tolist()))
                for i, (head, tail) in enumerate(zip(h.tolist(), t.tolist())):
                    if head in by_head:
                        two[i] -= a[by_head[head], tail]
        out[split] = float((two > 0).mean())
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dataset", choices=("dblp", "imdb"), required=True)
    parser.add_argument("--task")
    parser.add_argument("--view", choices=("physical", "compiled"), default="compiled")
    parser.add_argument("--data")
    parser.add_argument("--tolerance", type=float, default=0.05, help="max |train - test| gap, as in the lab audit")
    args = parser.parse_args()
    families = DBLP_TASK_VARIANTS if args.dataset == "dblp" else TASK_VARIANTS
    args.task = args.task or next(iter(families))
    args.data = args.data or PREPROCESSED_ROOT / ("DBLP" if args.dataset == "dblp" else
                                                  "IMDB" if args.task == "movie_year" else "IMDB_movie_director")
    ok = True
    for variant in families[args.task]:
        result = audit(args, variant)
        gap = abs(result["train"] - result["test"])
        ok &= gap <= args.tolerance
        print(f"{args.dataset} {args.task} {args.view} {variant}: 2-hop reach of the true tail "
              f"train(masked) {result['train']:.3f} val {result['val']:.3f} test {result['test']:.3f} "
              f"| gap {gap:.3f} {'ok' if gap <= args.tolerance else 'SHORTCUT'}")
    raise SystemExit(0 if ok else 2)


if __name__ == "__main__":
    main()
