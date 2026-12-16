"""With --process-separately a run with a failed dataset goes on with the others, then fails (offline)."""
import json

import pytest
from click.testing import CliRunner

from pocket_coffea.scripts import runner
from pocket_coffea.utils.logging import try_and_log_error


class FakeConfig:
    loaded = True
    years = ["2018"]
    do_postprocessing = True
    processor_instance = None

    def __init__(self, save_skimmed_files):
        self.save_skimmed_files = save_skimmed_files
        self.filesets = {
            name: {"files": ["f.root"], "metadata": {"year": "2018", "sample": name, "nevents": "10"}}
            for name in ("A", "B", "C")
        }

    def set_filesets_manually(self, filesets):
        self.filesets = filesets


@pytest.fixture
def run(tmp_path, monkeypatch):
    """Run the command. The datasets in `failing` raise inside the coffea runner."""
    processed, closed = [], []

    def invoke(*options, failing=(), save_skimmed_files=False):
        processed.clear()
        closed.clear()

        def fake_get_runner(error_log_file, exit_on_error, **kwargs):
            @try_and_log_error(error_log_file, exit_on_error)
            def process(fileset, **kwargs):
                processed.extend(fileset)
                if set(fileset) & set(failing):
                    raise OSError("Operation expired")
                return {"cutflow": {"initial": {name: 10 for name in fileset}}}
            return process

        monkeypatch.setattr(runner, "load_config", lambda *args, **kwargs: FakeConfig(save_skimmed_files))
        monkeypatch.setattr(runner, "get_runner", fake_get_runner)
        monkeypatch.setattr(runner, "print_processing_stats", lambda *args, **kwargs: None)
        monkeypatch.setattr(runner.executors_base.IterativeExecutorFactory, "close", lambda self: closed.append(True))
        result = CliRunner().invoke(runner.run, [
            "--cfg", "config.py", "-o", str(tmp_path), "--process-separately", "-e", "iterative",
            "--ignore-grid-certificate", *options])
        assert closed == [True]
        return result

    invoke.processed = processed
    return invoke


def outputs(tmp_path):
    return sorted(path.name for path in tmp_path.glob("output_*.coffea"))


@pytest.mark.parametrize("save_skimmed_files", [False, True])
@pytest.mark.parametrize("failing", ["B", "C"])
def test_failed_dataset_gives_an_error_after_the_others(failing, save_skimmed_files, run, tmp_path):
    result = run(failing=[failing], save_skimmed_files=save_skimmed_files)

    assert run.processed == ["A", "B", "C"]
    assert outputs(tmp_path) == [f"output_{name}.coffea" for name in "ABC" if name != failing]
    assert json.loads((tmp_path / "failed_jobs.json").read_text()) == [failing]
    assert isinstance(result.exception, SystemExit)
    assert result.exit_code == 1
    log = "".join(path.read_text() for path in tmp_path.glob("*.log"))
    assert f"1 job(s) failed: {failing}." in log
    assert "--resubmit-failed" in log


def test_resubmission_that_works_exits_with_0(run, tmp_path):
    assert run(failing=["B"]).exit_code == 1
    result = run("--resubmit-failed")
    assert result.exit_code == 0, result.output
    assert run.processed == ["B"]
    assert outputs(tmp_path) == ["output_A.coffea", "output_B.coffea", "output_C.coffea"]


def test_run_without_failures_exits_with_0(run, tmp_path):
    result = run()
    assert result.exit_code == 0, result.output
    assert not (tmp_path / "failed_jobs.json").exists()
