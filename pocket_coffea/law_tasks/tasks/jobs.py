"""Batch jobs with law: PrepareJobs splits the datasets into PocketCoffea jobs (the
manual-job executors' `prepare`), RunJobs runs them, one law branch per job, on
HTCondor (``--workflow htcondor``, the default) or here (``--workflow local``).

law then submits, polls, resubmits failed jobs (``--retries``) and shows their status
(``--print-status``) in place of `check-jobs`. The jobs must see the store
($ANALYSIS_STORE) at the same path as the submitting node (AFS or EOS at CERN)."""

import contextlib
import cProfile
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import law
import luigi

import pocket_coffea
from pocket_coffea.executors.executors_manual_jobs import PrepareOnlyExecutorFactory
from pocket_coffea.law_tasks import jobs as job_utils
from pocket_coffea.law_tasks import sources
from pocket_coffea.law_tasks.configuration.general import baseconfig, runnerconfig
from pocket_coffea.law_tasks.tasks.base import BaseTask
from pocket_coffea.law_tasks.tasks.datasets import CreateDatasets
from pocket_coffea.law_tasks.utils import (
    extract_executor_and_site,
    load_analysis_config,
    load_run_options,
)

law.contrib.load("htcondor")

JOBS_RECORD = "jobs.json"
BOOTSTRAP_FILE = Path(__file__).resolve().parent.parent / "bootstrap.sh"

logger = law.logger.get_logger(__name__)
# law gives a logger without an entry in law.cfg's [logging] section the level of its
# own, WARNING by default, which would hide these tasks' progress lines (datasets reused,
# Profile's measures, the space the jobs need, HaddSkims' rounds). An entry still decides
if law.config.Config.instance().get_expanded("logging", __name__, None) is None:
    logger.setLevel(logging.INFO)


def executor_parameter():
    """The jobs' --executor: its default run options are the jobs' (runnerconfig's
    --executor, whose default is "iterative", is the Runner's)."""
    return luigi.Parameter(
        default="condor@lxplus",
        description=(
            "Executor whose default run options the jobs get (memory, cores, queue, image, "
            "eos-prefix); law submits the jobs, not this executor. Default: condor@lxplus"
        ),
    )


