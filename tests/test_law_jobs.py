"""PrepareJobs and RunJobs, the law tasks that prepare PocketCoffea's batch jobs and run
them (offline: no config is loaded and nothing is submitted)."""
import json
import os
import socket
import stat

import pytest

law = pytest.importorskip("law")

from pocket_coffea.law_tasks import jobs as job_utils  # noqa: E402
from pocket_coffea.law_tasks.tasks import jobs as job_tasks  # noqa: E402

FILESETS = {
    "TT_2018": {"files": [f"TT{i}.root" for i in range(4)],
                "metadata": {"nevents": "4000", "sample": "TT", "year": "2018"}},
    "DY_2018": {"files": ["DY0.root"], "metadata": {"nevents": "1000", "sample": "DY", "year": "2018"}},
}
RUN_OPTIONS = {"max-events-per-job": {"default": 2000}, "chunksize": 100, "ignore-grid-certificate": True}


def n_pv(events, params, **kwargs):
    return events.PV.npvsGood > params["min"]


def n_pv_changed(events, params, **kwargs):
    return events.PV.npvsGood >= params["min"]


class FakeConfig:
    def __init__(self, filesets, skim=(n_pv,)):
        self.filesets = filesets
        self.skim = list(skim)
        self.do_postprocessing = True
        self.columns = {}
        self.workflow_options = {}

    def clone(self):
        return FakeConfig({})

    def set_filesets_manually(self, filesets):
        self.filesets = filesets

    def filter_dataset(self, nfiles):
        pass


@pytest.fixture
def store(tmp_path, monkeypatch):
    # law reuses a task made with the same parameters, with the branch map it read
    law.task.base.BaseRegister._BaseRegister__instance_cache.clear()
    monkeypatch.setenv("ANALYSIS_STORE", str(tmp_path / "store"))
    # the tasks hash the config file (law_tasks.sources): one, in the working directory
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.py").write_text("cfg = None\n")
    monkeypatch.setattr(job_tasks, "load_analysis_config", fake_loader(FILESETS, RUN_OPTIONS))
    return tmp_path / "store"


def fake_loader(filesets, run_options, f_hash=1, skim=(n_pv,)):
    """load_analysis_config: the config (its skim: the code it runs), and the files
    save_config writes."""
    def load(cfg, output_dir):
        config = {"datasets": {"names": sorted(filesets)},
                  "skim": [{"function": {"name": "nPV", "f_hash": f_hash}, "id": f"nPV__{f_hash}"}]}
        with open(f"{output_dir}/config.json", "w") as f:
            json.dump(config, f)
        with open(f"{output_dir}/parameters_dump.yaml", "w") as f:
            f.write("jets: {}\n")
        return FakeConfig(json.loads(json.dumps(filesets)), skim), dict(run_options)
    return load


def prepare(**params):
    task = job_tasks.PrepareJobs(**{"cfg": "config.py", "version": "v1", **params})
    task.run()
    return task, task.output()["jobs"].load(formatter="json")


def test_each_preparation_has_its_own_directory(store):
    task, first = prepare()
    assert [job["datasets"] for job in first["jobs"]] == [["TT_2018"], ["TT_2018"], ["DY_2018"]]
    preparation = store / "v1" / "PrepareJobs" / "preparations" / first["preparation"]
    for job in first["jobs"]:
        assert job["output_file"] == f"{preparation}/output/output_job_{job['index']}.coffea"
        assert job["script"] == f"{preparation}/jobs/job.sh"
        assert all(os.path.exists(path) for path in job["input_files"])
    # condor@lxplus's run options, written for law to submit
    assert first["resources"]["site"] == "lxplus"
    assert first["resources"]["queue"] == "microcentury"
    assert first["resources"]["proxy"] is None

    task.output()["jobs"].remove()
    _, second = prepare()
    assert second["preparation"] != first["preparation"]
    assert not set(job["output_file"] for job in first["jobs"]) & set(job["output_file"] for job in second["jobs"])


def test_split_by_category_is_refused(store, monkeypatch):
    monkeypatch.setattr(job_tasks, "load_analysis_config",
                        fake_loader(FILESETS, {**RUN_OPTIONS, "split-by-category": True}))
    with pytest.raises(ValueError, match="split-by-category"):
        prepare()


