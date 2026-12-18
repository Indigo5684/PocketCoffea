"""Offline test of the condor@lpc job script with split-by-category and the output on EOS.

The script written by ``ExecutorFactoryCondorLPC.submit_jobs`` (dry run) is run under
bash with stub ``pocket-coffea``, ``split-output``, ``xrdcp`` and ``sleep`` commands, so
no condor, EOS or proxy is needed.
"""
import os
import stat
import subprocess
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

from pocket_coffea.executors.executors_lpc import ExecutorFactoryCondorLPC  # noqa: E402

# An output directory on EOS, given by its FUSE path as users do.
OUTPUT_DIR = "/eos/uscms/store/user/someone/out"

STUBS = {
    # The runner writes the unsplit output into the directory given with -o.
    "pocket-coffea": """#!/bin/bash
echo "pocket-coffea $*" >> "$LOG"
out=""
while [ $# -gt 0 ]; do [ "$1" = "-o" ] && out="$2"; shift; done
mkdir -p "$out" && echo data > "$out/output_all.coffea"
""",
    # split-output reads output_all.coffea in the current directory.
    "split-output": """#!/bin/bash
echo "split-output $* (cwd $(basename "$PWD"))" >> "$LOG"
[ -f "$1" ] || { echo "no input $1"; exit 1; }
echo a > output_CAT1.coffea
echo b > output_CAT2.coffea
""",
    "xrdcp": """#!/bin/bash
echo "xrdcp $*" >> "$LOG"
[ -n "$XRDCP_FAIL" ] && exit 1
[ -f "$2" ] || exit 1
""",
    "sleep": "#!/bin/bash\nexit 0\n",
}


def _run_job(tmp_path, monkeypatch, xrdcp_fail=False):
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in STUBS.items():
        p = bindir / name
        p.write_text(body)
        p.chmod(p.stat().st_mode | stat.S_IXUSR)

    # No runner.py next to sys.prefix: the script calls `pocket-coffea run`.
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "noprefix" / "env"))
    ex = ExecutorFactoryCondorLPC.__new__(ExecutorFactoryCondorLPC)  # __init__ needs a proxy
    ex.run_options = {
        "ignore-grid-certificate": True,
        "split-by-category": True,
        "dry-run": True,
        "cores-per-worker": 1,
        "chunksize": 1000,
    }
    ex.jobs_dir = str(jobs)
    ex.x509_path = "/nonexistent/proxy"
    ex.outputdir = OUTPUT_DIR
    ex.config = types.SimpleNamespace(columns=[], workflow_options={})
    ex.submit_jobs(["job0"])

    log = tmp_path / "log.txt"
    env = {
        "PATH": f"{bindir}:/usr/bin:/bin",
        "LOG": str(log),
        "_CONDOR_SCRATCH_DIR": str(scratch),
    }
    if xrdcp_fail:
        env["XRDCP_FAIL"] = "1"
    r = subprocess.run(
        ["bash", str(jobs / "job.sh"), "0", "config_job_0.pkl", "1000"],
        cwd=scratch, capture_output=True, text=True, env=env, timeout=60,
    )
    markers = sorted(
        f for f in os.listdir(jobs)
        if f.startswith("job_0.") and not f.endswith(".sub")
    )
    calls = log.read_text().splitlines() if log.exists() else []
    return r, markers, calls


def test_split_by_category_on_eos_copies_each_category(tmp_path, monkeypatch):
    r, markers, calls = _run_job(tmp_path, monkeypatch)
    assert r.returncode == 0, r.stdout + r.stderr
    assert markers == ["job_0.done"]
    assert "split-output output_all.coffea -b category -o output.coffea (cwd output)" in calls
    copies = sorted(c.split() for c in calls if c.startswith("xrdcp"))
    assert [c[:3] for c in copies] == [
        ["xrdcp", "-f", "output_CAT1.coffea"],
        ["xrdcp", "-f", "output_CAT2.coffea"],
    ]
    # Each category file goes to the EOS output directory over xrootd, renamed per job.
    for (_, _, _, dest), cat in zip(copies, ["CAT1", "CAT2"]):
        assert dest.startswith("root://cmseos.fnal.gov/")
        assert dest.endswith(f"{OUTPUT_DIR[len('/eos/uscms'):]}/output_{cat}_job_0.coffea")


def test_split_by_category_on_eos_failed_copy_marks_job_failed(tmp_path, monkeypatch):
    r, markers, calls = _run_job(tmp_path, monkeypatch, xrdcp_fail=True)
    assert r.returncode != 0
    assert markers == ["job_0.failed"]
