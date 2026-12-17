"""merge-outputs -jc does not take an output left by an earlier submission for a job of this one."""
import os
import time

import pytest
import yaml

from pocket_coffea.scripts.merge_outputs import has_job_markers, merge_outputs, stale_job_output


def make_jobs(tmp_path, statuses):
    """A jobs directory as the condor executors write it, and an output file for every job."""
    job_dir, output_dir = tmp_path / "jobs", tmp_path / "output"
    job_dir.mkdir()
    output_dir.mkdir()
    jobs = {}
    for i, status in enumerate(statuses):
        name = f"job_{i}"
        fileset = job_dir / f"fileset_job_{i}.json"
        fileset.write_text("{}")
        output = output_dir / f"output_job_{i}.coffea"
        output.write_bytes(b"x" * 100)
        if status:
            (job_dir / f"{name}.{status}").touch()
        jobs[name] = {"filesets": {}, "fileset_file": str(fileset), "output_file": str(output)}
    config = {"job_name": "job", "job_dir": str(job_dir), "output_dir": str(output_dir),
              "config_pkl_total": str(job_dir / "missing.pkl"), "jobs_list": jobs}
    with open(job_dir / "jobs_config.yaml", "w") as f:
        yaml.dump(config, f)
    return job_dir, jobs


def make_older(path, than):
    t = os.path.getmtime(than) - 60
    os.utime(path, (t, t))


def merge_refused(job_dir, capsys):
    """Run the merge; return what it printed. It must stop before reading any output."""
    with pytest.raises((SystemExit, Exception)) as error:
        merge_outputs([], None, jobs_config=str(job_dir))
    if isinstance(error.value, SystemExit):
        assert error.value.code not in (0, None)
    else:
        assert "not all jobs are done" in str(error.value).lower()
    return capsys.readouterr().out


@pytest.mark.parametrize("status", ["failed", "running", "idle", None])
def test_output_of_a_job_that_is_not_done_is_refused(tmp_path, capsys, status):
    # job_1 failed (or is still running) in this submission; its output is left by the previous one
    job_dir, _ = make_jobs(tmp_path, ["done", status, "done"])
    printed = merge_refused(job_dir, capsys)
    assert "job_1" in printed and "not done" in printed
    assert "job_0" not in printed and "All jobs are done" not in printed


def test_output_older_than_its_fileset_is_refused(tmp_path, capsys):
    # no status files, as for a job run by hand: the dates decide
    job_dir, jobs = make_jobs(tmp_path, [None, None])
    make_older(jobs["job_1"]["output_file"], jobs["job_1"]["fileset_file"])
    printed = merge_refused(job_dir, capsys)
    assert "job_1" in printed and "older than" in printed
    assert "All jobs are done" not in printed


def test_split_by_category_output_of_a_job_that_is_not_done_is_refused(tmp_path, capsys):
    job_dir, jobs = make_jobs(tmp_path, ["done", "failed"])
    config = yaml.safe_load((job_dir / "jobs_config.yaml").read_text())
    config["split_by_category"] = True
    for job in jobs.values():
        base = job["output_file"]
        os.rename(base, base.replace("output_job_", "output_categoryA_job_"))
    (job_dir / "jobs_config.yaml").write_text(yaml.dump(config))
    printed = merge_refused(job_dir, capsys)
    assert "job_1" in printed and "not done" in printed


def test_finished_jobs_pass_the_check(tmp_path):
    job_dir, jobs = make_jobs(tmp_path, ["done", "done"])
    assert has_job_markers(job_dir)
    for name, job in jobs.items():
        assert stale_job_output(job_dir, name, job, [job["output_file"]], True) is None


def test_jobs_without_status_files_or_filesets_pass_the_check(tmp_path):
    # a jobs_config.yaml written by hand, or by an older version, has neither
    job_dir, jobs = make_jobs(tmp_path, [None])
    job = {"output_file": jobs["job_0"]["output_file"]}
    assert not has_job_markers(job_dir)
    assert stale_job_output(job_dir, "job_0", job, [job["output_file"]], False) is None