def test_a_preparation_waits_for_the_lock(store):
    directory = store / "v1" / "PrepareJobs"
    directory.mkdir(parents=True)
    lock = directory / job_utils.LOCK_NAME
    lock.write_text(json.dumps({"task": "RunJobs", "host": "elsewhere", "pid": 1, "since": "then"}))
    with pytest.raises(RuntimeError, match="in use by RunJobs of process 1 on elsewhere"):
        prepare()
    assert not (directory / "jobs.json").exists()
    assert lock.exists()  # someone else's: kept


def test_the_lock_is_reentrant_and_removed(tmp_path):
    with job_utils.directory_lock(tmp_path, "PrepareJobs"):
        record = json.loads((tmp_path / job_utils.LOCK_NAME).read_text())
        assert (record["host"], record["pid"]) == (socket.gethostname(), os.getpid())
        with job_utils.directory_lock(tmp_path, "RunJobs"):
            pass
        assert (tmp_path / job_utils.LOCK_NAME).exists()
    assert not (tmp_path / job_utils.LOCK_NAME).exists()


def write_law_record(directory, ids):
    directory.mkdir(parents=True, exist_ok=True)
    jobs = {str(i + 1): {"job_id": job_id, "branches": [i]} for i, job_id in enumerate(ids)}
    (directory / "htcondor_jobs_0To3.json").write_text(json.dumps({"jobs": jobs}))


def test_preparing_again_is_refused_while_jobs_are_queued(store, monkeypatch):
    write_law_record(store / "v1" / "PrepareJobs" / "law", ["17.0", "17.1", "18.0"])
    monkeypatch.setattr(job_utils, "query_condor_queue", lambda ids: ["17.1", "18.0"])
    with pytest.raises(RuntimeError, match=r"2 HTCondor job\(s\).*condor_rm 17 18"):
        prepare()
    assert not (store / "v1" / "PrepareJobs" / "jobs.json").exists()

    monkeypatch.setattr(job_utils, "query_condor_queue", lambda ids: [])
    _, record = prepare()
    # law's record of the earlier jobs is moved aside, so RunJobs does not poll them as the new ones
    directory = store / "v1" / "PrepareJobs"
    assert not (directory / "law").exists()
    assert (directory / f"law-before-{record['preparation']}" / "htcondor_jobs_0To3.json").exists()


def test_an_unreadable_queue_is_a_warning(tmp_path):
    write_law_record(tmp_path, ["17.0"])
    warning = job_utils.refuse_queued_jobs(tmp_path, query=lambda ids: "condor_q is not available here")
    assert "condor_q is not available here" in warning
    assert job_utils.refuse_queued_jobs(tmp_path / "none") is None


def write_fake_jobs(store, preparation="p1", write_output=True):
    """A jobs record whose job script exits 0, writing its output or not, as PocketCoffea's
    job script does when a job fails."""
    jobs_dir = store / "v1" / "PrepareJobs" / "preparations" / preparation / "jobs"
    jobs_dir.mkdir(parents=True)
    output = jobs_dir.parent / "output" / "output_job_0.coffea"
    output.parent.mkdir()
    script = jobs_dir / "job.sh"
    body = f'printf "%s" "a real output" > {output}\n' if write_output else f"touch {jobs_dir}/job_$1.failed\n"
    script.write_text("#!/bin/bash\n" + body + "exit 0\n")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    (jobs_dir / "fileset_job_0.json").write_text("{}")
    (jobs_dir / "job_0.done").write_text("")  # left by an earlier attempt
    job = {"index": 0, "script": str(script), "arguments": ["0", "fileset_job_0.json", "100", "1"],
           "input_files": [str(jobs_dir / "fileset_job_0.json"), str(script)],
           "output_file": str(output), "chunksize": 100, "datasets": ["TT_2018"]}
    resources = {"site": "lxplus", "cores": 2, "memory": "3GB", "disk": "2GB", "queue": "workday",
                 "image": "/cvmfs/image", "accounting_group": None, "proxy": None}
    job_utils.write_jobs_record(str(store / "v1" / "PrepareJobs" / "jobs.json"), preparation, [], resources)
    record = json.loads((store / "v1" / "PrepareJobs" / "jobs.json").read_text())
    record["jobs"] = [job]
    (store / "v1" / "PrepareJobs" / "jobs.json").write_text(json.dumps(record))
    return job


