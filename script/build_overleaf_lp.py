"""MOTIF link-prediction tables for the Overleaf write-up (DBLP, IMDb Movie--Year, NELL-995).

Writes three LaTeX tables:
  * summary      -- per dataset and method, one Orig. row and one Inv. row, with metrics averaged
                    over the dataset variants (± the average per-variant std over seeds), Delta = max - min
                    of the seed-averaged variant scores, tau = mean pairwise Kendall-tau, and training time.
  * results      -- SCR layout: one row per dataset / method / variant, Precision, Recall, F1, Hits@1,
                    Hits@3, MRR, mean ± population std over the three training seeds.
  * invariance   -- SCR layout: Kendall-tau, tau@1, tau@3 per variant pair.
Definitions follow SCR/INV-GNN-12D9/docs/results/METRICS.md (§3-4.4, §6).

    python script/build_overleaf_lp.py --output results/overleaf_lp
"""
from __future__ import annotations

import argparse
from itertools import combinations
import json
from pathlib import Path

import numpy as np
from scipy.stats import kendalltau

from lp_data import ROOT, TASK_VARIANTS, DBLP_TASK_VARIANTS
from lp_metrics import average_ranks, binary_metrics, check_alignment, mean_tau_b
from nell_lp import SEEDS as NELL_SEEDS, macro_binary
from report_seeds import finetuned_runs, load_scores

R = ROOT / "results"
DATASETS = [  # (key, label, dataset, task, variants, zero-shot root, original FT tag, invariant FT tag)
    ("dblp", "DBLP", "dblp", "paper_conference", DBLP_TASK_VARIANTS["paper_conference"],
     "motif_zeroshot_dblp_lp_det_full", "det_seeds", "inv_loo_seeds"),
    ("my", "IMDb (Movie--Year)", "imdb", "movie_year", TASK_VARIANTS["movie_year"],
     "motif_zeroshot_imdb_lp_det_full", "det_seeds", "inv_seeds"),
    ("nell", "NELL-995", "nell", None, ("v1", "v2", "v3"), "motif_zeroshot_nell_lp_full", "seeds", "inv_seeds"),
]


def measure(arrays):
    ranks = average_ranks(arrays["scores"])
    b = binary_metrics(arrays["scores"], arrays.get("candidates"), arrays.get("positives"))
    p, r = b["precision"], b["recall"]
    return {"precision": p, "recall": r, "f1": 2 * p * r / (p + r) if p + r else 0.0,
            "hits@1": float(np.mean(ranks <= 1)), "hits@3": float(np.mean(ranks <= 3)),
            "mrr": float(np.mean(1 / ranks)), "_ranks": ranks}


def tau_at(ranks_a, ranks_b, k):
    a, b = (ranks_a <= k).astype(int), (ranks_b <= k).astype(int)
    if np.array_equal(a, b):
        return 1.0
    return float(kendalltau(a, b).statistic)  # METRICS §4.2: tau_b of hit indicators across queries


def stats(values):
    v = np.asarray(values, float)
    return float(v.mean()), float(v.std(ddof=0))


def training_minutes(dataset, task, tag, variants):
    times = []
    for v in variants:
        for path in (R / f"motif_finetune_{dataset}_lp_{tag}" / task).glob(f"**/train_{v}/seed*/training_summary.json"):
            times.append(json.loads(path.read_text())["total_seconds"] / 60)
    if len(times) != 3 * len(variants):
        raise ValueError(f"Expected {3 * len(variants)} training summaries for {tag}, found {len(times)}")
    return float(np.mean(times))


def nell_measure(arrays):
    """NELL README protocol: H@k/MRR from filtered pessimistic ranks over both directions; macro P/R/F1 over the
    true answer and its 50 fixed negatives at raw score > 0."""
    ranks = arrays["ranks"].reshape(-1)
    return {**macro_binary(arrays["cand_scores"]), "hits@1": float(np.mean(ranks <= 1)),
            "hits@3": float(np.mean(ranks <= 3)), "mrr": float(np.mean(1 / ranks)), "_ranks": ranks}


