"""law tasks for a HEP analysis with pocket_coffea"""

import glob
import os

import law
import luigi
import luigi.util

from pocket_coffea.law_tasks import dataset_cache
from pocket_coffea.law_tasks.configuration.general import baseconfig, datasetconfig
from pocket_coffea.law_tasks.tasks.base import BaseTask
from pocket_coffea.law_tasks.utils import (
    create_datasets_paths,
    import_analysis_config,
    merge_datasets_definition,
    modify_dataset_output_path,
)
from pocket_coffea.utils.dataset import build_datasets


@luigi.util.inherits(baseconfig)
@luigi.util.inherits(datasetconfig)
class CreateDatasets(BaseTask):
    """Create dataset json files"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # if wildcard in --datasets-definition parameter create a list
        # if not list only has one entry
        self.datasets_definition_list = [
            file
            for definition in self.dataset_definition
            for file in glob.glob(definition)
        ]
        if not self.datasets_definition_list:
            raise FileNotFoundError(
                law.util.colored(
                    "No datasets definition file found."
                    "Check the path to the datasets definition file: "
                    f"{self.dataset_definition}",
                    color="light red",
                ),
            )

        # load config and get dataset configuration
        self.config, _ = import_analysis_config(self.cfg)
        self.dataset_config = self.config.datasets_cfg

        # load the datasets definition files and merge them into one
        self.merged_datasets = merge_datasets_definition(
            [
                os.path.abspath(definition_file)
                for definition_file in self.datasets_definition_list
            ],
        )

        # make sure, that the dataset_dir is full path in the datasets definition
        # so that the build_datasets function saves it at the correct path
        self.merged_dataset_file = self.local_path("datasets_merged.json")
        # modify paths but do not save them yet, only in run method
        self.merged_datasets = modify_dataset_output_path(
            dataset_definition=self.merged_datasets,
            dataset_configuration=self.dataset_config,
        )

    def output(self):
        """json files for datasets"""
        return {
            "merged definition": law.LocalFileTarget(self.merged_dataset_file),
            "json files": [
                law.LocalFileTarget(dataset)
                for dataset in create_datasets_paths(
                    datasets=self.merged_datasets,
                    split_by_year=self.split_by_year,
                )
            ],
        }

    def cache_dir(self):
        """Where each key of the definitions is resolved, with its record"""
        return self.local_path("resolved")

    def selected_keys(self):
        return list(self.keys) if self.keys else list(self.merged_datasets)

    def query_options(self):
        """The options that change what a query returns"""
        return {
            "local_prefix": self.local_prefix,
            "allowlist_sites": list(self.allowlist_sites),
            "blocklist_sites": list(self.blocklist_sites),
            "prioritylist_sites": list(self.prioritylist_sites),
            "regex_sites": self.regex_sites,
            "include_redirector": self.include_redirector,
            "sort_replicas": self.sort_replicas,
            "split_by_year": self.split_by_year,
        }

    def keys_to_resolve(self):
        return dataset_cache.keys_to_resolve(
            self.cache_dir(),
            self.merged_datasets,
            self.selected_keys(),
            self.query_options(),
            refresh_days=self.refresh_days,
            resolve_again=self.resolve_again,
            overwrite=self.overwrite,
        )

    def complete(self):
        # complete once the files exist and no key needs to be queried again (new,
        # changed, asked for, or still being filled and older than --refresh-days)
        return super().complete() and not self.keys_to_resolve()

    def run(self):
        # modify paths and save the definition in merged output file
        modify_dataset_output_path(
            dataset_definition=self.merged_datasets,
            dataset_configuration=self.dataset_config,
            output_file=self.merged_dataset_file,
        )

        # query only the keys that need it, each into its own part of the cache
        to_resolve = self.keys_to_resolve()
        for key, reason in to_resolve.items():
            self.publish_message(f"{key}: resolved ({reason})")
        dataset_cache.resolve(
            self.cache_dir(),
            self.merged_datasets,
            list(to_resolve),
            self.query_options(),
            build=build_datasets,
            download=self.download,
            check=self.check,
            split_by_year=self.split_by_year,
            local_prefix=self.local_prefix,
            allowlist_sites=self.allowlist_sites,
            blocklist_sites=self.blocklist_sites,
            prioritylist_sites=self.prioritylist_sites,
            regex_sites=self.regex_sites,
            parallelize=self.parallelize,
            include_redirector=self.include_redirector,
            sort_replicas=self.sort_replicas,
            file_events=True,
        )
        # the dataset json files, from the parts of every key resolved so far
        dataset_cache.assemble(self.cache_dir(), self.merged_datasets)
