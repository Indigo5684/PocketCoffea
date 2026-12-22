"""The Plotter's done file: plots of another output, style or parameters are not complete
(offline: no plot is drawn)."""
import os

import pytest

law = pytest.importorskip("law")

from pocket_coffea.law_tasks.tasks import plotting  # noqa: E402


class FakePlotManager:
    def __init__(self):
        self.calls = []

    def plot_datamc_all(self, **kwargs):
        self.calls.append(kwargs)


@pytest.fixture
def runner_outputs(tmp_path, monkeypatch):
    law.task.base.BaseRegister._BaseRegister__instance_cache.clear()
    monkeypatch.setenv("ANALYSIS_STORE", str(tmp_path / "store"))
    # the tasks hash the config file (law_tasks.sources): one, in the working directory
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.py").write_text("cfg = None\n")
    manager = FakePlotManager()
    monkeypatch.setattr(plotting.PlotterBase, "setup_plot_manager", lambda self: manager)
    outputs = plotting.Runner(cfg="config.py", version="v1").output()
    os.makedirs(outputs["coffea"].parent.path)
    for name, target in outputs.items():
        with open(target.path, "w") as f:
            f.write(f"{name} 1")
    style = tmp_path / "style.yaml"
    style.write_text("plotting_style: {}\n")
    return outputs, style, manager


def plotter(style, **params):
    return plotting.Plotter(cfg="config.py", version="v1", plot_style=str(style), **params)


def test_the_plots_are_complete_once_made(runner_outputs):
    _, style, manager = runner_outputs
    task = plotter(style)
    assert not task.complete()
    task.run()
    assert len(manager.calls) == 1
    assert task.complete()


def test_a_new_output_makes_the_plots_incomplete(runner_outputs):
    outputs, style, _ = runner_outputs
    plotter(style).run()
    with open(outputs["coffea"].path, "w") as f:
        f.write("coffea 2, merged again")
    assert not plotter(style).complete()


def test_a_changed_style_or_parameter_file_makes_the_plots_incomplete(runner_outputs):
    outputs, style, _ = runner_outputs
    plotter(style).run()
    style.write_text("plotting_style: {labels_mc: {TT: tt}}\n")
    assert not plotter(style).complete()
    plotter(style).run()
    with open(outputs["parameters"].path, "w") as f:
        f.write("parameters 2")
    assert not plotter(style).complete()


def test_other_plotting_parameters_make_the_plots_incomplete(runner_outputs):
    _, style, _ = runner_outputs
    plotter(style).run()
    # same done file: neither the variables nor the format are in its path
    assert plotter(style, variables=("jet_pt",)).output().path == plotter(style).output().path
    assert not plotter(style, variables=("jet_pt",)).complete()
    assert not plotter(style, plot_format="png").complete()
    assert plotter(style, plot_workers=8).complete()  # how, not what, is plotted


def test_an_empty_done_file_of_an_earlier_version_is_not_complete(runner_outputs):
    _, style, _ = runner_outputs
    task = plotter(style)
    task.output().parent.touch()
    task.output().touch()
    assert not task.complete()


def test_plots_whose_inputs_are_gone_stay_complete(runner_outputs):
    outputs, style, _ = runner_outputs
    plotter(style).run()
    os.remove(outputs["coffea"].path)
    assert plotter(style).complete()