@luigi.util.inherits(baseconfig, runnerconfig)
class PrepareJobs(BaseTask):
    """Split the datasets into PocketCoffea jobs and write what they need, without
    submitting them. Each preparation writes into a new directory,
    ``preparations/<id>/`` (jobs and outputs), so the outputs of an earlier preparation
    are never mixed with this one's; ``jobs.json`` names the current one."""

    executor = executor_parameter()
    max_jobs = luigi.IntParameter(
        default=job_utils.MAX_JOBS,
        significant=False,
        description=(
            "Refuse to prepare more jobs than this (a mistaken split can fill the store and "
            f"the queue). Default: {job_utils.MAX_JOBS}"
        ),
    )

    reprocess = luigi.BoolParameter(
        default=False,
        significant=False,
        description=(
            "Make jobs for every dataset, also those an earlier preparation already processed "
            "the same way. Default: False"
        ),
    )

    def requires(self):
        return CreateDatasets.req(self)

    def store_parts(self):
        if self.test:
            return super().store_parts() + ("test",)
        return super().store_parts()

    def output(self):
        return {"jobs": self.local_file_target(JOBS_RECORD)}

    def law_directory(self):
        """Where RunJobs keeps law's submission records and the jobs' logs."""
        return self.local_path("law")

    def complete(self):
        # A changed configuration is prepared again; the datasets it processes the same
        # way are then taken from this preparation (their dataset keys do not change)
        if not super().complete():
            return False
        recorded = self.output()["jobs"].load(formatter="json").get("sources")
        return recorded == sources.sources_hash(self.cfg)

    def run(self):
        directory = self.local_path()
        with job_utils.directory_lock(directory, self.task_family):
            warning = job_utils.refuse_queued_jobs(self.law_directory())
            if warning:
                logger.warning(warning)
            preparation = job_utils.new_preparation_id()
            # law's record of the jobs of the last preparation: RunJobs would poll them as
            # this one's. Kept beside, with their logs
            if os.path.exists(self.law_directory()):
                os.replace(self.law_directory(), self.local_path(f"law-before-{preparation}"))
            self.prepare(directory, preparation)

    def space_reports(self, directory, preparation, base, output_dir, config, to_run, jobs):
        """[(info line, warning or None)] on the space the jobs need: their outputs in the
        store (sized from the outputs of earlier preparations) and, for a skim config, the
        skims in its folder (sized from Profile's skim bytes per event)."""
        reports = []
        if jobs:
            per_job = job_utils.earlier_output_bytes(os.path.join(directory, "preparations"), exclude=(preparation,))
            need = per_job * len(jobs) if per_job is not None else None
            how = (f"{len(jobs)} job{'s' if len(jobs) != 1 else ''} of about {job_utils.human_bytes(per_job)}, the mean output of earlier "
                   "preparations" if per_job is not None else "no earlier preparation's outputs to size them from")
            line, warning = job_utils.space_report("The jobs' outputs", str(output_dir), need, how)
            inputs = job_utils.directory_bytes(base / "jobs")
            reports.append((f"{line} Their inputs take {job_utils.human_bytes(inputs)}.", warning))
        folder = getattr(config, "save_skimmed_files_folder", None)
        if to_run and getattr(config, "save_skimmed_files", False) and folder:
            profile_dir = Profile.req(self).local_path()
            estimate = job_utils.skim_estimate(to_run, job_utils.skim_bytes_per_event(profile_dir))
            if estimate:
                need, estimated = estimate
                how = (f"Profile's skim bytes per event times the datasets' events, {estimated} of "
                       f"{len(to_run)} datasets")
            else:
                need, how = None, "run Profile to measure it"
            reports.append(job_utils.space_report("The skims", folder, need, how))
        return reports

    def prepare(self, directory, preparation):
        base = Path(directory, "preparations", preparation)
        output_dir = base / "output"
        output_dir.mkdir(parents=True)

        config, run_options = load_analysis_config(self.cfg, output_dir=str(output_dir))
        run_options, config = load_run_options(
            run_options=run_options,
            executor=self.executor,
            config=config,
            test=self.test,
            scaleout=self.scaleout,
            limit_files=self.limit_files,
            limit_chunks=self.limit_chunks,
        )
        if self.skip_bad_files is not None:
            run_options["skip-bad-files"] = self.skip_bad_files
        if run_options.get("split-by-category"):
            raise ValueError(
                "split-by-category is not supported by PrepareJobs: a job then writes one "
                "output per category, and RunJobs checks one output per job."
            )
        run_options["jobs-dir"] = str(base)
        run_options["job-name"] = "jobs"

        # Datasets that an earlier preparation already processed the same way are taken
        # from it: only the others get jobs
        fingerprint = job_utils.setup_fingerprint(output_dir, config)
        keys = {name: job_utils.dataset_key(fileset, fingerprint) for name, fileset in config.filesets.items()}
        reused = {} if self.reprocess else job_utils.reusable_datasets(
            os.path.join(directory, "preparations"), keys, exclude=(preparation,)
        )
        for name, entry in sorted(reused.items()):
            logger.info(f"{name}: taken from preparation {entry['preparation']} ({len(entry['outputs'])} outputs)")
        to_run = {name: fileset for name, fileset in config.filesets.items() if name not in reused}

        factory = PrepareOnlyExecutorFactory(run_options, outputdir=str(output_dir))
        jobs = factory.prepare(config, to_run, str(output_dir)) if to_run else []
        if len(jobs) > self.max_jobs:
            shutil.rmtree(base)
            raise ValueError(
                f"{len(jobs)} jobs, more than --max-jobs {self.max_jobs}: check the splitting "
                "(max-events-per-job, scaleout), or raise --max-jobs."
            )
        _, site = extract_executor_and_site(self.executor)
        warning = job_utils.extra_cores_warning(
            site, run_options.get("mem-per-worker"), run_options["cores-per-worker"]
        )
        if warning:
            logger.warning(warning)
        for line, warning in self.space_reports(directory, preparation, base, output_dir, config, to_run, jobs):
            logger.info(line)
            if warning:
                logger.warning(warning)
        resources = {
            "site": site,
            "cores": run_options["cores-per-worker"],
            "memory": run_options.get("mem-per-worker"),
            "disk": run_options.get("disk-per-worker"),
            "queue": run_options.get("queue"),
            "image": run_options.get("worker-image"),
            "accounting_group": run_options.get("accounting-group"),
            "proxy": getattr(factory, "x509_path", None),
            "eos_prefix": run_options.get("eos-prefix"),
        }
        # a copy stays with the preparation, for later ones to find what it processed
        configuration = sources.sources_hash(self.cfg)
        job_utils.write_jobs_record(str(base / JOBS_RECORD), preparation, jobs, resources, keys, reused, configuration)
        job_utils.write_jobs_record(
            self.output()["jobs"].path, preparation, jobs, resources, keys, reused, configuration
        )
        logger.info(f"Prepared {len(jobs)} jobs in {base}")


