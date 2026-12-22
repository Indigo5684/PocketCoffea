from coffea.util import load, save
from coffea.processor import accumulate 
import click
import os, sys
from rich import print
from rich.console import Console
from rich.progress import Progress
import cloudpickle
import yaml
from pocket_coffea.utils.filter_output import TypeChecker, get_datasets_in_output, remove_datasets_from_output
from pocket_coffea.utils.skim import save_skimed_dataset_definition
from pocket_coffea.utils.processed_events import compare_processed_events, report_processed_events, MissingEventsError
from itertools import islice
from functools import reduce
import shlex, time, uuid
import pickle
from glob import glob
import gc
from fnmatch import fnmatch
from pocket_coffea.utils.job_split import load_jobs_config
mem_threshold = 0.5 # ~50% + memory needed to dump files, is the empirical threshold on lxplus


def filter_variables(out, patterns):
    '''Keep only the histograms in out["variables"] whose name matches one of the glob patterns.'''
    if patterns and "variables" in out:
        out["variables"] = {k: v for k, v in out["variables"].items() if any(fnmatch(k, p) for p in patterns)}
    return out

def load_filtered(f, variables=None, exclude_datasets=None):
    '''Load one output file, keeping only the histograms matching `variables` and
    removing every entry of the datasets in `exclude_datasets`.'''
    out = filter_variables(load(f), variables)
    if exclude_datasets:
        remove_datasets_from_output(out, exclude_datasets)
    return out

class MergeError(Exception):
    '''The merge cannot be done or is not finished; the message says why. The merge-outputs command
    prints it and exits with status 1.'''

class MergeMemoryExceeded(MergeError):
    '''The merged result did not fit in the allowed memory. It was written in parts to the
    files `fragments`, which together hold every input once and are not postprocessed.'''
    def __init__(self, fragments):
        self.fragments = fragments
        super().__init__(f"The merged output does not fit in the allowed memory: it was written in parts to {fragments}")

def print_how_to_finish(fragments, outputfile, configurator=None, base_file=None, variables=None, force=False, save_skim=False):
    '''Tell the user that the merge is not finished, and how to finish it from the fragments.'''
    print(f"[red][b]The merge is NOT finished: {outputfile} was not written.[/b] The merged output does not fit in the "
          f"allowed memory, so it was written in {len(fragments)} part(s) to {os.path.dirname(fragments[0])}[/]")
    if save_skim:
        # Merging by file list does not write skimmed_dataset_definition.json
        print("[yellow]These are skim outputs: run the same merge-outputs -jc command again on a machine with more memory "
              "(or with a higher -m), so that the skimmed dataset definition is written too.[/]")
        return
    command = ["merge-outputs"] + ([base_file] if base_file else []) + fragments + ["-o", outputfile]
    if base_file:
        command.append("--replace")
    if configurator:
        command += ["-cfg", configurator]
    if variables:
        command += ["--variables", ",".join(variables)]
    if force:
        command.append("-f")
    print("[yellow]To finish it, run this on a machine with more memory (or here with a higher -m):[/]")
    # not with rich, which would wrap the command and read [...] in it as markup
    sys.stdout.write(shlex.join(command) + "\n")

