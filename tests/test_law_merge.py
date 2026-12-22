"""Merge, the law task that merges the outputs of RunJobs (offline: synthetic outputs,
a stand-in configurator)."""
import json
import os

import cloudpickle
import pytest

law = pytest.importorskip("law")
coffea_util = pytest.importorskip("coffea.util")

from pocket_coffea.law_tasks import jobs as job_utils  # noqa: E402
from pocket_coffea.law_tasks.tasks import jobs as job_tasks  # noqa: E402

FILESETS = {
    "TT_2018": {"files": ["TT0.root"], "metadata": {"nevents": "3000", "sample": "TT", "isMC": "True"}},
    "DATA_2018": {"files": ["D0.root"], "metadata": {"nevents": "500", "sample": "DATA", "isMC": "False"}},
}


class Postprocessor:
    def postprocess(self, accumulator):
        return {**accumulator, "postprocessed": True}


class StandInConfigurator:
    def __init__(self, filesets):
        self.filesets = filesets
        self.processor_instance = Postprocessor()
        self.save_skimmed_files = False


@pytest.fixture
def store(tmp_path, monkeypatch):
    law.task.base.BaseRegister._BaseRegister__instance_cache.clear()
    monkeypatch.setenv("ANALYSIS_STORE", str(tmp_path / "store"))
    # the tasks hash the config file (law_tasks.sources): one, in the working directory
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.py").write_text("cfg = None\n")
    return tmp_path / "store"


def prepared(store, read, preparation="p1", reused_outputs=(), test=False):
    """A preparation as PrepareJobs and RunJobs leave it: one output per (dataset, events
    read), the configurator, and jobs.json listing every output."""
    directory = store / "v1" / "PrepareJobs" / ("test" if test else "")
    output_dir = directory / "preparations" / preparation / "output"
    output_dir.mkdir(parents=True)
    with open(output_dir / "configurator.pkl", "wb") as f:
        cloudpickle.dump(StandInConfigurator(FILESETS), f)
    (output_dir / "config.json").write_text("{}")
    (output_dir / "parameters_dump.yaml").write_text("jets: {}\n")
    outputs = []
    for i, (dataset, events) in enumerate(read):
        path = output_dir / f"output_job_{i}.coffea"
        coffea_util.save({"cutflow": {"initial": {dataset: events}}, "sumw": {dataset: float(events)}}, str(path))
        outputs.append(str(path))
    outputs += list(reused_outputs)
    record = {"preparation": preparation, "resources": {}, "jobs": [], "reused": {}, "outputs": outputs}
    (directory / "jobs.json").write_text(json.dumps(record))
    return outputs


@pytest.fixture
def warnings(monkeypatch):
    seen = []
    monkeypatch.setattr(job_tasks.logger, "warning", lambda message: seen.append(message))
    return seen


def merge(**params):
    return job_tasks.Merge(cfg="config.py", version="v1", **params)


def test_merge_writes_the_postprocessed_output_and_its_record(store):
    outputs = prepared(store, [("TT_2018", 2000), ("TT_2018", 1000), ("DATA_2018", 500)])
    task = merge()
    assert not task.complete()
    task.run()
    merged = coffea_util.load(task.output()["coffea"].path)
    assert merged["cutflow"]["initial"] == {"TT_2018": 3000, "DATA_2018": 500}
    assert merged["sumw"] == {"TT_2018": 3000.0, "DATA_2018": 500.0}
    assert merged["postprocessed"]
    record = task.output()["merge"].load(formatter="json")
    assert record["outputs"] == outputs and record["read_in_part"] == []
    assert len(record["id"]) == 16
    assert task.output()["configurator"].exists() and task.output()["parameters"].exists()
    assert task.complete()
    assert not (store / "v1" / "Merge" / "merge_cache").exists()


def test_a_new_preparation_makes_merge_run_again(store):
    prepared(store, [("TT_2018", 3000), ("DATA_2018", 500)])
    merge().run()
    assert merge().complete()
    earlier = json.loads((store / "v1" / "PrepareJobs" / "jobs.json").read_text())["outputs"]
    prepared(store, [("DATA_2018", 500)], preparation="p2", reused_outputs=earlier[:1])
    assert not merge().complete()


def test_missing_outputs_are_refused(store):
    outputs = prepared(store, [("TT_2018", 3000), ("DATA_2018", 500)])
    os.remove(outputs[1])
    with pytest.raises(RuntimeError, match="1 of 2 job outputs are missing"):
        merge().run()
    assert not merge().output()["coffea"].exists()


def test_data_read_in_part_is_refused_unless_allowed(store, warnings):
    prepared(store, [("TT_2018", 2900), ("DATA_2018", 400)])
    with pytest.raises(RuntimeError, match="DATA_2018: 400 of 500 events read"):
        merge().run()
    assert not merge().output()["coffea"].exists()
    task = merge(allow_partial_data=True)
    task.run()
    assert task.output()["merge"].load(formatter="json")["read_in_part"] == ["DATA_2018", "TT_2018"]
    assert warnings == ["Read in part: DATA_2018: 400 of 500 events read", "Read in part: TT_2018: 2900 of 3000 events read"]


def test_simulation_read_in_part_only_warns(store, warnings):
    prepared(store, [("TT_2018", 2900), ("DATA_2018", 500)])
    task = merge()
    task.run()
    assert task.output()["merge"].load(formatter="json")["read_in_part"] == ["TT_2018"]
    assert warnings == ["Read in part: TT_2018: 2900 of 3000 events read"]


def test_a_test_run_is_not_checked(store):
    prepared(store, [("TT_2018", 10)], test=True)  # --test reads a few chunks; DATA_2018 none
    task = merge(test=True)
    task.run()
    assert task.output()["merge"].load(formatter="json")["read_in_part"] == []


def test_an_output_too_large_for_memory_is_refused(store):
    # more outputs than one batch of merge-outputs (5): the memory limit is passed with
    # outputs left to merge
    prepared(store, [("TT_2018", 250)] * 12 + [("DATA_2018", 500)])
    with pytest.raises(RuntimeError, match="does not fit in .* partial merges under .*merge_cache"):
        merge(max_mem_gb=1e-6).run()
    assert not merge().output()["coffea"].exists()
    # under merge_cache (in a directory of their own with newer merge-outputs)
    assert list((store / "v1" / "Merge" / "merge_cache").rglob("*.coffea"))
