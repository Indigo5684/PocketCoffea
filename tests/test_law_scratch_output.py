"""Law tasks write their outputs in a scratch directory and move them into place only when
they succeed (offline: the processing is replaced)."""
import types
from pathlib import Path

import pytest

law = pytest.importorskip("law")

from pocket_coffea.law_tasks.tasks import runner as runner_task  # noqa: E402


@pytest.fixture
def runner(tmp_path, monkeypatch):
    monkeypatch.setenv("ANALYSIS_STORE", str(tmp_path / "store"))
    # the tasks hash the config file (law_tasks.sources): one, in the working directory
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.py").write_text("cfg = None\n")
    law.task.base.BaseRegister._BaseRegister__instance_cache.clear()

    def load_analysis_config(cfg, output_dir):
        for name in ("parameters_dump.yaml", "config.json", "configurator.pkl"):
            with open(f"{output_dir}/{name}", "w") as f:
                f.write(name)
        return types.SimpleNamespace(processor_instance=None), {}

    monkeypatch.setattr(runner_task, "load_analysis_config", load_analysis_config)
    monkeypatch.setattr(runner_task, "load_run_options", lambda run_options, config, **kw: (run_options, config))
    monkeypatch.setattr(runner_task, "get_executor", lambda *args: None)
    return runner_task.Runner(cfg="config.py", version="v1")


def test_a_failed_run_leaves_no_output(runner, monkeypatch, tmp_path):
    def process_datasets(output_path, **kwargs):
        with open(output_path, "w") as f:
            f.write("half")
        raise RuntimeError("the processing failed")

    monkeypatch.setattr(runner_task, "process_datasets", process_datasets)
    with pytest.raises(RuntimeError, match="the processing failed"):
        runner.run()
    directory = Path(runner.output()["coffea"].parent.path)  # .../Runner/src-<hash>
    assert not any(target.exists() for target in runner.output().values())
    assert not runner.complete()
    assert list(directory.parent.iterdir()) == []  # no output directory, no scratch left


def test_a_successful_run_moves_every_output_into_place(runner, monkeypatch, tmp_path):
    def process_datasets(output_path, **kwargs):
        with open(output_path, "w") as f:
            f.write("output")

    monkeypatch.setattr(runner_task, "process_datasets", process_datasets)
    runner.run()
    assert runner.complete()
    assert runner.output()["coffea"].load(formatter="text") == "output"
    assert sorted(p.name for p in (tmp_path / "store" / "v1").iterdir()) == ["Runner"]


def test_scratch_output_replaces_earlier_files(runner, tmp_path):
    directory = tmp_path / "out"
    directory.mkdir()
    (directory / "old.txt").write_text("old")
    (directory / "same.txt").write_text("old")
    with runner.scratch_output(directory) as scratch:
        (scratch / "same.txt").write_text("new")
    assert (directory / "same.txt").read_text() == "new"
    assert (directory / "old.txt").read_text() == "old"
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".")] == []
