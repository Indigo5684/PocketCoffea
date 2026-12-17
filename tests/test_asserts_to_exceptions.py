"""Checks of configuration and DAS answers raise a real exception, not an AssertionError.

An ``assert`` disappears under ``python -O``; these checks must stay.
"""
import io
import json
import subprocess
import sys

import hist
import numpy as np
import pytest
from omegaconf import OmegaConf

import pocket_coffea.lib.calibrators.common.common as calib_common
import pocket_coffea.utils.dataset as dataset_module
from pocket_coffea.lib.calibrators.common.common import JetsSoftdropMassCalibrator
from pocket_coffea.lib.jets import msoftdrop_correction
from pocket_coffea.utils.dataset import Sample
from pocket_coffea.utils.stat.combine import Datacard, combine_datacards
from pocket_coffea.utils.stat.processes import MCProcess, MCProcesses
from pocket_coffea.utils.stat.systematics import Systematics


def _softdrop(jet_coll_name, subjet_type):
    return msoftdrop_correction(
        calib_params=None,
        variations=None,
        events=None,
        subjet_type=subjet_type,
        jet_coll_name=jet_coll_name,
        chunk_metadata={},
        nano_version=None,
    )


def test_softdrop_correction_rejects_small_radius_collection():
    with pytest.raises(ValueError, match="Jet collection cannot be calibrated"):
        _softdrop("Jet", "AK4PFPuppi")


def test_softdrop_correction_rejects_unknown_subjet_type():
    with pytest.raises(ValueError, match="AK8PFPuppi subjet type cannot be calibrated"):
        _softdrop("FatJet", "AK8PFPuppi")


def test_softdrop_calibrator_with_no_jet_type_raises(monkeypatch):
    monkeypatch.setattr(calib_common, "get_nano_version", lambda *args: 9)
    calibrator = object.__new__(JetsSoftdropMassCalibrator)
    calibrator.year = calibrator._year = "2018"
    calibrator.params = None
    calibrator.jet_calib_param = OmegaConf.create({"collection": {"2018": {"AK4PFchs": "Jet"}}})
    calibrator.jets_calibrated = {}
    calibrator.jets_calibrated_types = []
    calibrator.calibrated_collections = []
    with pytest.raises(ValueError, match=r"No jet types were calibrated.*AK4PFchs"):
        calibrator.initialize(events=None)


def test_das_dataset_without_parent_raises(monkeypatch):
    monkeypatch.setattr(
        dataset_module.os, "popen", lambda command: io.StringIO(json.dumps([{"parent": []}]))
    )
    sample = object.__new__(Sample)
    sample.name = "sample"
    sample.is_local = False
    sample.das_names = ["/A/B/NANOAODSIM"]
    sample.metadata = {"isMC": True}
    sample.parentslist = []
    with pytest.raises(RuntimeError, match=r"/A/B/NANOAODSIM has none or more than one parent \(0\)"):
        sample.get_parentlist()


def _datacard():
    year, sample, dataset, category = "2018", "sig_sample", "sig_dataset", "cat"
    histogram = hist.Hist(
        hist.axis.StrCategory([category], name="cat"),
        hist.axis.StrCategory(["nominal"], name="variation"),
        hist.axis.Regular(3, 0, 3, name="x"),
        storage=hist.storage.Weight(),
    )
    histogram.view()["value"][0, 0, :] = np.array([1.0, 2.0, 3.0])
    return Datacard(
        histograms={sample: {dataset: histogram}},
        datasets_metadata={"by_datataking_period": {year: {sample: [dataset]}}},
        cutflow={"presel": {dataset: {"nominal": 100}}},
        years=[year],
        mc_processes=MCProcesses([MCProcess(name="sig", samples=[sample], is_signal=True, years=[year])]),
        systematics=Systematics([]),
        category=category,
        verbose=False,
    )


def test_datacard_rejects_data_process_among_mc():
    datacard = _datacard()
    datacard.mc_processes["sig"].is_data = True
    with pytest.raises(ValueError, match=r"either data or MC.*\['sig'\]"):
        datacard.rearrange_histograms(is_data=False)


def test_datacard_rejects_process_without_year():
    datacard = _datacard()
    datacard.mc_processes["sig"].years = [None]
    with pytest.raises(ValueError, match="process sig has None in its years"):
        datacard.rearrange_histograms(is_data=False)


def test_combine_datacards_rejects_script_name_without_sh(tmp_path):
    with pytest.raises(ValueError, match="'cards.txt'"):
        combine_datacards({}, str(tmp_path), path="cards.txt")


def test_combine_datacards_check_survives_python_O(tmp_path):
    code = (
        "from pocket_coffea.utils.stat.combine import combine_datacards\n"
        "try:\n"
        f"    combine_datacards({{}}, {str(tmp_path)!r}, path='cards.txt')\n"
        "except ValueError:\n"
        "    raise SystemExit(0)\n"
        "raise SystemExit(1)\n"
    )
    result = subprocess.run([sys.executable, "-O", "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
