"""RunJobs --transfer-files: the jobs run where the store is not seen (offline: nothing is
submitted, and the store is moved away before the job runs)."""
import json
import os
import subprocess
import tarfile

import pytest

law = pytest.importorskip("law")

from pocket_coffea.law_tasks import jobs as job_utils  # noqa: E402
from pocket_coffea.law_tasks.tasks import jobs as job_tasks  # noqa: E402
from tests.test_law_jobs import store, write_fake_jobs  # noqa: E402,F401


def test_a_bundle_is_named_by_its_files(tmp_path):
    code = tmp_path / "analysis"
    (code / "__pycache__").mkdir(parents=True)
    (code / "config.py").write_text("cfg = 1\n")
    (code / ".hidden").write_text("x")
    (code / "__pycache__" / "config.cpython-311.pyc").write_bytes(b"x")
    first = job_utils.make_bundle(code, tmp_path / "bundles")
    assert job_utils.make_bundle(code, tmp_path / "bundles") == first
    assert os.path.basename(first).startswith("analysis.") and first.endswith(".tgz")
    with tarfile.open(first) as tar:
        assert tar.getnames() == ["analysis/config.py"]
    assert oct(os.stat(first).st_mode & 0o777) == "0o600"
    (code / "config.py").write_text("cfg = 2\n")
    assert job_utils.make_bundle(code, tmp_path / "bundles") != first


def test_a_git_checkout_sends_its_tracked_files(tmp_path):
    code = tmp_path / "analysis"
    code.mkdir()
    (code / "config.py").write_text("cfg = 1\n")
    (code / "output.coffea").write_text("an output")
    try:
        subprocess.run(["git", "init", "-q", str(code)], check=True)
        subprocess.run(["git", "-C", str(code), "add", "config.py"], check=True)
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("no git")
    assert job_utils.bundle_files(code) == ["config.py"]


def test_a_bundle_too_large_is_refused(tmp_path):
    (tmp_path / "analysis").mkdir()
    (tmp_path / "analysis" / "output.coffea").write_bytes(b"x" * 2000)
    with pytest.raises(ValueError, match="keep outputs out of it"):
        job_utils.make_bundle(tmp_path / "analysis", tmp_path / "bundles", max_bytes=1000)


def test_the_job_script_is_localized():
    script = (
        "export X509_USER_PROXY=/afs/u/x509up\nJOBDIR=/store/p/jobs\n"
        "cp output/output_all.coffea /store/p/output/output_job_$JOBID.coffea\n"
        "xrdcp -f output/output_all.coffea root://eosuser.cern.ch//eos/user/u/out/output_job_$JOBID.coffea\n"
    )
    local = job_utils.localize_job_script(script, "/store/p/jobs", "/store/p/output", None, "/job/jobs", "/job", "/job/proxy")
    assert local.splitlines() == [
        "export X509_USER_PROXY=/job/proxy", "JOBDIR=/job/jobs",
        "cp output/output_all.coffea /job/output_job_$JOBID.coffea",
        script.splitlines()[3],
    ]
    eos = job_utils.localize_job_script(script, "/store/p/jobs", "/eos/user/u/out", "root://eosuser.cern.ch/", "/job/jobs", "/job")
    assert "xrdcp -f output/output_all.coffea /job/output_job_$JOBID.coffea" in eos
    assert "x509up" in eos  # no proxy given: unchanged


def submit_config():
    config = law.htcondor.HTCondorJobFileFactory.Config()
    config.custom_content, config.render_variables, config.input_files, config.output_files = [], {}, {}, {}
    config.custom_log_file = "stdall.txt"
    return config


def test_the_jobs_get_the_code_and_their_files(store, tmp_path):
    job = write_fake_jobs(store)
    (tmp_path / "my.analysis").mkdir()
    (tmp_path / "my.analysis" / "config.py").write_text("cfg = 1\n")
    task = job_tasks.RunJobs(cfg=str(tmp_path / "my.analysis" / "config.py"), version="v1", transfer_files=True)
    config = task.htcondor_job_config(submit_config(), [1], [[0]])
    names = sorted(os.path.basename(f.path) for f in config.input_files.values())
    assert [n.rsplit(".", 2)[0] for n in names] == ["jobs-p1", "my.analysis", "pocket_coffea"]
    assert config.render_variables["pc_bundle_dirs"] == "my.analysis"
    assert config.render_variables["pythonpath"] == ""
    assert config.output_files == {
        "output_job_$(pc_branch).coffea": os.path.join(os.path.dirname(job["output_file"]), "output_job_$(pc_branch).coffea")}
    assert config.grouped_queue_arguments == {"pc_branch": ["0"]}
    assert config.postfix_output_files is False
    assert config.custom_log_file == "stdall$(law_job_postfix).txt"
    jobs_bundle = [f.path for f in config.input_files.values() if "jobs-p1" in f.path][0]
    with tarfile.open(jobs_bundle) as tar:
        assert sorted(tar.getnames()) == ["jobs/fileset_job_0.json", "jobs/job.sh", "jobs/jobs.json"]


