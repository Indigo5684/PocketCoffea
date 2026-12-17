"""Manual jobs write per-chunk columns given as an `/eos` path over XRootD, and a cut-short copy fails."""
import os
from types import SimpleNamespace

import awkward as ak
import cloudpickle
import pytest

from pocket_coffea.executors.executors_manual_jobs import ExecutorFactoryManualABC
from pocket_coffea.utils import utils


class FakeConfig:
    def __init__(self, filesets, workflow_options):
        self.filesets = filesets
        self.do_postprocessing = True
        self.columns = {"TT": "a column"}
        self.workflow_options = workflow_options

    def clone(self):
        # as Configurator.clone: a new object that shares the workflow options dict
        return FakeConfig(self.filesets, self.workflow_options)

    def set_filesets_manually(self, filesets):
        self.filesets = filesets


def prepare_lxplus(tmp_path, monkeypatch, workflow_options):
    executors_lxplus = pytest.importorskip("pocket_coffea.executors.executors_lxplus")
    filesets = {"TT_2018": {"files": ["TT0.root"], "metadata": {"nevents": "100", "sample": "TT", "year": "2018"}}}
    options = {"max-events-per-job": 1000, "chunksize": 100, "cores-per-worker": 1, "ignore-grid-certificate": True,
               "skip-bad-files": False, "jobs-dir": str(tmp_path), "queue": "espresso",
               "eos-prefix": "root://eosuser.cern.ch/", "split-by-category": False, "worker-image": "image",
               "mem-per-worker": "2GB", "retries": 1}
    outputdir = str(tmp_path / "out")
    factory = executors_lxplus.get_executor_factory("condor", run_options=options, outputdir=outputdir)
    monkeypatch.setattr(executors_lxplus.subprocess, "run", lambda *a, **k: pytest.fail("no submission"))
    config = FakeConfig(filesets, workflow_options)
    # the first steps of `submit`, which write the job inputs
    factory.config, factory.outputdir, factory.filesets = config, outputdir, filesets
    factory.prepare_jobs(factory.prepare_splitting(filesets))
    with open(tmp_path / "job" / "configurator_jobs.pkl", "rb") as f:
        return config, cloudpickle.load(f)


def test_eos_column_path_is_written_over_xrootd_by_the_jobs(tmp_path, monkeypatch):
    options = {"dump_columns_as_arrays_per_chunk": "/eos/user/u/user/columns", "other": 1}
    config, job_config = prepare_lxplus(tmp_path, monkeypatch, options)
    assert job_config.workflow_options == {
        "dump_columns_as_arrays_per_chunk": "root://eosuser.cern.ch//eos/user/u/user/columns", "other": 1}
    # the user's configurator is not changed
    assert config.workflow_options["dump_columns_as_arrays_per_chunk"] == "/eos/user/u/user/columns"


@pytest.mark.parametrize("column_dir", [
    "./columns", "/tmp/columns", "/afs/cern.ch/user/u/user/columns",
    "root://eoscms.cern.ch//eos/cms/store/user/u/columns",
])
def test_other_column_paths_are_kept(tmp_path, monkeypatch, column_dir):
    _, job_config = prepare_lxplus(tmp_path, monkeypatch, {"dump_columns_as_arrays_per_chunk": column_dir})
    assert job_config.workflow_options == {"dump_columns_as_arrays_per_chunk": column_dir}


@pytest.mark.parametrize("run_options, workflow_options", [
    ({}, {"dump_columns_as_arrays_per_chunk": "/eos/user/u/user/columns"}),  # an executor without eos-prefix
    ({"eos-prefix": "root://eosuser.cern.ch/"}, {}),
])
def test_workflow_options_without_rewrite(run_options, workflow_options):
    factory = SimpleNamespace(run_options=run_options)
    assert ExecutorFactoryManualABC.job_workflow_options(factory, workflow_options) is workflow_options


def test_dump_ak_array_writes_a_local_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    utils.dump_ak_array(ak.Array({"x": [1, 2, 3]}), "chunk.parquet", str(tmp_path / "columns") + "/", ["TT", "nominal"])
    assert ak.from_parquet(tmp_path / "columns/TT/nominal/chunk.parquet").x.tolist() == [1, 2, 3]


def test_dump_ak_array_fails_on_a_truncated_copy(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def truncated_copy(src, dst):
        with open(src, "rb") as fin, open(dst, "wb") as fout:
            fout.write(fin.read()[:10])

    monkeypatch.setattr(utils.shutil, "copy", truncated_copy)
    with pytest.raises(Exception) as err:
        utils.dump_ak_array(ak.Array({"x": [1, 2, 3]}), "chunk.parquet", str(tmp_path / "columns") + "/", ["TT"])
    # skip-bad-files takes an OSError for a bad input file and drops the chunk silently
    assert not isinstance(err.value, OSError)
    assert "incomplete" in str(err.value)
    assert os.path.getsize(tmp_path / "columns/TT/chunk.parquet") == 10
