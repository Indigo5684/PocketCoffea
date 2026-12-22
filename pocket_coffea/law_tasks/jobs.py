"""Helpers of the law tasks that prepare PocketCoffea's batch jobs and run them
(`pocket_coffea.law_tasks.tasks.jobs`). They do not import law, so that they can be
tested without it."""

import contextlib
import datetime
import glob
import hashlib
import json
import math
import os
import re
import shutil
import socket
import subprocess
import tempfile
from pathlib import Path

# Written by PrepareJobs in its output directory while it prepares the jobs, and held by
# RunJobs while it submits and polls them: two law runs never prepare one directory at
# once, and a preparation never starts while another law run watches the jobs
LOCK_NAME = "jobs.lock"
# A job's output smaller than this is not a result: the job failed (law's resubmission
# then reruns it). The job script reports a failure through its flag files and exits 0,
# so the output is the only sure sign of success
MIN_OUTPUT_BYTES = 10
# periodic_hold_subcode of a job held for running past its wall-time limit
WALL_TIME_HOLD_SUBCODE = 4242
# PrepareJobs refuses more jobs than this unless --max-jobs is raised
MAX_JOBS = 10_000
# Memory that a site gives with each core: a job asking more is given (and charged)
# more cores than it requested. At lxplus the schedd sets RequestCpus to
# ceil(RequestMemory / 3072 MB) (measured, November 2026): the default 3GB is one core
MEMORY_PER_CORE_MB = {"lxplus": 3072}


def new_preparation_id():
    """A name for one preparation of the jobs, never given twice: the UTC time and six
    random hex digits ("20261218T101500Z-3fa9c1")."""
    now = datetime.datetime.now(datetime.timezone.utc)
    return f"{now:%Y%m%dT%H%M%SZ}-{os.urandom(3).hex()}"


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def size_in_mb(value):
    """A submit-file memory size ("3GB", "2000MB", "1536", 2048) in MB, as condor_submit
    reads it: 1024-based, a bare number in MB. None for None."""
    if value is None:
        return None
    match = re.fullmatch(r"\s*([0-9.]+)\s*([KMGT]?)B?\s*", str(value), re.IGNORECASE)
    if not match:
        raise ValueError(f"Not a memory size: {value!r}")
    powers = {"k": -1, "": 0, "m": 0, "g": 1, "t": 2}
    return math.ceil(float(match.group(1)) * 1024 ** powers[match.group(2).lower()])