def unpack_on_worker(store, tmp_path, monkeypatch):
    """The job's directory on a worker: the jobs bundle unpacked as the bootstrap does; the
    store moved away, so that any read from it fails."""
    record_path = store / "v1" / "PrepareJobs" / "jobs.json"
    record = json.loads(record_path.read_text())
    bundle = job_utils.make_jobs_bundle(record, str(record_path), str(tmp_path / "jobs-p1.tgz"))
    worker = tmp_path / "worker"
    (worker / "pc_bundles").mkdir(parents=True)
    with tarfile.open(bundle) as tar:
        tar.extractall(worker / "pc_bundles")
    os.rename(store, tmp_path / "store-not-seen")
    monkeypatch.setenv("LAW_JOB_INIT_DIR", str(worker))
    monkeypatch.setenv(job_utils.TRANSFERRED_JOBS_ENV, str(worker / "pc_bundles" / "jobs"))
    law.task.base.BaseRegister._BaseRegister__instance_cache.clear()
    return worker


def test_a_job_runs_where_the_store_is_not_seen(store, tmp_path, monkeypatch):
    write_fake_jobs(store)
    worker = unpack_on_worker(store, tmp_path, monkeypatch)
    task = job_tasks.RunJobs(cfg="config.py", version="v1", branch=0, preparation="p1", transfer_files=True)
    assert task.requires() == []
    task.run()
    assert (worker / "output_job_0.coffea").read_text() == "a real output"
    assert task.complete()
    assert not (tmp_path / "store-not-seen" / "v1" / "PrepareJobs" / "preparations" / "p1" / "output" / "output_job_0.coffea").exists()


def test_a_failed_job_where_the_store_is_not_seen(store, tmp_path, monkeypatch):
    write_fake_jobs(store, write_output=False)
    worker = unpack_on_worker(store, tmp_path, monkeypatch)
    task = job_tasks.RunJobs(cfg="config.py", version="v1", branch=0, preparation="p1", transfer_files=True)
    with pytest.raises(RuntimeError, match="wrote no output.*marked it failed"):
        task.run()
    assert (worker / "pc_bundles" / "jobs" / "job_0.failed").exists()


def test_the_bootstrap_unpacks_the_bundles(tmp_path):
    code = tmp_path / "analysis"
    code.mkdir()
    (code / "mymodule.py").write_text("WHERE = __file__\n")
    worker = tmp_path / "worker"
    worker.mkdir()
    bundle = job_utils.make_bundle(code, worker)
    jobs = tmp_path / "jobs.tgz"
    (tmp_path / "jobs.json").write_text("{}")
    with tarfile.open(jobs, "w:gz") as tar:
        tar.add(tmp_path / "jobs.json", arcname="jobs/jobs.json")
    os.rename(jobs, worker / "jobs-p1.tgz")
    text = job_tasks.BOOTSTRAP_FILE.read_text()
    for key, value in {"analysis_store": "/store", "pythonpath": "", "law_config_file": "",
                       "pc_bundles": f"{os.path.basename(bundle)} jobs-p1.tgz", "pc_bundle_dirs": "analysis"}.items():
        text = text.replace("{{" + key + "}}", value)
    (tmp_path / "bootstrap.sh").write_text(text)
    out = subprocess.run(
        ["bash", "-c", f'source {tmp_path}/bootstrap.sh && echo "$PYTHONPATH" && echo "$POCKET_COFFEA_LAW_JOBS" '
                       '&& python -c "import mymodule; print(mymodule.WHERE)" && type -t law'],
        env={"PATH": os.environ["PATH"], "LAW_JOB_INIT_DIR": str(worker)}, capture_output=True, text=True, check=True,
    ).stdout.split()
    assert out[0] == f"{worker}/pc_bundles:{worker}/pc_bundles/analysis"
    assert out[1] == f"{worker}/pc_bundles/jobs"
    assert out[2] == f"{worker}/pc_bundles/analysis/mymodule.py"
    assert out[3] == "function"
