"""CreateDatasets queries only the datasets that need it (offline: the query is stubbed)."""
import datetime
import json
import types

import pytest

law = pytest.importorskip("law")

from pocket_coffea.law_tasks import dataset_cache  # noqa: E402
from pocket_coffea.law_tasks.tasks import datasets as datasets_task  # noqa: E402

DEFINITIONS = {
    "TT": {"sample": "TT", "json_output": "datasets/signal.json",
           "files": [{"das_names": ["/TT/Run3Summer22NanoAODv12/NANOAODSIM"], "metadata": {"year": "2022_preEE", "isMC": True}}]},
    "WW": {"sample": "WW", "json_output": "datasets/signal.json",
           "files": [{"das_names": ["/WW/Run3Summer22NanoAODv12/NANOAODSIM"], "metadata": {"year": "2022_preEE", "isMC": True}}]},
    "DATA": {"sample": "DATA_Muon", "json_output": "datasets/data.json",
             "files": [{"das_names": ["/Muon0/Run2024I-PromptReco-v1/NANOAOD"], "metadata": {"year": "2024", "isMC": False}}]},
}


class FakeQuery:
    """build_datasets: writes each key's list (and its redirector variant), counting the keys
    it was asked for. `version` stands for what the query returns now."""

    def __init__(self):
        self.asked = []
        self.version = 1

    def __call__(self, cfg, keys, overwrite, **kwargs):
        definitions = json.load(open(cfg))
        for key in keys:
            self.asked.append(key)
            entry = definitions[key]
            name = f"{entry['sample']}_{entry['files'][0]['metadata']['year']}"
            content = {name: {"files": [f"/store/{key}_v{self.version}.root"], "metadata": entry["files"][0]["metadata"]}}
            json.dump(content, open(entry["json_output"], "w"))
            json.dump(content, open(entry["json_output"].replace(".json", "_redirector.json"), "w"))


@pytest.fixture
def make_task(tmp_path, monkeypatch):
    monkeypatch.setenv("ANALYSIS_STORE", str(tmp_path / "store"))
    definition_file = tmp_path / "definitions.json"
    definitions = json.loads(json.dumps(DEFINITIONS))
    definition_file.write_text(json.dumps(definitions))
    jsons = [str(tmp_path / "datasets" / "signal.json"), str(tmp_path / "datasets" / "data.json")]
    monkeypatch.setattr(datasets_task, "import_analysis_config",
                        lambda cfg: (types.SimpleNamespace(datasets_cfg={"jsons": jsons}), None))
    query = FakeQuery()
    monkeypatch.setattr(datasets_task, "build_datasets", query)

    def make(definitions=None, **params):
        if definitions is not None:
            definition_file.write_text(json.dumps(definitions))
        law.task.base.BaseRegister._BaseRegister__instance_cache.clear()
        return datasets_task.CreateDatasets(
            cfg="config.py", version="v1", dataset_definition=[str(definition_file)], **params)

    make.query = query
    make.tmp_path = tmp_path
    return make


def run(task):
    assert not task.complete()
    task.run()
    assert task.complete()


def test_only_new_datasets_are_queried(make_task):
    run(make_task())
    assert sorted(make_task.query.asked) == ["DATA", "TT", "WW"]
    signal = json.load(open(make_task.tmp_path / "datasets" / "signal.json"))
    assert sorted(signal) == ["TT_2022_preEE", "WW_2022_preEE"]  # two keys, one file
    assert (make_task.tmp_path / "datasets" / "signal_redirector.json").exists()

    make_task.query.asked.clear()
    assert make_task().complete()
    zz = {"sample": "ZZ", "json_output": "datasets/signal.json",
          "files": [{"das_names": ["/ZZ/Run3Summer22NanoAODv12/NANOAODSIM"], "metadata": {"year": "2022_preEE"}}]}
    run(make_task({**DEFINITIONS, "ZZ": zz}))
    assert make_task.query.asked == ["ZZ"]
    signal = json.load(open(make_task.tmp_path / "datasets" / "signal.json"))
    assert sorted(signal) == ["TT_2022_preEE", "WW_2022_preEE", "ZZ_2022_preEE"]


