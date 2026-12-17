"""Offline test of the EOS output URL that condor@lpc writes into its job script.

``ExecutorFactoryCondorLPC.submit_jobs`` is run as a dry run (no condor, EOS or proxy) and
the generated ``job.sh`` is read.
"""
import sys
import types

import pytest


def _ensure_rucio_importable():
    try:
        import rucio.client  # noqa: F401
        import rucio.common.client  # noqa: F401
    except (ImportError, OSError):
        rucio = types.ModuleType("rucio")
        client = types.ModuleType("rucio.client")
        client.Client = object
        common = types.ModuleType("rucio.common")
        common_client = types.ModuleType("rucio.common.client")
        common_client.detect_client_location = lambda *a, **k: {}
        rucio.client = client
        rucio.common = common
        common.client = common_client
        for name, mod in [("rucio", rucio), ("rucio.client", client),
                          ("rucio.common", common), ("rucio.common.client", common_client)]:
            sys.modules.setdefault(name, mod)


_ensure_rucio_importable()

from pocket_coffea.executors.executors_lpc import ExecutorFactoryCondorLPC  # noqa: E402


def _job_script(tmp_path, monkeypatch, outputdir, eos_prefix=None, split=False):
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "noprefix" / "env"))
    ex = ExecutorFactoryCondorLPC.__new__(ExecutorFactoryCondorLPC)  # __init__ needs a proxy
    ex.run_options = {
        "ignore-grid-certificate": True,
        "split-by-category": split,
        "dry-run": True,
        "cores-per-worker": 1,
        "chunksize": 1000,
    }
    if eos_prefix is not None:
        ex.run_options["eos-prefix"] = eos_prefix
    ex.jobs_dir = str(jobs)
    ex.x509_path = "/nonexistent/proxy"
    ex.outputdir = outputdir
    ex.config = types.SimpleNamespace(columns=[], workflow_options={})
    ex.submit_jobs(["job0"])
    return (jobs / "job.sh").read_text()


@pytest.mark.parametrize("split", [False, True])
def test_fuse_path_with_default_prefix_is_not_doubled(tmp_path, monkeypatch, split):
    script = _job_script(tmp_path, monkeypatch, "/eos/uscms/store/user/someone/out", split=split)
    assert "/eos/uscms/eos/uscms" not in script
    assert "root://cmseos.fnal.gov//eos/uscms/store/user/someone/out/" in script
    assert "xrdcp" in script


@pytest.mark.parametrize("prefix", ["root://cmseos.fnal.gov//eos/uscms/", "root://cmseos.fnal.gov//eos/uscms"])
def test_fuse_path_with_prefix_given_explicitly(tmp_path, monkeypatch, prefix):
    script = _job_script(tmp_path, monkeypatch, "/eos/uscms/store/user/someone/out", eos_prefix=prefix)
    assert "/eos/uscms/eos/uscms" not in script
    assert "root://cmseos.fnal.gov//eos/uscms/store/user/someone/out/output_job_$JOBID.coffea" in script


def test_prefix_without_path_keeps_the_whole_path(tmp_path, monkeypatch):
    # A host-only prefix worked before and must give the same URL.
    script = _job_script(tmp_path, monkeypatch, "/eos/uscms/store/user/someone/out",
                         eos_prefix="root://cmseos.fnal.gov/")
    assert "root://cmseos.fnal.gov//eos/uscms/store/user/someone/out/output_job_$JOBID.coffea" in script


def test_output_off_eos_is_untouched(tmp_path, monkeypatch):
    out = str(tmp_path / "local_out")
    script = _job_script(tmp_path, monkeypatch, out)
    assert "Output will be transferred back by HTCondor" in script
    assert "cmseos.fnal.gov" not in script