def extra_cores_warning(site, memory, cores):
    """Why jobs asking ``memory`` and ``cores`` at ``site`` would be given more cores than
    they ask for (MEMORY_PER_CORE_MB), else None."""
    per_core = MEMORY_PER_CORE_MB.get(site)
    memory_mb = size_in_mb(memory)
    if not per_core or memory_mb is None:
        return None
    billed = -(-memory_mb // per_core)
    if billed <= int(cores or 1):
        return None
    return (
        f"The jobs ask for {memory} and {cores} core(s), which {site} gives (and counts "
        f"against your share) as {billed} cores, at about {per_core} MB a core. Ask for "
        f"less memory (mem-per-worker), at most {per_core * int(cores or 1)} MB, if the "
        "jobs do not need it."
    )


@contextlib.contextmanager
def directory_lock(directory, holder):
    """Hold `<directory>/jobs.lock` for the block. The file is created exclusively and
    names its holder (``holder``, the host and the process). The same process can hold
    it again inside the block (a law run that prepares the jobs and then submits them).

    :raises RuntimeError: when another process holds it, saying who and how to remove a
        stale lock
    """
    os.makedirs(directory, exist_ok=True)
    lock = os.path.join(os.path.abspath(directory), LOCK_NAME)
    try:
        handle = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        record = _read_json(lock)
        if record.get("host") == socket.gethostname() and record.get("pid") == os.getpid():
            yield
            return
        raise RuntimeError(_lock_holder_message(lock, record)) from None
    try:
        with os.fdopen(handle, "w") as stream:
            json.dump(
                {"task": holder, "host": socket.gethostname(), "pid": os.getpid(), "since": _now()},
                stream,
            )
        yield
    finally:
        os.unlink(lock)


def _lock_holder_message(lock, record):
    host, pid = record.get("host", "?"), record.get("pid")
    gone = ""
    if host == socket.gethostname() and isinstance(pid, int):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            gone = f" No process {pid} runs on this host now."
        except OSError:  # it runs, as another user
            pass
    return (
        f"{os.path.dirname(lock)} is in use by {record.get('task', 'a law task')} of process "
        f"{pid if pid is not None else '?'} on {host} since {record.get('since', '?')}: "
        f"wait for that law run to end.{gone} If it has ended (killed, or its node "
        f"rebooted), the lock is stale: delete {lock} and run again."
    )


def _read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def law_submitted_job_ids(directory):
    """The HTCondor ids ("123.0") of the jobs that law's HTCondor workflow submitted from
    ``directory`` (its `htcondor_jobs*.json` records)."""
    ids = set()
    for record in glob.glob(os.path.join(directory, "htcondor_jobs*.json")):
        for job in _read_json(record).get("jobs", {}).values():
            if isinstance(job, dict) and job.get("job_id"):
                ids.add(str(job["job_id"]))
    return sorted(ids)


def query_condor_queue(job_ids):
    """The jobs among ``job_ids`` that HTCondor still lists (idle, running or held).

    Kept apart so that tests can replace it.

    :return: the ids, or a string saying why the queue could not be read
    """
    if shutil.which("condor_q") is None:
        return "condor_q is not available here"
    clusters = sorted({job_id.split(".")[0] for job_id in job_ids})
    try:
        result = subprocess.run(
            ["condor_q", *clusters, "-af", "ClusterId", "ProcId"],
            capture_output=True, text=True, timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"condor_q failed: {error}"
    if result.returncode != 0:
        return f"condor_q failed: {result.stderr.strip() or result.returncode}"
    listed = {".".join(line.split()) for line in result.stdout.splitlines() if line.strip()}
    return sorted(listed & set(job_ids))


def refuse_queued_jobs(law_directory, query=None):
    """Refuse to prepare the jobs again while HTCondor still lists jobs that law submitted
    for the last preparation: they would go on running unwatched. Where the queue cannot
    be read, warn and go on: a late job writes into its own preparation's directory,
    which nothing reads any more.

    :raises RuntimeError: naming the jobs and how to remove them
    :return: a warning, or None
    """
    ids = law_submitted_job_ids(law_directory)
    if not ids:
        return None
    queued = (query or query_condor_queue)(ids)
    if isinstance(queued, str):
        return (
            f"Jobs were submitted for the last preparation and {queued}. Preparing again: "
            "remove any of them still queued (condor_rm), their outputs are not read."
        )
    if not queued:
        return None
    clusters = sorted({job.split(".")[0] for job in queued})
    shown = " ".join(clusters[:10]) + (" ..." if len(clusters) > 10 else "")
    raise RuntimeError(
        f"{len(queued)} HTCondor job(s) of the last preparation are still queued or running, "
        f"and the jobs are being prepared again: they would go on running unwatched. Wait for "
        f"them, or remove them with `condor_rm {shown}`, and run again. law's record of them is "
        f"in {law_directory}."
    )


def job_succeeded(output_file):
    """Whether a job left a real output: the file exists and has at least
    MIN_OUTPUT_BYTES."""
    try:
        return os.path.getsize(output_file) >= MIN_OUTPUT_BYTES
    except OSError:
        return False


def wall_time_lines(limit_s, site=None):
    """Submit lines that hold a job running longer than ``limit_s`` seconds in its current
    execution. RunJobs removes held jobs, so law sees it fail and resubmits it, within
    its --retries. At lxplus, `+MaxRuntime` asks for that time (plus five minutes) in
    place of the queue's. None or 0: no limit."""
    if not limit_s:
        return []
    limit_s = int(limit_s)
    hours = f"{limit_s / 3600:.2f}".rstrip("0").rstrip(".")
    lines = [
        ("periodic_hold", f"(JobStatus == 2) && ((time() - JobCurrentStartDate) > {limit_s})"),
        ("periodic_hold_reason", f'"Ran past its wall-time limit of {hours} h: law resubmits it"'),
        ("periodic_hold_subcode", WALL_TIME_HOLD_SUBCODE),
    ]
    if site == "lxplus":
        lines.append(("+MaxRuntime", limit_s + 300))
    return lines


def write_jobs_record(path, preparation, jobs, resources, dataset_keys=None, reused=None, sources=None):
    """Write the record RunJobs builds its branches from, atomically: one entry per
    `PreparedJob`, the preparation id, the jobs' resources, the datasets taken from an
    earlier preparation (``reused``, see reusable_datasets) and "outputs", every output
    file of the datasets, new and reused."""
    dataset_keys = dataset_keys or {}
    reused = reused or {}
    entries = [
        {
            "index": job.index,
            "script": job.script,
            "arguments": list(job.arguments),
            "input_files": list(job.input_files),
            "output_file": job.output_file,
            "chunksize": job.chunksize,
            "datasets": sorted(job.fileset),
            "dataset_keys": {d: dataset_keys[d] for d in sorted(job.fileset) if d in dataset_keys},
        }
        for job in jobs
    ]
    record = {
        "preparation": preparation,
        "sources": sources,
        "resources": resources,
        "jobs": entries,
        "reused": reused,
        "outputs": [job["output_file"] for job in entries]
        + [output for dataset in sorted(reused) for output in reused[dataset]["outputs"]],
    }
    partial = f"{path}.{os.getpid()}.tmp"
    with open(partial, "w") as f:
        json.dump(record, f, indent=1)
    os.replace(partial, path)
    return record


def run_prepared_job(job, scratch, run=subprocess.run):
    """Run one prepared job as HTCondor would: its input files copied into ``scratch``, its
    script started there with its arguments. Returns the script's exit status, which
    does not tell whether the job succeeded (job_succeeded does)."""
    for path in job["input_files"]:
        shutil.copy(path, os.path.join(scratch, os.path.basename(path)))
    environment = {**os.environ, "_CONDOR_SCRATCH_DIR": str(scratch)}
    script = os.path.join(scratch, os.path.basename(job["script"]))
    return run(["bash", script, *job["arguments"]], cwd=scratch, env=environment).returncode


def remove_flag_files(jobs_dir, index):
    """Remove the flag files that an earlier attempt of job ``index`` left (the job script
    only adds them)."""
    for flag in ("idle", "running", "done", "failed", "timeout"):
        with contextlib.suppress(FileNotFoundError):
            os.unlink(os.path.join(jobs_dir, f"job_{index}.{flag}"))


def copy_proxy(destination):
    """Copy the grid proxy of this session to ``destination``, readable by the user alone,
    where the jobs read it (`PreparedJob.input_files`). Nothing to do when it is there."""
    from pocket_coffea.utils.network import get_proxy_path

    source = get_proxy_path()
    if os.path.abspath(source) == os.path.abspath(destination):
        return
    partial = f"{destination}.{os.getpid()}.tmp"
    handle = os.open(partial, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(handle, "wb") as out, open(source, "rb") as src:
        shutil.copyfileobj(src, out)
    os.replace(partial, destination)


def logical_file_name(path):
    """The part of a file's URL from /store/ on, the same at every site; the whole URL
    when it has none."""
    index = path.find("/store/")
    return path[index:] if index >= 0 else path


def _without_object_ids(value):
    """A config.json entry without the `f_hash` and `id` of its cut functions, which come
    from object identities and change from one process to the next, and without the files
    the code is in (code_fingerprint has the code itself)."""
    if isinstance(value, dict):
        return {k: _without_object_ids(v) for k, v in value.items()
                if k not in ("f_hash", "id", "src_file", "srcfile")}
    if isinstance(value, list):
        return [_without_object_ids(v) for v in value]
    return value


def setup_fingerprint(saved_dir, config):
    """A hash of how the datasets are processed: the files `Configurator.save_config` wrote
    in ``saved_dir`` (config.json without its datasets, parameters_dump.yaml) and the code
    the configuration ``config`` uses (code_fingerprint). The config file itself is not in
    it, so editing its list of datasets, or its comments, changes no dataset's key."""
    digest = hashlib.sha256()
    with open(os.path.join(saved_dir, "config.json")) as f:
        config_json = json.load(f)
    config_json.pop("datasets", None)
    digest.update(json.dumps(_without_object_ids(config_json), sort_keys=True).encode())
    # its contents only: the dump's path holds the preparation
    digest.update(b"\0")
    dump = os.path.join(saved_dir, "parameters_dump.yaml")
    if os.path.isfile(dump):
        with open(dump, "rb") as f:
            digest.update(f.read())
    digest.update(b"\0" + code_fingerprint(config).encode())
    return digest.hexdigest()


# The parts of a Configurator that hold the code run on the events
CODE_ATTRIBUTES = (
    "workflow", "workflow_options", "skim", "preselections", "categories",
    "weights_classes", "calibrators", "variables", "columns",
)
# How far code_fingerprint follows the functions a function calls
CODE_DEPTH = 6
_SIMPLE = (bool, int, float, str, bytes, type(None))


def _is_simple(value):
    if isinstance(value, _SIMPLE):
        return True
    if isinstance(value, (tuple, list, frozenset, set)):
        return all(_is_simple(v) for v in value)
    if isinstance(value, dict):
        return all(_is_simple(k) and _is_simple(v) for k, v in value.items())
    return False


def _stable_repr(value):
    """repr of a simple value, with sets in a fixed order (their own order changes between
    Python processes for strings)."""
    if isinstance(value, (set, frozenset)):
        return "{" + ", ".join(sorted(_stable_repr(v) for v in value)) + "}"
    if isinstance(value, (list, tuple)):
        return type(value).__name__ + "(" + ", ".join(_stable_repr(v) for v in value) + ")"
    if isinstance(value, dict):
        return "{" + ", ".join(sorted(f"{_stable_repr(k)}: {_stable_repr(v)}" for k, v in value.items())) + "}"
    return repr(value)


def _followed(obj):
    """Whether code_fingerprint looks into ``obj``'s code: the analysis's and PocketCoffea's,
    not that of installed libraries (numpy, awkward, coffea) or of Python itself."""
    import inspect
    import sysconfig
    import types

    module = getattr(obj, "__module__", None) or ""
    if module.split(".")[0] == "pocket_coffea":
        return True
    if module in ("builtins", "abc", "typing") or module.split(".")[0] in ("dataclasses", "functools", "enum"):
        return False
    try:
        path = inspect.getsourcefile(obj) or inspect.getfile(obj)
    except (TypeError, OSError):
        # Python code made at run time (cloudpickle, a REPL): look at it; compiled
        # objects of libraries (numpy's ufuncs) have no code to look at
        return isinstance(obj, (types.FunctionType, type))
    libraries = {sysconfig.get_paths()[k] for k in ("stdlib", "platstdlib", "purelib", "platlib")}
    return not any(os.path.abspath(path).startswith(os.path.abspath(lib) + os.sep) for lib in libraries)


def _source_digest(obj):
    """A hash of ``obj``'s source by its syntax tree (comments and formatting do not count),
    or of its compiled code where the source is not available."""
    import ast
    import inspect
    import textwrap

    try:
        tree = ast.parse(textwrap.dedent(inspect.getsource(obj)))
        text = ast.dump(tree)
    except (OSError, TypeError, SyntaxError, IndentationError):
        code = getattr(obj, "__code__", None)
        text = repr(_code_parts(code)) if code is not None else repr(obj)
    return hashlib.sha256(text.encode()).hexdigest()


def _code_parts(code):
    return (
        code.co_code,
        code.co_names,
        tuple(_code_parts(c) if hasattr(c, "co_code") else repr(c) for c in code.co_consts),
    )


def _code_names(code):
    names = set(code.co_names)
    for const in code.co_consts:
        if hasattr(const, "co_names"):
            names |= _code_names(const)
    return names


def code_fingerprint(config):
    """A hash of the code a configuration runs on the events: every function and class
    that its skim, preselections, categories, weights, calibrators, workflow, variables and
    columns reference, by their source's syntax tree, with the simple values they close
    over, take as defaults or read from their module (a PT_CUT = 25 constant), and the
    functions and classes these call or derive from, followed into the analysis's code and
    PocketCoffea's (not into installed libraries). Where an object is defined does not
    count, so the config file's other contents (its list of datasets) are not in it."""
    import types

    entries, seen = set(), set()

    def visit(obj, depth):
        if id(obj) in seen or depth > CODE_DEPTH:
            return
        if isinstance(obj, (types.ModuleType,)) or _is_simple(obj):
            return
        seen.add(id(obj))
        if isinstance(obj, (staticmethod, classmethod)):
            visit(obj.__func__, depth)
        elif isinstance(obj, types.MethodType):
            visit(obj.__func__, depth)
        elif isinstance(obj, types.FunctionType):
            if not _followed(obj):
                return
            name = f"{obj.__module__}.{obj.__qualname__}"
            extra = []
            for cell in obj.__closure__ or ():
                try:
                    value = cell.cell_contents
                except ValueError:
                    continue
                extra.append(_stable_repr(value) if _is_simple(value) else type(value).__name__)
                visit(value, depth + 1)
            for value in [*(obj.__defaults__ or ()), *(obj.__kwdefaults__ or {}).values()]:
                extra.append(_stable_repr(value) if _is_simple(value) else type(value).__name__)
                visit(value, depth + 1)
            for global_name in sorted(_code_names(obj.__code__)):
                if global_name in obj.__globals__:
                    value = obj.__globals__[global_name]
                    if _is_simple(value):
                        extra.append(f"{global_name}={_stable_repr(value)}")
                    else:
                        visit(value, depth + 1)
            entries.add((name, _source_digest(obj), tuple(extra)))
        elif isinstance(obj, type):
            if not _followed(obj):
                return
            entries.add((f"{obj.__module__}.{obj.__qualname__}", _source_digest(obj), ()))
            for base in obj.__mro__[1:]:
                visit(base, depth + 1)
            for value in vars(obj).values():
                visit(value, depth + 1)
        elif isinstance(obj, dict):
            for key in sorted(obj, key=repr):
                visit(obj[key], depth)
        elif isinstance(obj, (list, tuple, set, frozenset)):
            for value in obj:
                visit(value, depth)
        elif hasattr(obj, "__dict__") and _followed(type(obj)):
            visit(type(obj), depth + 1)
            for key in sorted(vars(obj)):
                visit(vars(obj)[key], depth)

    for attribute in CODE_ATTRIBUTES:
        visit(getattr(config, attribute, None), 0)
    digest = hashlib.sha256()
    for name, source, extra in sorted(entries):
        digest.update(f"{name} {source} {extra}\n".encode())
    return digest.hexdigest()


def dataset_key(fileset, fingerprint):
    """The key of one dataset of a fileset ({"files": [...], "metadata": {...}}): a hash of
    its files' logical names, its metadata and the processing (setup_fingerprint). Two
    preparations that give a dataset the same key give it the same output."""
    content = {
        "files": sorted(logical_file_name(path) for path in fileset["files"]),
        "metadata": fileset.get("metadata", {}),
        "setup": fingerprint,
    }
    return hashlib.sha256(json.dumps(content, sort_keys=True, default=str).encode()).hexdigest()[:16]


def reusable_datasets(preparations_dir, keys, exclude=()):
    """The datasets of ``keys`` ({dataset: key}) that an earlier preparation already
    processed with the same key: every job of that preparation holding the dataset holds
    only it, has the same key and left its output. A job mixing datasets is never reused,
    as its output holds the other datasets too.

    :return: {dataset: {"key", "preparation", "outputs"}}, from the latest preparation
        that has it
    """
    found = {}
    records = sorted(glob.glob(os.path.join(preparations_dir, "*", "jobs.json")), reverse=True)
    for path in records:
        record = _read_json(path)
        if record.get("preparation") in exclude:
            continue
        by_dataset = {}
        for job in record.get("jobs", []):
            for dataset in job.get("datasets", []):
                by_dataset.setdefault(dataset, []).append(job)
        for dataset, jobs in by_dataset.items():
            if dataset in found or dataset not in keys:
                continue
            if all(
                job["datasets"] == [dataset]
                and job.get("dataset_keys", {}).get(dataset) == keys[dataset]
                and job_succeeded(job["output_file"])
                for job in jobs
            ):
                found[dataset] = {
                    "key": keys[dataset],
                    "preparation": record["preparation"],
                    "outputs": [job["output_file"] for job in jobs],
                }
    return found


# The most a directory sent to the jobs (make_bundle) may hold: a config directory with
# outputs in it would otherwise be sent to every job
MAX_BUNDLE_BYTES = 200 * 1024**2
# Set by the bootstrap on a worker that got the jobs' files by transfer: where they are
TRANSFERRED_JOBS_ENV = "POCKET_COFFEA_LAW_JOBS"


def bundle_files(directory):
    """The files of ``directory`` to send to the jobs, relative and sorted: the files git
    tracks, as they are now, when it is in a git checkout; else every file but hidden
    ones and __pycache__."""
    directory = os.path.abspath(directory)
    try:
        listed = subprocess.run(
            ["git", "-C", directory, "ls-files", "-z", "--cached", "."],
            capture_output=True, text=True, check=True,
        ).stdout
        names = [name for name in listed.split("\0") if name]
    except (OSError, subprocess.CalledProcessError):
        names = None
    if not names:
        names = []
        for root, dirs, files in os.walk(directory):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d != "__pycache__"]
            names += [
                os.path.relpath(os.path.join(root, f), directory)
                for f in files if not f.startswith(".") and not f.endswith(".pyc")
            ]
    return sorted(n for n in set(names) if os.path.isfile(os.path.join(directory, n)))


def make_bundle(directory, store_dir, max_bytes=MAX_BUNDLE_BYTES):
    """A tarball of the files of ``directory`` (bundle_files), under the directory's name,
    in ``store_dir``, named by a checksum of their names and contents: the same files
    give the same bundle, made once. Readable by the user alone.

    :raises ValueError: when the files take more than ``max_bytes``
    :return: the bundle's path
    """
    import tarfile

    directory = os.path.abspath(directory)
    names = bundle_files(directory)
    size = sum(os.path.getsize(os.path.join(directory, n)) for n in names)
    if size > max_bytes:
        raise ValueError(
            f"{directory} holds {size / 1024**2:.0f} MB to send to every job, more than "
            f"{max_bytes / 1024**2:.0f} MB: keep outputs out of it, or track only the code with git."
        )
    digest = hashlib.sha256()
    for name in names:
        digest.update(name.encode() + b"\0")
        with open(os.path.join(directory, name), "rb") as f:
            digest.update(f.read())
    base = os.path.basename(directory)
    target = os.path.join(store_dir, f"{base}.{digest.hexdigest()[:16]}.tgz")
    if os.path.exists(target):
        return target
    os.makedirs(store_dir, exist_ok=True)
    handle, partial = tempfile.mkstemp(dir=store_dir, prefix=f".{base}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as out, tarfile.open(fileobj=out, mode="w:gz") as tar:
            for name in names:
                tar.add(os.path.join(directory, name), arcname=os.path.join(base, name), recursive=False)
        os.replace(partial, target)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(partial)
        raise
    return target


def make_jobs_bundle(record, record_path, destination):
    """A tarball of what the jobs of a preparation read (their input files but the grid
    proxy, which HTCondor sends, and the jobs record), under jobs/, at ``destination``;
    made once."""
    import tarfile

    if os.path.exists(destination):
        return destination
    proxy = record["resources"].get("proxy")
    paths = {record_path: "jobs/jobs.json"}
    for job in record["jobs"]:
        for path in job["input_files"]:
            if path != proxy:
                paths[path] = f"jobs/{os.path.basename(path)}"
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    partial = f"{destination}.{os.getpid()}.tmp"
    with tarfile.open(partial, "w:gz") as tar:
        for path, name in sorted(paths.items(), key=lambda item: item[1]):
            tar.add(path, arcname=name, recursive=False)
    os.chmod(partial, 0o600)
    os.replace(partial, destination)
    return destination


def localize_job_script(text, jobs_dir, output_dir, eos_prefix, local_jobs_dir, local_output_dir, proxy=None):
    """The job script of a prepared job made to run where the store is not seen: its jobs
    directory (flag files) and its output directory (also as an EOS URL with
    ``eos_prefix``) become local directories, and the grid proxy the one HTCondor gave the
    job (``proxy``)."""
    replacements = []
    if eos_prefix and output_dir.startswith("/eos/"):
        replacements.append((eos_prefix + output_dir, local_output_dir))
    replacements += [(output_dir, local_output_dir), (jobs_dir, local_jobs_dir)]
    for old, new in replacements:
        text = text.replace(old, new)
    if proxy:
        text = re.sub(r"export X509_USER_PROXY=\S+", f"export X509_USER_PROXY={proxy}", text)
    return text


# Merging the jobs' outputs (Merge)

MERGE_RECORD = "merge.json"


def merge_job_outputs(paths, cache_dir, max_mem_gb=None):
    """Accumulate the jobs' outputs with merge-outputs' own reduction, largest first, so
    that a memory problem shows early. merge-outputs exits when the merged output does not
    fit in ``max_mem_gb`` and leaves partial merges in ``cache_dir``: that becomes an
    error here, which names them."""
    import psutil

    from pocket_coffea.scripts import merge_outputs

    if not max_mem_gb:
        max_mem_gb = psutil.virtual_memory().available / 1024**3
    paths = sorted(paths, key=os.path.getsize, reverse=True)
    # merge-outputs stops with exit() here, or (in newer versions) raises MergeMemoryExceeded
    stopped = (SystemExit, *[e for e in [getattr(merge_outputs, "MergeMemoryExceeded", None)] if e])
    try:
        return merge_outputs.merge_group_reduction(paths, cachedir=str(cache_dir), max_mem_gb=max_mem_gb)
    except stopped:
        fragments = sorted(glob.glob(os.path.join(str(cache_dir), "**", "*.coffea"), recursive=True))
        raise RuntimeError(
            f"The merged output does not fit in {max_mem_gb:.1f} GB of memory: merge-outputs "
            f"left {len(fragments)} partial merges under {cache_dir}. Run Merge again with a higher "
            "--max-mem-gb, or merge them on a machine with more memory with `merge-outputs "
            "<the partial merges> -o <output> -cfg <the preparation's configurator.pkl>`."
        ) from None


def _is_mc(metadata):
    return str(metadata.get("isMC", True)).lower() in ("true", "1")


def read_in_part(output, filesets):
    """The datasets of ``filesets`` whose events were not all read: {dataset: {"read",
    "expected", "isMC"}}, from the output's cutflow["initial"] and the metadata's
    nevents (a dataset absent from the output was read 0 times)."""
    initial = output.get("cutflow", {}).get("initial", {})
    partial = {}
    for name, fileset in filesets.items():
        metadata = fileset.get("metadata", {})
        if "nevents" not in metadata:
            continue
        expected, read = int(metadata["nevents"]), int(initial.get(name, 0))
        if read != expected:
            partial[name] = {"read": read, "expected": expected, "isMC": _is_mc(metadata)}
    return partial


def merge_id(paths):
    """A short id of the files merged (paths, sizes, modification times), for the tasks
    after Merge to tell when it merged something else."""
    digest = hashlib.sha256()
    for path in sorted(paths):
        stat = os.stat(path)
        digest.update(f"{path}\0{stat.st_size}\0{stat.st_mtime_ns}\n".encode())
    return digest.hexdigest()[:16]


# Measuring how fast a configuration runs (Profile)

PROFILE_REPORT = "profile.json"
# The memory request over the largest peak measured: a profile reads a few chunks of one
# file, a job many chunks of many files. A judgment, not a measurement: compare with the
# jobs' own peaks (HTCondor's MemoryUsage) afterwards
MEMORY_MARGIN = 1.5
# HTCondor's quantum of RequestMemory, in MB
MEMORY_QUANTUM_MB = 128


def reset_peak_memory():
    """Reset this process's peak resident memory (Linux: /proc/self/clear_refs), so the
    next peak_memory_mb() is the peak since now. False where it cannot be reset."""
    try:
        with open("/proc/self/clear_refs", "w") as f:
            f.write("5")
        return True
    except OSError:
        return False


def peak_memory_mb():
    """This process's peak resident memory in MB (VmHWM), or None where unknown."""
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmHWM:"):
                    return int(line.split()[1]) / 1024
    except OSError:
        pass
    return None


def round_events(events):
    """Events per job, rounded down to two significant digits (4_512_345 -> 4_500_000)."""
    events = int(events)
    if events < 100:
        return max(events, 1)
    step = 10 ** (len(str(events)) - 2)
    return events // step * step


def job_size_suggestion(measures, target_hours, memory_margin=MEMORY_MARGIN):
    """From ``measures`` ({dataset: {"sample", "events", "seconds", "peak_mb"}}), the run
    options that make a job last ``target_hours``: max-events-per-job per sample (its
    slowest dataset; "default": the slowest sample) and mem-per-worker (the largest peak
    times ``memory_margin``, rounded up to MEMORY_QUANTUM_MB). Datasets of which no event
    was read are left out."""
    rates = {}
    for measure in measures.values():
        if measure["events"] > 0 and measure["seconds"] > 0:
            rate = measure["events"] / measure["seconds"]
            sample = measure["sample"]
            rates[sample] = min(rate, rates.get(sample, rate))
    suggestion = {}
    if rates:
        seconds = target_hours * 3600
        per_sample = {sample: round_events(rate * seconds) for sample, rate in sorted(rates.items())}
        suggestion["max-events-per-job"] = {"default": min(per_sample.values()), **per_sample}
    peaks = [m["peak_mb"] for m in measures.values() if m.get("peak_mb")]
    if peaks:
        memory = math.ceil(max(peaks) * memory_margin / MEMORY_QUANTUM_MB) * MEMORY_QUANTUM_MB
        suggestion["mem-per-worker"] = f"{memory}MB"
    return suggestion


# Where the time goes (Profile --parts): the cumulative time of the steps of
# BaseProcessorABC.process, by the names of its methods (and of
# CalibratorsManager.calibrate), in the analysis's code and PocketCoffea's (installed
# libraries' functions of the same name do not count). NanoEvents reads a branch when a
# step first uses it, so each step's time includes reading what it touches first.
PROFILE_STATS = "profile.prof"
PARTS = {
    "metadata and skim": ("load_metadata", "load_metadata_extra", "process_extra_before_skim",
                          "skim_events", "skip_existing_skimmed_chunk"),
    "calibrations": ("calibrate",),
    "objects and variables": ("process_extra_after_skim", "initialize_calibrators",
                              "process_extra_after_calibrators", "apply_object_preselection",
                              "count_objects", "define_common_variables_before_presel",
                              "process_extra_before_presel", "define_common_variables_after_presel",
                              "process_extra_after_presel"),
    "preselection and categories": ("get_preselection_mask", "apply_preselections", "define_categories"),
    "weights": ("define_weights", "compute_weights", "compute_weights_extra"),
    "histograms": ("define_custom_axes_extra", "define_histograms", "define_histograms_extra",
                   "fill_histograms", "fill_histograms_extra"),
    "columns": ("define_column_accumulators", "define_column_accumulators_extra",
                "fill_column_accumulators", "fill_column_accumulators_extra"),
    "skim export": ("export_skimmed_chunk",),
    "counting events": ("count_events",),
}
REST = "rest of process()"
OUTSIDE = "outside process() (opening the files, merging the chunks' outputs)"
TOP_FUNCTIONS = 15


def _own_code(path):
    """Whether a profiled function's file is the analysis's or PocketCoffea's, not an
    installed library's or Python's."""
    path = path.replace("\\", "/")
    return "pocket_coffea/" in path or not ("-packages/" in path or path.startswith("~") or "/lib/python" in path)


def time_by_part(stats, total):
    """Seconds per PARTS entry, from the cumulative times in ``stats`` (pstats.Stats) of
    the functions of each step, in the analysis's code and PocketCoffea's (a name found
    in several of them counts once, with its largest time: an override calling super()
    is nested in itself); the rest of BaseProcessorABC.process, and of ``total`` (the
    seconds of the whole processing) the time outside it."""
    largest = {}
    for (path, _, name), (_, _, _, cumulative, _) in stats.stats.items():
        if _own_code(path):
            largest[name] = max(cumulative, largest.get(name, 0.0))
    parts = {part: sum(largest.get(name, 0.0) for name in names) for part, names in PARTS.items()}
    process = largest.get("process", 0.0)
    parts[REST] = max(process - sum(parts.values()), 0.0)
    parts[OUTSIDE] = max(total - process, 0.0)
    return {part: round(seconds, 3) for part, seconds in parts.items()}


def top_functions(stats, count=TOP_FUNCTIONS):
    """The ``count`` functions of ``stats`` with the most cumulative time."""
    ranked = sorted(stats.stats.items(), key=lambda item: -item[1][3])[:count]
    return [
        {"function": f"{path}:{line}({name})", "cumulative_s": round(cumulative, 3),
         "own_s": round(own, 3), "calls": calls}
        for (path, line, name), (_, calls, own, cumulative, _) in ranked
    ]


def directory_bytes(path):
    """Bytes of the files under ``path`` (0 if it does not exist)."""
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            with contextlib.suppress(OSError):
                total += os.path.getsize(os.path.join(root, name))
    return total


# Space where the jobs write (PrepareJobs): the store, for the jobs' inputs and outputs,
# and the skim folder

def human_bytes(value):
    value = float(value)
    for unit in ("B", "kB", "MB", "GB", "TB"):
        if abs(value) < 1000 or unit == "PB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1000
    return f"{value:.1f} PB"


def eos_location(location):
    """(MGM URL, path) of an EOS location (an xrootd URL, or a /eos/<instance>/ path of
    the FUSE mount, as at CERN), else None."""
    if location.startswith("root://"):
        host, _, path = location[len("root://"):].partition("/")
        path = "/" + path.lstrip("/")
        return (f"root://{host}", path) if path.startswith("/eos/") else None
    parts = location.split("/")
    if location.startswith("/eos/") and len(parts) > 2 and parts[2]:
        instance = parts[2].split("-")[0]  # /eos/home-n/... is eoshome-n's, which eosuser serves
        instance = "user" if instance == "home" else instance
        return f"root://eos{instance}.cern.ch", location
    return None


def _command(args):
    """The output of a command that reports space, or None when it is missing or fails."""
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def eos_quota(mgm, path):
    """(free, total) logical bytes of the EOS quota node of ``path``: from ``eos quota
    -m``, else (the PocketCoffea image has no eos command) from XRootD's space query,
    which EOS answers for group areas (/eos/cms/store/user) but not for user homes;
    None when neither tells."""
    out = _command(["eos", mgm, "quota", "-m", path]) or ""
    for line in out.splitlines():
        fields = dict(item.split("=", 1) for item in line.split() if "=" in item)
        if fields.get("quota") == "node" and "maxlogicalbytes" in fields:
            total, used = int(fields["maxlogicalbytes"]), int(fields["usedlogicalbytes"])
            return max(total - used, 0), total
    fields = dict(item.split("=", 1) for item in (_xrootd_space(mgm, path) or "").split("&") if "=" in item)
    try:
        total, free = int(fields["oss.space"]), int(fields["oss.free"])
    except (KeyError, ValueError):
        return None
    return (free, total) if total > 0 else None


def _xrootd_space(mgm, path):
    """XRootD's answer to a space query on ``path`` ("oss.space=...&oss.free=..."), or
    None."""
    try:
        from XRootD import client
        from XRootD.client.flags import QueryCode
    except ImportError:
        return None
    try:
        status, response = client.FileSystem(mgm).query(QueryCode.SPACE, path, timeout=60)
    except Exception:
        return None
    if not status.ok or not response:
        return None
    return response.decode(errors="replace").rstrip("\0") if isinstance(response, bytes) else str(response)


def afs_quota(path):
    """(free, total) bytes of the AFS volume of ``path`` (``fs listquota``, in kB), or
    None."""
    out = _command(["fs", "listquota", path]) or ""
    lines = out.splitlines()
    if len(lines) < 2:
        return None
    fields = lines[1].split()
    try:
        quota, used = int(fields[1]) * 1024, int(fields[2]) * 1024
    except (IndexError, ValueError):
        return None
    return max(quota - used, 0), quota


def free_space(location):
    """(free bytes, total bytes, what was measured) where ``location`` is, or None when
    it cannot be told: the EOS quota for an EOS path or URL, the AFS quota for an AFS
    path (the disk's figures there are the whole cell's), the disk's otherwise."""
    eos = eos_location(location)
    if eos:
        found = eos_quota(*eos)
        return (*found, "EOS quota") if found else None
    if "://" in location:
        return None
    path = os.path.abspath(location)
    while not os.path.exists(path) and path != os.path.dirname(path):
        path = os.path.dirname(path)
    if os.path.realpath(path).startswith("/afs/"):
        found = afs_quota(path)
        return (*found, "AFS quota") if found else None
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    return usage.free, usage.total, "disk"


def earlier_output_bytes(preparations_dir, exclude=()):
    """The mean size of the job outputs of earlier preparations (None if there is none)."""
    sizes = []
    for path in glob.glob(os.path.join(preparations_dir, "*", "output", "output_job_*.coffea")):
        if Path(path).parts[-3] not in exclude:
            with contextlib.suppress(OSError):
                sizes.append(os.path.getsize(path))
    return sum(sizes) / len(sizes) if sizes else None


def skim_bytes_per_event(profile_dir):
    """{dataset: bytes of skim per event read} from the Profile reports in
    ``profile_dir`` (profile*.json, the latest report of a dataset counts)."""
    rates = {}
    for path in sorted(glob.glob(os.path.join(profile_dir, "profile*.json")), key=os.path.getmtime):
        report = _read_json(path) or {}
        for name, measure in report.get("datasets", {}).items():
            if measure.get("skim_bytes_per_event") is not None:
                rates[name] = measure["skim_bytes_per_event"]
    return rates


def skim_estimate(filesets, rates):
    """(bytes, datasets estimated) of the skims of ``filesets``: each dataset's events
    (its metadata's nevents) times its own measured bytes per event, else the mean of
    the measured datasets of its kind (simulation or data). None when nothing of its
    kind was measured."""
    by_kind = {}
    for name, rate in rates.items():
        if name in filesets:
            by_kind.setdefault(_is_mc(filesets[name]["metadata"]), []).append(rate)
    total, estimated = 0.0, 0
    for name, fileset in filesets.items():
        metadata = fileset.get("metadata", {})
        kind = by_kind.get(_is_mc(metadata))
        rate = rates.get(name, sum(kind) / len(kind) if kind else None)
        if rate is None:
            continue
        total += rate * int(metadata.get("nevents") or 0)
        estimated += 1
    return (total, estimated) if estimated else None


def space_report(what, location, need, how):
    """(info line, warning or None) on whether ``need`` bytes (``how``: where the figure
    comes from; None when it is unknown) fit in ``location``."""
    space = free_space(location)
    there = (f"{human_bytes(space[0])} free of {human_bytes(space[1])} ({space[2]})"
             if space else "free space unknown")
    if need is None:
        return f"{what} go to {location}: {there}; their size is not known ({how}).", None
    line = f"{what} go to {location}: about {human_bytes(need)} ({how}); {there}."
    if space and need > space[0]:
        return line, (
            f"{what} may not fit in {location}: about {human_bytes(need)} ({how}), "
            f"{human_bytes(space[0])} free ({space[2]}). Free some space, or write elsewhere."
        )
    return line, None


# Merging the skimmed chunks (HaddSkims)

HADD_RECORD = "hadd.done.json"
HADD_DEFINITION = "skimmed_dataset_definition_hadd.json"


def hadd_groups(hadd_json):
    """The groups of hadd-skimmed-files' hadd.json: [{"dataset", "output", "inputs",
    "expected"}], expected the sum of the inputs' skimmed events."""
    groups = []
    for dataset, conf in sorted(hadd_json.items()):
        for output, inputs in conf["files"].items():
            groups.append({
                "dataset": dataset,
                "output": output,
                "inputs": list(inputs),
                "expected": conf.get("nevents_per_outfile", {}).get(output),
            })
    return groups


def check_hadd_output(group):
    """(status, message) of a group's output: hadd-skimmed-files' own check (exists, an
    Events tree, the expected entries; with uproot where ROOT is missing)."""
    from pocket_coffea.scripts.hadd_skimmed_files import _check_output_file

    _, status, message, _ = _check_output_file((group["output"], group["expected"], False))
    return status, message


def write_hadd_round(work_dir, groups, number, flavour, batch_name):
    """The submit file of one round of hadd jobs, for ``groups`` only, and the hadd.json
    subset it reads: hadd-skimmed-files' per-group job (do_hadd_job_splitbyfile.py,
    written by its --dry), with held jobs removed. Returns the submit file's path."""
    subset = {}
    for group in groups:
        entry = subset.setdefault(group["dataset"], {"files": {}, "nevents_per_outfile": {}})
        entry["files"][group["output"]] = group["inputs"]
        entry["nevents_per_outfile"][group["output"]] = group["expected"]
    name = f"round_{number}"
    with open(os.path.join(work_dir, f"{name}.json"), "w") as f:
        json.dump(subset, f, indent=1)
    logs = os.path.join(work_dir, "condor")
    os.makedirs(logs, exist_ok=True)
    lines = [
        ("Executable", "do_hadd_job_splitbyfile.py"),
        ("Universe", "vanilla"),
        ("Error", f"{logs}/{name}_$(ClusterId).$(ProcId).err"),
        ("Output", f"{logs}/{name}_$(ClusterId).$(ProcId).out"),
        ("Log", f"{logs}/{name}_$(ClusterId).log"),
        ("MY.SendCredential", "True"),
        ("+JobFlavour", f'"{flavour}"'),
        ("JobBatchName", f'"{batch_name}"'),
        ("arguments", f"$(dataset) $(group) {name}.json"),
        ("should_transfer_files", "YES"),
        ("when_to_transfer_output", "ON_EXIT"),
        ("transfer_input_files", f"{work_dir}/do_hadd_job_splitbyfile.py, {work_dir}/{name}.json"),
        # a held job leaves the queue: its group is checked and submitted again
        ("periodic_remove", "(JobStatus == 5)"),
    ]
    path = os.path.join(work_dir, f"{name}.sub")
    with open(path, "w") as f:
        f.writelines(f"{key} = {value}\n" for key, value in lines)
        f.write("queue dataset, group from (\n")
        f.writelines(f"{group['dataset']} {group['output']}\n" for group in groups)
        f.write(")\n")
    return path


def submit_condor(submit_file, cwd):
    """condor_submit ``submit_file`` from ``cwd``; returns the cluster id."""
    result = subprocess.run(
        ["condor_submit", "-terse", os.path.basename(submit_file)],
        cwd=cwd, capture_output=True, text=True, timeout=600,
    )
    if result.returncode != 0:
        raise RuntimeError(f"condor_submit {submit_file} failed: {result.stderr.strip()}")
    return result.stdout.split(".")[0].strip()


def jobs_left(cluster):
    """How many jobs of ``cluster`` HTCondor still lists, or a string saying why the queue
    could not be read."""
    try:
        result = subprocess.run(
            ["condor_q", str(cluster), "-af", "ProcId"], capture_output=True, text=True, timeout=120
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"condor_q failed: {error}"
    if result.returncode != 0:
        return f"condor_q failed: {result.stderr.strip() or result.returncode}"
    return len([line for line in result.stdout.splitlines() if line.strip()])


def local_path_of(url):
    """A root://host//path URL as the path of the FUSE mount (/path); other paths as given."""
    if url.startswith("root://"):
        rest = url[len("root://"):]
        slash = rest.find("/")
        if slash != -1:
            return rest[slash + 1:]
    return url


def delete_chunks(groups):
    """Delete the skimmed chunks that ``groups`` merged, through the file system (EOS's
    FUSE mount at CERN). Returns the chunks that could not be deleted."""
    outputs = {local_path_of(group["output"]) for group in groups}
    left = []
    for group in groups:
        for chunk in group["inputs"]:
            path = local_path_of(chunk)
            if path in outputs:
                raise RuntimeError(f"{chunk} is both a chunk and a merged output: nothing deleted after it.")
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
            except OSError:
                left.append(chunk)
    return left