def summarize(runs, variants, measure=measure, scores=lambda a: a["scores"]):
    """runs: {seed: {variant: arrays}} -> per-variant metric stats, per-pair tau stats, per-seed values."""
    per = {s: {v: measure(runs[s][v]) for v in variants} for s in runs}
    keys = ("precision", "recall", "f1", "hits@1", "hits@3", "mrr")
    rows = {v: {k: stats([per[s][v][k] for s in runs]) for k in keys} for v in variants}
    pairs = {}
    for a, b in combinations(variants, 2):
        pairs[(a, b)] = {
            "tau": stats([mean_tau_b(scores(runs[s][a]), scores(runs[s][b]))[0] for s in runs]),
            "tau@1": stats([tau_at(per[s][a]["_ranks"], per[s][b]["_ranks"], 1) for s in runs]),
            "tau@3": stats([tau_at(per[s][a]["_ranks"], per[s][b]["_ranks"], 3) for s in runs])}
    identical = all(np.array_equal(scores(runs[s][variants[0]]), scores(runs[s][v])) and
                    np.array_equal(per[s][variants[0]]["_ranks"], per[s][v]["_ranks"]) for s in runs for v in variants)
    return {"rows": rows, "pairs": pairs, "identical": identical}


def load(dataset, task, variants, zs_root, orig_tag, inv_tag):
    zs = {view: {"zero-shot": {v: load_scores(R / zs_root / task / view / v / "scores.npz") for v in variants}}
          for view in ("physical", "compiled")}
    orig = finetuned_runs(sorted(R.glob(f"motif_finetune_matrix_{dataset}_lp_{orig_tag}_s*")), dataset, task, variants)
    inv = finetuned_runs(sorted(R.glob(f"motif_finetune_matrix_{dataset}_lp_{inv_tag}_s*")), dataset, task, variants)
    reference = orig[next(iter(orig))][variants[0]]
    for runs in (zs["physical"], zs["compiled"], orig, inv):
        for arrays in (a for seed in runs.values() for a in seed.values()):
            check_alignment(reference, arrays)
    return {"ZS": (summarize(zs["physical"], variants), summarize(zs["compiled"], variants), None),
            "FT": (summarize(orig, variants), summarize(inv, variants),
                   (training_minutes(dataset, task, orig_tag, variants), training_minutes(dataset, task, inv_tag, variants)))}


def load_nell(variants, zs_root, orig_tag, inv_tag):
    def npz(path):
        with np.load(path) as z:
            return {k: z[k] for k in z.files}
    queries = None
    def check(arrays):
        nonlocal queries
        queries = arrays["queries"] if queries is None else queries
        if not np.array_equal(queries, arrays["queries"]) or arrays["cand_scores"].shape != (len(queries), 2, 51):
            raise ValueError("NELL test queries or candidate sets differ between runs")
        return arrays
    def finetuned(tag, view):
        return {s: {v: check(npz(R / f"motif_finetuned_nell_lp_{tag}_train_{v}_s{s}" / "link_prediction" / view / v
                                 / "scores.npz")) for v in variants} for s in NELL_SEEDS}
    def minutes(tag, view):
        times = [json.loads((R / f"motif_finetune_nell_lp_{tag}" / view / f"train_{v}" / f"seed{s}" /
                             "training_summary.json").read_text())["total_seconds"] / 60 for v in variants for s in NELL_SEEDS]
        return float(np.mean(times))
    zs = {view: {"zero-shot": {v: check(npz(R / zs_root / "link_prediction" / view / v / "scores.npz")) for v in variants}}
          for view in ("physical", "compiled")}
    kw = {"measure": nell_measure, "scores": lambda a: a["cand_scores"].reshape(-1, a["cand_scores"].shape[-1])}
    return {"ZS": (summarize(zs["physical"], variants, **kw), summarize(zs["compiled"], variants, **kw), None),
            "FT": (summarize(finetuned(orig_tag, "physical"), variants, **kw),
                   summarize(finetuned(inv_tag, "compiled"), variants, **kw),
                   (minutes(orig_tag, "physical"), minutes(inv_tag, "compiled")))}


