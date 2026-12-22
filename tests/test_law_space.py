"""The space checks of PrepareJobs: where the jobs' outputs and the skims go, how much is
free there (disk, AFS quota, EOS quota) and whether what they need fits (offline: the
quota commands are stood in)."""
import json
import logging

import pytest

from pocket_coffea.law_tasks import jobs as job_utils

EOS_QUOTA = (
    "quota=node gid=1 space=/eos/user/a/someone/ usedbytes=200 usedlogicalbytes=100 "
    "usedfiles=3 maxbytes=2000 maxlogicalbytes=1000 maxfiles=50 percentageusedbytes=10 "
    "statusbytes=ok statusfiles=ok\n"
)
AFS_QUOTA = (
    "Volume Name                    Quota       Used %Used   Partition\n"
    "user.someone               10485760    2165848   21%         65%\n"
)


@pytest.fixture
def commands(monkeypatch):
    calls = []

    def run(args):
        calls.append(args)
        if args[0] == "eos":
            return EOS_QUOTA
        if args[0] == "fs":
            return AFS_QUOTA
        return None

    monkeypatch.setattr(job_utils, "_command", run)
    return calls


@pytest.mark.parametrize("location, expected", [
    ("/eos/user/a/someone/skims", ("root://eosuser.cern.ch", "/eos/user/a/someone/skims")),
    ("/eos/home-a/someone", ("root://eosuser.cern.ch", "/eos/home-a/someone")),
    ("/eos/cms/store/user/someone", ("root://eoscms.cern.ch", "/eos/cms/store/user/someone")),
    ("root://eoscms.cern.ch//eos/cms/store/user/someone", ("root://eoscms.cern.ch", "/eos/cms/store/user/someone")),
    ("root://xrootd.example//store/user/someone", None),
    ("/data/skims", None),
])
def test_eos_locations(location, expected):
    assert job_utils.eos_location(location) == expected


def test_eos_and_afs_quotas_are_read(commands, monkeypatch):
    assert job_utils.free_space("root://eosuser.cern.ch//eos/user/a/someone/x") == (900, 1000, "EOS quota")
    assert commands[-1] == ["eos", "root://eosuser.cern.ch", "quota", "-m", "/eos/user/a/someone/x"]
    monkeypatch.setattr(job_utils.os.path, "realpath", lambda path: "/afs/cern.ch/user/s/someone")
    assert job_utils.free_space("/afs/cern.ch/user/s/someone/store") == (
        (10485760 - 2165848) * 1024, 10485760 * 1024, "AFS quota")


def test_a_disk_is_measured_and_an_unknown_place_is_said_so(commands, tmp_path):
    free, total, how = job_utils.free_space(str(tmp_path / "not" / "yet"))
    assert how == "disk" and 0 < free <= total
    assert job_utils.free_space("root://xrootd.example//store/user/x") is None


def test_space_report_warns_when_it_does_not_fit(commands):
    line, warning = job_utils.space_report("The skims", "/eos/user/a/someone/s", 800, "measured")
    assert "800 B" in line and "900 B free of 1.0 kB (EOS quota)" in line and warning is None
    line, warning = job_utils.space_report("The skims", "/eos/user/a/someone/s", 2000, "measured")
    assert warning.startswith("The skims may not fit in /eos/user/a/someone/s: about 2.0 kB")
    line, warning = job_utils.space_report("The skims", "/eos/user/a/someone/s", None, "run Profile")
    assert "not known (run Profile)" in line and warning is None


def test_skim_estimate_uses_each_dataset_or_its_kind():
    filesets = {
        "TT": {"metadata": {"nevents": "1000", "isMC": "True"}},
        "WW": {"metadata": {"nevents": "100", "isMC": "True"}},
        "DATA": {"metadata": {"nevents": "10", "isMC": "False"}},
    }
    # WW not profiled: the mean of the simulation measured; no data measured
    assert job_utils.skim_estimate(filesets, {"TT": 2.0}) == (2000 + 200, 2)
    assert job_utils.skim_estimate(filesets, {"DATA": 3.0, "TT": 2.0}) == (2000 + 200 + 30, 3)
    assert job_utils.skim_estimate(filesets, {}) is None


def test_earlier_outputs_size_the_new_ones(tmp_path):
    for preparation, size in (("a", 100), ("b", 300), ("new", 5000)):
        output = tmp_path / preparation / "output"
        output.mkdir(parents=True)
        (output / "output_job_0.coffea").write_bytes(b"x" * size)
    assert job_utils.earlier_output_bytes(str(tmp_path), exclude=("new",)) == 200
    assert job_utils.earlier_output_bytes(str(tmp_path / "none")) is None


def test_without_the_eos_command_xrootd_tells_a_group_quota(monkeypatch):
    monkeypatch.setattr(job_utils, "_command", lambda args: None)
    answers = {
        "/eos/cms/store/user/someone": "oss.cgroup=default&oss.space=4000&oss.free=1500&oss.used=2500",
        "/eos/user/a/someone": "oss.cgroup=default&oss.space=0&oss.free=0&oss.used=0",  # homes: no answer
    }
    monkeypatch.setattr(job_utils, "_xrootd_space", lambda mgm, path: answers.get(path))
    assert job_utils.free_space("/eos/cms/store/user/someone") == (1500, 4000, "EOS quota")
    assert job_utils.free_space("/eos/user/a/someone") is None
    assert job_utils.free_space("root://eoscms.cern.ch//eos/cms/other") is None
