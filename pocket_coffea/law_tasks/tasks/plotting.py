import hashlib
import json
import os

import law
import luigi
import luigi.util

from pocket_coffea.law_tasks.configuration.plotting import (
    plottingconfig,
    plottingsystematicsconfig,
)
from pocket_coffea.law_tasks.tasks.base import BaseTaskWithTest
from pocket_coffea.law_tasks.tasks.runner import Runner
from pocket_coffea.law_tasks.utils import (
    exclude_samples_from_plotting,
    filter_items_by_regex,
    load_plotting_style,
    load_sample_names,
)
from pocket_coffea.utils.plot_utils import PlotManager

# load contrib packages for law
law.contrib.load("coffea")


def get_log_scale_str(log_scale_x: bool = False, log_scale_y: bool = False) -> str:
    """Get the appropriate log scale string for file targets.

    Parameters
    ----------
    log_scale_x : bool, optional
        if x axis is log scale, by default False
    log_scale_y : bool, optional
        if y axis is log scale, by default False

    Returns
    -------
    str
        depending on the log scale, the string will be:
        "log-log", "log-x", "log-y" or "lin"
    """
    if log_scale_x and log_scale_y:
        return "log-log"
    elif log_scale_x:
        return "log-x"
    elif log_scale_y:
        return "log-y"
    else:
        return "lin"


class NoMatchingVariableError(Exception):
    """Exception raised when no matching variable is found in coffea output"""


def _file_digest(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()[:16]


@luigi.util.inherits(plottingconfig)
@luigi.util.inherits(Runner)
class PlotterBase(BaseTaskWithTest):
    """Base class for plotting tasks"""

    def requires(self):
        return Runner.req(self)

    def plot_inputs(self):
        """What the plots are made from: the plotting parameters, the coffea output (path,
        size and modification time) and the contents of the parameter, config and style
        files. The done file holds them, and complete() compares them."""
        inp = self.input()
        coffea = os.stat(inp["coffea"].path)
        files = {
            "coffea": [inp["coffea"].path, coffea.st_size, coffea.st_mtime_ns],
            "parameters": _file_digest(inp["parameters"].path),
            "config": _file_digest(inp["config"].path),
        }
        if self.plot_style != law.NO_STR and os.path.isfile(self.plot_style):
            files["plot_style"] = _file_digest(self.plot_style)
        names = [*plottingconfig.get_param_names(), *plottingsystematicsconfig.get_param_names()]
        parameters = {
            name: value
            for name, value in self.to_str_params().items()
            if name in names and name not in ("plot_verbose", "plot_workers")
        }
        return {"parameters": parameters, "files": files}

    def complete(self):
        # the plots of an older output, style or other parameters are not complete
        if not super().complete():
            return False
        try:
            current = self.plot_inputs()
        except FileNotFoundError:
            return True  # the inputs are gone: nothing to compare the plots with
        try:
            with open(self.output().path) as f:
                return json.load(f) == current
        except ValueError:  # an empty done file, from before the inputs were recorded
            return False

    def write_done(self):
        self.output().parent.touch()
        with open(self.output().path, "w") as f:
            json.dump(self.plot_inputs(), f, indent=1, sort_keys=True)

    def setup_plot_manager(self):
        inp = self.input()

        # load histograms
        output_coffea = inp["coffea"].load()

        # load plotting parameters
        plotting_parameters = load_plotting_style(
            inp["parameters"].abspath, self.plot_style
        )
        if self.blind:
            data_samples = load_sample_names(inp["config"].path, prefix="DATA")
            plotting_parameters = exclude_samples_from_plotting(
                plotting_parameters, data_samples
            )

        available_variables = list(output_coffea["variables"].keys())
        if self.variables:
            # get variables that should not be plotted
            output_variables = output_coffea["variables"]
            vars_to_keep = {
                key
                for pattern in self.variables
                for key in filter_items_by_regex(pattern, output_variables.keys())
            }
            vars_to_pop = set(output_variables.keys()) - vars_to_keep

            for key in vars_to_pop:
                output_coffea["variables"].pop(key, None)

        if not output_coffea["variables"]:
            raise NoMatchingVariableError(
                f"Could not find any matching variable of {self.variables} in the coffea output.\n"
                f"Available variables are: {available_variables}"
            )

        # plot histograms
        return PlotManager(
            variables=output_coffea["variables"].keys(),
            hist_objs=output_coffea["variables"],
            datasets_metadata=output_coffea["datasets_metadata"],
            plot_dir=self.output().absdirname,
            style_cfg=plotting_parameters,
            verbose=self.plot_verbose,
            workers=self.plot_workers,
            log_x=self.log_scale_x,
            log_y=self.log_scale_y,
            density=self.density,
        )


class Plotter(PlotterBase):
    """Create plots from coffea output
    requires Runner task
    """

    def output(self):
        blind_str = "blind" if self.blind else "data-mc"
        logscale_str = get_log_scale_str(self.log_scale_x, self.log_scale_y)
        if self.plot_dir != law.NO_STR:
            return self.local_file_target(
                self.plot_dir, blind_str, logscale_str, ".plots_done"
            )
        return self.local_file_target(blind_str, logscale_str, ".plots_done")

    def run(self):
        plot_manager = self.setup_plot_manager()

        if self.compare:
            plot_manager.plot_comparison_all(
                ratio=not self.no_ratio, format=self.plot_format
            )
        else:
            plot_manager.plot_datamc_all(
                syst=self.plot_syst, ratio=not self.no_ratio, format=self.plot_format
            )

        self.write_done()


@luigi.util.inherits(plottingsystematicsconfig)
class PlotSystematics(PlotterBase):
    """Plot the nominal, up and down shift of systematics"""

    def output(self):
        syst_str = "systematics_ratio" if self.ratio else "systematics"
        logscale_str = get_log_scale_str(self.log_scale_x, self.log_scale_y)
        if self.plot_dir != law.NO_STR:
            return self.local_file_target(
                self.plot_dir, syst_str, logscale_str, ".plots_done"
            )
        return self.local_file_target(syst_str, logscale_str, ".plots_done")

    def run(self):
        plot_manager = self.setup_plot_manager()

        plot_manager.plot_systematic_shifts_all(
            format=self.plot_format, ratio=self.ratio
        )

        self.write_done()