def pm(m, s, scale=1.0, digits=4):
    return f"{m * scale:.{digits}f} $\\pm$ {s * scale:.{digits}f}"


def cell(method, value, small=False):
    """ZS is one frozen run, so its +- 0 carries no information and is left out. small: std in a smaller font,
    so the nine-column results table fits the page without being scaled down."""
    if "ZS" in method:
        return f"{value[0]:.4f}"
    return f"{value[0]:.4f}\\,{{\\scriptsize $\\pm$ {value[1]:.4f}}}" if small else pm(*value)


def averaged(summary, key):
    """Variant average of seed means, ± average per-variant std; Delta = max - min of seed means."""
    means = [summary["rows"][v][key][0] for v in summary["rows"]]
    stds = [summary["rows"][v][key][1] for v in summary["rows"]]
    return float(np.mean(means)), float(np.mean(stds)), float(max(means) - min(means))


def mean_tau(summary):
    return float(np.mean([p["tau"][0] for p in summary["pairs"].values()]))


TABLE_HEAD = "\\begin{table*}[htbp]\n\\centering\n"
RULE = "\\noalign{\\hrule height 1.2pt}\n"


SPACING = "\\renewcommand{\\arraystretch}{1.3}\n\\setlength{\\tabcolsep}{6pt}\n"


def summary_table(data):
    """One Orig. row and one Inv. row per task and method, so no cell has to hold two values."""
    lines = [TABLE_HEAD, SPACING,
             "\\caption{MOTIF: link prediction, original vs.\\ invariant arm. Metrics in \\%, averaged over the dataset "
             "variants.}\n",
             "\\label{tab:motif-lp-orig-inv}\n\\adjustbox{max width=\\textwidth}{%\n",
             "\\begin{tabular}{|l|l|l|c|c|c|c|c|c|c|}\n", RULE,
             "\\textbf{Task} & \\textbf{Model} & \\textbf{Arm} & \\textbf{Hits@1} $\\uparrow$ & \\textbf{Hits@3} $\\uparrow$ & "
             "\\textbf{$\\Delta$Hits@3} $\\downarrow$ & \\textbf{MRR} $\\uparrow$ & \\textbf{$\\Delta$MRR} $\\downarrow$ & "
             "\\textbf{Kendall-$\\tau$} $\\uparrow$ & \\textbf{Time (min)} $\\downarrow$ \\\\\n", "\\hline\n"]
    for key, label, *_ in DATASETS:
        task = label.replace("IMDb (Movie--Year)", "IMDb-MY") + "-LP"
        for mi, method in enumerate(("ZS", "FT")):
            orig, inv, minutes = data[key][method]
            for ai, (arm, summary) in enumerate((("Orig.", orig), ("Inv.", inv))):
                cells = []
                for metric in ("hits@1", "hits@3", "mrr"):
                    m, s, d = averaged(summary, metric)
                    cells.append(f"{m*100:.2f}" if method == "ZS" else f"{m*100:.2f} $\\pm$ {s*100:.2f}")
                    if metric != "hits@1":
                        cells.append(f"{d*100:.2f}")
                cells.append(f"{mean_tau(summary):.2f}")
                cells.append("--" if minutes is None else f"{minutes[ai]:.2f}")
                first = f"\\multirow{{4}}{{*}}{{{task}}}" if mi == 0 and ai == 0 else ""
                model = f"\\multirow{{2}}{{*}}{{MOTIF ({method})}}" if ai == 0 else ""
                lines.append(f"{first} & {model} & {arm} & " + " & ".join(cells) + " \\\\\n")
            lines.append("\\cline{2-10}\n" if mi == 0 else "\\hline\n")
    lines += [RULE, "\\end{tabular}}\n",
              "\\par\\vspace{4pt}{\\footnotesize\\raggedright Performance is averaged over the dataset variants "
              "(DBLP v1--v3, IMDb Movie--Year v1--v4, NELL-995 v1--v3); $\\pm$ is the average per-variant standard deviation "
              "over the three training seeds (DBLP and IMDb: 1566911444, 20241017, 20251017; NELL-995: 1024, 42, 1337; "
              "population std). $\\Delta$ is the max--min spread "
              "of the seed-averaged variant scores. Kendall-$\\tau$ is the mean pairwise $\\tau_b$ over candidate-score "
              "rankings across variants. Time is the average fine-tuning time per run on one V100 (DBLP and IMDb: 1000 steps; NELL-995: one "
              "epoch, 9355 steps). "
              "Orig.\\ trains and tests each physical variant; Inv.\\ trains and tests on the compiled semantic program "
              "of each variant, which is identical for all variants. ZS is the frozen motif\\_3g checkpoint (a single run, "
              "no $\\pm$). DBLP Inv.\\ fine-tuning hides the batch papers' Area support (leave-one-out mask); hiding only "
              "the query paper's own paper\\_to\\_area edge, as in the lab's CMPNN, gives MRR 62.25, within seed noise. "
              "NELL-995 Inv.\\ compiles every variant to the same minimal graph (a direct athlete edge is dropped when the "
              "athlete's team gives exactly the same single league, sport or stadium). "
              "All runs use deterministic (atomic-free) MOTIF kernels.\\par}\n",
              "\\end{table*}\n"]
    return "".join(lines)


