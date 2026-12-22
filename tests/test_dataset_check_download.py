import json

import pytest

from pocket_coffea.utils import dataset as dataset_module
from pocket_coffea.utils.dataset import Dataset, Sample

URL = "root://site.example//store/mc/Run3/TTto2L2Nu/file1.root"


def _sample():
    # A Sample as get_filelist leaves it, without querying DAS and Rucio
    sample = Sample.__new__(Sample)
    sample.name = "TTTo2L2Nu_2022"
    sample.fileslist_concrete = [URL]
    return sample


def test_check_files_reports_missing_local_copies(tmp_path, capsys):
    _sample().check_files(str(tmp_path))
    assert "Missing file" in capsys.readouterr().out

    local = tmp_path / "store/mc/Run3/TTto2L2Nu/file1.root"
    local.parent.mkdir(parents=True)
    local.write_text("")
    _sample().check_files(str(tmp_path))
    assert "Missing file" not in capsys.readouterr().out


def test_download_copies_the_files_at_the_sites(tmp_path, monkeypatch):
    parsl = pytest.importorskip("parsl")
    copied = []

    def fake_copy(command):
        copied.append(command)
        return 0

    monkeypatch.setattr(dataset_module.os, "system", fake_copy)
    dataset = Dataset.__new__(Dataset)
    dataset.prefix = str(tmp_path)
    dataset.outfile = str(tmp_path / "datasets.json")
    dataset.sample_dict_concrete = {"TTTo2L2Nu_2022": {"files": [URL], "metadata": {"year": "2022"}}}
    try:
        dataset.download()
    finally:
        parsl.dfk().cleanup()
        parsl.clear()

    local = str(tmp_path / "store/mc/Run3/TTto2L2Nu/file1.root")
    assert copied == [f"xrdcp -P {URL} {local}"]
    written = json.loads((tmp_path / "datasets_download.json").read_text())
    assert written["TTTo2L2Nu_2022"]["files"] == [local]