def run_branch(**params):
    return job_tasks.RunJobs(cfg="config.py", version="v1", workflow="local", branch=0, **params)


def test_a_job_succeeds_only_with_its_output(store):
    job = write_fake_jobs(store)
    task = run_branch()
    assert task.output().path == job["output_file"]
    task.run()
    assert task.complete()
    assert not os.path.exists(os.path.join(os.path.dirname(job["script"]), "job_0.done"))


def test_a_job_without_output_fails_although_it_exits_0(store):
    write_fake_jobs(store, write_output=False)
    with pytest.raises(RuntimeError, match="wrote no output.*marked it failed"):
        run_branch().run()


def test_an_htcondor_job_requires_nothing(store):
    """On a worker, the jobs were prepared before they were submitted: requiring them
    would build CreateDatasets, which needs the dataset definitions."""
    write_fake_jobs(store)
    assert run_branch(preparation="p1").requires() == []
    assert isinstance(run_branch().requires(), job_tasks.PrepareJobs)


def test_a_job_of_an_earlier_preparation_is_not_run(store):
    write_fake_jobs(store, preparation="new")
    with pytest.raises(RuntimeError, match="submitted for preparation old"):
        run_branch(preparation="old").run()


def test_the_workflow_runs_on_htcondor_by_default(store):
    write_fake_jobs(store)
    task = job_tasks.RunJobs(cfg="config.py", version="v1")
    assert task.workflow == "htcondor"
    assert task.branch_map == {0: json.loads((store / "v1" / "PrepareJobs" / "jobs.json").read_text())["jobs"][0]}


def test_submit_lines(store):
    write_fake_jobs(store)
    task = job_tasks.RunJobs(cfg="config.py", version="v1", job_max_runtime=1.5)
    config = law.htcondor.HTCondorJobFileFactory.Config()
    config.custom_content, config.render_variables = [], {}
    lines = dict(task.htcondor_job_config(config, 1, [0]).custom_content)
    assert lines["periodic_remove"] == "(JobStatus == 5)"
    assert lines["periodic_hold"] == "(JobStatus == 2) && ((time() - JobCurrentStartDate) > 5400)"
    assert lines["periodic_hold_subcode"] == job_utils.WALL_TIME_HOLD_SUBCODE
    assert lines["+MaxRuntime"] == 5400 + 300
    assert lines["+JobFlavour"] == '"workday"'
    assert (lines["RequestCpus"], lines["RequestMemory"]) == (2, "3GB")
    assert lines["MY.SingularityImage"] == '"/cvmfs/image"'
    assert "x509userproxy" not in lines
    assert lines["output"] == lines["error"] == "logs/job_$(Cluster).$(Process).out"
    assert (store / "v1" / "PrepareJobs" / "law" / "logs").is_dir()
    assert config.render_variables["analysis_store"] == str(store)
    assert task.htcondor_cmdline_args() == {"--preparation": "p1"}
    assert task.htcondor_use_local_scheduler()


def test_no_wall_time_limit_by_default():
    assert job_utils.wall_time_lines(0, "lxplus") == []
    assert [k for k, _ in job_utils.wall_time_lines(3600, "rubin")] == [
        "periodic_hold", "periodic_hold_reason", "periodic_hold_subcode"]


def test_job_succeeded(tmp_path):
    output = tmp_path / "output_job_0.coffea"
    assert not job_utils.job_succeeded(output)
    output.write_bytes(b"x" * (job_utils.MIN_OUTPUT_BYTES - 1))
    assert not job_utils.job_succeeded(output)
    output.write_bytes(b"x" * job_utils.MIN_OUTPUT_BYTES)
    assert job_utils.job_succeeded(output)


