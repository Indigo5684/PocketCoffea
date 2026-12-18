"""merge-outputs -jc with jobs split by category merges a job only if it wrote every category group."""
import types

import cloudpickle
import pytest
import yaml

from pocket_coffea.scripts import merge_outputs as mo

GROUPS = ("category0", "category1")


def make_split_jobs(tmp_path, njobs=3):
    """Jobs split by category, all done, each with one output per category group."""
    job_dir, output_dir = tmp_path / "jobs", tmp_path / "output"
    job_dir.mkdir()
    output_dir.mkdir()
    configurator = types.SimpleNamespace(
        processor_instance=types.SimpleNamespace(postprocess=lambda out: out), save_skimmed_files=False)
    with open(job_dir / "configurator.pkl", "wb") as f:
        cloudpickle.dump(configurator, f)
    jobs = {}
    for i in range(njobs):
        fileset = job_dir / f"fileset_job_{i}.json"
        fileset.write_text("{}")
        (job_dir / f"job_{i}.done").touch()
        for group in GROUPS:
            (output_dir / f"output_{group}_job_{i}.coffea").write_bytes(b"x" * 100)
        jobs[f"job_{i}"] = {"filesets": {}, "fileset_file": str(fileset),
                            "output_file": str(output_dir / f"output_job_{i}.coffea")}
    config = {"job_name": "job", "job_dir": str(job_dir), "output_dir": str(output_dir), "split_by_category": True,
              "config_pkl_total": str(job_dir / "configurator.pkl"), "jobs_list": jobs}
    (job_dir / "jobs_config.yaml").write_text(yaml.dump(config))
    return job_dir, output_dir


@pytest.fixture
def merged(monkeypatch):
    """The files merged into each output, by output name (instead of reading coffea files)."""
    saved = {}
    monkeypatch.setattr(mo, "merge_group_reduction", lambda files, **kw: sorted(f.split("/")[-1] for f in files))
    monkeypatch.setattr(mo, "save", lambda out, name: saved.__setitem__(name.split("/")[-1], out))
    return saved


def run_merge(job_dir, output_dir, **kwargs):
    mo.merge_outputs([], str(output_dir / "output_merged.coffea"), jobs_config=str(job_dir), **kwargs)


def test_complete_jobs_are_merged_by_group(tmp_path, merged):
    job_dir, output_dir = make_split_jobs(tmp_path)
    run_merge(job_dir, output_dir)
    assert merged == {f"output_merged_{g}.coffea": [f"output_{g}_job_{i}.coffea" for i in range(3)] for g in GROUPS}


@pytest.mark.parametrize("damage, problem", [
    (lambda path: path.unlink(), "missing category1"),
    (lambda path: path.write_bytes(b""), "corrupted category1"),
])
def test_a_job_without_one_of_its_category_files_is_incomplete(tmp_path, merged, capsys, damage, problem):
    job_dir, output_dir = make_split_jobs(tmp_path)
    damage(output_dir / "output_category1_job_0.coffea")
    with pytest.raises((SystemExit, Exception)) as error:
        run_merge(job_dir, output_dir)
    if isinstance(error.value, SystemExit):
        assert error.value.code not in (0, None)
    printed = capsys.readouterr().out
    assert "job_0" in printed and problem in printed
    assert "job_1" not in printed and "All jobs are done" not in printed
    assert merged == {}


def test_skip_check_leaves_the_incomplete_job_out_of_every_group(tmp_path, merged):
    job_dir, output_dir = make_split_jobs(tmp_path)
    (output_dir / "output_category1_job_0.coffea").unlink()
    run_merge(job_dir, output_dir, skip_check=True)
    # category0 must not hold events of a job that category1 lacks
    assert merged == {f"output_merged_{g}.coffea": [f"output_{g}_job_{i}.coffea" for i in (1, 2)] for g in GROUPS}
