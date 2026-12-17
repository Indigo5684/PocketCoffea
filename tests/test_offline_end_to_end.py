"""Yields of the base processor against values computed with numpy.

Offline: synthetic NanoAOD written with uproot, coffea's iterative executor, no EOS and no
proxy. The default parameters need /cvmfs.
"""
import json

import awkward as ak
import numpy as np
import pytest
import uproot
from coffea import processor
from coffea.nanoevents import NanoAODSchema

from pocket_coffea.lib.cut_functions import get_nObj_less, get_nObj_min
from pocket_coffea.lib.hist_manager import Axis, HistConf
from pocket_coffea.lib.weights import WeightLambda
from pocket_coffea.lib.weights.common import common_weights
from pocket_coffea.parameters import defaults
from pocket_coffea.parameters.cuts import passthrough
from pocket_coffea.utils.configurator import Configurator
from pocket_coffea.workflows.base import BaseProcessorABC

XSEC = 88.29
MC, DATA = "TT_2018", "DATA_2018"
NBINS = 8

# A weight of 2, 3 (up) and 1 (down) for every event
FLAT = WeightLambda.wrap_func(
    "endtoend_flat", lambda p, m, e, s, v: [np.full(s, x) for x in (2.0, 3.0, 1.0)], has_variations=True
)
FLAT_VARIATIONS = {"nominal": 2.0, "endtoend_flatUp": 3.0, "endtoend_flatDown": 1.0}


class JetCounter(BaseProcessorABC):
    def apply_object_preselection(self, variation):
        self.events["JetGood"] = self.events.Jet[self.events.Jet.pt > 30]

    def count_objects(self, variation):
        self.events["nJetGood"] = ak.num(self.events.JetGood)


def write_nano(path, n, rng, isMC):
    """Write n events; return the generator weights, the skim decision and the number of good jets."""
    njet = rng.integers(0, 6, n)
    jets = ak.zip({k: ak.unflatten(rng.uniform(lo, hi, njet.sum()).astype(np.float32), njet)
                   for k, (lo, hi) in {"pt": (10, 100), "eta": (-2.4, 2.4), "phi": (-3.1, 3.1), "mass": (5, 20)}.items()})
    genw = (rng.uniform(20, 100, n) * np.where(rng.random(n) < 0.3, -1, 1)).astype(np.float32)
    branches = {"Jet": jets, "run": np.full(n, 315257, np.uint32), "luminosityBlock": np.ones(n, np.uint32),
                "event": np.arange(n, dtype=np.uint64)}
    if isMC:
        branches["genWeight"] = genw
    with uproot.recreate(path) as f:
        f["Events"] = branches
    return (genw.astype(np.float64), ak.to_numpy(ak.any(jets.pt >= 20, axis=1)),
            ak.to_numpy(ak.sum(jets.pt > 30, axis=1)))


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    d = tmp_path_factory.mktemp("end_to_end")
    rng = np.random.default_rng(1)
    # two files of simulation, so that the sums are accumulated over files and chunks
    parts = [write_nano(d / f"tt_{i}.root", n, rng, True) for i, n in enumerate((2500, 1500))]
    genw, mc_skim, mc_njet = (np.concatenate(arrays) for arrays in zip(*parts))
    _, data_skim, data_njet = write_nano(d / "data.root", 1200, rng, False)
    datasets = {
        MC: {"metadata": {"sample": "TT", "year": "2018", "isMC": "True", "xsec": str(XSEC), "nevents": "4000"},
             "files": [str(d / "tt_0.root"), str(d / "tt_1.root")]},
        DATA: {"metadata": {"sample": "DATA", "year": "2018", "isMC": "False", "era": "A", "primaryDataset": "X",
                            "nevents": "1200"},
               "files": [str(d / "data.root")]},
    }
    with open(d / "datasets.json", "w") as f:
        json.dump(datasets, f)
    return {"json": str(d / "datasets.json"), "genw": genw, "mc": (mc_skim, mc_njet), "data": (data_skim, data_njet)}


