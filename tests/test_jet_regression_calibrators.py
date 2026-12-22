"""The pT regression and the parsing of jet variation names, as the current and the
legacy jet calibrators run them, on synthetic jets (no input files needed).

Both calibrators must give the same regressed jets and route a variation name to the
same collection and shift."""
from types import SimpleNamespace

import awkward as ak
import numpy as np
import pytest
from omegaconf import OmegaConf

from pocket_coffea.lib.calibrators.common.common import (
    JetsCalibrator,
    JetsSoftdropMassCalibrator,
)
from pocket_coffea.lib.calibrators.legacy.legacy_calibrators import (
    JetsCalibrator as LegacyJetsCalibrator,
    JetsPtRegressionCalibrator as LegacyJetsPtRegressionCalibrator,
)

REGRESSION_CLASSES = [JetsCalibrator, LegacyJetsPtRegressionCalibrator]

# Three events with 2, 0 and 3 jets.
COUNTS = [2, 0, 3]
FIELDS = {
    "pt": [50.0, 30.0, 100.0, 40.0, 25.0],
    "mass": [8.0, 5.0, 12.0, 6.0, 4.0],
    "rawFactor": [0.1, 0.2, 0.05, 0.0, 0.3],
    "PNetRegPtRawCorr": [1.1, 0.0, 0.9, 1.2, 1.05],
    "PNetRegPtRawCorrNeutrino": [1.02, 1.03, 1.0, 1.1, 0.0],
    "btagPNetB": [0.9, 0.1, 0.05, 0.6, 0.2],
    "btagPNetCvL": [0.1, 0.2, 0.7, 0.1, 0.1],
    "UParTAK4RegPtRawCorr": [1.05, 0.95, 0.0, 1.15, 1.0],
    "UParTAK4RegPtRawCorrNeutrino": [1.08, 1.0, 1.01, 1.2, 1.1],
    "btagUParTAK4B": [0.8, 0.3, 0.1, 0.05, 0.6],
    "btagUParTAK4CvL": [0.2, 0.6, 0.1, 0.1, 0.1],
}


def make_jets(drop=None):
    fields = {k: np.array(v) for k, v in FIELDS.items() if k != drop}
    return ak.unflatten(ak.zip(fields), COUNTS)


def expected(jet_type, regression_params):
    f = {k: np.array(v) for k, v in FIELDS.items()}
    algo = "PNet" if "PNet" in jet_type else "UParTAK4"
    corr, corr_nu = f[f"{algo}RegPtRawCorr"], f[f"{algo}RegPtRawCorrNeutrino"]
    if "PlusNeutrino" in jet_type:
        factor = corr * corr_nu if algo == "PNet" else corr_nu
    else:
        factor = corr
    pt = f["pt"] * (1 - f["rawFactor"]) * factor
    mass = f["mass"] * (1 - f["rawFactor"]) * factor
    if regression_params is None:
        mask = np.ones(len(pt), dtype=bool)
    else:
        mask = (f[f"btag{algo}B"] >= regression_params.cut_btagB) | (
            f[f"btag{algo}CvL"] >= regression_params.cut_btagCvL
        )
    mask = mask & (corr != 0) & (corr_nu != 0)
    return pt, mass, mask


@pytest.mark.parametrize("cls", REGRESSION_CLASSES, ids=lambda c: c.__module__.split(".")[-1])
@pytest.mark.parametrize(
    "jet_type", ["AK4PFPuppiPNet", "AK4PFPuppiPNetPlusNeutrino", "AK4PFPuppiUParT", "AK4PFPuppiUParTPlusNeutrino"]
)
@pytest.mark.parametrize("cuts", [None, SimpleNamespace(cut_btagB=0.5, cut_btagCvL=0.5)])
def test_regression_values(cls, jet_type, cuts):
    jets = make_jets()
    calib = object.__new__(cls)
    out, mask = calib.apply_regression(jets, jet_type, cuts)

    pt, mass, exp_mask = expected(jet_type, cuts)
    assert ak.num(out).tolist() == COUNTS
    assert ak.num(mask).tolist() == COUNTS
    np.testing.assert_array_equal(ak.to_numpy(ak.flatten(out.pt)), pt)
    np.testing.assert_array_equal(ak.to_numpy(ak.flatten(out.mass)), mass)
    np.testing.assert_array_equal(ak.to_numpy(ak.flatten(out.rawFactor)), np.zeros(len(pt)))
    np.testing.assert_array_equal(ak.to_numpy(ak.flatten(mask)), exp_mask)
    # The other fields are kept, and the input is left as it was.
    assert ak.to_list(out.btagPNetB) == ak.to_list(jets.btagPNetB)
    assert ak.to_list(jets.pt) == ak.to_list(make_jets().pt)


