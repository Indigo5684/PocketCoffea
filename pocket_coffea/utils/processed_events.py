'''Compare the events processed for each dataset with the number of events of the dataset.

A chunk can be dropped without failing the run: with ``skip-bad-files``, coffea skips any
chunk whose processing raises an ``OSError`` (a file that cannot be opened or read, but also
a full disk or a failed local copy), and a job whose output is missing can be left out of a
merge. ``cutflow["initial"]`` counts the events read for each dataset, before any cut, so it
must equal the ``nevents`` of the dataset's metadata once every chunk has been processed.
'''
from collections.abc import Mapping

from rich import print as rprint
from rich.table import Table
from rich.console import Console


class MissingEventsError(Exception):
    '''Some datasets were not processed in full: the message lists them.'''


def compare_processed_events(output, filesets):
    '''Compare ``output["cutflow"]["initial"]`` with the ``nevents`` metadata of every dataset of ``filesets``.

    Returns a list of ``(dataset, expected, processed)`` for each dataset whose counts differ,
    with ``processed`` None for a dataset absent from the output, and ``expected`` None for a
    dataset whose metadata has no ``nevents`` (it cannot be checked).
    '''
    problems = []
    if not filesets:
        return problems
    cutflow = output.get("cutflow") if isinstance(output, Mapping) else None
    initial = cutflow.get("initial") if isinstance(cutflow, Mapping) else None
    processed_by_dataset = initial if isinstance(initial, Mapping) else {}
    for dataset, fileset in filesets.items():
        nevents = (fileset.get("metadata") or {}).get("nevents")
        processed = processed_by_dataset.get(dataset)
        if nevents is None:
            problems.append((dataset, None, processed))
            continue
        expected = int(nevents)
        if processed is None or int(processed) != expected:
            problems.append((dataset, expected, None if processed is None else int(processed)))
    return problems


def report_processed_events(problems, tolerated=None, hint=""):
    '''Print the datasets of ``problems`` (from compare_processed_events) that were not processed in full.

    The datasets in ``tolerated`` (True for all of them) only get a warning. Returns the
    message of the error to raise for the others, or None if there is none.
    '''
    unchecked = sorted({dataset for dataset, expected, _ in problems if expected is None})
    if unchecked:
        rprint(f"[yellow]No nevents in the metadata of {len(unchecked)} dataset(s), so their processed events "
               f"are not checked: {unchecked}[/]")
    mismatches = {}
    for dataset, expected, processed in problems:
        if expected is not None:
            mismatches[dataset] = (expected, processed)
    if not mismatches:
        return None

    table = Table(title="Datasets not processed in full")
    for column in ("Dataset", "nevents", "Processed", "Missing"):
        table.add_column(column)
    for dataset, (expected, processed) in sorted(mismatches.items()):
        table.add_row(dataset, str(expected), "absent" if processed is None else str(processed),
                      str(expected - (processed or 0)))
    Console().print(table)

    errors = sorted(d for d in mismatches if not (tolerated is True or d in (tolerated or ())))
    warned = sorted(d for d in mismatches if d not in errors)
    if warned:
        rprint(f"[yellow]Tolerated as requested: {warned}[/]")
    if not errors:
        return None
    message = (f"{len(errors)} dataset(s) were not processed in full: the events read (cutflow['initial']) "
               f"differ from the nevents of their metadata, or the dataset is absent from the output: {errors}.")
    return f"{message} {hint}".strip()