def merge_group_reduction(output_files, N_reduction=5, cachedir="merge_cache", max_mem_gb=8, verbose=False, variables=None,
                          exclude_datasets=None, type_checker=None):
    # Each output is compared with the types seen so far before it is accumulated
    if type_checker is None:
        type_checker = TypeChecker()
    with Progress() as progress:
        task1 = progress.add_task("[cyan]Merging...", total=len(output_files))
    
        def reduce_in_groups(iterable, group_size):
            import psutil
            result = None
            # Always work with the iterator directly, don't recreate it
            while batch := list(islice(iterable, group_size)):
                batchlen = len(batch)
                if verbose:
                    filesize = sum([os.path.getsize(f) for f in batch])/1024**3
                    print(f"File size (on disk) to load: {filesize:.3f} GB")
                # The excluded datasets are removed before the type check: their
                # entries are dropped anyway and must not stop the merge
                loaded_batch = [load_filtered(f, variables, exclude_datasets) for f in batch]
                for f, out in zip(batch, loaded_batch):
                    type_checker.check_or_raise(out, f)
                batch_acc = accumulate(loaded_batch)
                del loaded_batch, batch
                if result is None:
                    result = batch_acc
                else:
                    # Add the batch into the result in place (iadd): accumulate([result, batch_acc])
                    # built a new copy of the whole merged result for every batch
                    result = accumulate([batch_acc], result)
                mem_usage = psutil.Process(os.getpid()).memory_info().rss / 1024**3
                if verbose: 
                    print(f"Current memory usage: {mem_usage:.3f} GB ({mem_usage/max_mem_gb*100:.1f}%)")
                del batch_acc
                progress.update(task1, advance=batchlen)
                if mem_usage > max_mem_gb * mem_threshold:
                    # return the result so-far, and the files still to merge (None after the last batch)
                    remaining = list(iterable)
                    return result, iter(remaining) if remaining else None

            gc.collect()
            return result, None

        # Convert to iterator once at the beginning
        itr = iter(list(output_files))
        counter = 0
        fragments = []
        # Each merge writes to a directory of its own: the fragments of an earlier attempt are not
        # mixed with the new ones, and not deleted, since they can be the inputs of this merge.
        fragments_dir = os.path.join(os.path.abspath(cachedir), f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}")
        while itr:
            result, itr = reduce_in_groups(itr, N_reduction)
            if counter==0 and itr is None:
                # Got full merge in one pass, no need to cache intermediate results
                return result
            else:
                # We are here because memory usage of "result" exceeded max_memory. Cache it on disk and start again.
                os.makedirs(fragments_dir, exist_ok=True)
                interm_output = f"{fragments_dir}/merge_{counter}.coffea"
                print(f"[green]Dumping intermediate result to {interm_output} since memory utilization of merged object exceeded {mem_threshold*100:.0f}% of {max_mem_gb:.1f} GB.[/]")
                save(result, interm_output)
                fragments.append(interm_output)
                if verbose: 
                    print(f"Intermediate output size on disk: {os.path.getsize(interm_output)/1024**3:.3f} GB")
                print()
                del result
                gc.collect()
                counter += 1

    raise MergeMemoryExceeded(fragments)

def process_failed(mark_failed, statusfile, job_dir, job_name, message="missing"):
    if mark_failed and statusfile and statusfile.endswith((".idle", ".running")):
        # The job is not finished: a .failed file would make check-jobs --resubmit start a second copy
        state = statusfile.rsplit(".", 1)[1]
        print(f"[yellow]Job {job_name} {message}, but it is still {state}: not marked failed[/]")
        return
    if mark_failed and statusfile:
        statusfilesuff = statusfile.split('/')[-1]
        os.system(f"mv {statusfile} {job_dir}/{job_name}.failed")
        print(f"[yellow]Job {job_name} {message}: {statusfilesuff} -> {job_name}.failed[/]")
    elif mark_failed:
        os.system(f"touch {job_dir}/{job_name}.failed")
        print(f"[yellow]Job {job_name} {message}: Created {job_name}.failed[/]")
    else:
        print(f"[red]Job {job_name} output is {message}[/]")

JOB_MARKERS = ("idle", "running", "done", "failed")


def has_job_markers(job_dir):
    """True if the jobs directory holds the status files written by the condor job script."""
    return any(glob(f"{job_dir}/*.{marker}") for marker in JOB_MARKERS)


def stale_job_output(job_dir, job_name, job, outputs, use_markers):
    """Why the outputs of a job cannot be merged although they exist, or None.

    An output found in the output directory may be left by an earlier submission: the job
    must be marked done, and its outputs must be newer than its fileset file.
    """
    if use_markers and not os.path.exists(f"{job_dir}/{job_name}.done"):
        status = [m for m in JOB_MARKERS if os.path.exists(f"{job_dir}/{job_name}.{m}")]
        return f"not from this submission: the job is not done (status: {', '.join(status) or 'none'})"
    fileset_file = job.get("fileset_file")
    if fileset_file and os.path.exists(fileset_file):
        if any(os.path.getmtime(out) < os.path.getmtime(fileset_file) for out in outputs):
            return f"older than the job's fileset {fileset_file}, so not from this submission"
    return None