@luigi.util.inherits(baseconfig, runnerconfig)
class RunJobs(BaseTask, law.htcondor.HTCondorWorkflow, law.LocalWorkflow):
    """Run the jobs of PrepareJobs, one law branch per job.

    A job succeeds only if it leaves an output file: the job script reports a failure
    through flag files and exits 0. A held job is removed, so law sees it fail and
    resubmits it within ``--retries``; ``--job-max-runtime`` holds jobs that run longer."""

    executor = executor_parameter()
    preparation = luigi.Parameter(
        default="",
        significant=False,
        description="(set by RunJobs for its HTCondor jobs) the preparation the job was submitted for",
    )
    job_max_runtime = luigi.FloatParameter(
        default=0.0,
        significant=False,
        description=(
            "Hours after which a running job is held, and so removed and resubmitted by law; "
            "at lxplus also the job's +MaxRuntime. 0: no limit (the queue's). Default: 0"
        ),
    )

    transfer_files = luigi.BoolParameter(
        default=False,
        significant=False,
        description=(
            "The workers do not see the store (as at the LPC): send PocketCoffea, the config's "
            "directory (--bundle-dirs) and the jobs' files with each job, and bring its output "
            "back by HTCondor file transfer. Default: False"
        ),
    )
    bundle_dirs = law.CSVParameter(
        default=(),
        significant=False,
        description=(
            "With --transfer-files: directories to send to the jobs and put on their PYTHONPATH; "
            "default: the config file's directory. PocketCoffea is always sent"
        ),
    )

    # Select the branches again once the jobs are prepared within this law run
    reset_branch_map_before_run = True

    def prepare_jobs_task(self):
        return PrepareJobs.req(self)

    def workflow_requires(self):
        requirements = super().workflow_requires()
        requirements["jobs"] = self.prepare_jobs_task()
        return requirements

    def requires(self):
        # An HTCondor job (--preparation set) runs jobs prepared before it was submitted;
        # requiring them would make the worker build CreateDatasets, which looks for the
        # dataset definitions in its own working directory
        return [] if self.preparation else self.prepare_jobs_task()

    def transferred_dir(self):
        """On a worker that got the jobs' files by transfer, where they are; else None."""
        return os.environ.get(job_utils.TRANSFERRED_JOBS_ENV) or None

    def jobs_record(self):
        if self.transferred_dir():
            with open(os.path.join(self.transferred_dir(), JOBS_RECORD)) as f:
                return json.load(f)
        return self.prepare_jobs_task().output()["jobs"].load(formatter="json")

    @law.dynamic_workflow_condition
    def workflow_condition(self):
        if self.transferred_dir():  # a worker that does not see the store
            return os.path.exists(os.path.join(self.transferred_dir(), JOBS_RECORD))
        # the jobs as prepared: a job that runs while the config is edited still finds its
        # branch (it refuses to run if the jobs were prepared again since)
        return self.prepare_jobs_task().output()["jobs"].exists()

    @workflow_condition.create_branch_map
    def create_branch_map(self):
        return dict(enumerate(self.jobs_record()["jobs"]))

    @workflow_condition.output
    def output(self):
        if self.transferred_dir():  # HTCondor brings it back from the job's directory
            name = os.path.basename(self.branch_data["output_file"])
            return law.LocalFileTarget(os.path.join(os.environ["LAW_JOB_INIT_DIR"], name))
        return law.LocalFileTarget(self.branch_data["output_file"])

    def run(self):
        current = self.jobs_record()["preparation"]
        if self.preparation and self.preparation != current:
            raise RuntimeError(
                f"Job {self.branch} was submitted for preparation {self.preparation}, and the "
                f"jobs were prepared again since ({current}): not run."
            )
        if self.preparation:  # an HTCondor job: its law run holds the lock
            self.run_job()
            return
        with job_utils.directory_lock(self.prepare_jobs_task().local_path(), self.task_family):
            proxy = self.jobs_record()["resources"].get("proxy")
            if proxy:
                job_utils.copy_proxy(proxy)
            self.run_job()

    def run_job(self):
        """Run this branch's job in a scratch directory and check its output."""
        job = self.branch_data
        output = self.output()
        output.remove()
        if self.transferred_dir():
            job = self.localized_job(job, output)
        job_utils.remove_flag_files(os.path.dirname(job["script"]), job["index"])
        with tempfile.TemporaryDirectory(dir=os.environ.get("LAW_JOB_TMP")) as scratch:
            job_utils.run_prepared_job(job, scratch)
        if not job_utils.job_succeeded(output.path):
            failed = os.path.join(os.path.dirname(job["script"]), f"job_{job['index']}.failed")
            raise RuntimeError(
                f"Job {self.branch} wrote no output {output.path}"
                + (" (the job script marked it failed)" if os.path.exists(failed) else "")
                + ": see its log above."
            )

    def localized_job(self, job, output):
        """The job as it runs where the store is not seen: its files from the transferred
        copy, its script rewritten to keep its flag files there and to write its output
        beside the job (``output``), where HTCondor takes it back from."""
        local = self.transferred_dir()
        resources = self.jobs_record()["resources"]
        with open(os.path.join(local, os.path.basename(job["script"]))) as f:
            text = f.read()
        text = job_utils.localize_job_script(
            text,
            jobs_dir=os.path.dirname(job["script"]),
            output_dir=os.path.dirname(job["output_file"]),
            eos_prefix=resources.get("eos_prefix"),
            local_jobs_dir=local,
            local_output_dir=os.path.dirname(output.path),
            proxy=os.environ.get("X509_USER_PROXY"),
        )
        script = os.path.join(local, f"local_{os.path.basename(job['script'])}")
        with open(script, "w") as f:
            f.write(text)
        inputs = [os.path.join(local, os.path.basename(p)) for p in job["input_files"]]
        return {
            **job,
            "script": script,
            "input_files": [p for p in inputs if os.path.exists(p)] + [script],
        }

    # HTCondor
    def htcondor_output_directory(self):
        return law.LocalDirectoryTarget(self.prepare_jobs_task().law_directory())

    def htcondor_create_job_file_factory(self, **kwargs):
        # The submit files go in the store, not in this node's /tmp (law's default):
        # the schedd may run on another machine and read them later
        if not kwargs.get("dir"):
            files = os.path.join(self.prepare_jobs_task().law_directory(), "files")
            os.makedirs(files, exist_ok=True)
            kwargs.update(dir=files, mkdtemp=True)
        return super().htcondor_create_job_file_factory(**kwargs)

    def htcondor_bootstrap_file(self):
        return law.JobInputFile(str(BOOTSTRAP_FILE), share=True, render_job=True)

    def htcondor_use_local_scheduler(self):
        # A job has no central luigi scheduler to reach
        return True

    def htcondor_cmdline_args(self):
        return {"--preparation": self.jobs_record()["preparation"]}

    @contextlib.contextmanager
    def htcondor_workflow_run_context(self):
        """While it submits and polls: the PrepareJobs directory locked, so that no other
        law run prepares the jobs again meanwhile, and the grid proxy copied where the
        jobs read it."""
        with job_utils.directory_lock(self.prepare_jobs_task().local_path(), self.task_family):
            proxy = self.jobs_record()["resources"].get("proxy")
            if proxy:
                job_utils.copy_proxy(proxy)
            with super().htcondor_workflow_run_context():
                yield

    def htcondor_job_config(self, config, job_num, branches):
        resources = self.jobs_record()["resources"]
        site = resources.get("site")
        pythonpath = [os.path.dirname(os.path.dirname(pocket_coffea.__file__))]
        pythonpath += [p for p in os.environ.get("PYTHONPATH", "").split(":") if p]
        config.render_variables.update(
            analysis_store=os.environ["ANALYSIS_STORE"],
            law_config_file=os.environ.get("LAW_CONFIG_FILE", ""),
            pythonpath=":".join(dict.fromkeys(pythonpath)),
            pc_bundles="",
            pc_bundle_dirs="",
        )
        if self.transfer_files:
            self.transfer_job_files(config, job_num, branches)
        # The jobs' own output and HTCondor's event log, relative to law's directory (the
        # submission's initialdir): without them a job that fails before its task runs
        # leaves nothing to read
        os.makedirs(os.path.join(self.prepare_jobs_task().law_directory(), "logs"), exist_ok=True)
        lines = [
            ("output", "logs/job_$(Cluster).$(Process).out"),
            ("error", "logs/job_$(Cluster).$(Process).out"),
            ("log", "logs/job_$(Cluster).log"),
            ("RequestCpus", resources["cores"]),
        ]
        if resources.get("memory"):
            lines.append(("RequestMemory", resources["memory"]))
        if resources.get("disk"):
            lines.append(("RequestDisk", resources["disk"]))
        if resources.get("proxy"):
            lines.append(("x509userproxy", resources["proxy"]))
        if resources.get("image"):
            lines.append(("MY.SingularityImage", f'"{resources["image"]}"'))
        if resources.get("accounting_group"):
            lines.append(("+AccountingGroup", f'"{resources["accounting_group"]}"'))
        if site == "lxplus":
            lines += [("+JobFlavour", f'"{resources["queue"]}"'), ("MY.SendCredential", True)]
        # law counts a held job as failed and submits it again: the held one leaves the
        # queue, rather than run later beside its replacement
        lines.append(("periodic_remove", "(JobStatus == 5)"))
        lines += job_utils.wall_time_lines(self.job_max_runtime * 3600, site)
        config.custom_content += lines
        return config


    def bundles(self):
        """The bundles of code sent to the jobs (job_utils.make_bundle): PocketCoffea, and the
        config file's directory or --bundle-dirs. Made once for the same files."""
        store = os.path.join(self.prepare_jobs_task().law_directory(), "bundles")
        directories = [os.path.dirname(os.path.abspath(pocket_coffea.__file__))]
        directories += list(self.bundle_dirs) or [os.path.dirname(os.path.abspath(self.cfg))]
        return [job_utils.make_bundle(d, store) for d in directories]

    def transfer_job_files(self, config, job_num, branches):
        """With --transfer-files: the bundles of code and the jobs' files go with each job by
        HTCondor file transfer, and its output comes back into the preparation's output
        directory. In a grouped submission (one submit file for many jobs, law's default)
        the output's name is given per job through the queue variable pc_branch."""
        record = self.jobs_record()
        law_dir = self.prepare_jobs_task().law_directory()
        jobs_bundle = job_utils.make_jobs_bundle(
            record,
            self.prepare_jobs_task().output()["jobs"].path,
            os.path.join(law_dir, "bundles", f"jobs-{record['preparation']}.tgz"),
        )
        bundles = self.bundles()
        for i, path in enumerate([*bundles, jobs_bundle]):
            config.input_files[f"pc_bundle_{i}"] = law.JobInputFile(path, copy=False)
        config.render_variables["pc_bundles"] = " ".join(os.path.basename(p) for p in [*bundles, jobs_bundle])
        # the directories' names: "<name>.<checksum>.tgz"
        config.render_variables["pc_bundle_dirs"] = " ".join(
            os.path.basename(p).rsplit(".", 2)[0] for p in bundles[1:]
        )
        # only the bundles: the paths of this node may not exist there, and must not be used
        config.render_variables["pythonpath"] = ""
        grouped = isinstance(job_num, (list, tuple))
        jobs = branches if grouped else [branches]
        if any(len(b) != 1 for b in jobs):
            raise ValueError("With --transfer-files a job runs one branch: leave --tasks-per-job at 1.")
        numbers = [b[0] for b in jobs]
        outputs = {n: self.branch_map[n]["output_file"] for n in numbers}
        directories = {os.path.dirname(path) for path in outputs.values()}
        if len(directories) != 1:
            raise ValueError(f"The jobs' outputs are in several directories: {sorted(directories)}")
        macro = "$(pc_branch)" if grouped else str(numbers[0])
        config.output_files[f"output_job_{macro}.coffea"] = os.path.join(directories.pop(), f"output_job_{macro}.coffea")
        config.postfix_output_files = False
        if grouped:
            config.grouped_queue_arguments = {"pc_branch": [str(n) for n in numbers]}
        if config.custom_log_file:  # law's own log (--transfer-logs) keeps one name per job
            config.custom_log_file = "stdall$(law_job_postfix).txt" if grouped else f"stdall_{numbers[0]}To{numbers[0] + 1}.txt"