def run(sample, weights, subsamples=None, workflow_options=None):
    cfg = Configurator(
        parameters=defaults.get_default_parameters(),
        datasets={"jsons": [sample["json"]],
                  "filter": {"samples": ["TT", "DATA"], "samples_exclude": [], "year": ["2018"]},
                  "subsamples": subsamples or {}},
        workflow=JetCounter,
        workflow_options=workflow_options or {},
        skim=[get_nObj_min(1, minpt=20.0, coll="Jet")],
        preselections=[passthrough],
        categories={"baseline": [passthrough], "2j": [get_nObj_min(2, coll="JetGood")]},
        weights={"common": {"inclusive": weights, "bycategory": {}}, "bysample": {}},
        weights_classes=common_weights + [FLAT],
        calibrators=[],
        variations={"weights": {"common": {"inclusive": [FLAT.name], "bycategory": {}}, "bysample": {}}},
        variables={"nJetGood": HistConf([Axis(coll="events", field="nJetGood", bins=NBINS, start=0, stop=NBINS, label="n")])},
        columns={},
    )
    cfg.load()
    runner = processor.Runner(executor=processor.IterativeExecutor(status=False), chunksize=1000,
                              schema=NanoAODSchema, format="root")
    out = runner(cfg.filesets, treename="Events", processor_instance=cfg.processor_instance)
    return out, cfg.parameters.lumi.picobarns["2018"]["tot"] * XSEC


def check(out, sample_name, dataset, weights, njet, selection, variation="nominal"):
    """Compare the histogram, its variances, the cutflow, sumw and sumw2 with the weights of the selected events."""
    for cat, in_cat in {"baseline": selection, "2j": selection & (njet >= 2)}.items():
        w = weights[in_cat]
        h = out["variables"]["nJetGood"][sample_name][dataset]
        h = h[{"cat": cat, "variation": variation} if dataset == MC else {"cat": cat}]
        for field, per_event in (("value", w), ("variance", w**2)):
            expected = np.bincount(njet[in_cat], weights=per_event, minlength=NBINS)
            np.testing.assert_allclose(h.view()[field], expected, rtol=1e-5, atol=1e-9 * per_event.sum(),
                                       err_msg=f"{sample_name} {cat} {variation} {field}")
        assert out["cutflow"][cat][dataset][sample_name]["nominal"] == in_cat.sum()
        if dataset != MC or variation != "nominal":
            continue  # sumw and sumw2 hold the nominal weights of simulation only
        assert out["sumw"][cat][dataset][sample_name][variation] == pytest.approx(w.sum(), rel=1e-5)
        assert out["sumw2"][cat][dataset][sample_name][variation] == pytest.approx((w**2).sum(), rel=1e-5)


@pytest.mark.parametrize("genweight", ["genWeight", "signOf_genWeight"])
def test_simulation_is_normalized_to_the_sum_of_generator_weights(sample, genweight):
    out, lumi_xsec = run(sample, [genweight, "lumi", "XS", FLAT.name])
    skim, njet = sample["mc"]
    gen = sample["genw"] if genweight == "genWeight" else np.sign(sample["genw"])
    # the sum is over all the events, before the skim
    for variation, factor in FLAT_VARIATIONS.items():
        check(out, "TT", MC, factor * lumi_xsec * gen / gen.sum(), njet, skim, variation)
    assert out["sum_genweights"][MC] == pytest.approx(sample["genw"].sum(), rel=1e-5)
    assert out["sum_signOf_genweights"][MC] == np.sign(sample["genw"]).sum()
    assert out["cutflow"]["initial"][MC] == len(skim)
    assert out["cutflow"]["skim"][MC] == skim.sum()


def test_subsamples_are_normalized_to_the_whole_sample(sample):
    subsamples = {"TT": {"few": [get_nObj_less(3, coll="JetGood")], "many": [get_nObj_min(3, coll="JetGood")]}}
    out, lumi_xsec = run(sample, ["genWeight", "lumi", "XS", FLAT.name], subsamples=subsamples)
    skim, njet = sample["mc"]
    weights = lumi_xsec * sample["genw"] / sample["genw"].sum()
    for variation, factor in FLAT_VARIATIONS.items():
        check(out, "TT__few", MC, factor * weights, njet, skim & (njet < 3), variation)
        check(out, "TT__many", MC, factor * weights, njet, skim & (njet >= 3), variation)


def test_donotscale_sumgenweights(sample):
    out, lumi_xsec = run(sample, ["genWeight", "lumi", "XS", FLAT.name],
                         workflow_options={"donotscale_sumgenweights": True})
    skim, njet = sample["mc"]
    check(out, "TT", MC, 2 * lumi_xsec * sample["genw"], njet, skim)


def test_sample_without_generator_weight_is_not_rescaled(sample):
    out, lumi_xsec = run(sample, ["lumi", "XS", FLAT.name])
    skim, njet = sample["mc"]
    check(out, "TT", MC, np.full(len(skim), 2 * lumi_xsec), njet, skim)


def test_data_is_counted(sample):
    out, _ = run(sample, ["genWeight", "lumi", "XS", FLAT.name])
    skim, njet = sample["data"]
    check(out, "DATA", DATA, np.ones(len(skim)), njet, skim)
    assert DATA not in out["sum_genweights"]
