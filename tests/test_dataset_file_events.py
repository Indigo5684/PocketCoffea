"""build_datasets can keep the events of each file it queries (file_events), beside the
dataset json files; by default it writes what it always did."""
import json

import numpy as np
import pytest

uproot = pytest.importorskip("uproot")

from pocket_coffea.utils.dataset import Dataset  # noqa: E402


@pytest.fixture
def local_dataset(tmp_path):
    files = tmp_path / "files"
    files.mkdir()
    for name, n in (("a.root", 30), ("b.root", 12)):
        with uproot.recreate(files / name) as f:
            f["Events"] = {"x": np.arange(n)}

    def make():
        cfg = {
            "sample": "TT",
            "json_output": str(tmp_path / "out" / "tt.json"),
            "files": [{"local_files": [str(files / "*.root")], "metadata": {"year": "2018", "isMC": True}}],
        }
        (tmp_path / "out").mkdir(exist_ok=True)
        return Dataset(name="TT", cfg=cfg)

    return make, tmp_path / "out", files


def test_the_events_of_each_file_are_written_when_asked(local_dataset):
    make, out, files = local_dataset
    dataset = make()
    dataset.save(file_events=True)
    events = json.load(open(out / "tt_file_events.json"))
    assert events == {"TT_2018": {str(files / "a.root"): 30, str(files / "b.root"): 12}}
    assert json.load(open(out / "tt.json"))["TT_2018"]["metadata"]["nevents"] == "42"


def test_by_default_nothing_more_is_written(local_dataset):
    make, out, _ = local_dataset
    make().save()
    assert sorted(p.name for p in out.iterdir()) == ["tt.json", "tt_redirector.json"]
