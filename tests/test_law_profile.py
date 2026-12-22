"""Profile, the law task that measures how fast the analysis runs to size its jobs
(offline: the processing and the clock are stood in)."""
import json
import types
from pathlib import Path

import pytest

law = pytest.importorskip("law")

from pocket_coffea.law_tasks import jobs as job_utils  # noqa: E402
from pocket_coffea.law_tasks.tasks import jobs as job_tasks  # noqa: E402
from tests.test_law_jobs import FakeConfig, fake_loader  # noqa: E402

FILESETS = {
    "TT_2018": {"files": ["TT0.root", "TT1.root"], "metadata": {"nevents": "4000", "sample": "TT"}},
    "TT_2017": {"files": ["TT2.root"], "metadata": {"nevents": "4000", "sample": "TT"}},
    "DY_2018": {"files": ["DY0.root"], "metadata": {"nevents": "1000", "sample": "DY"}},
}
# events read and seconds taken by each dataset
MEASURED = {"TT_2018": (2000, 10.0), "TT_2017": (2000, 20.0), "DY_2018": (2000, 4.0)}


@pytest.fixture
def profiled(tmp_path, monkeypatch):
    law.task.base.BaseRegister._BaseRegister__instance_cache.clear()
    monkeypatch.setenv("ANALYSIS_STORE", str(tmp_path / "store"))
    # the tasks hash the config file (law_tasks.sources): one, in the working directory
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.py").write_text("cfg = None\n")
    monkeypatch.setattr(job_tasks, "load_analysis_config", fake_loader(FILESETS, {"chunksize": 1000}))
    monkeypatch.setattr(FakeConfig, "filter_dataset", lambda self, n: self.filesets.update(
        {k: {**v, "files": v["files"][:n]} for k, v in self.filesets.items()}))
    now = [0.0]
    monkeypatch.setattr(job_tasks, "_clock", lambda: now[0])
    calls = []

    def process(name, fileset, config, run_options, chunks):
        calls.append((name, fileset["files"], run_options["chunksize"], chunks))
        events, seconds = MEASURED[name]
        now[0] += seconds
        return events

    monkeypatch.setattr(job_tasks, "profile_dataset", process)
    monkeypatch.setattr(job_utils, "peak_memory_mb", lambda: 1800.0)
    return calls


def test_profile_measures_each_dataset_and_suggests_job_sizes(profiled):
    task = job_tasks.Profile(cfg="config.py", version="v1", target_hours=1.0)
    task.run()
    # one file of each dataset, the jobs' chunksize, --profile-chunks chunks
    assert sorted(profiled) == [("DY_2018", ["DY0.root"], 1000, 2), ("TT_2017", ["TT2.root"], 1000, 2),
                                ("TT_2018", ["TT0.root"], 1000, 2)]
    report = json.loads(open(task.output().path).read())
    assert report["datasets"]["DY_2018"] == {"sample": "DY", "events": 2000, "seconds": 4.0,
                                             "events_per_second": 500.0, "peak_mb": 1800.0}
    # TT: its slowest dataset (100 events/s); default: the slowest sample; 1800 MB x 1.5
    assert report["suggestion"] == {
        "max-events-per-job": {"default": 360_000, "DY": 1_800_000, "TT": 360_000},
        "mem-per-worker": "2816MB",
    }
    assert task.complete()


def test_profile_of_some_samples(profiled):
    task = job_tasks.Profile(cfg="config.py", version="v1", samples=["DY"])
    task.run()
    assert [call[0] for call in profiled] == ["DY_2018"]
    assert task.output().basename == "profile-DY.json"
    with pytest.raises(ValueError, match="No dataset of the samples"):
        job_tasks.Profile(cfg="config.py", version="v1", samples=["WJets"]).run()


def test_job_size_suggestion():
    assert job_utils.round_events(4_512_345) == 4_500_000
    assert job_utils.round_events(57) == 57
    measures = {"A": {"sample": "A", "events": 0, "seconds": 3.0, "peak_mb": None}}
    assert job_utils.job_size_suggestion(measures, 1.0) == {}


def test_peak_memory_can_be_read_here():
    if not job_utils.reset_peak_memory():
        pytest.skip("no /proc/self/clear_refs")
    assert job_utils.peak_memory_mb() > 0


def _work(n):
    return sum(i * i for i in range(n))