@luigi.util.inherits(baseconfig, runnerconfig)
class Merge(BaseTask):
    """Merge the outputs of the jobs, new and reused (the "outputs" of jobs.json), into one
    postprocessed output, as `merge-outputs -jc` does, beside the preparation's
    parameters_dump.yaml, config.json and configurator.pkl, as the Runner leaves them.

    It is complete while what it merged is what jobs.json lists: a new preparation makes
    it merge again. merge.json records what was merged."""

    executor = executor_parameter()
    max_mem_gb = luigi.FloatParameter(
        default=0.0,
        significant=False,
        description=(
            "Memory (GB) the merged output may take before merge-outputs writes it in parts, "
            "which Merge then refuses. 0: the memory available. Default: 0"
        ),
    )
    allow_partial_data = luigi.BoolParameter(
        default=False,
        significant=False,
        description=(
            "Merge also when a data dataset was not read in full (a file skipped as bad); "
            "simulation read in part only gets a warning. Default: False"
        ),
    )

    def requires(self):
        return RunJobs.req(self)

    def prepare_jobs_task(self):
        return PrepareJobs.req(self)

    def store_parts(self):
        if self.test:
            return super().store_parts() + ("test",)
        return super().store_parts()

    def output(self):
        return {
            key: self.local_file_target(name)
            for key, name in [
                ("coffea", self.coffea_output),
                ("parameters", "parameters_dump.yaml"),
                ("config", "config.json"),
                ("configurator", "configurator.pkl"),
                ("merge", job_utils.MERGE_RECORD),
            ]
        }

    def complete(self):
        if not super().complete():
            return False
        prepared = self.prepare_jobs_task().output()["jobs"]
        if not prepared.exists():
            return False
        merged = self.output()["merge"].load(formatter="json")
        return sorted(merged["outputs"]) == sorted(prepared.load(formatter="json")["outputs"])

    def run(self):
        import cloudpickle
        from coffea.util import save

        from pocket_coffea.utils.skim import save_skimed_dataset_definition

        prepare = self.prepare_jobs_task()
        record = prepare.output()["jobs"].load(formatter="json")
        outputs = record["outputs"]
        if not outputs:
            raise RuntimeError("jobs.json lists no outputs: there is nothing to merge.")
        missing = [path for path in outputs if not job_utils.job_succeeded(path)]
        if missing:
            raise RuntimeError(
                f"{len(missing)} of {len(outputs)} job outputs are missing or empty, e.g. "
                f"{missing[0]}: run RunJobs until every job succeeded."
            )
        source = prepare.local_path("preparations", record["preparation"], "output")
        with open(source / "configurator.pkl", "rb") as f:
            configurator = cloudpickle.load(f)

        cache = self.local_path("merge_cache")
        shutil.rmtree(cache, ignore_errors=True)  # partial merges of an earlier attempt
        with self.scratch_output() as scratch:
            merged = job_utils.merge_job_outputs(outputs, cache, self.max_mem_gb or None)
            accepted = self.check_read_in_full(merged, configurator.filesets)
            merged = configurator.processor_instance.postprocess(merged)
            if getattr(configurator, "save_skimmed_files", False):
                save_skimed_dataset_definition(
                    merged,
                    str(scratch / "skimmed_dataset_definition.json"),
                    check_initial_events=not self.limited(),
                    skip_initial_events_check_datasets=accepted,
                )
            save(merged, str(scratch / self.coffea_output))
            for name in ("parameters_dump.yaml", "config.json", "configurator.pkl"):
                shutil.copy(source / name, scratch / name)
            with open(scratch / job_utils.MERGE_RECORD, "w") as f:
                json.dump(
                    {
                        "preparation": record["preparation"],
                        "outputs": outputs,
                        "id": job_utils.merge_id(outputs),
                        "read_in_part": accepted,
                    },
                    f,
                    indent=1,
                )
        shutil.rmtree(cache, ignore_errors=True)
        logger.info(f"Merged {len(outputs)} outputs into {self.output()['coffea'].path}")

    def limited(self):
        """Whether the run read only some files or chunks on purpose."""
        return bool(self.test or self.limit_files or self.limit_chunks)

    def check_read_in_full(self, merged, filesets):
        """Refuse data read in part unless --allow-partial-data, warn for simulation (its
        normalization uses the generator weights of what was read). Returns the datasets
        read in part that are let through."""
        if self.limited():
            logger.info("--test, --limit-files or --limit-chunks: the datasets are not all read.")
            return []
        partial = job_utils.read_in_part(merged, filesets)
        lines = {
            name: f"{name}: {p['read']} of {p['expected']} events read" for name, p in sorted(partial.items())
        }
        data = [name for name, p in partial.items() if not p["isMC"]]
        if data and not self.allow_partial_data:
            raise RuntimeError(
                "Data datasets were not read in full (a file skipped as bad, or lost):\n  "
                + "\n  ".join(lines[name] for name in sorted(data))
                + "\nRun the jobs again, or merge anyway with --allow-partial-data."
            )
        for name in sorted(partial):
            logger.warning(f"Read in part: {lines[name]}")
        return sorted(partial)


