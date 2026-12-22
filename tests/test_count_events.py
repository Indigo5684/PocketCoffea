"""`count_events` fills the cutflow, sumw and sumw2 of each category (offline)."""
from collections import defaultdict
from types import SimpleNamespace

import awkward as ak
import numpy as np
import pytest

from pocket_coffea.workflows import base
from pocket_coffea.workflows.base import BaseProcessorABC

RNG = np.random.default_rng(37)
WEIGHT = RNG.normal(1.0, 0.5, 1000)
MASKS = {"all": np.ones(1000, dtype=bool), "sel": RNG.random(1000) < 0.3}
SUBSAMPLE = RNG.random(1000) < 0.5


class Weights:
    def get_weight(self, category):
        return WEIGHT

    def get_weight_only_subsample(self, subsample, category):
        return np.full(1000, 2.0)


def processor(masks, multidim=False, subsamples=False):
    tree = lambda: defaultdict(dict)
    return SimpleNamespace(
        _categories=SimpleNamespace(get_masks=lambda: list(masks.items()), is_multidim=multidim),
        _subsamples={"DY": SimpleNamespace(get_masks=lambda: [("odd", SUBSAMPLE)])},
        _hasSubsamples=subsamples, _sample="DY", _dataset="DY_2018", _isMC=True,
        weights_manager=Weights(),
        output={"cutflow": tree(), "sumw": tree(), "sumw2": tree()},
    )


def counted(proc, key, category, sample="DY"):
    return proc.output[key][category]["DY_2018"][sample]["nominal"]


def test_numpy_masks_are_summed_without_awkward(monkeypatch):
    def ak_sum(*args, **kwargs):
        raise AssertionError("numpy arrays must not be summed through awkward")

    monkeypatch.setattr(base.ak, "sum", ak_sum)
    BaseProcessorABC.count_events(processor(MASKS, subsamples=True), "nominal")


def test_counts_and_sums():
    proc = processor(MASKS, subsamples=True)
    BaseProcessorABC.count_events(proc, "nominal")
    for category, mask in MASKS.items():
        cutflow, sumw, sumw2 = (counted(proc, key, category) for key in ("cutflow", "sumw", "sumw2"))
        assert (type(cutflow), type(sumw), type(sumw2)) == (np.int64, np.float64, np.float64)
        assert cutflow == mask.sum()
        assert sumw == pytest.approx(WEIGHT[mask].sum(), rel=1e-12)
        assert sumw2 == pytest.approx((WEIGHT[mask] ** 2).sum(), rel=1e-12)
        both = mask & SUBSAMPLE
        assert counted(proc, "cutflow", category, "DY__odd") == both.sum()
        assert counted(proc, "sumw", category, "DY__odd") == pytest.approx(2 * WEIGHT[both].sum(), rel=1e-12)


def test_multidimensional_mask_counts_events():
    mask = ak.Array([[True, False], [], [False, False], [False, True]] * 250)
    proc = processor({"jets": mask}, multidim=True)
    BaseProcessorABC.count_events(proc, "nominal")
    assert counted(proc, "cutflow", "jets") == 500
    assert counted(proc, "sumw", "jets") == pytest.approx(WEIGHT[np.tile([True, False, False, True], 250)].sum())
