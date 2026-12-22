"""The events processed for each dataset are compared with its nevents at the end of runner and merge-outputs -jc.

With skip-bad-files, coffea drops any chunk whose processing raises an OSError, with only a
Python warning; a merge can also leave out a job. The check makes the run fail instead.
"""
import warnings

import cloudpickle
import numpy as np
import pytest
import uproot
import yaml
from click.testing import CliRunner
from coffea import processor
from coffea.nanoevents import BaseSchema
from coffea.util import save

from pocket_coffea.scripts import runner
from pocket_coffea.utils.logging import try_and_log_error
from pocket_coffea.utils.processed_events import (
    MissingEventsError, compare_processed_events, report_processed_events)


def _fileset(nevents=None, files=("f.root",)):
    metadata = {"year": "2018", "sample": "DATA"}
    if nevents is not None:
        metadata["nevents"] = str(nevents)
    return {"files": list(files), "metadata": metadata}


# --- the comparison ---------------------------------------------------------------------

def test_compare_lists_short_absent_and_unchecked_datasets():
    filesets = {"A": _fileset(400), "B": _fileset(100), "C": _fileset(50), "D": _fileset()}
    output = {"cutflow": {"initial": {"A": 400, "B": 70, "D": 5}}}
    assert compare_processed_events(output, filesets) == [("B", 100, 70), ("C", 50, None), ("D", None, 5)]


def test_report_fails_unless_tolerated():
    problems = [("B", 100, 70), ("C", 50, None), ("D", None, 5)]
    error = report_processed_events(problems)
    assert "2 dataset(s) were not processed in full" in error and "['B', 'C']" in error
    assert "['C']" in report_processed_events(problems, tolerated=["B"])
    assert report_processed_events(problems, tolerated=True) is None
    assert report_processed_events([("D", None, 5)]) is None


class _CountEvents(processor.ProcessorABC):
    """Counts the events of each chunk; the chunk starting at `failing_start` raises OSError."""

    def __init__(self, failing_start):
        self.failing_start = failing_start

    def process(self, events):
        if events.metadata["entrystart"] == self.failing_start:
            raise OSError(28, "No space left on device")
        return {"cutflow": {"initial": {events.metadata["dataset"]: len(events)}}}

    def postprocess(self, accumulator):
        return accumulator


def test_chunk_dropped_by_skip_bad_files_is_reported(tmp_path):
    path = str(tmp_path / "nano.root")
    with uproot.recreate(path) as f:
        f["Events"] = {"x": np.arange(400, dtype=np.float32)}
    filesets = {"DATA_2018": {"files": {path: "Events"}, "metadata": {"nevents": "400"}}}
    run = processor.Runner(executor=processor.IterativeExecutor(), chunksize=100, skipbadfiles=True,
                           schema=BaseSchema, format="root")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        output = run(filesets, treename="Events", processor_instance=_CountEvents(failing_start=100))
    # coffea gives no error: one chunk of 100 events is missing
    assert output["cutflow"]["initial"]["DATA_2018"] == 300
    assert compare_processed_events(output, filesets) == [("DATA_2018", 400, 300)]
    assert "DATA_2018" in report_processed_events(compare_processed_events(output, filesets))


# --- runner -------------------------------------------------------------------------------

class FakeConfig:
    loaded = True
    years = ["2018"]
    do_postprocessing = True
    processor_instance = None
    save_skimmed_files = False

    def __init__(self):
        self.filesets = {name: {"files": ["f.root"], "metadata": {"year": "2018", "sample": name, "nevents": "10"}}
                         for name in ("A", "B", "C")}

    def set_filesets_manually(self, filesets):
        self.filesets = filesets


@pytest.fixture
def run_cli(tmp_path, monkeypatch):
    """Run the runner command; `processed` gives the events read for each dataset (absent: not in the output)."""

    def invoke(*options, processed):
        def fake_get_runner(error_log_file, exit_on_error, **kwargs):
            @try_and_log_error(error_log_file, exit_on_error)
            def process(fileset, **kwargs):
                return {"cutflow": {"initial": {name: processed[name] for name in fileset if name in processed}}}
            return process

        monkeypatch.setattr(runner, "load_config", lambda *args, **kwargs: FakeConfig())
        monkeypatch.setattr(runner, "get_runner", fake_get_runner)
        monkeypatch.setattr(runner, "print_processing_stats", lambda *args, **kwargs: None)
        monkeypatch.setattr(runner.executors_base.IterativeExecutorFactory, "close", lambda self: None)
        return CliRunner().invoke(runner.run, [
            "--cfg", "config.py", "-o", str(tmp_path), "-e", "iterative", "--ignore-grid-certificate", *options])

    return invoke