def test_a_changed_definition_is_queried_again(make_task):
    run(make_task())
    make_task.query.asked.clear()
    changed = json.loads(json.dumps(DEFINITIONS))
    changed["WW"]["files"][0]["das_names"] = ["/WW/Run3Summer22NanoAODv12-v2/NANOAODSIM"]
    run(make_task(changed))
    assert make_task.query.asked == ["WW"]


def test_resolve_again(make_task, monkeypatch):
    run(make_task())
    make_task.query.asked.clear()
    make_task.query.version = 2
    asked_since = datetime.datetime.now(datetime.timezone.utc)  # a new law run
    monkeypatch.setattr(dataset_cache, "PROCESS_START", asked_since)
    run(make_task(resolve_again=["DATA_Muon"]))  # a sample name
    assert make_task.query.asked == ["DATA"]
    data = json.load(open(make_task.tmp_path / "datasets" / "data.json"))
    assert data["DATA_Muon_2024"]["files"] == ["/store/DATA_v2.root"]
    make_task.query.asked.clear()
    monkeypatch.setattr(dataset_cache, "PROCESS_START", datetime.datetime.now(datetime.timezone.utc))
    run(make_task(resolve_again=["all"]))
    assert sorted(make_task.query.asked) == ["DATA", "TT", "WW"]


def test_a_dataset_still_being_filled_is_refreshed(make_task):
    run(make_task())
    cache = make_task.tmp_path / "store" / "v1" / "CreateDatasets" / "resolved"
    later = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=8)
    reasons = dataset_cache.keys_to_resolve(cache, DEFINITIONS, list(DEFINITIONS), make_task().query_options(), now=later)
    assert list(reasons) == ["DATA"]  # PromptReco; the simulation is final
    assert "still being filled" in reasons["DATA"]
    # an older record, as a week later
    record = json.load(open(cache / "DATA" / dataset_cache.RECORD_NAME))
    record["resolved_at"] = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=8)).isoformat()
    json.dump(record, open(cache / "DATA" / dataset_cache.RECORD_NAME, "w"))
    make_task.query.asked.clear()
    run(make_task())
    assert make_task.query.asked == ["DATA"]


def test_final_in_the_definition_wins():
    entry = DEFINITIONS["DATA"]
    assert not dataset_cache.is_final(entry)
    assert dataset_cache.is_final({**entry, "final": True})
    assert not dataset_cache.is_final({**DEFINITIONS["TT"], "final": False})


def test_a_failed_query_keeps_no_record(make_task, monkeypatch):
    def failing(cfg, keys, overwrite, **kwargs):
        raise RuntimeError("DAS is down")

    monkeypatch.setattr(datasets_task, "build_datasets", failing)
    task = make_task()
    with pytest.raises(RuntimeError, match="DAS is down"):
        task.run()
    assert not task.complete()
    assert not list((make_task.tmp_path / "store" / "v1" / "CreateDatasets" / "resolved").glob("*/resolved.json"))


class CountingQuery(FakeQuery):
    """build_datasets with file_events: also writes each key's events per file."""

    def __call__(self, cfg, keys, overwrite, file_events=False, **kwargs):
        self.file_events = file_events
        super().__call__(cfg, keys, overwrite, **kwargs)
        definitions = json.load(open(cfg))
        for key in keys:
            entry = definitions[key]
            name = f"{entry['sample']}_{entry['files'][0]['metadata']['year']}"
            events = {name: {f"/store/{key}_v{self.version}.root": 100}}
            json.dump(events, open(entry["json_output"].replace(".json", dataset_cache.FILE_EVENTS_SUFFIX), "w"))


def test_the_events_of_each_file_are_kept_beside_the_lists(make_task, monkeypatch):
    query = CountingQuery()
    monkeypatch.setattr(datasets_task, "build_datasets", query)
    task = make_task()
    run(task)
    assert query.file_events is True
    assert dataset_cache.file_events(task.cache_dir(), task.merged_datasets) == {
        "TT_2022_preEE": {"/store/TT_v1.root": 100},
        "WW_2022_preEE": {"/store/WW_v1.root": 100},
        "DATA_Muon_2024": {"/store/DATA_v1.root": 100},
    }
    # in the cache only: the dataset json files are as before
    assert sorted(p.name for p in (make_task.tmp_path / "datasets").iterdir()) == [
        "data.json", "data_redirector.json", "signal.json", "signal_redirector.json"]
