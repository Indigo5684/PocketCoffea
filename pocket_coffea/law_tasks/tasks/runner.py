import os

import law
import law.contrib
import luigi

from pocket_coffea.law_tasks.configuration.general import baseconfig, runnerconfig
from pocket_coffea.law_tasks.tasks.base import BaseTask
from pocket_coffea.law_tasks.tasks.datasets import CreateDatasets
from pocket_coffea.law_tasks.utils import (
    get_executor,
    import_analysis_config,
    load_analysis_config,
    load_run_options,
    process_datasets,
)
from pocket_coffea.utils import build_jets_calibrator

# load contrib packages for law
law.contrib.load("coffea")


@luigi.util.inherits(baseconfig, runnerconfig)
class Runner(BaseTask):
    """Run the analysis with pocket_coffea
    requires CreateDatasets task
    """

    # init class attributes
    config = None

    def requires(self) -> dict[str, law.Task]:
        return CreateDatasets.req(self)

    def store_parts(self) -> tuple[str]:
        # a changed configuration is processed again, beside the earlier output
        parts = super().store_parts() + (self.sources_part(),)
        if self.test:
            return parts + ("test",)
        return parts

    @property
    def skip_output_removal(self) -> bool:
        return not self.test

    def output(self) -> dict[str, law.LocalFileTarget]:
        return {
            key: self.local_file_target(filename)
            for key, filename in [
                ("coffea", self.coffea_output),
                ("parameters", "parameters_dump.yaml"),
                ("config", "config.json"),
                ("configurator", "configurator.pkl"),
            ]
        }

    def run(self):
        # every output is written in a scratch directory and moved into place at the end:
        # a run that fails half-way leaves none of them, so it is not taken as complete
        output = self.output()["coffea"]
        with self.scratch_output(output.parent.path) as scratch:
            self.run_in(scratch, os.path.join(scratch, output.basename))

    def run_in(self, output_dir, coffea_output):
        # load analysis configuration
        self.config, run_options = load_analysis_config(
            self.cfg, output_dir=str(output_dir)
        )
        run_options, self.config = load_run_options(
            run_options=run_options,
            executor=self.executor,
            config=self.config,
            test=self.test,
            scaleout=self.scaleout,
            limit_files=self.limit_files,
            limit_chunks=self.limit_chunks,
        )

        # overwrite skip-bad-files if specified on command line
        if self.skip_bad_files is not None:
            run_options["skip-bad-files"] = self.skip_bad_files

        executor = get_executor(self.executor, run_options, str(output_dir))

        process_datasets(
            coffea_executor=executor,
            config=self.config,
            run_options=run_options,
            processor_instance=self.config.processor_instance,
            output_path=coffea_output,
            process_separately=self.process_separately,
        )