def results_table(data):
    cols = ("precision", "recall", "f1", "hits@1", "hits@3", "mrr")
    lines = [TABLE_HEAD, SPACING.replace("6pt", "4pt"),
             "\\caption{MOTIF: link prediction results (DBLP, IMDb (Movie--Year), NELL-995). Zero-shot, fine-tuned (original arm) and "
             "fine-tuned invariant arm; mean $\\pm$ standard deviation over three seeds.}\n",
             "\\label{tab:motif-lp-results}\n\\adjustbox{max width=\\textwidth}{%\n",
             "\\begin{tabular}{|l|l|l|c|c|c|c|c|c|}\n", RULE,
             "\\textbf{Dataset} & \\textbf{Method} & \\textbf{Variant} & \\textbf{Precision} & \\textbf{Recall} & \\textbf{F1} & "
             "\\textbf{Hits@1} & \\textbf{Hits@3} & \\textbf{MRR} \\\\\n", "\\hline\n"]
    for key, label, _, _, variants, *_ in DATASETS:
        blocks = [("MOTIF (ZS)", data[key]["ZS"][0], False), ("MOTIF (FT)", data[key]["FT"][0], False),
                  ("MOTIF (FT, Inv.)", data[key]["FT"][1], True)]
        nrows = sum(1 if collapse else len(variants) for *_, collapse in blocks)
        for bi, (name, summary, collapse) in enumerate(blocks):
            if collapse and not summary["identical"]:
                raise ValueError(f"{label} {name}: invariant scores differ across variants")
            shown = [(f"{variants[0]}--{variants[-1]}", variants[0])] if collapse else [(v, v) for v in variants]
            for ri, (vlabel, v) in enumerate(shown):
                first = f"\\multirow{{{nrows}}}{{*}}{{{label}}}" if bi == 0 and ri == 0 else ""
                meth = f"\\multirow{{{len(shown)}}}{{*}}{{{name}}}" if ri == 0 else ""
                vals = " & ".join(cell(name, summary["rows"][v][c], small=True) for c in cols)
                lines.append(f"{first} & {meth} & {vlabel} & {vals} \\\\\n")
            lines.append("\\cline{2-9}\n" if bi < len(blocks) - 1 else "\\hline\n")
    lines += [RULE, "\\end{tabular}}\n",
              "\\par\\vspace{2pt}{\\footnotesize\\raggedright DBLP and IMDb: each query ranks the true tail among 20 "
              "candidates (ties get the average rank); Precision, Recall and F1 pool all (query, candidate) pairs, "
              "positive at $\\sigma(s) \\geq 0.5$; seeds 1566911444, 20241017, 20251017. NELL-995 (dataset README "
              "protocol): filtered ranking over all 74{,}536 entities in both directions (pessimistic ties); "
              "Precision, Recall and F1 are macro-averaged over the positive and negative class on the true answer and "
              "its 50 fixed negatives, positive at raw score $> 0$; seeds 1024, 42, 1337. Mean $\\pm$ population "
              "standard deviation over seeds; ZS is one frozen run (no $\\pm$). Invariant-arm models and scores are bitwise identical "
              "across variants, so they are shown once (v1--v$n$).\\par}\n",
              "\\end{table*}\n"]
    return "".join(lines)


