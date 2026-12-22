"""Profile, the law task that measures how fast the analysis runs to size its jobs
(offline: the processing and the clock are stood in)."""
import json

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
