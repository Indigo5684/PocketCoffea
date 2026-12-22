"""condor@lxplus jobs copy the per-chunk column files back when they are written in the job's directory."""
import os
import subprocess
import sys

import pytest

from pocket_coffea.executors.executors_manual_jobs import build_job_script

# Stands in for the runner: writes the coffea output and one column file, as a job does
FAKE_RUNNER = """
import os
os.makedirs("output", exist_ok=True)
open("output/output_all.coffea", "w").write("coffea")
os.makedirs("columns/TT_2018/baseline/nominal", exist_ok=True)
open("columns/TT_2018/baseline/nominal/chunk_0.parquet", "w").write("parquet")
"""


def run_job(tmp_path, column_command):
    jobs, out, scratch = tmp_path / "jobs", tmp_path / "out", tmp_path / "scratch"
    for d in (jobs, out, scratch):
        d.mkdir()
    (scratch / "runner.py").write_text(FAKE_RUNNER)
    (scratch / "inner.yaml").write_text("{}\n")
    script = scratch / "job.sh"
    script.write_text(build_job_script(
        env_extras="sleep() { :; }",  # no wait between the retries of a failing copy
        abs_jobdir_path=str(jobs), abs_output_path=str(out), copy_command="cp",
        runnercmd=f"{sys.executable} runner.py", inner_yaml_basename="inner.yaml",
        split_by_category=False, cores_per_worker=1,
        column_command=column_command.format(out=out),
    ))
    script.chmod(0o755)
    subprocess.run([str(script), "0", "fileset_job_0.json", "10", "1"], cwd=scratch, check=False,
                   env={**os.environ, "_CONDOR_SCRATCH_DIR": str(scratch)}, capture_output=True, timeout=120)
    return jobs, out


def test_columns_are_copied_before_the_job_is_done(tmp_path):
    jobs, out = run_job(tmp_path, '[ -d "./columns" ] && run_with_retries "cp -r ./columns {out}"')
    assert (out / "columns/TT_2018/baseline/nominal/chunk_0.parquet").read_text() == "parquet"
    assert (out / "output_job_0.coffea").exists()
    assert sorted(p.name for p in jobs.iterdir()) == ["job_0.done"]


def test_a_failed_copy_of_the_columns_fails_the_job(tmp_path):
    jobs, _ = run_job(tmp_path, 'run_with_retries "false"')
    assert sorted(p.name for p in jobs.iterdir()) == ["job_0.failed"]


def test_the_copy_comes_after_the_output_and_before_done(tmp_path):
    script = build_job_script(
        env_extras="", abs_jobdir_path="/jobs", abs_output_path="/out", copy_command="cp", runnercmd="run",
        inner_yaml_basename="inner.yaml", split_by_category=False, cores_per_worker=1, column_command="COPY_COLUMNS")
    assert script.index("output_job_$JOBID.coffea") < script.index("COPY_COLUMNS") < script.index("job_$JOBID.done")


class FakeConfig:
    def __init__(self, filesets, columns_dir):
        self.filesets = filesets
        self.do_postprocessing = True
        self.columns = {"TT": "a column"}
        self.workflow_options = {"dump_columns_as_arrays_per_chunk": columns_dir}

    def clone(self):
        return self

    def set_filesets_manually(self, filesets):
        self.filesets = filesets


@pytest.mark.parametrize("columns_dir, output, copy", [
    ("./columns", "out", 'run_with_retries "cp -r ./columns {tmp}/out"'),
    ("columns", "/eos/user/u/user/out", 'run_with_retries "xrdcp -f -r columns root://eosuser.cern.ch//eos/user/u/user/out"'),
    # written by the jobs themselves: nothing to copy
    ("/eos/user/u/user/columns", "out", None),
    ("root://eosuser.cern.ch//eos/user/u/user/columns", "out", None),
])
def test_lxplus_job_script_copies_columns_from_the_job_directory(tmp_path, monkeypatch, columns_dir, output, copy):
    executors_lxplus = pytest.importorskip("pocket_coffea.executors.executors_lxplus")
    filesets = {"TT_2018": {"files": ["TT0.root"], "metadata": {"nevents": "100", "sample": "TT", "year": "2018"}}}
    options = {"max-events-per-job": 1000, "chunksize": 100, "cores-per-worker": 1, "ignore-grid-certificate": True,
               "skip-bad-files": False, "jobs-dir": str(tmp_path), "queue": "espresso",
               "eos-prefix": "root://eosuser.cern.ch/", "split-by-category": False, "worker-image": "image",
               "mem-per-worker": "2GB", "retries": 1}
    outputdir = output if output.startswith("/") else str(tmp_path / output)
    makedirs = os.makedirs
    # an output on EOS is not created on this machine
    monkeypatch.setattr(os, "makedirs", lambda path, *a, **k: None if str(path).startswith("/eos") else makedirs(path, *a, **k))
    factory = executors_lxplus.get_executor_factory("condor", run_options=options, outputdir=outputdir)
    monkeypatch.setattr(executors_lxplus.subprocess, "run", lambda *a, **k: pytest.fail("no submission"))
    factory.prepare(FakeConfig(filesets, columns_dir), filesets, outputdir)
    script = (tmp_path / "job" / "job.sh").read_text()
    if copy is None:
        assert " -r " not in script
    else:
        assert copy.format(tmp=tmp_path) in script
