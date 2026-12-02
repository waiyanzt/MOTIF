import os

import torch

import triton
import triton.language as tl


# Deterministic (atomic-free) reductions for the Triton kernels. They are used by default;
# MOTIF_DETERMINISTIC=0 restores the original atomic kernels.
#
# The original kernels accumulate with tl.atomic_add, so the order of the floating-point
# additions depends on thread scheduling and two runs with the same seed and input drift apart.
# Here every output row is written by exactly one program, in a fixed order:
#
#   * a "pull" over a CSR whose rows are the outputs (the forward kernels already work this way), or
#   * a two-pass sorted-segment sum: items are sorted by output row and split into fixed chunks; each
#     program sums its chunk sequentially and stores one partial per (chunk, row) "run" to its own
#     slot (tl.store, no atomics); a second kernel sums the runs of each row in run order.
#
# Results are bitwise reproducible for a fixed graph, GPU type and chunk size. They can differ from the
# atomic kernels in the last bits, because the additions are grouped differently. Measured on DBLP
# fine-tuning (V100, 1000 steps): two atomic runs with the same seed and input already differed in the
# 7th digit of the step-1 gradient norm and ended with different weights and best steps; two runs with
# these kernels were bitwise identical at every step, at the same speed. Bitwise reproducibility is
# required for the invariant arm, where identical inputs must give identical models (Kendall-tau = 1).

CHUNK = 256


def enabled():
    return os.environ.get("MOTIF_DETERMINISTIC", "1") != "0"