def test_one_law_run_prepares_and_runs_the_jobs(store, monkeypatch):
    """The whole graph through luigi's scheduler, the jobs run here (--workflow local):
    the branches are known only once the jobs are prepared, within the same law run."""
    import luigi

    monkeypatch.setattr(job_tasks.PrepareJobs, "requires", lambda self: [])
    ran = []

    def fake_job(job, scratch):
        ran.append(job["index"])
        with open(job["output_file"], "w") as f:
            f.write("a real output")
        return 0

    monkeypatch.setattr(job_utils, "run_prepared_job", fake_job)
    task = job_tasks.RunJobs(cfg="config.py", version="v1", workflow="local")
    assert luigi.build([task], local_scheduler=True, log_level="WARNING")
    assert sorted(ran) == [0, 1, 2]
    assert task.complete()
    assert not (store / "v1" / "PrepareJobs" / job_utils.LOCK_NAME).exists()


def test_too_many_jobs_are_refused(store):
    with pytest.raises(ValueError, match="3 jobs, more than --max-jobs 2"):
        prepare(max_jobs=2)
    directory = store / "v1" / "PrepareJobs"
    assert not (directory / "jobs.json").exists()
    assert list((directory / "preparations").iterdir()) == []
    _, record = prepare(max_jobs=3)
    assert len(record["jobs"]) == 3


@pytest.mark.parametrize("memory, cores, cores_given", [
    ("3GB", 1, 1), ("3000MB", 1, 1), ("4GB", 1, 2), ("8GB", 2, 3), ("6000", 2, 2), ("10GB", 4, 4)])
def test_extra_cores_warning_at_lxplus(memory, cores, cores_given):
    warning = job_utils.extra_cores_warning("lxplus", memory, cores)
    if cores_given == cores:
        assert warning is None
    else:
        assert f"as {cores_given} cores" in warning
    assert job_utils.extra_cores_warning("rubin", memory, cores) is None


def test_size_in_mb():
    assert [job_utils.size_in_mb(v) for v in ("2GB", "2 GB", "1536", 2048, "512KB", None)] == [
        2048, 2048, 1536, 2048, 1, None]
    with pytest.raises(ValueError):
        job_utils.size_in_mb("lots")


def finish(record, skip=()):
    """Write the outputs of the jobs of a preparation, as RunJobs would."""
    for job in record["jobs"]:
        if job["index"] not in skip:
            with open(job["output_file"], "w") as f:
                f.write("a real output")


def prepare_again(store, monkeypatch, filesets, run_options=RUN_OPTIONS, **params):
    law.task.base.BaseRegister._BaseRegister__instance_cache.clear()
    (store / "v1" / "PrepareJobs" / "jobs.json").unlink()
    monkeypatch.setattr(job_tasks, "load_analysis_config", fake_loader(filesets, run_options, **params.pop("loader", {})))
    return prepare(**params)[1]


WW = {"files": ["root://site.example//store/mc/WW0.root"], "metadata": {"nevents": "1000", "sample": "WW", "year": "2018"}}


def test_only_new_datasets_get_jobs(store, monkeypatch):
    _, first = prepare()
    finish(first)
    second = prepare_again(store, monkeypatch, {**FILESETS, "WW_2018": WW})
    assert [job["datasets"] for job in second["jobs"]] == [["WW_2018"]]
    assert sorted(second["reused"]) == ["DY_2018", "TT_2018"]
    assert second["reused"]["TT_2018"]["preparation"] == first["preparation"]
    # every output of the datasets, new and taken over
    assert sorted(second["outputs"]) == sorted([j["output_file"] for j in first["jobs"]] + [second["jobs"][0]["output_file"]])
    # the next preparation finds them through the second one too
    finish(second)
    third = prepare_again(store, monkeypatch, {**FILESETS, "WW_2018": WW})
    assert third["jobs"] == [] and sorted(third["reused"]) == ["DY_2018", "TT_2018", "WW_2018"]


def test_a_changed_dataset_gets_jobs_again(store, monkeypatch):
    _, first = prepare()
    finish(first)
    changed = {**FILESETS, "DY_2018": {**FILESETS["DY_2018"], "files": ["DY0.root", "DY1.root"]}}
    second = prepare_again(store, monkeypatch, changed)
    assert [job["datasets"] for job in second["jobs"]] == [["DY_2018"]]
    assert sorted(second["reused"]) == ["TT_2018"]


