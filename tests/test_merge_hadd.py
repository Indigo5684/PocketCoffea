"""Offline tests for merge_outputs / hadd fixes.

do_hadd needs ROOT (present in the CI container). The rucio stub is defensive in case
an import chain pulls it (the local image's rucio file is unreadable).
"""
import sys
import types

import pytest


def _ensure_rucio_importable():
    try:
        import rucio.client  # noqa: F401
        import rucio.common.client  # noqa: F401
        return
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
        sys.modules.setdefault("rucio", rucio)
        sys.modules.setdefault("rucio.client", client)
        sys.modules.setdefault("rucio.common", common)
        sys.modules.setdefault("rucio.common.client", common_client)


_ensure_rucio_importable()


def _install_fake_root():
    """Minimal ROOT stub so do_hadd can be exercised where ROOT is not installed."""
    if "ROOT" in sys.modules:
        return

    class _Tree:
        def Write(self):
            pass

        def GetEntries(self):
            return 0

    class _Chain:
        def Add(self, f):
            pass

        def GetEntries(self):
            return 0

        def CloneTree(self, n, option=""):
            return _Tree()

    class _File:
        def IsZombie(self):
            return False

        def Close(self):
            pass

    root = types.ModuleType("ROOT")
    root.TChain = lambda name: _Chain()
    root.TFile = types.SimpleNamespace(Open=lambda path, mode: _File())
    sys.modules["ROOT"] = root


def test_do_hadd_does_not_nameerror_on_R(tmp_path):
    # The fix binds R via `import ROOT as R` inside do_hadd; verify it resolves R (here a
    # stub) and returns a (path, code) tuple instead of raising NameError on unbound R.
    _install_fake_root()
    from pocket_coffea.scripts.hadd_skimmed_files import do_hadd

    out = str(tmp_path / "out.root")
    result = do_hadd((out, [str(tmp_path / "does_not_exist.root")]))
    assert result == (out, 0)


def test_merge_outputs_no_inputs_no_config_exits_cleanly(tmp_path):
    import pocket_coffea.scripts.merge_outputs as mo

    # Previously this raised NameError on the unset job_config; it should now print a
    # message and exit(1).
    with pytest.raises(SystemExit):
        mo.merge_outputs([], str(tmp_path / "out.coffea"), jobs_config=None, force=True)


def test_merge_outputs_loads_each_file_once(tmp_path, monkeypatch):
    import pocket_coffea.scripts.merge_outputs as mo

    calls = []
    monkeypatch.setattr(mo, "load", lambda f: calls.append(f) or {"n": 1})

    files = [str(tmp_path / f"f{i}.coffea") for i in range(3)]
    mo.merge_outputs(files, str(tmp_path / "out.coffea"), jobs_config=None, force=True, max_mem_gb=100)

    # The type check runs on the outputs loaded for the merge: no second reading
    assert sorted(calls) == files


def _write_jobs_dir(tmp_path, jobs):
    """A jobs directory as the manual-job executors write it: one output per job and a
    jobs_config.yaml whose filesets carry each dataset's sample."""
    import types
    import cloudpickle
    import yaml
    from coffea.util import save

    samples = {"DATA_2018_EraA": "DATA", "QCD_2018": "QCD"}
    jobs_list = {}
    for i, events in enumerate(jobs):
        out = str(tmp_path / f"output_job_{i}.coffea")
        save({"cutflow": {"initial": dict(events)}, "sum_genweights": {d: float(n) for d, n in events.items()}}, out)
        jobs_list[f"job_{i}"] = {"output_file": out,
                                 "filesets": {d: {"metadata": {"sample": samples[d]}} for d in events}}
    cfg = types.SimpleNamespace(save_skimmed_files=False,
                                processor_instance=types.SimpleNamespace(postprocess=lambda acc: acc))
    with open(tmp_path / "config.pkl", "wb") as f:
        cloudpickle.dump(cfg, f)
    with open(tmp_path / "jobs_config.yaml", "w") as f:
        yaml.safe_dump({"job_dir": str(tmp_path), "output_dir": str(tmp_path),
                        "config_pkl_total": str(tmp_path / "config.pkl"), "jobs_list": jobs_list}, f)


