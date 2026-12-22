"""hadd-skimmed-files --check validates the groups in hadd.json and leaves that file alone.

The hadd is planned with --dry and the outputs are written with uproot, so ROOT is not needed.
"""
import json
import os

import numpy as np
import pytest
import uproot
from click.testing import CliRunner
from coffea.util import save

from pocket_coffea.scripts.hadd_skimmed_files import hadd_skimmed_files

N_INPUTS = {"TT_2018": 6, "DY_2018": 2}
PLAN = ["-e", "250"]  # two inputs of 100 events per output


def _save_merged_output(n_inputs=N_INPUTS):
    nevents = {d: 100 * n for d, n in n_inputs.items()}
    save({
        "skimmed_files": {d: [f"{d}_in{i}.root" for i in range(n)] for d, n in n_inputs.items()},
        "nskimmed_events": {d: [100] * n for d, n in n_inputs.items()},
        "datasets_metadata": {"by_dataset": {
            d: {"sample": d.split("_")[0], "size": "1000", "isMC": "False"} for d in n_inputs}},
        "cutflow": {"initial": nevents, "skim": nevents},
    }, "merged.coffea")


def _hadd(*options, outputdir="hadd"):
    return CliRunner().invoke(
        hadd_skimmed_files, ["-fl", "merged.coffea", "-o", outputdir, "-s", "1", *options])


def _write_outputs():
    for conf in json.load(open("hadd.json")).values():
        for outfile, nevents in conf["nevents_per_outfile"].items():
            os.makedirs(os.path.dirname(outfile), exist_ok=True)
            with uproot.recreate(outfile) as f:
                f["Events"] = {"event": np.arange(nevents)}


@pytest.fixture
def hadd_run(tmp_path, monkeypatch):
    """A finished hadd run in the current directory. Returns the text of its hadd.json."""
    monkeypatch.chdir(tmp_path)
    _save_merged_output()
    result = _hadd(*PLAN, "--dry")
    assert result.exit_code == 0, result.output
    _write_outputs()
    return open("hadd.json").read()


@pytest.mark.parametrize("options", [
    PLAN, ["--filter-datasets", "DY_2018"], ["-fs", "DY"], [], ["-e", "100"], ["-f", "1"]])
def test_check_passes_and_keeps_the_manifest(hadd_run, options):
    result = _hadd(*options, "--check")
    assert result.exit_code == 0, result.output
    assert "Total failed: 0 / " + ("1" if "DY" in "".join(options) else "4") in result.output
    assert open("hadd.json").read() == hadd_run
    assert not os.path.exists("hadd_failed.json")


def test_check_finds_a_missing_output(hadd_run):
    missing = "hadd/TT_2018/TT_2018_2.root"
    os.remove(missing)
    result = _hadd("--check")
    assert result.exit_code == 0, result.output
    assert json.load(open("hadd_failed.json")) == {"TT_2018": {
        "files": {missing: ["TT_2018_in2.root", "TT_2018_in3.root"]},
        "nevents_per_outfile": {missing: 200}}}
    assert open("hadd.json").read() == hadd_run


def test_check_names_the_datasets_not_in_the_manifest(hadd_run):
    assert _hadd(*PLAN, "--dry", "--filter-datasets", "DY_2018").exit_code == 0
    result = _hadd("--check")
    assert result.exit_code == 0, result.output
    assert "NOT CHECKED, not in hadd.json: TT_2018" in result.output


def test_check_refuses_the_manifest_of_another_run(hadd_run):
    result = _hadd("--check", outputdir="other")
    assert result.exit_code == 1 and "another folder" in result.output
    # the same folder written in another way is accepted
    assert _hadd("--check", outputdir=os.path.abspath("hadd") + "/").exit_code == 0

    _save_merged_output({"TT_2018": 7, "DY_2018": 2})
    result = _hadd("--check")
    assert result.exit_code == 1 and "are not those of --files-list" in result.output
    assert open("hadd.json").read() == hadd_run


def test_check_without_a_manifest_uses_the_options(hadd_run):
    os.remove("hadd.json")
    result = _hadd(*PLAN, "--check")
    assert result.exit_code == 0, result.output
    assert "Total failed: 0 / 4" in result.output
    assert not os.path.exists("hadd.json")