def test_profile_parts_says_where_the_time_goes(profiled, monkeypatch):
    process = job_tasks.profile_dataset

    def busy(*args):
        _work(20000)
        return process(*args)

    monkeypatch.setattr(job_tasks, "profile_dataset", busy)
    task = job_tasks.Profile(cfg="config.py", version="v1", parts=True)
    task.run()
    # its own report: cProfile slows the processing, so the plain one keeps its job sizes
    assert task.output().basename == "profile-parts.json"
    report = json.loads(open(task.output().path).read())
    assert set(report["parts"]) == {*job_utils.PARTS, job_utils.REST, job_utils.OUTSIDE}
    assert any("_work" in entry["function"] for entry in report["top_functions"])
    import pstats

    pstats.Stats(str(task.output().parent.path) + "/" + job_utils.PROFILE_STATS)


def test_time_by_part_takes_the_steps_of_process():
    site = "/usr/local/lib/python3.11/site-packages"

    class Stats:  # (file, line, name): (calls, primitive calls, own, cumulative, callers)
        stats = {
            ("/x/pocket_coffea/workflows/base.py", 1, "process"): (2, 2, 0.1, 9.0, {}),
            ("/ana/workflow.py", 1, "process"): (2, 2, 0.1, 9.5, {}),  # calls super().process
            ("/x/pocket_coffea/lib/calibrators/calibrators_manager.py", 1, "calibrate"): (2, 2, 0.1, 3.0, {}),
            ("/x/pocket_coffea/lib/calibrators/common.py", 1, "calibrate"): (2, 2, 0.1, 2.5, {}),  # inside it
            ("/x/pocket_coffea/workflows/base.py", 2, "fill_histograms"): (2, 2, 0.1, 2.0, {}),
            ("/ana/workflow.py", 2, "apply_object_preselection"): (2, 2, 0.1, 1.5, {}),
            (f"{site}/numpy/core/fromnumeric.py", 1, "count_events"): (1, 1, 1.0, 7.0, {}),  # not ours
            ("~", 0, "<built-in method numpy.sum>"): (9, 9, 4.0, 4.0, {}),
        }

    parts = job_utils.time_by_part(Stats(), total=12.0)
    assert parts["calibrations"] == 3.0
    assert parts["histograms"] == 2.0 and parts["objects and variables"] == 1.5
    assert parts["counting events"] == 0.0
    assert parts[job_utils.REST] == 3.0  # 9.5 - 6.5
    assert parts[job_utils.OUTSIDE] == 2.5  # 12 - 9.5
    assert [f["function"] for f in job_utils.top_functions(Stats(), 2)] == [
        "/ana/workflow.py:1(process)", "/x/pocket_coffea/workflows/base.py:1(process)"]


def test_a_skim_config_skims_into_the_profile_and_measures_the_skim(profiled, monkeypatch, tmp_path):
    """The skims go to a scratch directory, never to the config's skim folder (the jobs
    would take them for theirs), and their size per event goes into the report."""
    folder = tmp_path / "eos-skims"
    loader = job_tasks.load_analysis_config

    def load(cfg, output_dir):
        config, run_options = loader(cfg, output_dir)
        config.save_skimmed_files = True
        config.save_skimmed_files_folder = str(folder)
        config.processor_instance = types.SimpleNamespace(cfg=config)
        return config, run_options

    monkeypatch.setattr(job_tasks, "load_analysis_config", load)
    process = job_tasks.profile_dataset
    seen = []

    def skim(name, fileset, config, run_options, chunks):
        target = Path(config.processor_instance.cfg.save_skimmed_files_folder) / name
        seen.append(target)
        target.mkdir(parents=True)
        (target / "chunk.root").write_bytes(b"x" * 5000)
        return process(name, fileset, config, run_options, chunks)

    monkeypatch.setattr(job_tasks, "profile_dataset", skim)
    task = job_tasks.Profile(cfg="config.py", version="v1")
    task.run()
    assert not folder.exists()
    assert not any(path.exists() for path in seen)  # the scratch skims are removed
    report = json.loads(open(task.output().path).read())
    assert report["datasets"]["DY_2018"]["skim_bytes"] == 5000
    assert report["datasets"]["DY_2018"]["skim_bytes_per_event"] == 2.5
    assert job_utils.skim_bytes_per_event(task.output().parent.path)["TT_2017"] == 2.5