def append_configs(c1, c2):
    """
    Merges config c2 into c1. Updates dicts, extends lists, 
    and fills None values in c1 with values from c2.
    """
    for attr, v1 in vars(c1).items():
        # Skip parameters as requested
        if attr == 'parameters': continue
        
        v2 = getattr(c2, attr, None)
        
        if isinstance(v1, dict) and isinstance(v2, dict):
            v1.update(v2)
        elif isinstance(v1, list) and isinstance(v2, list):
            v1.extend(v2)
        elif v1 is None and v2 is not None:
            setattr(c1, attr, v2)
            
    return c1

def warn_if_job_outputs(inputfiles):
    '''Warn when explicit input files look like the outputs of manual jobs, which should be
    merged with -jc: a merge by file list does not check that every job is done.'''
    job_outputs = [f for f in inputfiles if fnmatch(os.path.basename(f), "output_job_*.coffea")]
    if not job_outputs:
        return
    jobs_configs = sorted({os.path.dirname(c) for f in job_outputs
                           for c in glob(os.path.join(os.path.dirname(os.path.abspath(f)), "*", "jobs_config.yaml"))})
    jobs_dir = jobs_configs[0] if len(jobs_configs) == 1 else "<jobs dir>"
    print(f"[yellow]{len(job_outputs)} input file(s) are job outputs (output_job_*.coffea). Merge them with "
          f"[b]merge-outputs -jc {jobs_dir}[/b]: a merge by file list does not check that every job is done, "
          f"merges any older output that matches, and is postprocessed only with -cfg.[/]")