@pytest.mark.parametrize("cls", REGRESSION_CLASSES, ids=lambda c: c.__module__.split(".")[-1])
def test_regression_errors(cls):
    calib = object.__new__(cls)
    with pytest.raises(ValueError, match="Regression algorithm AK4PFPuppi is not supported"):
        calib.apply_regression(make_jets(), "AK4PFPuppi")
    with pytest.raises(ValueError, match="Missing required fields for regression: btagPNetCvL"):
        calib.apply_regression(make_jets(drop="btagPNetCvL"), "AK4PFPuppiPNet")


def test_both_calibrators_agree():
    cuts = SimpleNamespace(cut_btagB=0.5, cut_btagCvL=0.5)
    for jet_type in ["AK4PFPuppiPNetPlusNeutrino", "AK4PFPuppiUParT"]:
        results = [object.__new__(cls).apply_regression(make_jets(), jet_type, cuts) for cls in REGRESSION_CLASSES]
        (jets_a, mask_a), (jets_b, mask_b) = results
        assert ak.to_list(jets_a) == ak.to_list(jets_b)
        assert ak.to_list(mask_a) == ak.to_list(mask_b)


# Variation names: "<jet type>_<variation>Up|Down".

def _legacy_jets_calibrator():
    calib = object.__new__(LegacyJetsCalibrator)
    calib.year = "2018"
    calib.jet_calib_param = OmegaConf.create({"collection": {"2018": {"AK4PFchs": "Jet", "AK8PFPuppi": "FatJet"}}})
    calib._variations = ["AK4PFchs_JES_TotalUp", "AK4PFchs_JES_TotalDown", "AK4PFchs_JERx", "AK8PFPuppi_JESUp",
                         "AK4PFPuppi_JESUp"]
    calib.jets_calibrated = {
        "Jet": {"JES_Total": SimpleNamespace(up="jet-up", down="jet-down")},
    }
    return calib


def test_legacy_jets_variation_routing():
    calib = _legacy_jets_calibrator()
    assert calib.calibrate(None, None, "nominal") == {"Jet": calib.jets_calibrated["Jet"]}
    assert calib.calibrate(None, None, "AK4PFchs_JES_TotalUp") == {"Jet": "jet-up"}
    assert calib.calibrate(None, None, "AK4PFchs_JES_TotalDown") == {"Jet": "jet-down"}
    with pytest.raises(ValueError, match="Jet type AK4PFPuppi not found in the parameters for year 2018"):
        calib.calibrate(None, None, "AK4PFPuppi_JESUp")
    with pytest.raises(ValueError, match="JET Variation AK4PFchs_JERx is not recognized"):
        calib.calibrate(None, None, "AK4PFchs_JERx")
    with pytest.raises(ValueError, match="Jet collection FatJet not found in the calibrated jets"):
        calib.calibrate(None, None, "AK8PFPuppi_JESUp")


def _softdrop_calibrator():
    calib = object.__new__(JetsSoftdropMassCalibrator)
    calib.year = "2022"
    calib.jet_calib_param = OmegaConf.create({"collection": {"2022": {"AK8PFPuppi": "FatJet", "AK4PFPuppi": "Jet"}}})
    calib._variations = ["AK8PFPuppi_JES_TotalUp", "AK8PFPuppi_JES_TotalDown", "AK8PFPuppi_JESx",
                         "AK4PFPuppi_JESUp", "AK4PFchs_JESUp"]
    fatjets = ak.unflatten(ak.zip({
        "msoftdrop": np.array([60.0, 80.0, 100.0]),
        "msoftdrop_JES_Total_up": np.array([61.0, 81.0, 101.0]),
        "msoftdrop_JES_Total_down": np.array([59.0, 79.0, 99.0]),
    }), [1, 2])
    calib.jets_calibrated = {"FatJet": fatjets}
    return calib


def test_softdrop_variation_routing():
    calib = _softdrop_calibrator()
    assert ak.to_list(calib.calibrate(None, None, "nominal")["FatJet"].msoftdrop) == [[60.0], [80.0, 100.0]]
    up = calib.calibrate(None, None, "AK8PFPuppi_JES_TotalUp")
    assert ak.to_list(up["FatJet"].msoftdrop) == [[61.0], [81.0, 101.0]]
    down = calib.calibrate(None, None, "AK8PFPuppi_JES_TotalDown")
    assert ak.to_list(down["FatJet"].msoftdrop) == [[59.0], [79.0, 99.0]]
    # The calibrator's own nominal collection is not changed by a variation.
    assert ak.to_list(calib.jets_calibrated["FatJet"].msoftdrop) == [[60.0], [80.0, 100.0]]
    with pytest.raises(ValueError, match="Jet type AK4PFchs not found in the parameters for year 2022"):
        calib.calibrate(None, None, "AK4PFchs_JESUp")
    with pytest.raises(ValueError, match="JET Variation AK8PFPuppi_JESx is not recognized"):
        calib.calibrate(None, None, "AK8PFPuppi_JESx")
    with pytest.raises(ValueError, match="Jet collection Jet not found in the calibrated jets"):
        calib.calibrate(None, None, "AK4PFPuppi_JESUp")
