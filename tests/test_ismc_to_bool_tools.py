"""The tools outside the processor read ``isMC`` like the processor does (``to_bool``)."""

import json

import pytest
from click.testing import CliRunner
from coffea.util import save

from pocket_coffea.scripts.hadd_skimmed_files import hadd_skimmed_files
from pocket_coffea.workflows.genweights import genWeightsProcessor

MC_SPELLINGS = [True, "True", "true", "TRUE", "1", "yes", 1]
DATA_SPELLINGS = [False, "False", "false", "0", "no", 0]


def _run_hadd_dry(tmp_path, monkeypatch, is_mc):
    output = {
        "skimmed_files": {"DS": ["a.root", "b.root"]},
        "nskimmed_events": {"DS": [10, 20]},
        "datasets_metadata": {
            "by_dataset": {"DS": {"sample": "S", "isMC": is_mc, "size": "1000"}}
        },
        "cutflow": {"skim": {"DS": 30}, "initial": {"DS": 100}},
        "sum_genweights": {"DS": 50.0},
        "sum_genweights_skimmed": {"DS": 25.0},
    }
    save(output, str(tmp_path / "output_all.coffea"))
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(
        hadd_skimmed_files,
        ["-fl", str(tmp_path / "output_all.coffea"), "-o", str(tmp_path / "out"), "--dry"],
    )
    return result


@pytest.mark.parametrize("is_mc", MC_SPELLINGS, ids=repr)
def test_hadd_definition_mc_spellings(tmp_path, monkeypatch, is_mc):
    result = _run_hadd_dry(tmp_path, monkeypatch, is_mc)
    assert result.exit_code == 0, result.output
    definition = json.load(open(tmp_path / "skimmed_dataset_definition_hadd.json"))
    metadata = definition["DS"]["metadata"]
    assert float(metadata["skim_rescale_genweights"]) == pytest.approx(2.0)
    assert metadata["sum_genweights"] == pytest.approx(50.0)


@pytest.mark.parametrize("is_mc", DATA_SPELLINGS, ids=repr)
def test_hadd_definition_data_spellings(tmp_path, monkeypatch, is_mc):
    result = _run_hadd_dry(tmp_path, monkeypatch, is_mc)
    assert result.exit_code == 0, result.output
    definition = json.load(open(tmp_path / "skimmed_dataset_definition_hadd.json"))
    metadata = definition["DS"]["metadata"]
    assert "skim_rescale_genweights" not in metadata
    assert "sum_genweights" not in metadata


def test_hadd_definition_unknown_spelling_fails(tmp_path, monkeypatch):
    result = _run_hadd_dry(tmp_path, monkeypatch, "Ture")
    assert result.exit_code != 0
    assert isinstance(result.exception, ValueError)
    assert not (tmp_path / "skimmed_dataset_definition_hadd.json").exists()


@pytest.mark.parametrize(
    "is_mc,expected",
    [(v, True) for v in MC_SPELLINGS] + [(v, False) for v in DATA_SPELLINGS],
    ids=repr,
)
def test_genweights_processor_ismc(is_mc, expected):
    proc = object.__new__(genWeightsProcessor)
    proc.events_metadata = {
        "dataset": "DS",
        "sample": "S",
        "year": "2022_preEE",
        "isMC": is_mc,
        "xsec": 1.0,
    }
    proc.load_metadata()
    assert proc._isMC is expected
