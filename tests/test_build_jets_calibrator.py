"""The script part of ``pocket_coffea/utils/build_jets_calibrator.py``.

Run as ``python build_jets_calibrator.py params.yaml``, it builds one legacy (txt) jet
factory file per calibration label from ``default_jets_calibration``. The coffea classes
that read the JEC text files are replaced by stand-ins, so no correction file is needed.
"""
import gzip
import runpy
import sys
from pathlib import Path

import cloudpickle
import coffea.jetmet_tools
import coffea.lookup_tools
import pytest
from omegaconf import OmegaConf

import pocket_coffea.utils.build_jets_calibrator as build_jets_calibrator

SCRIPT = Path(build_jets_calibrator.__file__)


class FakeExtractor:
    def __init__(self):
        self.files = []

    def add_weight_sets(self, weight_sets):
        self.files += [w.split(" ")[-1] for w in weight_sets]

    def finalize(self):
        pass

    def make_evaluator(self):
        return tuple(self.files)


def fake_jec_stack(evaluator):
    return evaluator


def fake_jets_factory(name_map, jec_stack):
    return {"name_map": sorted(name_map.keys()), "files": list(jec_stack)}


@pytest.fixture
def fake_coffea(monkeypatch):
    monkeypatch.setattr(coffea.lookup_tools, "extractor", FakeExtractor)
    monkeypatch.setattr(coffea.jetmet_tools, "JECStack", fake_jec_stack)
    monkeypatch.setattr(coffea.jetmet_tools, "CorrectedJetsFactory", fake_jets_factory)


def run_script(monkeypatch, params_file):
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), str(params_file)])
    runpy.run_path(str(SCRIPT), run_name="__main__")


def load(path):
    with gzip.open(path, "rb") as f:
        return cloudpickle.load(f)


def test_one_factory_file_per_label(tmp_path, monkeypatch, fake_coffea):
    # The jet types do not all define the same labels, and MC and Data have different ones.
    params = {
        "jets_calibration": {},
        "default_jets_calibration": {
            "factory_files_dir": str(tmp_path / "jec"),
            "jec_name_map_MC": {"JetPt": "pt", "ptGenJet": "pt_gen"},
            "jec_name_map_Data": {"JetPt": "pt"},
            "factory_configuration_MC": {
                "AK4": {
                    "Full": {"2018": ["ak4_full.txt"]},
                    "noJER": {"2018": ["ak4_nojer.txt"]},
                },
                "AK8": {"Full": {"2018": ["ak8_full.txt"]}},
            },
            "factory_configuration_Data": {
                "AK4": {"JES": {"2018": {"A": ["ak4_data_A.txt"]}}},
            },
        },
    }
    params_file = tmp_path / "params.yaml"
    OmegaConf.save(OmegaConf.create(params), params_file)

    run_script(monkeypatch, params_file)

    files = sorted(p.name for p in (tmp_path / "jec").iterdir())
    assert files == [
        "jets_calibrator_Full.pkl.gz",
        "jets_calibrator_JES.pkl.gz",
        "jets_calibrator_noJER.pkl.gz",
    ]
    mc_map = ["JetPt", "ptGenJet"]
    assert load(tmp_path / "jec" / "jets_calibrator_Full.pkl.gz") == {
        "MC": {
            "AK4": {"2018": {"name_map": mc_map, "files": ["ak4_full.txt"]}},
            "AK8": {"2018": {"name_map": mc_map, "files": ["ak8_full.txt"]}},
        },
        "Data": {},
    }
    assert load(tmp_path / "jec" / "jets_calibrator_noJER.pkl.gz") == {
        "MC": {"AK4": {"2018": {"name_map": mc_map, "files": ["ak4_nojer.txt"]}}},
        "Data": {},
    }
    assert load(tmp_path / "jec" / "jets_calibrator_JES.pkl.gz") == {
        "MC": {},
        "Data": {"AK4": {"2018": {"A": {"name_map": ["JetPt"], "files": ["ak4_data_A.txt"]}}}},
    }


def test_missing_defaults_are_reported(tmp_path, monkeypatch, fake_coffea):
    params_file = tmp_path / "params.yaml"
    OmegaConf.save(OmegaConf.create({"jets_calibration": {}}), params_file)
    with pytest.raises(Exception, match="does not contain the key"):
        run_script(monkeypatch, params_file)