def merge_outputs(inputfiles, outputfile, jobs_config=None, force=False, replace=False, N_reduction=5, max_mem_gb=None, cache_dir=None, verbose=False, skip_check=False, mark_failed=False, configurator=None, skip_initial_events_check_datasets=None, exclude_samples=None, variables=None):
    '''Merge coffea output files. Raises MergeError if the merge cannot be done or is not finished.'''
    # Initialised so the "no inputs and no -jc" branch below can test it without
    # NameError (it is only assigned when a jobs_config is provided).
    job_config = None
    if replace and len(inputfiles) == 0:
        raise MergeError("--replace only works when merging explicit input files (not with -jc).")
    if jobs_config is not None:
        # check if the user provided the config file or the directory
        if not os.path.isfile(jobs_config):
            if os.path.isfile(f"{jobs_config}/jobs_config.yaml"):
                jobs_config = f"{jobs_config}/jobs_config.yaml"
            elif os.path.isfile(f"{jobs_config}/job/jobs_config.yaml"):
                jobs_config = f"{jobs_config}/job/jobs_config.yaml"

        # read the job configuration file
        print(f"Reading job configuration file {jobs_config}")
        job_config = load_jobs_config(jobs_config)
        if "split_by_category" in job_config:   # Ensure back compatibility
            split_by_category = job_config["split_by_category"]
            if split_by_category:
                print("Jobs were split by category, hence will merge per category.")
        else:
            split_by_category = False
        job_dir = f'{job_config["job_dir"]}'

    if outputfile is None:
        if jobs_config is None:
            raise MergeError("Need to specify outputfile (-o) if no job configuration (-jc) is specified!")
        else:
            outputfile = os.path.join(job_config['output_dir'], "output_merged.coffea")
            print(f"Setting {outputfile} as output file.")

    if os.path.exists(outputfile) and not force:
        raise MergeError(f"Output file {outputfile} already exists. Use -f to overwrite it.")
    
    if max_mem_gb is None:
        import psutil
        max_mem_gb = psutil.virtual_memory().available / 1024 ** 3
        print(f"Setting max memory usage to {max_mem_gb:.1f} GB. Output will be split into smaller chunks if memory usage exceeds {mem_threshold*100:.0f}%.")
        print("[b]If you still see OOM kills, set a lower max memory with -m.[/]")
                
    # quite different behaviour in case of just files merging, or in case of merging jobs
    ninput = len(inputfiles)
    if ninput > 0:       
        print(f"[blue]Merging files into {outputfile}[/]")
        warn_if_job_outputs(inputfiles)
        if ninput < 100:
            print(sorted(inputfiles))
        else:
            print(f"Found {ninput} output files.")

        if cache_dir is None:
            cache_dir = os.path.join(os.path.dirname(os.path.abspath(outputfile)), "merge_cache")

        if replace:
            if ninput < 2:
                raise MergeError("--replace needs a base file plus at least one incoming file.")
            base_file, incoming_files = inputfiles[0], list(inputfiles[1:])
            print(f"[blue]--replace: '{base_file}' is the base; {len(incoming_files)} "
                  f"incoming file(s) will replace overlapping datasets.[/]")
            type_checker = TypeChecker()
            try:
                incoming_out = merge_group_reduction(incoming_files, N_reduction=N_reduction, cachedir=cache_dir,
                                                     max_mem_gb=max_mem_gb, verbose=verbose, variables=variables,
                                                     type_checker=type_checker)
            except MergeMemoryExceeded as exc:
                print_how_to_finish(exc.fragments, outputfile, configurator, base_file=base_file, variables=variables, force=force)
                raise
            datasets_to_replace = get_datasets_in_output(incoming_out)
            base_out = filter_variables(load(base_file), variables)
            type_checker.check_or_raise(base_out, base_file)
            base_datasets = get_datasets_in_output(base_out)
            replaced = sorted(datasets_to_replace & base_datasets)
            added    = sorted(datasets_to_replace - base_datasets)
            print(f"Replacing {len(replaced)} dataset(s) already in base: {replaced}")
            if added:
                print(f"[yellow]{len(added)} incoming dataset(s) not in base (added): {added}[/]")
            remove_datasets_from_output(base_out, datasets_to_replace)
            total_out = accumulate([base_out, incoming_out])
            del base_out, incoming_out
        else:
            try:
                total_out =  merge_group_reduction(inputfiles, N_reduction=N_reduction, cachedir=cache_dir,
                                                   max_mem_gb=max_mem_gb, verbose=verbose, variables=variables)
            except MergeMemoryExceeded as exc:
                print_how_to_finish(exc.fragments, outputfile, configurator, variables=variables, force=force)
                raise

        # Explicit-file merges are NOT postprocessed by default: their inputs are
        # assumed to be already-postprocessed outputs (e.g. per-dataset merged
        # files). Postprocessing is only needed for raw job outputs, which are
        # handled by the -jc branch below. Pass -cfg explicitly to postprocess the
        # merged result with a given configurator.
        if configurator is not None:
            configurators = configurator.split(",")
            allconfigurators = None
            for cf in configurators:
                with open(cf, 'rb') as f:
                    thisconfigurator = cloudpickle.load(f)
                if allconfigurators is None:
                    allconfigurators = thisconfigurator
                else:
                    allconfigurators = append_configs(allconfigurators, thisconfigurator)

            print(f"Applying postprocessing...")
            total_out = allconfigurators.processor_instance.postprocess(total_out)

            # Skim outputs: check the number of initial events and write the skimmed
            # dataset definition, as the -jc branch does
            if getattr(allconfigurators, "save_skimmed_files", False):
                skim_definition = os.path.join(os.path.dirname(os.path.abspath(outputfile)), "skimmed_dataset_definition.json")
                print(f"[blue]Saving skimmed dataset definition to {skim_definition}[/]")
                save_skimed_dataset_definition(total_out, skim_definition,
                                               skip_initial_events_check_datasets=skip_initial_events_check_datasets)
        else:
            print("No configurator specified (-cfg); merging without postprocessing.")

        save(total_out, outputfile)
        print(f"[green]Output saved to {outputfile}")

    else:
        if job_config is None:
            raise MergeError("No input files provided nor job configuration file")
        jobs_list = job_config['jobs_list']
        exclude_datasets = None
        if exclude_samples:
            excl = set(exclude_samples)
            job_datasets = lambda job: set((job.get("filesets") or {}).keys())
            exclude_datasets = {name for job in jobs_list.values()
                                for name, ds in (job.get("filesets") or {}).items()
                                if ds["metadata"]["sample"] in excl}
            # A job is dropped only if every dataset it holds is excluded. A job that
            # also holds other samples (the boundary jobs of a uniform split) is kept,
            # and the excluded datasets are removed from its output when it is loaded.
            kept = {n: j for n, j in jobs_list.items()
                    if not job_datasets(j) or job_datasets(j) - exclude_datasets}
            mixed = [n for n, j in kept.items() if job_datasets(j) & exclude_datasets]
            print(f"[yellow]Excluding samples {sorted(excl)}: dropping {len(jobs_list) - len(kept)} of {len(jobs_list)} jobs.[/]")
            if mixed:
                print(f"[yellow]{len(mixed)} job(s) also hold other samples and are kept; the datasets of the "
                      f"excluded samples are removed from their outputs: {mixed}[/]")
            if not kept:
                raise MergeError("No jobs left after --exclude-samples.")
            jobs_list = kept
        alldone = True
        output_files = []
        output_files_by_category = {}

        # First check that the jobs are done
        nfailed = 0
        use_markers = has_job_markers(job_dir)
        split_job_outputs = {}
        with Progress() as progress:
            task_ = progress.add_task("[cyan]Checking output files from jobs...[/]", total=len(list(jobs_list.keys())))
            for job_name, job in jobs_list.items():
                # Check output
                statusfile = None
                if mark_failed:                    
                    statusfiles = [fl for fl in glob(f"{job_dir}/{job_name}.*") if not fl.endswith(".sub")]
                    if len(statusfiles) > 1:
                        print(f"[red]Multiple status files found for job {job_name}: {statusfiles}")
                    elif len(statusfiles) == 0:
                        print(f"[red]No status file found for job {job_name}!")
                    else:
                        statusfile = statusfiles[0]
                if split_by_category:
                    # Listing all files with glob is slow   
                    this_job_outputs = glob(job['output_file'].replace("job_","*job_"))
                    if len(this_job_outputs) == 0:                        
                        alldone = False
                        process_failed(mark_failed, statusfile, job_dir, job_name, message="missing")
                        nfailed += 1
                    elif (reason := stale_job_output(job_dir, job_name, job, this_job_outputs, use_markers)):
                        alldone = False
                        process_failed(mark_failed, statusfile, job_dir, job_name, message=reason)
                        nfailed += 1
                    else:
                        # checked below, once the category groups of all jobs are known
                        split_job_outputs[job_name] = (statusfile, this_job_outputs)
                else:
                    if not os.path.exists(job['output_file']):
                        alldone = False
                        process_failed(mark_failed, statusfile, job_dir, job_name, message="missing")
                        nfailed += 1
                    elif (size := os.path.getsize(job['output_file'])) < 10:                        
                        alldone = False
                        process_failed(mark_failed, statusfile, job_dir, job_name, message=f"corrupted (size is {size:.0f} bytes)")
                        nfailed += 1
                    elif (reason := stale_job_output(job_dir, job_name, job, [job['output_file']], use_markers)):
                        alldone = False
                        process_failed(mark_failed, statusfile, job_dir, job_name, message=reason)
                        nfailed += 1
                    else:
                        output_files.append(job['output_file'])
                progress.update(task_, advance=1)

        if split_by_category:
            # Every job writes one file per category group: a job that misses one (a copy that
            # failed) or has a corrupted one is incomplete, and none of its files is merged, so
            # that every group holds the events of the same jobs.
            category_of = lambda path: "category" + path.split("category")[1].split("_")[0]
            all_categories = {category_of(f) for _, outputs in split_job_outputs.values() for f in outputs}
            for job_name, (statusfile, this_job_outputs) in split_job_outputs.items():
                missing = sorted(all_categories - {category_of(f) for f in this_job_outputs})
                corrupted = sorted(category_of(f) for f in this_job_outputs if os.path.getsize(f) < 10)
                if missing or corrupted:
                    alldone = False
                    problems = ([f"missing {', '.join(missing)}"] if missing else []) + (
                        [f"corrupted {', '.join(corrupted)} (under 10 bytes)"] if corrupted else [])
                    process_failed(mark_failed, statusfile, job_dir, job_name, message="; ".join(problems))
                    nfailed += 1
                    continue
                output_files.extend(this_job_outputs)
                for this_job_output in this_job_outputs:
                    output_files_by_category.setdefault(category_of(this_job_output), []).append(this_job_output)

        if not alldone and not skip_check:
            raise MergeError(f"Not all jobs are done yet. {nfailed} jobs are incomplete. Use --skip-check to force merging.")
        if alldone:
            print(f"[green]All jobs are done[/]")
        elif skip_check:
            print(f"[yellow]All jobs are not done, but proceeding since --skip-check is True.[/]")

        noutput = len(output_files)
        if noutput < 100:
            print(output_files)
        else:
            print(f"Found {noutput} output files.")

        cloudpickle_config = job_config['config_pkl_total']
        with open(cloudpickle_config, 'rb') as f:
            configurator = cloudpickle.load(f)

        # The datasets of every job, but those of the excluded samples, must be processed in full
        datasets_expected = {name: dataset for job in job_config['jobs_list'].values()
                             for name, dataset in (job.get("filesets") or {}).items()
                             if dataset["metadata"]["sample"] not in set(exclude_samples or ())}
        event_problems = {}

        if split_by_category:
            output_file_bunches = list(output_files_by_category.values())
            suffs = list(output_files_by_category.keys())
        else:
            output_file_bunches = [output_files]
            suffs = [None]

        unfinished = []
        for this_output_files,suff in zip(output_file_bunches,suffs):
            # Output file will be renamed with suffix if this is category-split
            thisoutputfile = outputfile
            if suff:
                thisoutputfile = thisoutputfile.replace(".coffea",f"_{suff}.coffea")
            
            # Check if output exists, again because these might be category-split outputs
            if os.path.exists(thisoutputfile) and not force:
                print(f"[red]Output file {thisoutputfile} already exists. Use -f to overwrite it. Skipping.[/]")
                continue

            if suff:
                print(f"[green]Doing set: {suff}[/]")

            # Do larger files first, so that OOM kills happen early on rather than later
            this_output_files = sorted(this_output_files, key=os.path.getsize, reverse=True)

            print(f"Merging output...")
            if cache_dir is None:
                cache_dir = os.path.join(os.path.abspath(job_config['output_dir']), "merge_cache")
            if suff:
                cache_dir += f"_{suff}"
            try:
                total_output = merge_group_reduction(this_output_files, N_reduction=N_reduction, cachedir=cache_dir, max_mem_gb=max_mem_gb, verbose=verbose, variables=variables,
                                                     exclude_datasets=exclude_datasets)
            except MergeMemoryExceeded as exc:
                print_how_to_finish(exc.fragments, thisoutputfile, cloudpickle_config, variables=variables, force=force,
                                    save_skim=bool(configurator.save_skimmed_files))
                # The other categories may still fit
                unfinished.append(thisoutputfile)
                continue
            
            # Since it was jobs, there was no postprocessing
            # we do it now after merging all the output
            # Apply postprocessing
            print(f"Applying postprocessing...")
            total_output = configurator.processor_instance.postprocess(total_output)

            # In case of skimming jobs save the dataset definition (like in runner)
            if configurator.save_skimmed_files:
                print(f"[blue]Saving skimmed dataset definition[/]")
                save_skimed_dataset_definition(total_output, f"{job_config['output_dir']}/skimmed_dataset_definition.json",
                                               skip_initial_events_check_datasets=skip_initial_events_check_datasets)

            # Save the output            
            print(f"[green]Saving output to {thisoutputfile}...[/]")
            save(total_output, thisoutputfile)
            # Every category group holds the cutflow of all the events
            event_problems.update({problem[0]: problem for problem in compare_processed_events(total_output, datasets_expected)})

            del total_output

        if unfinished:
            raise MergeError(f"{len(unfinished)} of {len(output_file_bunches)} merged output(s) were not written because of the "
                             f"memory limit: {unfinished}. See above how to finish them.")
        print(f"[green]Done![/]")
        print(f"Now make plots with [yellow]make-plots -inp {job_config['output_dir']}[/]")
        error = report_processed_events(
            list(event_problems.values()), tolerated=True if skip_check else skip_initial_events_check_datasets,
            hint="The merged output is saved. Check the jobs' logs for skipped chunks ('Failed processing file'); "
                 "pass the datasets with --skip-initial-events-check if this is expected.")
        if error:
            raise MissingEventsError(error)