def make_runs(keys, num_segments, chunk=CHUNK):
    """Split items sorted by `keys` into runs of equal key within one chunk; CSR of runs per key."""
    n = keys.numel()
    position = torch.arange(n, device=keys.device)
    boundary = torch.ones(n, dtype=torch.bool, device=keys.device)
    if n > 1:
        boundary[1:] = (keys[1:] != keys[:-1]) | (position[1:] // chunk != position[:-1] // chunk)
    run_ids = torch.cumsum(boundary.to(torch.int64), 0) - 1
    run_keys = keys[boundary]
    # integer counts are exact, so bincount's atomics cannot change the result
    counts = torch.bincount(run_keys, minlength=num_segments)
    run_ptr = torch.zeros(num_segments + 1, dtype=torch.int64, device=keys.device)
    run_ptr[1:] = torch.cumsum(counts, 0)
    return run_ids.contiguous(), run_ptr, int(run_keys.numel())


@triton.jit
def runs_reduce_kernel(out, partial, run_ptr, IN_CHAN: tl.constexpr, WG_SIZE: tl.constexpr):
    # out[s] = sum_{r in run_ptr[s]:run_ptr[s+1]} partial[r], summed in run order
    s = tl.program_id(0)
    feat_offsets = tl.arange(0, WG_SIZE) + tl.program_id(1) * WG_SIZE
    feat_valid_mask = feat_offsets < IN_CHAN
    start = tl.load(run_ptr + s)
    end = tl.load(run_ptr + s + 1)
    acc = tl.zeros((WG_SIZE,), dtype=tl.float32)
    for r in range(start, end):
        acc += tl.load(partial + r * IN_CHAN + feat_offsets, feat_valid_mask, 0.0)
    tl.store(out + s * IN_CHAN + feat_offsets, acc, feat_valid_mask)


def reduce_runs(partial, run_ptr, num_segments, num_features, wg_size, num_warps):
    out = torch.empty((num_segments, num_features), dtype=partial.dtype, device=partial.device)
    if num_segments > 0:
        grid = (num_segments, triton.cdiv(num_features, wg_size))
        runs_reduce_kernel[grid](out, partial, run_ptr, num_features, wg_size, num_warps=num_warps)
    return out


# ----------------------------------------------------------------------------- entity graph (RelConvSumAggr)
@triton.jit
def edge_type_partial_kernel(
      partial,       # output [num_runs, IN_CHAN]
      run_ids,       # run of every edge, edges sorted by type, shape [num_edges]
      src,           # source node (gradient target of h_in) of every sorted edge
      dst,           # output node of every sorted edge
      h_in,          # [num_nodes_src, IN_CHAN]
      dh_out,        # [num_nodes_dst, IN_CHAN]
      NUM_E,
      IN_CHAN        : tl.constexpr,
      CHUNK          : tl.constexpr,
      WG_SIZE        : tl.constexpr,
    ):
    # partial[run] = sum_{edges k in run} dh_out[dst_k] * h_in[src_k]
    start = tl.program_id(0) * CHUNK
    end = tl.minimum(start + CHUNK, NUM_E)
    feat_offsets = tl.arange(0, WG_SIZE) + tl.program_id(1) * WG_SIZE
    feat_valid_mask = feat_offsets < IN_CHAN
    cur_run = tl.load(run_ids + start)
    acc = tl.zeros((WG_SIZE,), dtype=tl.float32)
    for k in range(start, end):
        run = tl.load(run_ids + k)
        if run != cur_run:
            tl.store(partial + cur_run * IN_CHAN + feat_offsets, acc, feat_valid_mask)
            acc = tl.zeros((WG_SIZE,), dtype=tl.float32)
            cur_run = run
        s = tl.load(src + k)
        d = tl.load(dst + k)
        acc += tl.load(dh_out + d * IN_CHAN + feat_offsets, feat_valid_mask, 0.0) * \
               tl.load(h_in + s * IN_CHAN + feat_offsets, feat_valid_mask, 0.0)
    tl.store(partial + cur_run * IN_CHAN + feat_offsets, acc, feat_valid_mask)


def relconv_sum_backward(forward_kernel, h_out_grad, rowptr, indices, h_in, edge_types, rel_features,
                         work_group_size, num_warps=32):
    """Atomic-free gradients of out[i] = sum_{e in row i} h_in[col_e] * rels[type_e]."""
    h_out_grad = h_out_grad.contiguous()
    num_out, num_features = h_out_grad.shape
    num_src = h_in.shape[0]
    num_rels = rel_features.shape[0]
    num_work_groups = triton.cdiv(num_features, work_group_size)
    rows = torch.repeat_interleave(torch.arange(num_out, device=rowptr.device), rowptr[1:] - rowptr[:-1],
                                   output_size=indices.numel())

    # dh_in[j] = sum_{edges e with col_e = j} dh_out[row_e] * rels[type_e]: the forward kernel on the
    # transposed CSR (edges grouped by source, original order kept inside a group).
    by_src = torch.sort(indices, stable=True)[1]
    rowptr_t = torch.zeros(num_src + 1, dtype=rowptr.dtype, device=rowptr.device)
    rowptr_t[1:] = torch.cumsum(torch.bincount(indices, minlength=num_src), 0)
    h_in_grad = torch.empty_like(h_in)
    if num_src > 0:
        forward_kernel[(num_src, num_work_groups)](
            h_in_grad, rowptr_t, rows[by_src].contiguous(), h_out_grad, edge_types[by_src].contiguous(),
            rel_features, num_features, work_group_size, num_warps=num_warps)

    # drel[t] = sum_{edges e of type t} dh_out[row_e] * h_in[col_e]: two-pass sorted-segment sum.
    types, by_type = torch.sort(edge_types, stable=True)
    run_ids, run_ptr, num_runs = make_runs(types, num_rels)
    partial = torch.empty((num_runs, num_features), dtype=h_in.dtype, device=h_in.device)
    num_e = types.numel()
    if num_e > 0:
        edge_type_partial_kernel[(triton.cdiv(num_e, CHUNK), num_work_groups)](
            partial, run_ids, indices[by_type].contiguous(), rows[by_type].contiguous(), h_in, h_out_grad,
            num_e, num_features, CHUNK, work_group_size, num_warps=4)
    rel_in_grad = reduce_runs(partial, run_ptr, num_rels, num_features, work_group_size, 4)
    return h_in_grad, rel_in_grad


# ----------------------------------------------------------------------------- relation hypergraph
@triton.jit
def hyper_segment_partial_forward(
      partial,       # output [num_runs, IN_CHAN]
      run_ids,       # run of every sorted incidence, shape [num_inc]
      hp_index,      # row of hp for every source, shape [NUM_SRC, num_inc]
      hp,            # factor table [num_nodes * P, IN_CHAN]
      NUM_INC,
      IN_CHAN        : tl.constexpr,
      NUM_SRC        : tl.constexpr,
      CHUNK          : tl.constexpr,
      WG_SIZE        : tl.constexpr,
    ):
    # Same products as triton_hyper_segment.hyper_segment_sum_kernel_forward, stored per run.
    start = tl.program_id(0) * CHUNK
    end = tl.minimum(start + CHUNK, NUM_INC)
    feat_offsets = tl.arange(0, WG_SIZE) + tl.program_id(1) * WG_SIZE
    feat_valid_mask = feat_offsets < IN_CHAN
    cur_run = tl.load(run_ids + start)
    acc = tl.zeros((WG_SIZE,), dtype=tl.float32)
    for k in range(start, end):
        run = tl.load(run_ids + k)
        if run != cur_run:
            tl.store(partial + cur_run * IN_CHAN + feat_offsets, acc, feat_valid_mask)
            acc = tl.zeros((WG_SIZE,), dtype=tl.float32)
            cur_run = run
        prod = tl.full((WG_SIZE,), 1, dtype=tl.float32)
        for q in tl.static_range(NUM_SRC):
            row = tl.load(hp_index + q * NUM_INC + k)
            prod *= tl.load(hp + row * IN_CHAN + feat_offsets, feat_valid_mask, 0.0)
        acc += prod
    tl.store(partial + cur_run * IN_CHAN + feat_offsets, acc, feat_valid_mask)


@triton.jit
def hyper_segment_partial_backward(
      partial,       # output [num_runs, IN_CHAN]
      run_ids,       # run of every pair, pairs sorted by hp row, shape [num_pairs]
      grad_inc,      # incidence of every pair
      grad_place,    # place q of the source within its incidence
      seg_ids,       # segment (dst * NUM_TYPES + type) of every incidence
      hp_index,      # row of hp for every source, shape [NUM_SRC, num_inc]
      hp,            # factor table [num_nodes * P, IN_CHAN]
      gr,            # gradient table [num_nodes * NUM_TYPES, IN_CHAN]
      NUM_INC,
      NUM_PAIRS,
      IN_CHAN        : tl.constexpr,
      NUM_SRC        : tl.constexpr,
      CHUNK          : tl.constexpr,
      WG_SIZE        : tl.constexpr,
    ):
    # Same products as triton_hyper_segment.hyper_segment_sum_kernel_backward, stored per run.
    start = tl.program_id(0) * CHUNK
    end = tl.minimum(start + CHUNK, NUM_PAIRS)
    feat_offsets = tl.arange(0, WG_SIZE) + tl.program_id(1) * WG_SIZE
    feat_valid_mask = feat_offsets < IN_CHAN
    cur_run = tl.load(run_ids + start)
    acc = tl.zeros((WG_SIZE,), dtype=tl.float32)
    for i in range(start, end):
        run = tl.load(run_ids + i)
        if run != cur_run:
            tl.store(partial + cur_run * IN_CHAN + feat_offsets, acc, feat_valid_mask)
            acc = tl.zeros((WG_SIZE,), dtype=tl.float32)
            cur_run = run
        k = tl.load(grad_inc + i)
        place = tl.load(grad_place + i)
        seg = tl.load(seg_ids + k)
        prod = tl.load(gr + seg * IN_CHAN + feat_offsets, feat_valid_mask, 0.0)
        for q in tl.static_range(NUM_SRC):
            if place != q:
                row = tl.load(hp_index + q * NUM_INC + k)
                prod *= tl.load(hp + row * IN_CHAN + feat_offsets, feat_valid_mask, 0.0)
        acc += prod
    tl.store(partial + cur_run * IN_CHAN + feat_offsets, acc, feat_valid_mask)


def hyper_plan_runs(plan, num_nodes, num_types, num_pos, chunk):
    """Add (and cache in the plan) the run layouts of the forward incidences and backward pairs."""
    key = ("runs", num_nodes, num_types, num_pos, chunk)
    if key not in plan:
        forward = make_runs(plan["seg_ids"], num_nodes * num_types, chunk)
        backward = make_runs(plan["grad_rows"], num_nodes * num_pos, chunk)
        plan[key] = (forward, backward)
    return plan[key]


def hyper_segment_forward(plan, hp, num_nodes, num_types, num_pos, num_features, chunk, wg_size, num_warps):
    (run_ids, run_ptr, num_runs), _ = hyper_plan_runs(plan, num_nodes, num_types, num_pos, chunk)
    partial = torch.empty((num_runs, num_features), dtype=hp.dtype, device=hp.device)
    num_inc = plan["seg_ids"].numel()
    if num_inc > 0:
        grid = (triton.cdiv(num_inc, chunk), triton.cdiv(num_features, wg_size))
        hyper_segment_partial_forward[grid](
            partial, run_ids, plan["hp_index"], hp, num_inc,
            num_features, plan["hp_index"].shape[0], chunk, wg_size, num_warps=num_warps)
    return reduce_runs(partial, run_ptr, num_nodes * num_types, num_features, wg_size, num_warps)


def hyper_segment_backward(plan, hp, gr, num_nodes, num_types, num_pos, num_features, chunk, wg_size, num_warps):
    _, (run_ids, run_ptr, num_runs) = hyper_plan_runs(plan, num_nodes, num_types, num_pos, chunk)
    partial = torch.empty((num_runs, num_features), dtype=hp.dtype, device=hp.device)
    num_pairs = plan["grad_rows"].numel()
    if num_pairs > 0:
        grid = (triton.cdiv(num_pairs, chunk), triton.cdiv(num_features, wg_size))
        hyper_segment_partial_backward[grid](
            partial, run_ids, plan["grad_inc"], plan["grad_place"], plan["seg_ids"], plan["hp_index"],
            hp, gr, plan["seg_ids"].numel(), num_pairs,
            num_features, plan["hp_index"].shape[0], chunk, wg_size, num_warps=num_warps)
    return reduce_runs(partial, run_ptr, num_nodes * num_pos, num_features, wg_size, num_warps)
