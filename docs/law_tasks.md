# Running with law

## Introduction

A typical analysis with PocketCoffea consists of several steps, such as e.g. dataset preparation, dataset processing and plotting, which depend on each other. To handle these dependencies the python package [law](https://law.readthedocs.io/en/latest/) can be used to structure the analysis. With law you can define tasks that depend on each other by defining requirements and outputs.
```python
import law


class MyTask(law.Task):
    def requires(self):
        return MyOtherTask.req(self)

    def output(self):
        return law.LocalFileTarget("output.txt")

    def run(self):
        self.output().dump("Hello, World!")
```
law checks wether the output of a tasks exists and runs the task and its dependencies if the output is missing.

The following tasks are available in PocketCoffea (`pocket_coffea/law_tasks/tasks`):
  - `CreateDatasets`: prepare datasets for processing (see [Dataset lists](#dataset-lists))
  - `Runner`: run the analysis on the datasets
  - `PrepareJobs` and `RunJobs`: run the analysis as HTCondor jobs, one law branch per job (see [Batch jobs](#batch-jobs))
  - `Merge`: merge the outputs of `RunJobs` (see [Batch jobs](#batch-jobs))
  - `HaddSkims`: merge and check the skimmed chunks (see [Batch jobs](#batch-jobs))
  - `Profile`: measure how fast the analysis runs, to size its jobs (see [Batch jobs](#batch-jobs))
  - `Plotter`: create histogram plots from the processed datasets
  - `PlotSystematics`: create histogram plots for systematic shifts
  - `DatacardProducer`: create datacards and shapes files for statistical analysis with [combine](https://cms-analysis.github.io/HiggsAnalysis-CombinedLimit/latest/)

## Analysis Setup

For a general setup of an analysis with PocketCoffea see the [analysis example](https://pocketcoffea.readthedocs.io/en/stable/analysis_example.html). Here we focus on the setup with law.

Two additional files are needed to setup the analysis with law:
  - law.cfg: configuration file for law
  - setup.sh: setup script to set environment variables and index law tasks

So the directory structure looks like this:
```
analysis-config
|   config.py
|   law.cfg
|   setup.sh
|
└── datasets
|   |   datasets_definitions.json
|
└── parameters
|   |   object_preselection.yaml
|   |   plotting.yaml
|   |   ...
```

The setup file could look like this:
```bash
# setup PATHs and configurations for law

setup_analysis() {
    # get important paths
    orig="${PWD}"
    this_file="$( [ ! -z "${ZSH_VERSION}" ] && echo "${(%):-%x}" || echo "${BASH_SOURCE[0]}" )"
    this_dir="$( cd "$( dirname "${this_file}" )" && pwd )"
    cd "${orig}"

    # === analysis ===
    export ANALYSIS_STORE="/net/scratch/analysis_outputs"

    # === law ===
    export LAW_CONFIG_FILE="${this_dir}/law.cfg"
    export LAW_HOME="${this_dir}/.law"

    if which law &> /dev/null; then
        # source law's bash completion script
        source "$( law completion )" ""
        # index law and check if it was successful
        law index -q
        return_code=$?
        if [ ${return_code} -ne 0 ]; then
            echo "failed to index law with error code ${return_code}"
            return 1
        else
            echo "law tasks were successfully indexed"
        fi
    fi

}

setup_analysis "$@"
```

The `ANALYSIS_STORE` variable is used to specify the output directory for the analysis. Every task creates a subdirectory with its output.

### law configuration

A detailed description of the configuration of law can be found in the [configuration section](https://law.readthedocs.io/en/latest/config.html) of the law documentation.

The important part is the `[modules]` section, where all the modules that you want to use in your analysis are listed.

```bash
[modules]

# must be accessible to python (PYTHONPATH)
pocket_coffea.law_tasks.tasks.datasets
pocket_coffea.law_tasks.tasks.runner
pocket_coffea.law_tasks.tasks.plotting
pocket_coffea.law_tasks.tasks.datacard

# custom tasks
custom_tasks.tasks
```
You can also add custom tasks here, which must be accessible via `PYTHONPATH`. So you should add the following to your `setup.sh`:
```bash
export PYTHONPATH="${this_dir}:${PYTHONPATH}"
```

## Running law tasks

### Getting an Overview
You can get an overview of all available tasks if you index law in verbose mode:
```bash
law index -v
```

Tasks have different parameters which control the behavior of the task. The available parameters will be listed if you press `TAB` twice after the task name in the command line.
```bash
law run CreateDatasets <TAB><TAB>
```
To get an extensive list with descriptions of all parameters you can use the `--help` flag:
```bash
law run CreateDatasets --help
```

Tasks depend on each other, so you can use the `--print-deps <DEPTH>` flag to get an overview of the dependencies of a task, where `<DEPTH>` is an integer that specifies the depth of the dependency tree (-1 displays all dependencies).
```bash
law run Plotter --print-deps -1
```
This just prints the dependencies. To check which tasks have already been executed and which are still missing you can use the `--print-status <DEPTH>` flag.
```bash
law run Plotter --print-status -1
```

### Executing Tasks
To execute a task you simply use `law run` followed by the task name and the parameters. Some parameters have defaults, so you don't have to specify them. If you want to overwrite a default parameter you can do this by specifying the parameter with the new value.

Let's assume you have your configuration file in a folder `config/config.py`, you want to run on lxplus with the dask executor and you want to scale out to 50 workers. In the plots you dont want to plot the data and you want the y-axis to be logarithmic. You can run the plotting task like this:
```bash
law run Plotter --cfg config/config.py --version version01 --executor dask@lxplus --scaleout 50 --blind True --log-scale 
```
The version parameter is used to create a new directory in the output directory to for example separate different configurations. The parameters `--blind` and `--log-scale` are both boolean parameters, so to set them to `True` you can just specify them without a value.

A changed configuration runs again by itself: `Runner`, `DatacardProducer` and `Profile` write under `<store>/<version>/<Task>/src-<hash>/`, where the hash covers the config file, the Python modules it imports from its directory (followed through their imports, compared by their syntax tree, so comments, docstrings and formatting do not count), the YAML files under its directory whose names appear in those modules (the parameter files they load), and the PocketCoffea version. After a change the task writes into a new directory beside the earlier one, which is kept; delete old ones when no longer needed. Code or parameter files outside the config's directory, and the dataset definitions, are not in the hash: use a new `--version`, or `--remove-output`, after changing them.

If a task has already been executed and you want to rerun it you can use the `--remove-output <DEPTH>` flag, where `<DEPTH>` can be an integer or a tuple. The first integer specifies the depth of the dependency tree. For the second value you can choose between `d` (dry), `i` (interactive) and `a` (all). The third value is a boolean that specifies if the task should be executed after the removal (1) or not (0).
```bash
law run Plotter --cfg config.py --remove-output 0,i,1
```

When a task refuses a parameter before anything runs (for example `PrepareJobs` or `Merge` finding something wrong), law shows only the message. Set `POCKET_COFFEA_LAW_TRACEBACK=1` to see the whole traceback. Errors that are not such a refusal, and errors of a task that was already running, always keep their traceback.

The plotting tasks (`Plotter`, `PlotSystematics`) also run again by themselves when what they plot changed: their `.plots_done` file records the coffea output they read (path, size and modification time), the contents of its `parameters_dump.yaml` and `config.json` and of `--plot-style`, and the plotting parameters (`--variables`, `--plot-format`, ...; not `--plot-workers` or `--plot-verbose`), and the task is complete only while they are the same. Plots made before this was recorded are made again once. If the coffea output was deleted, the plots stay complete.

## Dataset lists

`CreateDatasets` queries each key of the datasets definition on its own and keeps the result in `<store>/<version>/CreateDatasets/resolved/<key>/`, with a record of what it was queried from and when. Then it writes the dataset json files from these parts. A later run queries only:
- the keys not queried yet, so adding one dataset to the definition makes one query;
- the keys whose definition, or the site options (`--allowlist-sites`, `--sort-replicas`, ...), changed;
- the keys of datasets still being filled, once their list is older than `--refresh-days` (default 7). A key is still being filled when one of its DAS names contains `PromptReco`, unless its definition has `"final": true`; `"final": false` marks one that has no `PromptReco` in its name;
- the keys named in `--resolve-again`: keys, samples, or `all` (e.g. after a replica moved). `--overwrite` queries every key again.

Lists made before this cache existed have no record: the first run queries every key once.

Beside each key's lists, `CreateDatasets` keeps the events of each file, as the query returned them (`<name>_file_events.json`: `{dataset: {file: events}}`, files by their logical name `/store/...` for DAS datasets, else as listed), which `dataset_cache.file_events` reads back. They stay in the cache: the dataset json files are as before. `build_datasets(..., file_events=True)` writes the same file beside its output when called from Python; `build-datasets` does not.

## Batch jobs

`Runner` runs with an executor that streams the work (iterative, futures, dask). To run the analysis as HTCondor jobs, as `condor@lxplus` does, use `RunJobs`. Add its module to `law.cfg`:
```bash
[modules]
pocket_coffea.law_tasks.tasks.jobs
```

`PrepareJobs` splits the datasets into jobs, with the same run options as the manual-job executors (`max-events-per-job`, `chunksize`, `cores-per-worker`, `mem-per-worker`, `queue`, `worker-image`, ...), taken from the `run_options` of the config and the defaults of `--executor` (default `condor@lxplus`). It submits nothing. `RunJobs` then runs each job as a branch of a law HTCondor workflow:
```bash
law run RunJobs --cfg config.py --version v01 --retries 3 --poll-interval 2min
law run RunJobs --cfg config.py --version v01 --print-status 1   # the jobs' status
law run RunJobs --cfg config.py --version v01 --workflow local   # the jobs run here, one after the other
```
law submits the jobs, polls them, resubmits a failed job up to `--retries` times and stops when all are done. If the law run is interrupted, run the same command again: it polls the jobs already submitted. The jobs run the job script of the manual-job executors, so their outputs are the usual `output_job_{i}.coffea`, which `merge-outputs` merges.

`Merge` runs `RunJobs` if needed, then merges the outputs of the jobs into one postprocessed output, `<store>/<version>/Merge/output.coffea` (`--coffea-output`), beside the `parameters_dump.yaml`, `config.json` and `configurator.pkl` of the preparation, as the `Runner` leaves them, so `make-plots -inp <store>/<version>/Merge` works on it:
```bash
law run Merge --cfg config.py --version v01 --RunJobs-retries 3
```
- It merges every output that `jobs.json` lists, those of datasets taken from an earlier preparation included, and refuses to merge while one is missing. `merge.json` records what was merged; after a new preparation `Merge` is no longer complete and merges again.
- A data dataset of which fewer events were read than its metadata's `nevents` (a file skipped as bad) is refused unless `--allow-partial-data`; simulation read in part gets a warning. With `--test`, `--limit-files` or `--limit-chunks` there is no such check.
- If the merged output does not fit in the memory (`--max-mem-gb`, default the memory available), `merge-outputs` writes it in parts: `Merge` then fails and names them, in `Merge/merge_cache/`.
- With skims (`save_skimmed_files`), it also writes `skimmed_dataset_definition.json`, as `merge-outputs` does.

With skims, `HaddSkims` then merges the skimmed chunks into larger files, as `hadd-skimmed-files` does, and checks them:
```bash
law run HaddSkims --cfg config.py --version v01 --hadd-dir /eos/user/<u>/<user>/skims/v01 --hadd-files 50
```
- It runs `hadd-skimmed-files --dry` on `Merge`'s output to group the chunks of each dataset (`--hadd-files` and `--hadd-events` are its `-f` and `-e`), submits one HTCondor job per group (the script's own job, on the node's `python3` and ROOT, as at CERN), waits for them, and checks each merged file: it must open, hold an `Events` tree, and have as many entries as its chunks' skimmed events. Groups that fail the check are submitted again, up to `--hadd-rounds` rounds (default 4); then the task fails and lists them. Merged files that already pass are not submitted again.
- It writes `skimmed_dataset_definition_hadd.json`, the dataset definition of the merged files, and `hadd.done.json`. After a new `Merge`, it merges again.
- `--delete-chunks` deletes the chunks once every merged file passed its check, through the file system (EOS's FUSE mount at CERN); chunks it could not delete are listed in `hadd.done.json`.
- The law run waits for the jobs (`--poll-seconds`, default 60): run it where it can stay, for example in `screen`.

- **The jobs must see `$ANALYSIS_STORE` at the same path** as the node that submits them (AFS or EOS at CERN). Each job runs law in the image of `worker-image`, with `$ANALYSIS_STORE`, `$LAW_CONFIG_FILE` and the `PYTHONPATH` of the submitting session (PocketCoffea's directory first).
- **Where the jobs cannot see `$ANALYSIS_STORE`** (a site without a shared file system), add `--transfer-files`. The jobs then get their code and job files from HTCondor: PocketCoffea's package and the directory of the config file (or the directories of `--bundle-dirs`) are sent as tarballs, with only the files tracked by git if the directory is a git checkout, together with the job files of the preparation, and each job writes its output beside it, from where HTCondor brings it back to the output directory of the preparation (or the EOS directory of the run options, which the submitting node must then see mounted). A tarball is made again only when its files change. A directory over 200 MB is refused: keep outputs and datasets out of it. The datasets are still read over XRootD. This mode was tested offline only, not yet at a site without a shared file system.
- **A job succeeds only if it leaves its output** (at least 10 bytes): the job script reports a failure through its flag files and exits 0.
- **Held jobs are removed**, so law counts them as failed and resubmits them. `--job-max-runtime <hours>` holds a job that runs longer than that, so it is resubmitted too; at lxplus it also sets the job's `+MaxRuntime`.
- **Each preparation has its own directory**, `<store>/<version>/PrepareJobs/preparations/<id>/` with `jobs/` and `output/`; `jobs.json` names the current one. `PrepareJobs` prepares again by itself when the configuration's hash changes (see [Executing Tasks](#executing-tasks)); to prepare again for another reason (more datasets in the dataset definitions), remove the preparation with `law run PrepareJobs <the same parameters> --remove-output 0,a,1`, then run `RunJobs`: outputs of the earlier preparation are never mixed with the new ones, and a job submitted for it refuses to run. law's record of the earlier jobs and their logs are moved to `law-before-<id>/`. Earlier preparations are kept: delete them once none of their jobs runs.
- **A dataset already processed is not processed again.** Each dataset has a key: a hash of its files' logical names (from `/store/`, so the same at every site), its metadata, and the processing: the saved configuration without its datasets, the parameters, and the code the configuration runs. That code is every function and class its skim, preselections, categories, weights, calibrators, workflow, variables and columns use, wherever it is defined, compared by syntax tree (comments and formatting do not count), with the simple values it reads (a `PT_MIN = 25` in its module, a threshold given to a function that makes the cut) and the functions and classes it calls or derives from, in the analysis and in PocketCoffea; installed libraries are not followed. When the jobs are prepared again, a dataset whose key matches one of an earlier preparation where all its jobs left their outputs gets no jobs: its outputs are taken from there. `jobs.json` lists them under `reused`, and every output of the datasets, new and reused, under `outputs`, for `merge-outputs`. So adding a dataset to the dataset definitions, or editing the config file's list of datasets, makes jobs for the new datasets only, and a change of a cut function makes jobs for every dataset. Only jobs that hold one dataset are reused: give `max-events-per-job` per sample (a dict, e.g. `{"default": 500000}`), since a single number lets a job mix datasets. A change the key cannot see (a correction file, a library's version, a value the code reads from a file or a mutable object) does not make jobs: use `--reprocess` to make jobs for every dataset.
- **Preparing again is refused while jobs of the last preparation are still in the HTCondor queue**: wait for them or remove them with `condor_rm`. Where `condor_q` cannot be run, a warning is shown instead.
- **One law run at a time works in the directory**: `PrepareJobs` holds `jobs.lock` there while it prepares, and `RunJobs` while it submits and polls. A law run that finds it held stops and names the holder. If that law run was killed, delete the stale lock.
- **`PrepareJobs` refuses more than 10,000 jobs** unless `--max-jobs` is raised, and warns when the memory asked per job (`mem-per-worker`) makes lxplus give each job more cores than `cores-per-worker`, at about 3 GB a core, which counts against your share.
- **`PrepareJobs` says where the jobs write and whether it fits**: the size of the jobs' inputs, the expected size of their outputs (the number of jobs times the mean output of earlier preparations) and, for a config that saves skims, of the skims (each dataset's events times the skim bytes per event `Profile` measured for it, else for its kind, simulation or data), each with the free space there. It warns when one may not fit. The free space is the EOS quota for an EOS path (`eos quota`, or XRootD's space query where the `eos` command is missing, as in the PocketCoffea image: EOS answers it for group areas such as `/eos/cms/store/user`, not for user homes), the AFS quota for an AFS path (`fs listquota`, which the image lacks too), and the disk's elsewhere; where it cannot be measured, the line says so.
- If the jobs need a grid proxy, `RunJobs` copies it to `$HOME` before submitting, where the jobs read it.
- Each job's output and error go to `law/logs/job_<cluster>.<process>.out`, beside HTCondor's event log. Add `--transfer-logs` to also get law's own log of each job.
- `split-by-category` is not supported: a job would write one output per category.

To size the jobs, `Profile` measures how fast the analysis runs: it processes one file of each dataset here (at most `--profile-chunks`, default 2, chunks of the jobs' `chunksize`), on one core with the iterative executor, and times each dataset, with the peak memory of the process:
```bash
law run Profile --cfg config.py --version v01 --target-hours 1.5
law run Profile --cfg config.py --version v01 --samples TTToSemiLeptonic,DATA_SingleMuon
```
`profile.json` (or `profile-<samples>.json`) holds the events read, seconds and peak memory of each dataset, and a suggestion: `max-events-per-job` per sample (from its slowest dataset; `default` the slowest sample) for jobs of `--target-hours` (default 1.75), and `mem-per-worker` (the largest peak times 1.5, rounded up to 128 MB). Nothing in the config changes: copy the values into its `run_options` if they suit. The rate depends on the machine (a busy login node is slower than a batch node) and the first dataset also pays the setup of the processing (loading corrections), so it looks slower than it is. The processing is not postprocessed, as in the jobs.

For a config that saves skims, the skims go to a scratch directory of the profile, never to the config's skim folder, and are deleted after they are measured: `profile.json` holds the skim's bytes per event of each dataset, from which `PrepareJobs` estimates the skims' size.

With `--parts`, cProfile also says where the time goes: the report (`profile-parts.json`) holds the seconds of each step of the processing (skim, calibrations, objects and variables, preselection and categories, weights, histograms, columns, skim export, the rest of `process()`, and outside it: opening the files and merging the chunks' outputs) and the 15 functions with the most cumulative time; `profile.prof` is the profile itself, for `snakeviz` or `pstats`. NanoEvents reads a branch when a step first uses it, so a step's time includes reading the branches it touches first (usually the object preselection). cProfile slows the processing: take the job sizes from a profile without `--parts`.

## File Transfer to WLCG

You can transfer files to the WLCG. For this you have to specify a directory on the WLCG where the files should be transferred to. This can be done in the law configuration file with
```bash
[wlcg_fs]
base: root://eosuser.cern.ch///eos/user/<u>/<user>/analysis_outputs
```

The file transfer requires `gfal2` to be installed (see the [law installation instructions](https://github.com/riga/law?tab=readme-ov-file#installation-and-dependencies)).

You need to have a proxy certificate to be able to transfer the files (the same that is used for getting dataset information). Alternatively you can create a Kerberos ticket with `kinit`.

Currently the following tasks support file transfer:
- DatacardProducer

### DatacardProducer
The `DatacardProducer` task creates a datacard and corresponding shapes file. It requires a python file defining the following variables:
- `processes`: an `MCProcesses` object with the Monte Carlo processes that should be included in the datacard
- `systematics`: a `Systematics` object with the systematic uncertainties that should be written to the datacard

Furthermore it can define the following optional variables:
- `data_processes`: a `DataProcesses` object with the data processes that should be included in the datacard
- `mcstat`: the configuration for the automatic statistical uncertainties
- `bins_edges`: the configuration of the bin edges for the histograms
- `bin_prefix`: the prefix for the bin in the datacard
- `bin_suffix`: the suffix for the bin in the datacard

For detailed information check the corresponing section in the documentation about the `Datacard` class.

To run the task, use the following command (with optional transfer to WLCG):
```bash
law run DatacardProducer --cfg config.py --version version01 --stat-config stat_config.py --variable <variable-name> --category <category-name> --years <year1,year2,...> (--transfer)
```