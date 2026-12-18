"""HaddSkims, the law task that merges the skimmed chunks with hadd-skimmed-files' jobs
and checks them (offline: HTCondor is stood in; a "job" writes its output with uproot)."""
import json
import os

import numpy as np
import pytest

law = pytest.importorskip("law")
uproot = pytest.importorskip("uproot")
coffea_util = pytest.importorskip("coffea.util")

from pocket_coffea.law_tasks import jobs as job_utils  # noqa: E402
from pocket_coffea.law_tasks.tasks import jobs as job_tasks  # noqa: E402


def write_events(path, entries):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with uproot.recreate(path) as f:
        f["Events"] = {"run": np.ones(entries, dtype=np.int32)}


@pytest.fixture
def merged(tmp_path, monkeypatch):
    """Merge's output of a skimming run: two datasets of skimmed chunks."""
    law.task.base.BaseRegister._BaseRegister__instance_cache.clear()
    monkeypatch.setenv("ANALYSIS_STORE", str(tmp_path / "store"))
    # the tasks hash the config file (law_tasks.sources): one, in the working directory
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.py").write_text("cfg = None\n")
    chunks = {"TT_2018": [(f"{tmp_path}/skims/TT_2018/chunk_{i}.root", 10 + i) for i in range(3)],
              "DATA_2018": [(f"{tmp_path}/skims/DATA_2018/chunk_0.root", 7)]}
    for files in chunks.values():
        for path, entries in files:
            write_events(path, entries)
    output = {
        "skimmed_files": {d: [p for p, _ in files] for d, files in chunks.items()},
        "nskimmed_events": {d: [n for _, n in files] for d, files in chunks.items()},
        "datasets_metadata": {"by_dataset": {
            "TT_2018": {"sample": "TT", "size": "1000", "isMC": "True", "nevents": "100"},
            "DATA_2018": {"sample": "DATA", "size": "500", "isMC": "False", "nevents": "50"}}},
        "cutflow": {"initial": {"TT_2018": 100, "DATA_2018": 50}, "skim": {"TT_2018": 33, "DATA_2018": 7}},
        "sum_genweights": {"TT_2018": 100.0}, "sum_genweights_skimmed": {"TT_2018": 33.0},
    }
    directory = tmp_path / "store" / "v1" / "Merge"
    directory.mkdir(parents=True)
    coffea_util.save(output, str(directory / "output.coffea"))
    for name in ("parameters_dump.yaml", "config.json", "configurator.pkl"):
        (directory / name).write_text("x")
    (directory / "merge.json").write_text(json.dumps({"id": "m1", "outputs": []}))
    return tmp_path


@pytest.fixture
def condor(monkeypatch):
    """HTCondor stood in: a submission runs its jobs at once, each writing its output
    with the entries its group expects, unless it is in ``fail`` for that round."""
    submitted, fail = [], {}

    def submit(submit_file, cwd):
        number = len(submitted) + 1
        with open(os.path.join(cwd, f"round_{number}.json")) as f:
            subset = json.load(f)
        groups = job_utils.hadd_groups(subset)
        submitted.append(submit_file)
        for group in groups:
            entries = group["expected"] - (1 if group["output"] in fail.get(number, ()) else 0)
            write_events(group["output"], entries)
        return str(1000 + number)

    monkeypatch.setattr(job_utils, "submit_condor", submit)
    monkeypatch.setattr(job_utils, "jobs_left", lambda cluster: 0)
    return submitted, fail


def hadd(**params):
    return job_tasks.HaddSkims(cfg="config.py", version="v1", **params)


def test_hadd_merges_checks_and_writes_the_definition(merged, condor):
    submitted, _ = condor
    task = hadd(hadd_files=2)
    task.run()
    assert len(submitted) == 1
    record = task.output()["record"].load(formatter="json")
    outputs = sorted(g["output"] for g in record["groups"])
    files = merged / "store" / "v1" / "HaddSkims" / "files"
    assert outputs == [f"{files}/DATA_2018/DATA_2018_1.root", f"{files}/TT_2018/TT_2018_1.root",
                       f"{files}/TT_2018/TT_2018_2.root"]
    definition = task.output()["definition"].load(formatter="json")
    assert definition["TT_2018"]["metadata"]["nevents"] == "33"
    assert sorted(definition["TT_2018"]["files"]) == outputs[1:]
    assert task.complete()
    assert all(os.path.exists(p) for files in [merged / "skims"] for p in files.rglob("*.root"))
    sub = open(submitted[0]).read()
    assert "periodic_remove = (JobStatus == 5)" in sub and "arguments = $(dataset) $(group) round_1.json" in sub


def test_a_failed_group_is_submitted_again(merged, condor):
    submitted, fail = condor
    files = merged / "store" / "v1" / "HaddSkims" / "files"
    fail[1] = {f"{files}/TT_2018/TT_2018_1.root"}
    hadd().run()
    assert len(submitted) == 2
    second = json.loads(open(submitted[1].replace(".sub", ".json")).read())
    assert list(second) == ["TT_2018"] and list(second["TT_2018"]["files"]) == [f"{files}/TT_2018/TT_2018_1.root"]


def test_groups_failing_every_round_fail_the_task(merged, condor):
    submitted, fail = condor
    files = merged / "store" / "v1" / "HaddSkims" / "files"
    bad = f"{files}/DATA_2018/DATA_2018_1.root"
    fail.update({1: {bad}, 2: {bad}})
    with pytest.raises(RuntimeError, match=r"(?s)1 merged files still fail .* after 2 rounds.*DATA_2018_1.root: wrong_nevents"):
        hadd(hadd_rounds=2).run()
    assert not hadd().output()["record"].exists()


def test_chunks_are_deleted_only_when_asked_and_after_the_check(merged, condor):
    hadd(delete_chunks=True).run()
    assert not list((merged / "skims").rglob("*.root"))


def test_a_new_merge_makes_hadd_run_again(merged, condor):
    hadd().run()
    assert hadd().complete()
    (merged / "store" / "v1" / "Merge" / "merge.json").write_text(json.dumps({"id": "m2", "outputs": []}))
    assert not hadd().complete()


def test_outputs_that_already_pass_are_not_submitted(merged, condor):
    submitted, _ = condor
    hadd().run()
    hadd().output()["record"].remove()
    hadd().run()
    assert len(submitted) == 1