def test_merge_exclude_samples_keeps_other_samples_of_mixed_jobs(tmp_path):
    # BUG-011: job_1 is the boundary job of a uniform split and holds DATA and QCD.
    # Excluding QCD dropped it whole, losing 400 of the 1000 DATA events.
    import pocket_coffea.scripts.merge_outputs as mo
    from coffea.util import load

    _write_jobs_dir(tmp_path, [{"DATA_2018_EraA": 600},
                               {"DATA_2018_EraA": 400, "QCD_2018": 100},
                               {"QCD_2018": 900}])
    merged = str(tmp_path / "merged.coffea")
    mo.merge_outputs([], merged, jobs_config=str(tmp_path), exclude_samples=["QCD"], max_mem_gb=64)

    out = load(merged)
    assert out["cutflow"]["initial"] == {"DATA_2018_EraA": 1000}
    assert out["sum_genweights"] == {"DATA_2018_EraA": 1000.0}


def test_merge_exclude_samples_skips_jobs_with_only_excluded_samples(tmp_path, monkeypatch):
    import pocket_coffea.scripts.merge_outputs as mo

    _write_jobs_dir(tmp_path, [{"DATA_2018_EraA": 600},
                               {"DATA_2018_EraA": 400, "QCD_2018": 100},
                               {"QCD_2018": 900}])
    loaded = []
    real_load = mo.load
    monkeypatch.setattr(mo, "load", lambda f: loaded.append(f) or real_load(f))
    mo.merge_outputs([], str(tmp_path / "merged.coffea"), jobs_config=str(tmp_path),
                     exclude_samples=["QCD"], max_mem_gb=64)
    assert sorted(f.rsplit("/", 1)[1] for f in loaded) == ["output_job_0.coffea", "output_job_1.coffea"]


def _write_mixed_jobs_dir(tmp_path, sumw):
    """Like `_write_jobs_dir`, but `sumw` gives the sum_genweights value of each dataset
    of each job as is, so that a test can give the same dataset different types."""
    import types
    import cloudpickle
    import yaml
    from coffea.util import save

    samples = {"DATA_2018_EraA": "DATA", "QCD_2018": "QCD"}
    jobs_list = {}
    for i, job in enumerate(sumw):
        out = str(tmp_path / f"output_job_{i}.coffea")
        save({"sum_genweights": dict(job)}, out)
        jobs_list[f"job_{i}"] = {"output_file": out,
                                 "filesets": {d: {"metadata": {"sample": samples[d]}} for d in job}}
    cfg = types.SimpleNamespace(save_skimmed_files=False,
                                processor_instance=types.SimpleNamespace(postprocess=lambda acc: acc))
    with open(tmp_path / "config.pkl", "wb") as f:
        cloudpickle.dump(cfg, f)
    with open(tmp_path / "jobs_config.yaml", "w") as f:
        yaml.safe_dump({"job_dir": str(tmp_path), "output_dir": str(tmp_path),
                        "config_pkl_total": str(tmp_path / "config.pkl"), "jobs_list": jobs_list}, f)


def test_merge_exclude_samples_type_check_ignores_excluded_datasets(tmp_path):
    # Two mixed jobs whose QCD entries differ in type. The type check runs on the
    # outputs after the excluded datasets are removed, so excluding QCD merges.
    import pocket_coffea.scripts.merge_outputs as mo
    from coffea.util import load

    _write_mixed_jobs_dir(tmp_path, [{"DATA_2018_EraA": 600.0, "QCD_2018": 100},
                                     {"DATA_2018_EraA": 400.0, "QCD_2018": 50.0}])
    merged = str(tmp_path / "merged.coffea")
    mo.merge_outputs([], merged, jobs_config=str(tmp_path), exclude_samples=["QCD"], max_mem_gb=64)
    assert load(merged)["sum_genweights"] == {"DATA_2018_EraA": 1000.0}


@pytest.mark.parametrize("exclude, sumw", [
    # without --exclude-samples the QCD mismatch stops the merge
    (None, [{"DATA_2018_EraA": 600.0, "QCD_2018": 100}, {"DATA_2018_EraA": 400.0, "QCD_2018": 50.0}]),
    # a mismatch in a dataset that is kept still stops it
    (["QCD"], [{"DATA_2018_EraA": 600.0, "QCD_2018": 100.0}, {"DATA_2018_EraA": 400, "QCD_2018": 50.0}]),
])
def test_merge_exclude_samples_type_check_still_catches_kept_datasets(tmp_path, exclude, sumw):
    import pocket_coffea.scripts.merge_outputs as mo

    _write_mixed_jobs_dir(tmp_path, sumw)
    with pytest.raises(TypeError, match="Type mismatch"):
        mo.merge_outputs([], str(tmp_path / "merged.coffea"), jobs_config=str(tmp_path),
                         exclude_samples=exclude, max_mem_gb=64)
