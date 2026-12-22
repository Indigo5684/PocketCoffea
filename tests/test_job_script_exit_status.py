"""The manual-job script exits non-zero for a failed job, and HTCondor leaves its resubmission to check-jobs."""
import os
import subprocess
import sys

import pytest

from pocket_coffea.executors.executors_manual_jobs import build_job_script

# Stands in for the runner: writes the coffea output, or fails
RUNNER = """
import os, sys
if sys.argv[1] == "fail":
    sys.exit(3)
os.makedirs("output", exist_ok=True)
open("output/output_all.coffea", "w").write("coffea")
"""


def run_job(tmp_path, outcome):
    jobs, out, scratch = tmp_path / "jobs", tmp_path / "out", tmp_path / "scratch"
    for d in (jobs, out, scratch):
        d.mkdir()
    (scratch / "runner.py").write_text(RUNNER)
    (scratch / "inner.yaml").write_text("{}\n")
    script = scratch / "job.sh"
    script.write_text(build_job_script(
        env_extras="", abs_jobdir_path=str(jobs), abs_output_path=str(out), copy_command="cp",
        runnercmd=f"{sys.executable} runner.py {outcome}", inner_yaml_basename="inner.yaml",
        split_by_category=False, cores_per_worker=1,
    ))
    script.chmod(0o755)
    # The XRootD rewrite helper finds nothing to change in an empty log, so a failed run is not repeated
    (scratch / "fileset_job_0.json").write_text("{}")
    result = subprocess.run([str(script), "0", "fileset_job_0.json", "10", "1"], cwd=scratch, check=False,
                            env={**os.environ, "_CONDOR_SCRATCH_DIR": str(scratch)}, capture_output=True,
                            text=True, timeout=300)
    return result, sorted(p.name for p in jobs.iterdir())


def test_a_failed_job_exits_non_zero(tmp_path):
    result, markers = run_job(tmp_path, "fail")
    assert markers == ["job_0.failed"]
    assert result.returncode == 1, result.stdout + result.stderr


def test_a_successful_job_exits_zero(tmp_path):
    result, markers = run_job(tmp_path, "ok")
    assert markers == ["job_0.done"]
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "out" / "output_job_0.coffea").read_text() == "coffea"


class FakeConfig:
    def __init__(self, filesets):
        self.filesets = filesets
        self.do_postprocessing = True
        self.columns = {}
        self.workflow_options = {}

    def clone(self):
        return self

    def set_filesets_manually(self, filesets):
        self.filesets = filesets


def test_lxplus_submit_files_leave_failed_jobs_to_check_jobs(tmp_path, monkeypatch):
    executors_lxplus = pytest.importorskip("pocket_coffea.executors.executors_lxplus")
    filesets = {"TT_2018": {"files": ["TT0.root"], "metadata": {"nevents": "100", "sample": "TT", "year": "2018"}}}
    options = {"max-events-per-job": 1000, "chunksize": 100, "cores-per-worker": 1, "ignore-grid-certificate": True,
               "skip-bad-files": False, "jobs-dir": str(tmp_path), "queue": "espresso",
               "eos-prefix": "root://eosuser.cern.ch/", "split-by-category": False, "worker-image": "image",
               "mem-per-worker": "2GB", "retries": 10}
    outputdir = str(tmp_path / "out")
    factory = executors_lxplus.get_executor_factory("condor", run_options=options, outputdir=outputdir)
    monkeypatch.setattr(executors_lxplus.subprocess, "run", lambda *a, **k: pytest.fail("no submission"))
    factory.prepare(FakeConfig(filesets), filesets, outputdir)
    for name in ("jobs_all.sub", "resubmit.sub"):
        lines = (tmp_path / "job" / name).read_text().splitlines()
        assert "retry_until = ExitCode == 1" in lines, name
        assert "max_retries = 10" in lines, name