def _log(tmp_path):
    return "".join(path.read_text() for path in tmp_path.glob("*.log"))


@pytest.mark.parametrize("separately", [False, True])
def test_runner_fails_when_events_are_missing(separately, run_cli, tmp_path):
    options = ["--process-separately"] if separately else []
    result = run_cli(*options, processed={"A": 10, "B": 7})
    assert result.exit_code == 1, result.output
    assert "2 dataset(s) were not processed in full" in _log(tmp_path)
    assert "['B', 'C']" in _log(tmp_path)
    # the outputs are saved all the same
    assert list(tmp_path.glob("output_*.coffea"))


@pytest.mark.parametrize("separately", [False, True])
def test_runner_complete_run_passes(separately, run_cli):
    options = ["--process-separately"] if separately else []
    result = run_cli(*options, processed={"A": 10, "B": 10, "C": 10})
    assert result.exit_code == 0, result.output


@pytest.mark.parametrize("options", [["--allow-missing-events"], ["-lc", "1"]])
def test_runner_missing_events_allowed_or_partial_run(options, run_cli):
    result = run_cli(*options, processed={"A": 10, "B": 7})
    assert result.exit_code == 0, result.output


# --- merge-outputs -jc ----------------------------------------------------------------------

class _Processor:
    def postprocess(self, accumulator):
        return accumulator


class _Configurator:
    save_skimmed_files = None
    processor_instance = _Processor()


@pytest.fixture
def jobs(tmp_path):
    """Two jobs of one dataset of 100 events, 50 each; returns (jobs_config, writer of job i's output)."""
    job_dir = tmp_path / "jobs"
    job_dir.mkdir()
    cfg = tmp_path / "configurator.pkl"
    with open(cfg, "wb") as f:
        cloudpickle.dump(_Configurator(), f)
    metadata = {"year": "2018", "sample": "DATA", "nevents": "100"}
    jobs_list = {f"job_{i}": {"output_file": str(tmp_path / f"output_job_{i}.coffea"),
                              "filesets": {"DATA_2018": {"files": [f"f{i}.root"], "metadata": metadata}}}
                 for i in range(2)}
    jobs_config = job_dir / "jobs_config.yaml"
    jobs_config.write_text(yaml.dump({"job_dir": str(job_dir), "output_dir": str(tmp_path),
                                      "config_pkl_total": str(cfg), "jobs_list": jobs_list}))

    def write(i, nevents):
        save({"cutflow": {"initial": {"DATA_2018": nevents}}}, jobs_list[f"job_{i}"]["output_file"])

    return str(jobs_config), write


def test_merge_jc_fails_when_a_job_lost_events(jobs, tmp_path):
    from pocket_coffea.scripts.merge_outputs import merge_outputs
    jobs_config, write = jobs
    write(0, 50)
    write(1, 40)  # a chunk of 10 events skipped in the job
    with pytest.raises(MissingEventsError, match="DATA_2018"):
        merge_outputs([], str(tmp_path / "merged.coffea"), jobs_config=jobs_config, max_mem_gb=8)
    assert (tmp_path / "merged.coffea").exists()  # saved before the check


def test_merge_jc_missing_events_tolerated(jobs, tmp_path):
    from pocket_coffea.scripts.merge_outputs import merge_outputs
    jobs_config, write = jobs
    write(0, 50)
    write(1, 40)
    merge_outputs([], str(tmp_path / "merged.coffea"), jobs_config=jobs_config, max_mem_gb=8,
                  skip_initial_events_check_datasets=["DATA_2018"])


def test_merge_jc_complete_passes(jobs, tmp_path):
    from pocket_coffea.scripts.merge_outputs import merge_outputs
    jobs_config, write = jobs
    write(0, 50)
    write(1, 50)
    merge_outputs([], str(tmp_path / "merged.coffea"), jobs_config=jobs_config, max_mem_gb=8)
