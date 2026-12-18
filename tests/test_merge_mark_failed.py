"""merge-outputs -jc --mark-failed marks only finished jobs as failed, never one that is idle or running."""
import pytest
import yaml

from pocket_coffea.scripts.merge_outputs import merge_outputs


def make_jobs(tmp_path, statuses):
    """A jobs directory with one status file per job and no output: every job is incomplete."""
    job_dir, output_dir = tmp_path / "jobs", tmp_path / "output"
    job_dir.mkdir()
    output_dir.mkdir()
    jobs = {}
    for i, status in enumerate(statuses):
        if status:
            (job_dir / f"job_{i}.{status}").touch()
        jobs[f"job_{i}"] = {"filesets": {}, "output_file": str(output_dir / f"output_job_{i}.coffea")}
    config = {"job_name": "job", "job_dir": str(job_dir), "output_dir": str(output_dir),
              "config_pkl_total": str(job_dir / "missing.pkl"), "jobs_list": jobs}
    (job_dir / "jobs_config.yaml").write_text(yaml.dump(config))
    return job_dir


def merge_with_mark_failed(job_dir):
    # it stops, since no job has an output (exit(1), or MergeError where the library raises)
    with pytest.raises((SystemExit, Exception)):
        merge_outputs([], None, jobs_config=str(job_dir), mark_failed=True)


def status_files(job_dir):
    return sorted(p.name for p in job_dir.iterdir() if p.name.startswith("job_"))


def test_idle_and_running_jobs_are_not_marked_failed(tmp_path, capsys):
    job_dir = make_jobs(tmp_path, ["idle", "running"])
    merge_with_mark_failed(job_dir)
    assert status_files(job_dir) == ["job_0.idle", "job_1.running"]
    printed = capsys.readouterr().out
    assert "job_0" in printed and "still idle" in printed
    assert "job_1" in printed and "still running" in printed


def test_finished_jobs_without_output_are_marked_failed(tmp_path):
    # a job marked done whose output is missing, a job already failed, and one without a status file
    job_dir = make_jobs(tmp_path, ["done", "failed", None])
    merge_with_mark_failed(job_dir)
    assert status_files(job_dir) == ["job_0.failed", "job_1.failed", "job_2.failed"]
