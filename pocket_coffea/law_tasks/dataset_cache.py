"""Per-dataset cache of CreateDatasets (pocket_coffea.law_tasks.tasks.datasets).

Each key of the datasets definition is resolved (its file list queried) into its own
directory, with a record of what it was resolved from and when. A later run queries
only the keys that are new, changed, asked for again, or still being filled and older
than the refresh time, and builds the dataset json files from the cached parts. It does
not import law, so that it can be tested without it."""

import datetime
import hashlib
import json
import os
import shutil

RECORD_NAME = "resolved.json"
# Beside each key's lists: the events of each file (build_datasets' file_events)
FILE_EVENTS_SUFFIX = "_file_events.json"
# A dataset still being filled (a PromptReco era while it is taken) is not final: its list
# is resolved again once older than the refresh time, unless its definition says
# "final": true
NOT_FINAL_MARKERS = ("PromptReco",)
REFRESH_DAYS = 7.0
RESOLVE_ALL = "all"


def is_final(entry):
    """Whether a definition entry names only final datasets: its "final" where given,
    else whether none of its DAS names is still being filled (NOT_FINAL_MARKERS)."""
    if entry.get("final") is not None:
        return bool(entry["final"])
    return not any(
        marker in name
        for files in entry.get("files", [])
        for name in files.get("das_names", [])
        for marker in NOT_FINAL_MARKERS
    )


def definition_hash(entry, options):
    """A hash of what a key is resolved from: its definition (without its json_output,
    which only says where the result goes) and the options of the query (sites, prefix,
    sorting)."""
    content = {"entry": {k: v for k, v in entry.items() if k != "json_output"}, "options": options}
    return hashlib.sha256(json.dumps(content, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


# When this process (the law run) started: a key asked for again (--resolve-again,
# --overwrite) is queried once in it, then complete
PROCESS_START = _now()


def keys_to_resolve(cache_dir, definitions, keys, options, refresh_days=REFRESH_DAYS,
                    resolve_again=(), overwrite=False, now=None, asked_since=None):
    """The keys among ``keys`` to query, with why: {key: reason}. A key asked for
    (``resolve_again``: keys, samples or "all"; ``overwrite``) is queried if it was last
    resolved before ``asked_since`` (default: when this process started)."""
    now = now or _now()
    asked_since = asked_since or PROCESS_START
    again = set(resolve_again)
    reasons = {}
    for key in keys:
        entry = definitions[key]
        record = _read_json(os.path.join(cache_dir, key, RECORD_NAME))
        asked = overwrite or RESOLVE_ALL in again or key in again or entry.get("sample") in again
        if asked and (record is None or datetime.datetime.fromisoformat(record["resolved_at"]) < asked_since):
            reasons[key] = "asked for"
        elif record is None:
            reasons[key] = "not resolved yet"
        elif record.get("hash") != definition_hash(entry, options):
            reasons[key] = "definition changed"
        elif not is_final(entry):
            resolved_at = datetime.datetime.fromisoformat(record["resolved_at"])
            age_days = (now - resolved_at).total_seconds() / 86400
            if age_days > refresh_days:
                reasons[key] = f"still being filled, resolved {age_days:.1f} days ago"
    return reasons


def resolve(cache_dir, definitions, keys, options, build, **build_kwargs):
    """Query ``keys`` with ``build`` (build_datasets), each into ``<cache_dir>/<key>/``,
    and record each. A key whose query fails keeps no record, so it is queried again."""
    if not keys:
        return
    os.makedirs(cache_dir, exist_ok=True)
    single = {}
    for key in keys:
        directory = os.path.join(cache_dir, key)
        shutil.rmtree(directory, ignore_errors=True)
        os.makedirs(directory)
        entry = dict(definitions[key])
        entry["json_output"] = os.path.join(directory, os.path.basename(entry["json_output"]))
        single[key] = entry
    definition_file = os.path.join(cache_dir, f"definitions.{os.getpid()}.json")
    with open(definition_file, "w") as f:
        json.dump(single, f, indent=1)
    try:
        build(cfg=definition_file, keys=list(keys), overwrite=True, **build_kwargs)
    finally:
        os.unlink(definition_file)
    resolved_at = _now().isoformat()
    for key in keys:
        record = {
            "hash": definition_hash(definitions[key], options),
            "resolved_at": resolved_at,
            "final": is_final(definitions[key]),
        }
        with open(os.path.join(cache_dir, key, RECORD_NAME), "w") as f:
            json.dump(record, f, indent=1)


def assemble(cache_dir, definitions):
    """Write the dataset json files from the cached parts of every key of ``definitions``
    that has one: the keys that share a json_output are merged into it, for each file
    build_datasets writes beside it (_redirector, _local, per year). Each file is written
    whole and replaced at once.

    :return: the files written
    """
    merged = {}
    for key, entry in definitions.items():
        directory = os.path.join(cache_dir, key)
        if _read_json(os.path.join(directory, RECORD_NAME)) is None:
            continue
        target_dir = os.path.dirname(os.path.abspath(entry["json_output"]))
        for name in sorted(os.listdir(directory)):
            if name == RECORD_NAME or name.endswith(FILE_EVENTS_SUFFIX) or not name.endswith(".json"):
                continue
            part = _read_json(os.path.join(directory, name)) or {}
            merged.setdefault(os.path.join(target_dir, name), {}).update(part)
    for path, content in merged.items():
        os.makedirs(os.path.dirname(path), exist_ok=True)
        partial = f"{path}.{os.getpid()}.tmp"
        with open(partial, "w") as f:
            json.dump(content, f, indent=2)
        os.replace(partial, path)
    return sorted(merged)


def file_events(cache_dir, definitions):
    """{dataset: {file: events}} of every key of ``definitions`` resolved so far, from
    the counts kept beside its lists (logical names for DAS datasets, else the files
    as listed). A key resolved before the counts were kept has none."""
    events = {}
    for key in definitions:
        directory = os.path.join(cache_dir, key)
        if _read_json(os.path.join(directory, RECORD_NAME)) is None:
            continue
        for name in sorted(os.listdir(directory)):
            if name.endswith(FILE_EVENTS_SUFFIX):
                events.update(_read_json(os.path.join(directory, name)) or {})
    return events
