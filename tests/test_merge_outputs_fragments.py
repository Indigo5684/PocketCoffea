"""merge-outputs when the merged result does not fit in the allowed memory.

It writes the result in parts. It must then exit with an error, keep those parts apart from
the ones of an earlier attempt, and print a command that finishes the merge from them.
"""
import os
import shlex
from glob import glob

import cloudpickle
import pytest
import yaml
from click.testing import CliRunner
from coffea.util import load, save

from pocket_coffea.scripts.merge_outputs import main, merge_outputs

TINY = 1e-6  # GB: every batch exceeds the limit


class FakeConfigurator:
    """What merge-outputs uses of a Configurator; postprocessing leaves a mark."""

    def __init__(self, save_skimmed_files=None):
        self.save_skimmed_files = save_skimmed_files
        self.processor_instance = self

    def postprocess(self, out):
        out["postprocessed"] = out.get("postprocessed", 0) + 1
        return out


def save_output(path, events=100, dataset="TT_2018"):
    save({"cutflow": {"initial": {dataset: events}}, "sum_genweights": {dataset: float(events)}}, str(path))
    return str(path)


def printed_commands(capsys):
    return [line for line in capsys.readouterr().out.splitlines() if line.startswith("merge-outputs ")]


def run_command(command, *extra):
    return CliRunner().invoke(main, shlex.split(command)[1:] + list(extra))


def initial_events(path, dataset="TT_2018"):
    return load(path)["cutflow"]["initial"][dataset]


def merge_expecting_fragments(*args, **kwargs):
    with pytest.raises(SystemExit) as exc:
        merge_outputs(*args, N_reduction=2, max_mem_gb=TINY, **kwargs)
    assert exc.value.code == 1


def test_fragments_of_explicit_files(tmp_path, capsys):
    inputs = [save_output(tmp_path / f"out_{i}.coffea") for i in range(5)]
    merged = str(tmp_path / "merged.coffea")
    (tmp_path / "merge_cache").mkdir()
    stale = save_output(tmp_path / "merge_cache" / "merge_7.coffea", events=999)

    merge_expecting_fragments(inputs, merged)

    assert not os.path.exists(merged)
    assert glob(str(tmp_path / "merge_cache" / "*.coffea")) == [stale]
    fragments = glob(str(tmp_path / "merge_cache" / "*" / "*.coffea"))
    assert sorted(initial_events(f) for f in fragments) == [100, 200, 200]

    command, = printed_commands(capsys)
    # A second failure, with the fragments as inputs and the same cache directory, keeps them
    assert run_command(command, "-m", str(TINY), "-n", "2").exit_code == 1
    assert all(os.path.exists(f) for f in fragments)
    assert run_command(command, "-m", "1000").exit_code == 0
    assert initial_events(merged) == 500


def test_result_complete_at_the_last_batch_is_not_a_fragment(tmp_path):
    inputs = [save_output(tmp_path / f"out_{i}.coffea") for i in range(2)]
    merged = str(tmp_path / "merged.coffea")
    merge_outputs(inputs, merged, N_reduction=2, max_mem_gb=TINY)
    assert initial_events(merged) == 200
    assert not (tmp_path / "merge_cache").exists()


def test_fragments_with_replace(tmp_path, capsys):
    base = {"cutflow": {"initial": {"TT_2018": 1000, "DY_2018": 70}},
            "sum_genweights": {"TT_2018": 1000.0, "DY_2018": 70.0}}
    save(base, str(tmp_path / "base.coffea"))
    incoming = [save_output(tmp_path / f"out_{i}.coffea") for i in range(4)]
    merged = str(tmp_path / "merged.coffea")

    merge_expecting_fragments([str(tmp_path / "base.coffea")] + incoming, merged, replace=True)

    command, = printed_commands(capsys)
    assert run_command(command, "-m", "1000").exit_code == 0
    assert initial_events(merged) == 400  # replaced, not added to the 1000 of the base
    assert initial_events(merged, "DY_2018") == 70


def write_jobs_config(tmp_path, outputs, configurator, split_by_category=False):
    config_pkl = str(tmp_path / "configurator.pkl")
    with open(config_pkl, "wb") as f:
        cloudpickle.dump(configurator, f)
    path = str(tmp_path / "jobs_config.yaml")
    with open(path, "w") as f:
        yaml.dump({"job_dir": str(tmp_path), "output_dir": str(tmp_path), "config_pkl_total": config_pkl,
                   "split_by_category": split_by_category,
                   "jobs_list": {f"job_{i}": {"output_file": str(out)} for i, out in enumerate(outputs)}}, f)
    return path


def test_fragments_of_split_jobs(tmp_path, capsys):
    """Every group of categories is tried, and each command postprocesses its own output."""
    for i in range(4):
        save_output(tmp_path / f"output_category0_job_{i}.coffea", events=100)
        save_output(tmp_path / f"output_category1_job_{i}.coffea", events=10)
    jobs_config = write_jobs_config(tmp_path, [tmp_path / f"output_job_{i}.coffea" for i in range(4)],
                                    FakeConfigurator(), split_by_category=True)

    merge_expecting_fragments([], None, jobs_config=jobs_config)

    assert glob(str(tmp_path / "output_merged*")) == []
    commands = printed_commands(capsys)
    assert len(commands) == 2
    for command in commands:
        assert run_command(command, "-m", "1000").exit_code == 0
    for group, events in (("category0", 400), ("category1", 40)):
        merged = str(tmp_path / f"output_merged_{group}.coffea")
        assert initial_events(merged) == events
        assert load(merged)["postprocessed"] == 1


def test_fragments_of_a_skim_ask_for_the_same_command(tmp_path, capsys):
    """Merging by file list writes no skimmed dataset definition, so it is not suggested."""
    outputs = [save_output(tmp_path / f"output_job_{i}.coffea") for i in range(4)]
    jobs_config = write_jobs_config(tmp_path, outputs, FakeConfigurator(save_skimmed_files="skim"))

    merge_expecting_fragments([], None, jobs_config=jobs_config)

    out = capsys.readouterr().out
    assert "same merge-outputs -jc command" in " ".join(out.split())
    assert not any(line.startswith("merge-outputs ") for line in out.splitlines())