@click.command()
@click.argument(
    'inputfiles',
    required=False,
    type=str,
    nargs=-1,
)
@click.option(
    "-o",
    "--outputfile",
    required=False,
    type=str,
    help="Output file",
)
@click.option(
    "-jc",
    "--jobs-config",
    required=False,
    type=str,
    help="Job configuration file",
)
@click.option(
    "-cfg",
    "--configurator",
    required=False,
    type=str,
    default=None,
    help="Configurator files, for postprocessing *.coffea input files",
)
@click.option(
    "-n",
    "--reduction",
    required=False,
    type=int,
    default=5,
    help="Number of output files to accumulate at a time",
)
@click.option(
    "-m",
    "--max_mem_gb",
    required=False,
    type=float,
    help="Max memory (in GB) allotted to the accumulated result, after which it is dumped to disk. Use about one-fourth of available RAM, e.g. 8 for a 32GB RAM machine.",
)
@click.option(
    "-cd",
    "--cache_dir",
    required=False,
    type=str,
    default=None,
    help="Cache dir for intermediate dumps, if any",
)
@click.option(
    "-v",
    "--verbose",
    is_flag=True,
    help="Display memory consumed by objects",
)

# overwrite option
@click.option(
    "-f",
    "--force",
    is_flag=True,
    help="Overwrite output file if it exists",
)