# The clock Profile times the datasets with (a name, so that tests can stand it in)
_clock = time.perf_counter


def profile_dataset(name, fileset, config, run_options, chunks):
    """Process one dataset here with the iterative executor, at most ``chunks`` chunks of
    the jobs' chunksize; returns the events read (the cutflow's "initial")."""
    from coffea import processor

    run = processor.Runner(
        executor=processor.IterativeExecutor(),
        chunksize=run_options["chunksize"],
        maxchunks=chunks,
        skipbadfiles=False,
        xrootdtimeout=run_options.get("xrootd-timeout"),
        schema=processor.NanoAODSchema,
    )
    output = run({name: fileset}, treename="Events", processor_instance=config.processor_instance)
    return int(output["cutflow"]["initial"].get(name, 0))


@luigi.util.inherits(baseconfig, runnerconfig)
class Profile(BaseTask):
    """Measure how fast the analysis runs, to size its jobs: each dataset (one file, at most
    --profile-chunks chunks of the jobs' chunksize) is processed here, on one core, timed,
    with this process's peak memory. profile.json holds the measures and the run options
    that make a job last --target-hours (max-events-per-job per sample) with a memory
    request covering the largest peak (mem-per-worker). Nothing is changed in the config:
    the values are a suggestion, and depend on the machine (a busy login node is slower
    than a batch node)."""

    executor = executor_parameter()
    profile_chunks = luigi.IntParameter(
        default=2, description="Chunks of each dataset to process. Default: 2"
    )
    target_hours = luigi.FloatParameter(
        default=1.75, significant=False, description="The run time of a job to size for. Default: 1.75"
    )
    samples = law.CSVParameter(
        default=(), description="Profile only these samples. Default: all"
    )
    parts = luigi.BoolParameter(
        default=False,
        description=(
            "Also profile the processing with cProfile: the time of each step of the "
            "processing (skim, calibrations, objects, preselection and categories, weights, "
            "histograms, columns, skim export; each with the reading of the branches it "
            "uses first) and the slowest functions go into the report, the profile itself "
            "into profile.prof "
            "(for snakeviz or pstats). cProfile slows the processing: take the job sizes "
            "from a profile without it. Default: False"
        ),
    )

    def requires(self):
        return CreateDatasets.req(self)

    def store_parts(self):
        return super().store_parts() + (self.sources_part(),)

    def output(self):
        name = job_utils.PROFILE_REPORT
        if self.samples:
            name = f"profile-{'-'.join(sorted(self.samples))}.json"
        if self.parts:
            name = name.replace(".json", "-parts.json")
        return self.local_file_target(name)

    def run(self):
        with self.scratch_output() as scratch:
            (scratch / "config").mkdir()
            config, run_options = load_analysis_config(self.cfg, output_dir=str(scratch / "config"))
            run_options, config = load_run_options(
                run_options=run_options,
                executor=self.executor,
                config=config,
                limit_files=1,
                limit_chunks=self.profile_chunks,
            )
            datasets = {
                name: fileset
                for name, fileset in config.filesets.items()
                if not self.samples or fileset["metadata"]["sample"] in self.samples
            }
            if not datasets:
                raise ValueError(f"No dataset of the samples {list(self.samples)} in the config.")
            # As the jobs: not postprocessed (Merge does it)
            config.do_postprocessing = False
            # A skim config writes its chunks here, not into its skim folder, where they
            # would be taken for the jobs' (skim_skip_existing) and merged with them
            skims = None
            if getattr(config, "save_skimmed_files", False):
                skims = scratch / "skims"
                config.save_skimmed_files_folder = str(skims)
                config.processor_instance.cfg.save_skimmed_files_folder = str(skims)
            profiler = cProfile.Profile() if self.parts else None
            measures = {}
            for name, fileset in sorted(datasets.items()):
                job_utils.reset_peak_memory()
                start = _clock()
                if profiler:
                    profiler.enable()
                try:
                    events = profile_dataset(name, fileset, config, run_options, self.profile_chunks)
                finally:
                    if profiler:
                        profiler.disable()
                seconds = _clock() - start
                measures[name] = {
                    "sample": fileset["metadata"]["sample"],
                    "events": events,
                    "seconds": round(seconds, 3),
                    "events_per_second": round(events / seconds, 1) if seconds > 0 else None,
                    "peak_mb": job_utils.peak_memory_mb(),
                }
                line = f"{name}: {events} events in {seconds:.1f} s, peak {measures[name]['peak_mb'] or 0:.0f} MB"
                if skims is not None:
                    written = job_utils.directory_bytes(skims / name)
                    measures[name]["skim_bytes"] = written
                    measures[name]["skim_bytes_per_event"] = round(written / events, 1) if events else None
                    line += f", skim {job_utils.human_bytes(written)}"
                logger.info(line)
            suggestion = job_utils.job_size_suggestion(measures, self.target_hours)
            report = {
                "host": socket.gethostname(),
                "chunksize": run_options["chunksize"],
                "chunks": self.profile_chunks,
                "target_hours": self.target_hours,
                "datasets": measures,
                "suggestion": suggestion,
            }
            if profiler:
                import pstats

                profiler.dump_stats(str(scratch / job_utils.PROFILE_STATS))
                stats = pstats.Stats(str(scratch / job_utils.PROFILE_STATS))
                report["parts"] = job_utils.time_by_part(stats, sum(m["seconds"] for m in measures.values()))
                report["top_functions"] = job_utils.top_functions(stats)
                total = sum(report["parts"].values()) or 1.0
                for part, seconds in sorted(report["parts"].items(), key=lambda item: -item[1]):
                    logger.info(f"{part}: {seconds:.1f} s ({seconds / total:.0%})")
            shutil.rmtree(scratch / "config")
            if skims is not None:
                shutil.rmtree(skims, ignore_errors=True)
            with open(scratch / self.output().basename, "w") as f:
                json.dump(report, f, indent=1)
        logger.info(f"Suggested run options for jobs of {self.target_hours} h: {json.dumps(suggestion)}")


