"""Check the atomic-free kernels (MOTIF_DETERMINISTIC=1) against the default kernels and plain PyTorch.

For random graphs it requires, for the entity kernel (RelConvSumAggr) and the relation-hypergraph kernel
(HyperRelConvSumAggrSegmented):
  * deterministic outputs and gradients match a float64 PyTorch reference (rtol 1e-5),
  * they match the default atomic kernels to the same tolerance,
  * two deterministic runs are bitwise identical (the default kernels are reported for contrast).

    MOTIF_DETERMINISTIC=0 python script/test_deterministic_kernels.py   # on a GPU node
"""
import os
import sys
from pathlib import Path

import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from motif.rspmm.triton_rspmm import RelConvSumAggr  # noqa: E402
from motif.rspmm.triton_hyper_segment import HyperRelConvSumAggrSegmented, _plan_cache  # noqa: E402
from motif.util import coo_to_csr  # noqa: E402


def run(fn, deterministic):
    os.environ["MOTIF_DETERMINISTIC"] = "1" if deterministic else "0"
    _plan_cache.clear()
    return fn()


def entity_case(num_nodes=3000, num_edges=60000, num_rels=24, features=256, seed=0):
    g = torch.Generator(device="cuda").manual_seed(seed)
    row = torch.randint(0, num_nodes, (num_edges,), device="cuda", generator=g)
    col = torch.randint(0, num_nodes, (num_edges,), device="cuda", generator=g)
    types = torch.randint(0, num_rels, (num_edges,), device="cuda", generator=g)
    h = torch.randn(num_nodes, features, device="cuda", generator=g)
    rel = torch.randn(num_rels, features, device="cuda", generator=g)
    grad = torch.randn(num_nodes, features, device="cuda", generator=g)
    rowptr, indices, etypes = coo_to_csr(row, col, types, num_nodes)

    def triton_fn():
        hh, rr = h.clone().requires_grad_(), rel.clone().requires_grad_()
        out = RelConvSumAggr.apply(hh, rowptr, indices, num_nodes, etypes, rr, 0)
        out.backward(grad)
        return out.detach(), hh.grad, rr.grad

    def reference():
        hh, rr = h.double().requires_grad_(), rel.double().requires_grad_()
        msg = hh[col] * rr[types]
        out = torch.zeros(num_nodes, features, dtype=torch.float64, device="cuda").index_add(0, row, msg)
        out.backward(grad.double())
        return out.detach(), hh.grad, rr.grad

    return triton_fn, reference


def hyper_case(num_nodes=50, num_inc=200000, num_types=7, num_src=2, num_pos=4, features=256, seed=1):
    g = torch.Generator(device="cuda").manual_seed(seed)
    dst = torch.sort(torch.randint(0, num_nodes, (num_inc,), device="cuda", generator=g))[0]
    rowptr = torch.zeros(num_nodes + 1, dtype=torch.long, device="cuda")
    rowptr[1:] = torch.cumsum(torch.bincount(dst, minlength=num_nodes), 0)
    indices = torch.randint(0, num_nodes, (num_src, num_inc), device="cuda", generator=g)  # 0 = padding node
    pos_index = torch.randint(1, num_pos, (num_src, num_inc), device="cuda", generator=g)
    types = torch.randint(0, num_types, (num_inc,), device="cuda", generator=g)
    h = torch.randn(num_nodes, features, device="cuda", generator=g) * 0.5
    rel = torch.randn(num_types, features, device="cuda", generator=g)
    pos = torch.randn(num_pos, features, device="cuda", generator=g) * 0.5
    grad = torch.randn(num_nodes, features, device="cuda", generator=g)

    def triton_fn():
        hh, rr = h.clone().requires_grad_(), rel.clone().requires_grad_()
        out = HyperRelConvSumAggrSegmented.apply(hh, rowptr, indices, num_nodes, types, rr, pos, pos_index, 0)
        out.backward(grad)
        return out.detach(), hh.grad, rr.grad

    def reference():
        hh, rr = h.double().requires_grad_(), rel.double().requires_grad_()
        factors = []
        for q in range(num_src):
            f = hh[indices[q]] + pos.double()[pos_index[q]]
            factors.append(torch.where((indices[q] == 0).unsqueeze(1), torch.ones_like(f), f))
        msg = rr[types] * torch.stack(factors).prod(0)
        out = torch.zeros(num_nodes, features, dtype=torch.float64, device="cuda").index_add(0, dst, msg)
        out.backward(grad.double())
        return out.detach(), hh.grad, rr.grad

    return triton_fn, reference


def close(a, b):
    return all(torch.allclose(x.double(), y.double(), rtol=1e-5, atol=1e-5 * float(y.abs().max())) for x, y in zip(a, b))


def bitwise(a, b):
    return all(torch.equal(x, y) for x, y in zip(a, b))


def main():
    ok = True
    for name, case in (("entity RelConvSumAggr", entity_case), ("relation HyperRelConvSumAggrSegmented", hyper_case)):
        triton_fn, reference = case()
        ref = reference()
        det1, det2 = run(triton_fn, True), run(triton_fn, True)
        atom1, atom2 = run(triton_fn, False), run(triton_fn, False)
        checks = {"deterministic ≈ float64 reference": close(det1, ref),
                  "deterministic ≈ default kernel": close(det1, atom1),
                  "deterministic run 1 == run 2 (bitwise)": bitwise(det1, det2)}
        print(f"== {name}")
        for check, passed in checks.items():
            print(f"  {'PASS' if passed else 'FAIL'}  {check}")
            ok &= passed
        print(f"  info  default kernel run 1 == run 2 (bitwise): {bitwise(atom1, atom2)}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