@click.option(
    "--replace",
    is_flag=True,
    help="Treat the FIRST input file as a base: remove from it every dataset that "
         "also appears in the remaining input files, so the later files replace "
         "(instead of sum with) the base content. Use raw (un-postprocessed) outputs.",
)

@click.option(
    "-s",
    "--skip-check",
    is_flag=True,
    help="Skip checking if all jobs were complete",
)

@click.option(
    "--mark-failed",
    is_flag=True,
    help="Mark condor@lxplus job status as failed",
)

@click.option(
    "--skip-initial-events-check",
    "skip_initial_events_check_datasets",
    multiple=True,
    help="Dataset name(s) for which a mismatch between the initial events in the "
         "metadata and the cutflow is tolerated (warning instead of error). Useful "
         "when a corrupted input file had to be skipped. Repeatable.",
)

@click.option(
    "-es",
    "--exclude-samples",
    required=False,
    type=str,
    default=None,
    help="Samples to exclude from the merge (comma separated). Only with -jc: jobs "
         "that hold only these samples are skipped, and their datasets are removed "
         "from the outputs of jobs that also hold other samples.",
)

@click.option(
    "-var",
    "--variables",
    required=False,
    type=str,
    default=None,
    help="Keep only these histograms in output['variables'] (comma separated, glob patterns allowed, "
         "e.g. 'jet_pt*,nJets'). Filtering is done on each file at load time, to save memory.",
)

def main(inputfiles, outputfile, jobs_config, force, replace, reduction, max_mem_gb, cache_dir, verbose, skip_check, mark_failed, configurator, skip_initial_events_check_datasets, exclude_samples, variables):
    '''Merge coffea output files'''
    try:
        merge_outputs(inputfiles, outputfile, jobs_config, force, replace, reduction, max_mem_gb, cache_dir, verbose, skip_check, mark_failed, configurator, list(skip_initial_events_check_datasets),
                      exclude_samples=exclude_samples.split(",") if exclude_samples else None,
                      variables=variables.split(",") if variables else None)
    except MergeError as error:
        raise click.ClickException(str(error)) from error

if __name__ == "__main__":
    main()
