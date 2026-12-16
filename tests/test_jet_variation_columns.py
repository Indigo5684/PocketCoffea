"""JetsCalibrator.calibrate returns the jets without the pt/mass columns of the variations.

Offline: synthetic jets, no correction files.
"""

import awkward as ak
import numpy as np
import pytest
from coffea.nanoevents.methods import nanoaod
from omegaconf import OmegaConf

from pocket_coffea.lib.calibrators.common.common import JetsCalibrator
from pocket_coffea.lib.jets import JET_SORTIDX_FIELD, jets_in_original_order

YEAR = "2024"
SOURCES = ["JES_Absolute", "JES_Regrouped_BBEC1", "JER"]
VARIATIONS = [f"AK4PFPuppi_{source}{shift}" for source in SOURCES for shift in ("Up", "Down")]
VARIED = [f"{q}_{source}_{d}" for source in SOURCES for q in ("pt", "mass") for d in ("up", "down")]


def make_jets():
    rng = np.random.default_rng(1)
    counts = rng.integers(0, 6, 200)
    n = counts.sum()
    raw_factor = rng.uniform(0.0, 0.3, n)
    pt = rng.uniform(10.0, 200.0, n)
    fields = {
        "pt": pt,
        "mass": pt / 10,
        "eta": rng.uniform(-5, 5, n),
        "phi": rng.uniform(-np.pi, np.pi, n),
        "charge": np.zeros(n),
        "rawFactor": raw_factor,
        "pt_raw": pt * (1 - raw_factor),
        "jec_factor": 1 / (1 - raw_factor),
        "jer_factor": np.ones(n),
        # written by jet_correction_corrlib for the nominal: they stay on the jets
        "pt_jer": pt,
        "mass_jer": pt / 10,
    }
    for source in SOURCES:
        for direction in ("up", "down"):
            # a different shift for each jet, so that the variations change the pt order
            shift = rng.uniform(0.7, 1.3, n)
            fields[f"pt_{source}_{direction}"] = pt * shift
            fields[f"mass_{source}_{direction}"] = pt / 10 * shift
    flat = ak.zip(fields, with_name="Jet", behavior=nanoaod.behavior)
    return ak.unflatten(flat, counts)


def make_calibrator(jets, sort_by_pt):
    params = OmegaConf.create({"jets_calibration": {
        "collection": {YEAR: {"AK4PFPuppi": "Jet"}},
        "sort_by_pt": {YEAR: {"AK4PFPuppi": sort_by_pt}},
    }})
    calibrator = JetsCalibrator(params, {"year": YEAR, "isMC": True}, do_variations=True)
    calibrator.jets_calibrated = {"Jet": jets}
    calibrator.jetcoll_to_alias = {"Jet": "AK4PFPuppi"}
    calibrator._variations = VARIATIONS
    return calibrator


@pytest.mark.parametrize("sort_by_pt", [True, False])
@pytest.mark.parametrize("variation", ["nominal", "other_calibratorUp", *VARIATIONS])
def test_variation_columns_are_not_on_the_jets(variation, sort_by_pt):
    jets = make_jets()
    out = make_calibrator(jets, sort_by_pt).calibrate(None, {}, variation)["Jet"]

    expected = [f for f in jets.fields if f not in VARIED] + [JET_SORTIDX_FIELD] * sort_by_pt
    assert sorted(out.fields) == sorted(expected)

    column = None
    if variation in VARIATIONS:
        source = variation[len("AK4PFPuppi_"):]
        column = source[:-2] + "_up" if source.endswith("Up") else source[:-4] + "_down"
    pt = jets[f"pt_{column}" if column else "pt"]
    mass = jets[f"mass_{column}" if column else "mass"]
    if sort_by_pt:
        assert ak.all(out.pt[:, :-1] >= out.pt[:, 1:])
        out = jets_in_original_order(out)
    assert ak.to_list(out.pt) == ak.to_list(pt)
    assert ak.to_list(out.mass) == ak.to_list(mass)
    assert ak.to_list(out.eta) == ak.to_list(jets.eta)


def test_jets_keep_their_methods_and_the_calibrator_its_columns():
    jets = make_jets()
    calibrator = make_calibrator(jets, sort_by_pt=True)
    out = calibrator.calibrate(None, {}, "nominal")["Jet"]
    assert type(out) is type(jets)
    assert ak.parameters(ak.flatten(out)) == ak.parameters(ak.flatten(jets))
    assert ak.to_list(ak.num(out.metric_table(out), axis=1)) == ak.to_list(ak.num(jets))
    # the next passes read them from here
    assert set(VARIED) <= set(calibrator.jets_calibrated["Jet"].fields)
