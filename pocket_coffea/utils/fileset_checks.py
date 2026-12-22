"""Checks of the datasets definition: datasets defined twice and files listed twice.

Kept dependency-free, so that it can be imported by the Configurator and tested alone.
"""
import re
from warnings import warn

from .metadata import to_bool

# Official CMS files have the same name at every site and behind every redirector
_CMS_FILE_NAME = re.compile(r"/store/(?:mc|data|himc|hidata)/.*")


def file_identity(path):
    """The name that identifies a file: for an official CMS file its logical name
    (``/store/mc/...``), whatever the site or redirector, otherwise the path as it is."""
    match = _CMS_FILE_NAME.search(path)
    return match.group(0) if match else path


def add_dataset(filesets, name, dataset, source, sources):
    """Add ``dataset``, read from the file ``source``, to ``filesets``. ``sources`` maps the
    names already added to the file they come from. Raise a ValueError if the name is
    already there with another content: one of the two definitions would be lost."""
    if name in filesets and filesets[name] != dataset:
        raise ValueError(
            f"Dataset {name} is defined in {sources[name]} and, with different files or metadata, in {source}. "
            "Remove or rename one of the two definitions."
        )
    filesets[name] = dataset
    sources.setdefault(name, source)


def check_duplicate_files(filesets):
    """Check that no file is processed twice for the same sample and year.

    Raise a ValueError if a file is listed twice in a dataset, or in two datasets of the
    same sample and year: its events would be counted twice. Warn if it is in datasets of
    different samples, or in data of different years, which can be intended. MC files used
    for more than one year are normal (e.g. the 2024 MC used for 2025) and are not reported.
    """
    repeated = {}   # (dataset, dataset) -> files in both; the same name twice for one dataset
    datasets_of_file = {}
    for name, dataset in filesets.items():
        for path in dataset["files"]:
            previous = datasets_of_file.setdefault(file_identity(path), [])
            for other in previous:
                repeated.setdefault((other, name), []).append(path)
            if name not in previous:
                previous.append(name)

    errors, warnings = [], []
    for (first, second), files in repeated.items():
        meta1, meta2 = filesets[first]["metadata"], filesets[second]["metadata"]
        where = f"twice in dataset {first}" if first == second else f"in both datasets {first} and {second}"
        message = f"{len(files)} file(s) {where}, e.g. {files[0]}"
        if meta1["sample"] != meta2["sample"]:
            warnings.append(f"{message} (samples {meta1['sample']} and {meta2['sample']})")
        elif str(meta1["year"]) == str(meta2["year"]):
            errors.append(message)
        elif not to_bool(meta1["isMC"]):
            warnings.append(f"{message} (data, years {meta1['year']} and {meta2['year']})")

    if warnings:
        warn("The same files are listed in more than one dataset. Their events are processed once for each "
             "dataset; check that this is intended:\n  " + "\n  ".join(warnings), stacklevel=2)
    if errors:
        raise ValueError("The same files are listed more than once for the same sample and year, so their events "
                         "would be counted twice. Remove the repeated files or datasets from the dataset JSON "
                         "files, or exclude them from the configuration:\n  " + "\n  ".join(errors))
