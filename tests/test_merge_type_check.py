"""merge-outputs checks the types of all its inputs, also with -jc, against every
output merged before, not only the first one (no EOS needed)."""
from types import SimpleNamespace

import cloudpickle
import numpy as np
import pytest
import yaml
from coffea.util import load, save

import pocket_coffea.scripts.merge_outputs as mo


def _output(dataset, sumw):
    return {"sum_genweights": {dataset: sumw}, "cutflow": {"initial": {dataset: 10}}}


# One dataset per job, as the manual-job executors split them. The two jobs of
# dataset B disagree in type; neither shares a key with the first job.
MISMATCH = [_output("A", np.float32(1.)), _output("B", np.float32(2.)), _output("B", np.float64(3.))]
MATCH = [_output("A", np.float32(1.)), _output("B", np.float32(2.)), _output("B", np.float32(3.))]


def _write(tmp_path, outputs):
    files = []
    for i, out in enumerate(outputs):
        files.append(str(tmp_path / f"output_job_{i}.coffea"))
        save(out, files[-1])
    return files


def _jobs_config(tmp_path, files):
    config_pkl = tmp_path / "configurator_total.pkl"
    # Stands for the configurator of the jobs: postprocess leaves the output as it is
    configurator = SimpleNamespace(
        save_skimmed_files=None, processor_instance=SimpleNamespace(postprocess=lambda out: out))
    with open(config_pkl, "wb") as f:
        cloudpickle.dump(configurator, f)
    jobs = {f"job_{i}": {"output_file": f} for i, f in enumerate(files)}
    path = tmp_path / "jobs_config.yaml"
    path.write_text(yaml.safe_dump({
        "job_dir": str(tmp_path), "output_dir": str(tmp_path), "jobs_list": jobs,
        "config_pkl_total": str(config_pkl),
    }))
    return str(path)


@pytest.mark.parametrize("reduction", [1, 5])
def test_files_mismatch_after_the_first_is_refused(tmp_path, capsys, reduction):
    files = _write(tmp_path, MISMATCH)
    with pytest.raises(TypeError, match="output_job_2"):
        mo.merge_outputs(files, str(tmp_path / "merged.coffea"), N_reduction=reduction, max_mem_gb=100)
    out = capsys.readouterr().out
    assert "sum_genweights.B" in out and "output_job_1" in out
    assert not (tmp_path / "merged.coffea").exists()


def test_jobs_config_mismatch_is_refused(tmp_path):
    jobs_config = _jobs_config(tmp_path, _write(tmp_path, MISMATCH))
    with pytest.raises(TypeError):
        mo.merge_outputs([], None, jobs_config=jobs_config, max_mem_gb=100)
    assert not (tmp_path / "output_merged.coffea").exists()


def test_jobs_config_matching_outputs_merge(tmp_path):
    jobs_config = _jobs_config(tmp_path, _write(tmp_path, MATCH))
    mo.merge_outputs([], None, jobs_config=jobs_config, max_mem_gb=100)
    merged = load(tmp_path / "output_merged.coffea")
    assert merged["sum_genweights"] == {"A": 1., "B": 5.}


def test_replace_base_mismatch_is_refused(tmp_path):
    base, incoming = _write(tmp_path, [_output("A", np.float64(1.)), _output("A", np.float32(2.))])
    with pytest.raises(TypeError, match="output_job_0"):
        mo.merge_outputs([base, incoming], str(tmp_path / "merged.coffea"), replace=True, max_mem_gb=100)


def test_type_checker_reference_is_the_first_value_seen():
    from pocket_coffea.utils.filter_output import TypeChecker

    checker = TypeChecker()
    assert checker.check({"a": {1: 1.0}, "l": [np.int64(1)]}, "first") == []
    assert checker.check({"b": np.float32(1.)}, "second") == []
    mismatches = checker.check({"a": {1: np.float32(1.)}, "b": 2.0, "l": [1]}, "third")
    assert sorted(mismatches) == [
        "'a.1': float32 in third, float in first",
        "'b': float in third, float32 in second",
        "'l[0]': int in third, int64 in first",
    ]
