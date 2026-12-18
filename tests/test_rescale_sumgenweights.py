"""Known answers for BaseProcessorABC.rescale_sumgenweights.

Histograms, `sumw` and `sumw2` of a simulated dataset are divided by the sum of
generator weights chosen by the sample's inclusive weights: `sum_genweights` for
`genWeight`, `sum_signOf_genweights` for `signOf_genWeight` (squared for
`sumw2`). Data and samples with neither weight are left alone. Subsamples follow
their parent sample.
"""
from types import SimpleNamespace

import hist
import numpy as np
import pytest

from pocket_coffea.workflows.base import BaseProcessorABC


class _Processor(BaseProcessorABC):
    def apply_object_preselection(self, variation):
        pass

    def count_objects(self, variation):
        pass


SUM_GENW = {"D_gen": 4.0, "D_sign": 5.0, "D_both": 8.0, "D_none": 10.0}
SUM_SIGN = {"D_gen": 40.0, "D_sign": 2.0, "D_both": 16.0, "D_none": 20.0}

# sample -> (inclusive weights, isMC, dataset, subsamples)
SAMPLES = {
    "Gen": (["genWeight", "lumi"], True, "D_gen", ["a", "b"]),
    "Sign": (["signOf_genWeight", "lumi"], True, "D_sign", ["x"]),
    "Both": (["genWeight", "signOf_genWeight"], True, "D_both", []),
    "None": (["lumi"], True, "D_none", []),
    "DATA": ([], False, "D_data", []),
}
# Expected divisor for each sample (None: not rescaled)
DIVISOR = {"Gen": 4.0, "Sign": 2.0, "Both": 8.0, "None": None, "DATA": None}


def _make_processor():
    proc = _Processor.__new__(_Processor)
    reversed_map = {}
    for sample, (_, _, _, subs) in SAMPLES.items():
        reversed_map[sample] = sample
        reversed_map.update({f"{sample}__{s}": sample for s in subs})
    proc.cfg = SimpleNamespace(
        subsamples_reversed_map=reversed_map,
        samples_metadata={s: {"isMC": v[1]} for s, v in SAMPLES.items()},
        weights_config={s: {"inclusive": v[0]} for s, v in SAMPLES.items()},
    )
    return proc


def _hist(value):
    h = hist.Hist(hist.axis.Regular(2, 0, 2, name="x"), storage=hist.storage.Weight())
    h.fill(x=[0.5, 1.5], weight=[value, value])
    return h


def _names(sample):
    _, _, _, subs = SAMPLES[sample]
    return [sample] + [f"{sample}__{s}" for s in subs]


def _make_output():
    output = {
        "sum_genweights": {d: v for d, v in SUM_GENW.items()},
        "sum_signOf_genweights": {d: v for d, v in SUM_SIGN.items()},
        "variables": {"var": {}},
        "sumw": {"cat": {}},
        "sumw2": {"cat": {}},
    }
    for sample, (_, _, dataset, _) in SAMPLES.items():
        for name in _names(sample):
            # Histograms are keyed by (sub)sample, then dataset
            output["variables"]["var"][name] = {dataset: _hist(16.0)}
        # sumw and sumw2 are keyed by dataset, then (sub)sample, primary first
        output["sumw"]["cat"][dataset] = {
            name: {"nominal": 16.0, "JES_Up": 32.0} for name in _names(sample)}
        output["sumw2"]["cat"][dataset] = {
            name: {"nominal": 64.0, "JES_Up": 128.0} for name in _names(sample)}
    return output


@pytest.fixture
def rescaled(capsys):
    proc = _make_processor()
    output = _make_output()
    proc.rescale_sumgenweights(output)
    return output, capsys.readouterr().out


@pytest.mark.parametrize("sample", list(SAMPLES))
def test_histograms(rescaled, sample):
    output, _ = rescaled
    dataset = SAMPLES[sample][2]
    div = DIVISOR[sample] or 1.0
    for name in _names(sample):
        h = output["variables"]["var"][name][dataset]
        np.testing.assert_allclose(h.values(), [16.0 / div] * 2)
        np.testing.assert_allclose(h.variances(), [256.0 / div**2] * 2)


@pytest.mark.parametrize("sample", list(SAMPLES))
def test_sumw_and_sumw2(rescaled, sample):
    output, _ = rescaled
    dataset = SAMPLES[sample][2]
    div = DIVISOR[sample] or 1.0
    for name in _names(sample):
        assert output["sumw"]["cat"][dataset][name] == pytest.approx(
            {"nominal": 16.0 / div, "JES_Up": 32.0 / div})
        assert output["sumw2"]["cat"][dataset][name] == pytest.approx(
            {"nominal": 64.0 / div**2, "JES_Up": 128.0 / div**2})


def test_both_weights_warns_and_uses_sum_genweights(rescaled):
    _, out = rescaled
    assert "Both genWeight and signOf_genWeight" in out
    assert "Using sum_genweights for rescaling by default" in out


def test_dataset_without_sum_is_not_rescaled():
    proc = _make_processor()
    output = _make_output()
    del output["sum_genweights"]["D_gen"]
    proc.rescale_sumgenweights(output)
    np.testing.assert_allclose(output["variables"]["var"]["Gen"]["D_gen"].values(), [16.0, 16.0])
    assert output["sumw"]["cat"]["D_gen"]["Gen"]["nominal"] == 16.0
    assert output["sumw2"]["cat"]["D_gen"]["Gen"]["nominal"] == 64.0