def test_a_dataset_with_a_missing_output_gets_jobs_again(store, monkeypatch):
    _, first = prepare()
    finish(first, skip=(1,))  # one of the two TT jobs failed
    second = prepare_again(store, monkeypatch, FILESETS)
    assert [job["datasets"] for job in second["jobs"]] == [["TT_2018"], ["TT_2018"]]
    assert sorted(second["reused"]) == ["DY_2018"]


def test_reprocess_and_a_changed_setup_make_every_job(store, monkeypatch):
    _, first = prepare()
    finish(first)
    assert len(prepare_again(store, monkeypatch, FILESETS, reprocess=True)["jobs"]) == 3
    # the cut functions' object hashes change in every process: not a change of setup
    assert prepare_again(store, monkeypatch, FILESETS, loader={"f_hash": 2})["jobs"] == []
    assert len(prepare_again(store, monkeypatch, FILESETS, loader={"skim": (n_pv_changed,)})["jobs"]) == 3


def test_editing_the_config_file_alone_keeps_the_outputs(store, monkeypatch):
    """Only the code the configuration runs is in the key, not the config file's bytes:
    taking a dataset out of its list keeps the others' outputs."""
    _, first = prepare()
    finish(first)
    (store.parent / "config.py").write_text("# the datasets: TT only\ncfg = None\n")
    second = prepare_again(store, monkeypatch, {"TT_2018": FILESETS["TT_2018"]})
    assert second["jobs"] == [] and sorted(second["reused"]) == ["TT_2018"]


def test_jobs_mixing_datasets_are_never_reused(store, monkeypatch):
    uniform = {**RUN_OPTIONS, "max-events-per-job": 5000}
    monkeypatch.setattr(job_tasks, "load_analysis_config", fake_loader(FILESETS, uniform))
    _, first = prepare()
    assert [job["datasets"] for job in first["jobs"]] == [["DY_2018", "TT_2018"]]
    finish(first)
    assert len(prepare_again(store, monkeypatch, FILESETS, uniform)["jobs"]) == 1


def test_the_key_ignores_the_site():
    a = {"files": ["root://xrootd-cms.infn.it//store/mc/A.root"], "metadata": {"sample": "A"}}
    b = {"files": ["root://eoscms.cern.ch//eos/cms/store/mc/A.root"], "metadata": {"sample": "A"}}
    assert job_utils.dataset_key(a, "setup") == job_utils.dataset_key(b, "setup")
    assert job_utils.dataset_key(a, "setup") != job_utils.dataset_key(a, "other setup")


def test_nothing_to_run_completes(store, monkeypatch):
    """When every dataset is taken from an earlier preparation, RunJobs has no branch."""
    import luigi

    _, first = prepare()
    finish(first)
    prepare_again(store, monkeypatch, FILESETS)
    law.task.base.BaseRegister._BaseRegister__instance_cache.clear()
    monkeypatch.setattr(job_tasks.PrepareJobs, "requires", lambda self: [])
    task = job_tasks.RunJobs(cfg="config.py", version="v1", workflow="local")
    assert luigi.build([task], local_scheduler=True, log_level="WARNING")


def test_preparing_says_whether_the_outputs_fit(store, monkeypatch):
    _, first = prepare()
    finish(first)  # outputs of 13 bytes each
    messages = []
    monkeypatch.setattr(job_tasks.logger, "info", messages.append)
    monkeypatch.setattr(job_tasks.logger, "warning", messages.append)
    monkeypatch.setattr(job_utils, "free_space", lambda location: (20, 10**6, "disk"))
    second = prepare_again(store, monkeypatch, FILESETS, reprocess=True)
    assert len(second["jobs"]) == 3
    assert any(m.startswith("The jobs' outputs go to") and "3 jobs of about 13 B" in m for m in messages)
    assert any(m.startswith("The jobs' outputs may not fit") and "about 39 B" in m for m in messages)