@luigi.util.inherits(baseconfig, runnerconfig)
class HaddSkims(BaseTask):
    """Merge the skimmed chunks of the jobs into larger files, as hadd-skimmed-files does,
    and check them: its --dry groups the chunks of each dataset (from Merge's output) and
    writes the per-group job; HaddSkims submits a job per group to HTCondor, waits for
    them, checks each output (an Events tree with the expected entries), submits the
    failed groups again for up to --hadd-rounds rounds, and writes the skimmed dataset
    definition. The jobs run on the node's own python3 and ROOT, as hadd-skimmed-files'
    jobs do: at CERN.

    It is complete while what it merged is Merge's last output."""

    executor = executor_parameter()
    hadd_dir = luigi.Parameter(
        default=law.NO_STR,
        description="Where the merged files go (an EOS path at CERN). Default: <store>/<version>/HaddSkims/files",
    )
    hadd_files = luigi.OptionalIntParameter(
        default=None, description="At most this many chunks per merged file (hadd-skimmed-files -f)"
    )
    hadd_events = luigi.OptionalIntParameter(
        default=None, description="At most this many events per merged file (hadd-skimmed-files -e)"
    )
    hadd_rounds = luigi.IntParameter(
        default=4, significant=False, description="Rounds of submission before failing. Default: 4"
    )
    hadd_flavour = luigi.Parameter(
        default="espresso", significant=False, description="+JobFlavour of the hadd jobs. Default: espresso"
    )
    poll_seconds = luigi.FloatParameter(
        default=60.0, significant=False, description="Seconds between two looks at the queue. Default: 60"
    )
    delete_chunks = luigi.BoolParameter(
        default=False,
        significant=False,
        description=(
            "Delete the chunks once every merged file passed its check (through the file "
            "system: EOS's FUSE mount at CERN). Default: False"
        ),
    )

    def requires(self):
        return Merge.req(self)

    def store_parts(self):
        if self.test:
            return super().store_parts() + ("test",)
        return super().store_parts()

    def output(self):
        return {
            "definition": self.local_file_target(job_utils.HADD_DEFINITION),
            "record": self.local_file_target(job_utils.HADD_RECORD),
        }

    def merge_record(self):
        return self.requires().output()["merge"].load(formatter="json")

    def complete(self):
        if not super().complete():
            return False
        merge = self.requires().output()["merge"]
        if not merge.exists():
            return False
        recorded = self.output()["record"].load(formatter="json")
        return recorded["merge_id"] == merge.load(formatter="json")["id"]

    def target_dir(self):
        return str(self.local_path("files")) if self.hadd_dir == law.NO_STR else self.hadd_dir

    def run(self):
        directory = self.local_path()
        directory.mkdir(parents=True, exist_ok=True)
        with job_utils.directory_lock(str(directory), self.task_family):
            merge_id = self.merge_record()["id"]
            work = directory / f"work-{merge_id}"
            work.mkdir(exist_ok=True)
            groups = self.plan(work)
            self.merge_groups(work, groups)
            left = job_utils.delete_chunks(groups) if self.delete_chunks else []
            with self.scratch_output() as scratch:
                shutil.copy(work / job_utils.HADD_DEFINITION, scratch / job_utils.HADD_DEFINITION)
                with open(scratch / job_utils.HADD_RECORD, "w") as f:
                    json.dump({"merge_id": merge_id, "groups": groups, "chunks_left": left}, f, indent=1)
        if left:
            logger.warning(f"{len(left)} chunks could not be deleted, e.g. {left[0]}")

    def plan(self, work):
        """hadd-skimmed-files --dry in ``work``: hadd.json, the job script and the dataset
        definition."""
        command = [
            sys.executable, "-m", "pocket_coffea.scripts.hadd_skimmed_files",
            "-fl", self.requires().output()["coffea"].path, "-o", self.target_dir(), "--dry",
        ]
        if self.hadd_files:
            command += ["-f", str(self.hadd_files)]
        if self.hadd_events:
            command += ["-e", str(self.hadd_events)]
        result = subprocess.run(command, cwd=work, capture_output=True, text=True)
        if result.returncode != 0 or not (work / "hadd.json").exists():
            raise RuntimeError(f"hadd-skimmed-files --dry failed:\n{result.stdout}{result.stderr}")
        with open(work / "hadd.json") as f:
            groups = job_utils.hadd_groups(json.load(f))
        if not groups:
            raise RuntimeError("Merge's output lists no skimmed chunks: does the config save skims?")
        return groups

    def merge_groups(self, work, groups):
        """Submit the groups whose output does not pass its check, wait, check again, for up
        to --hadd-rounds rounds."""
        # the jobs' script does not make the directories of its outputs
        for output_dir in sorted({os.path.dirname(job_utils.local_path_of(g["output"])) for g in groups}):
            os.makedirs(output_dir, exist_ok=True)
        for number in range(1, self.hadd_rounds + 1):
            failing = self.failing(groups)
            if not failing:
                return
            logger.info(f"Round {number}: {len(failing)} of {len(groups)} groups to merge")
            submit_file = job_utils.write_hadd_round(
                str(work), failing, number, self.hadd_flavour, f"hadd-{self.version}"
            )
            cluster = job_utils.submit_condor(submit_file, str(work))
            self.wait(cluster)
        failing = self.failing(groups)
        if failing:
            lines = "\n  ".join(f"{group['output']}: {group['why']}" for group in failing[:20])
            raise RuntimeError(
                f"{len(failing)} merged files still fail their check after {self.hadd_rounds} "
                f"rounds (logs in {work}/condor):\n  {lines}"
            )

    def failing(self, groups):
        failing = []
        for group in groups:
            status, message = job_utils.check_hadd_output(group)
            if status != "ok":
                failing.append({**group, "why": f"{status}, {message}"})
        return failing

    def wait(self, cluster):
        while True:
            left = job_utils.jobs_left(cluster)
            if isinstance(left, str):
                raise RuntimeError(f"Cannot follow the hadd jobs of cluster {cluster}: {left}")
            if left == 0:
                return
            time.sleep(self.poll_seconds)
