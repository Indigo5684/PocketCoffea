"""merge-outputs by explicit file list, on the outputs of a skim split in jobs.

With -cfg the merge is postprocessed like a -jc merge, so it must also check that no input
events are missing and write the skimmed dataset definition. Without -jc it cannot check
that every job is done, so it warns when its inputs are job outputs.
"""
import json
import os

import cloudpickle
import pytest
from coffea.util import save

import pocket_coffea.scripts.merge_outputs as mo

DATASET = "DATA_SingleMuon_2018_EraA"
NEVENTS = 1000
CHUNKS = [334, 333, 333]  # events read by each of the three jobs


class _Processor:
    def postprocess(self, accumulator):
        # As BaseProcessorABC.postprocess: the dataset metadata comes from the configuration
        accumulator["datasets_metadata"] = {"by_dataset": {
            DATASET: {"sample": "DATA_SingleMuon", "year": "2018", "isMC": "False", "nevents": str(NEVENTS)}}}
        return accumulator


class _Configurator:
    save_skimmed_files = "skims/"
    processor_instance = _Processor()


def _job_output(i, nevents):
    return {
        "cutflow": {"initial": {DATASET: nevents}, "skim": {DATASET: nevents // 2}},
        "skimmed_files": {DATASET: [f"skims/{DATASET}/chunk_{i}.root"]},
        "nskimmed_events": {DATASET: [nevents // 2]},
        "sum_genweights": {},
        "sum_signOf_genweights": {},
    }


@pytest.fixture
def skim_jobs(tmp_path):
    """Three job outputs of a skim, a jobs directory beside them and the saved configurator."""
    files = []
    for i, nevents in enumerate(CHUNKS):
        files.append(str(tmp_path / f"output_job_{i}.coffea"))
        save(_job_output(i, nevents), files[-1])
    (tmp_path / "job").mkdir()
    (tmp_path / "job" / "jobs_config.yaml").write_text("jobs_list: {}\n")
    cfg = tmp_path / "configurator.pkl"
    with open(cfg, "wb") as f:
        cloudpickle.dump(_Configurator(), f)
    return tmp_path, files, str(cfg)


def test_missing_job_output_is_refused(skim_jobs):
    tmp_path, files, cfg = skim_jobs
    out = tmp_path / "merged.coffea"
    with pytest.raises(Exception, match="Inconsistent number of initial events"):
        mo.merge_outputs(files[:2], str(out), configurator=cfg, max_mem_gb=8)
    assert not out.exists()
    assert not (tmp_path / "skimmed_dataset_definition.json").exists()


def test_missing_job_output_can_be_tolerated(skim_jobs):
    tmp_path, files, cfg = skim_jobs
    mo.merge_outputs(files[:2], str(tmp_path / "merged.coffea"), configurator=cfg, max_mem_gb=8,
                     skip_initial_events_check_datasets=[DATASET])
    definition = json.loads((tmp_path / "skimmed_dataset_definition.json").read_text())
    assert definition[DATASET]["metadata"]["nevents"] == str((CHUNKS[0] + CHUNKS[1]) // 2)


def test_complete_merge_writes_skim_definition(skim_jobs):
    tmp_path, files, cfg = skim_jobs
    mo.merge_outputs(files, str(tmp_path / "merged.coffea"), configurator=cfg, max_mem_gb=8)
    definition = json.loads((tmp_path / "skimmed_dataset_definition.json").read_text())
    assert definition[DATASET]["metadata"]["isSkim"] == "True"
    assert definition[DATASET]["metadata"]["nevents"] == str(sum(n // 2 for n in CHUNKS))
    assert sorted(definition[DATASET]["files"]) == sorted(f"skims/{DATASET}/chunk_{i}.root" for i in range(3))


def test_job_outputs_warn_to_use_jc(skim_jobs, capsys):
    tmp_path, files, _ = skim_jobs
    mo.merge_outputs(files, str(tmp_path / "merged.coffea"), max_mem_gb=8)
    printed = "".join(capsys.readouterr().out.split())  # rich may wrap long lines
    assert f"merge-outputs-jc{os.path.join(str(tmp_path), 'job')}" in printed


def test_other_files_do_not_warn(tmp_path, capsys):
    files = []
    for i, nevents in enumerate(CHUNKS[:2]):
        files.append(str(tmp_path / f"output_{DATASET}_{i}.coffea"))
        save(_job_output(i, nevents), files[-1])
    mo.merge_outputs(files, str(tmp_path / "merged.coffea"), max_mem_gb=8)
    assert "merge-outputs-jc" not in "".join(capsys.readouterr().out.split())