def invariance_table(data):
    lines = [TABLE_HEAD, SPACING,
             "\\caption{MOTIF: link prediction degree of invariance. Mean $\\pm$ standard deviation over seeds of the "
             "pairwise ranking comparisons across graph variants.}\n",
             "\\label{tab:motif-lp-invariance}\n\\adjustbox{max width=\\textwidth}{%\n",
             "\\begin{tabular}{|l|l|l|c|c|c|}\n", RULE,
             "\\textbf{Dataset} & \\textbf{Method} & \\textbf{Comparison} & \\textbf{Kendall-$\\tau$} & "
             "\\textbf{Kendall-$\\tau$@1} & \\textbf{Kendall-$\\tau$@3} \\\\\n", "\\hline\n"]
    for key, label, _, _, variants, *_ in DATASETS:
        blocks = [("MOTIF (ZS)", data[key]["ZS"][0], False), ("MOTIF (FT)", data[key]["FT"][0], False),
                  ("MOTIF (FT, Inv.)", data[key]["FT"][1], True)]
        npairs = len(variants) * (len(variants) - 1) // 2
        nrows = 2 * npairs + 1
        for bi, (name, summary, collapse) in enumerate(blocks):
            pairs = list(summary["pairs"].items())
            if collapse:
                pairs = [(("all", "pairs"), {k: (1.0, 0.0) for k in ("tau", "tau@1", "tau@3")})]
                if any(p[k] != (1.0, 0.0) for _, p in summary["pairs"].items() for k in p):
                    raise ValueError(f"{label} {name}: invariant pairs are not all 1")
            for ri, ((a, b), p) in enumerate(pairs):
                first = f"\\multirow{{{nrows}}}{{*}}{{{label}}}" if bi == 0 and ri == 0 else ""
                meth = f"\\multirow{{{len(pairs)}}}{{*}}{{{name}}}" if ri == 0 else ""
                comp = "all pairs" if collapse else f"{a} vs. {b}"
                lines.append(f"{first} & {meth} & {comp} & " + " & ".join(cell(name, p[k]) for k in ("tau", "tau@1", "tau@3"))
                             + " \\\\\n")
            lines.append("\\cline{2-6}\n" if bi < len(blocks) - 1 else "\\hline\n")
    lines += [RULE, "\\end{tabular}}\n",
              "\\par\\vspace{2pt}{\\footnotesize\\raggedright Kendall-$\\tau$ is the per-query $\\tau_b$ between two "
              "variants' candidate scores (NELL-995: the answer and its 50 negatives, per direction), averaged over queries. Kendall-$\\tau$@$k$ is $\\tau_b$ between the two "
              "variants' per-query Hits@$k$ indicator vectors across test queries (lab METRICS.md \\S4.2). FT compares "
              "independently trained models at the same seed. ZS is one frozen run (no $\\pm$).\\par}\n",
              "\\end{table*}\n"]
    return "".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, default=R / "overleaf_lp")
    args = parser.parse_args()
    data = {key: load_nell(list(variants), zs, o, i) if ds == "nell" else load(ds, task, list(variants), zs, o, i)
            for key, _, ds, task, variants, zs, o, i in DATASETS}
    args.output.mkdir(parents=True, exist_ok=True)
    for name, text in (("summary", summary_table(data)), ("results", results_table(data)),
                       ("invariance", invariance_table(data))):
        (args.output / f"{name}.tex").write_text(text, encoding="utf-8")
    print(f"Wrote {args.output}/{{summary,results,invariance}}.tex")


if __name__ == "__main__":
    main()
