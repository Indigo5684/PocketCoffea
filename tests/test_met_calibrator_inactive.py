"""METCalibrator with the Type-1 recomputation switched off for a dataset keeps the NanoAOD MET.

With the default parameters, Run 2 data have ``apply_data: False``: their MET must stay the
NanoAOD (Type-1 corrected) MET, not become the raw MET, while simulation is recomputed.
"""
import awkward as ak
import numpy as np
import pytest

from pocket_coffea.lib.calibrators.common.common import METCalibrator
from pocket_coffea.parameters import defaults


@pytest.fixture(scope="module")
def params():
    return defaults.get_default_parameters()


def _jet(pt, phi):
    return {"pt": pt, "eta": 0.0, "phi": phi, "rawFactor": 0.0, "muonSubtrFactor": 0.0,
            "chEmEF": 0.0, "neEmEF": 0.0}


def _events(met, raw_met):
    # Jets below the 15 GeV threshold: the recomputed Type-1 MET equals the raw MET.
    return ak.Array([{
        raw_met: {"pt": 40.0, "phi": 0.5},
        met: {"pt": 50.0, "phi": 1.0},
        "Jet": [_jet(10.0, 0.0)],
        "CorrT1METJet": [{"rawPt": 5.0, "eta": 0.0, "phi": 0.0, "rawFactor": 0.0,
                          "muonSubtrFactor": 0.0, "EmEF": 0.0}],
    }, {
        raw_met: {"pt": 60.0, "phi": -2.0},
        met: {"pt": 70.0, "phi": -1.5},
        "Jet": [],
        "CorrT1METJet": [],
    }])


@pytest.mark.parametrize("year", ["2016_PreVFP", "2016_PostVFP", "2017", "2018", "2018_v15"])
def test_data_without_type1_keeps_nanoaod_met(params, year):
    cfg = params.met_calibration[year]
    assert not cfg.apply_data  # the case of the default parameters
    calibrator = METCalibrator(params, metadata={"year": year, "isMC": False})
    events = _events(cfg.MET_collection, cfg.RawMET_collection)
    calibrator.initialize(events)
    out = calibrator.calibrate(events, orig_colls={}, variation="nominal")
    assert np.allclose(ak.to_numpy(out[f"{cfg.MET_collection}.pt"]), [50.0, 70.0])
    assert np.allclose(ak.to_numpy(out[f"{cfg.MET_collection}.phi"]), [1.0, -1.5])


def test_mc_with_type1_still_starts_from_raw_met(params):
    cfg = params.met_calibration["2018"]
    assert cfg.apply_MC
    calibrator = METCalibrator(params, metadata={"year": "2018", "isMC": True})
    events = _events(cfg.MET_collection, cfg.RawMET_collection)
    calibrator.initialize(events)
    out = calibrator.calibrate(events, orig_colls={}, variation="nominal")
    assert np.allclose(ak.to_numpy(out["MET.pt"]), [40.0, 60.0])
    assert np.allclose(ak.to_numpy(out["MET.phi"]), [0.5, -2.0])
