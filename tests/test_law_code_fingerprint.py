"""code_fingerprint: the hash of the code a configuration runs, which is in the key that
lets PrepareJobs reuse a dataset's outputs."""
import importlib.util
import itertools
import textwrap

import pytest

from pocket_coffea.law_tasks import jobs as job_utils

_count = itertools.count()

CUTS = """
import numpy as np

from pocket_coffea.lib.cut_definition import Cut

PT_MIN = 25


def leading_pt(events):
    return events.Jet.pt[:, 0]


def jet_cut(events, params, **kwargs):
    return (leading_pt(events) > PT_MIN) & (np.abs(events.Jet.eta[:, 0]) < params["eta"])


def make_cut(threshold):
    def ht_cut(events, params, **kwargs):
        return events.HT > threshold
    return ht_cut


jets = Cut(name="jets", params={"eta": 2.4}, function=jet_cut)
ht = Cut(name="ht", params={}, function=make_cut(300))
"""


class Config:
    def __init__(self, module, datasets=()):
        self.skim = [module.jets]
        self.preselections = [module.ht]
        self.datasets = list(datasets)  # not code: never in the hash


def fingerprint(tmp_path, source=CUTS, datasets=()):
    path = tmp_path / f"cuts_{next(_count)}.py"
    path.write_text(textwrap.dedent(source))
    spec = importlib.util.spec_from_file_location("cuts", path)  # one name: where it is does not count
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return job_utils.code_fingerprint(Config(module, datasets))


def test_the_same_code_has_the_same_hash(tmp_path):
    assert fingerprint(tmp_path) == fingerprint(tmp_path)


def test_comments_formatting_and_datasets_do_not_count(tmp_path):
    edited = CUTS.replace("PT_MIN = 25", "# a comment\nPT_MIN = 25  # GeV").replace(
        "return events.Jet.pt[:, 0]", "return events.Jet.pt[ :,0 ]")
    assert fingerprint(tmp_path, edited, datasets=["TT"]) == fingerprint(tmp_path)


@pytest.mark.parametrize("old, new", [
    ('params["eta"])', 'params["eta"]) & (events.nJet > 1)'),  # the cut's body
    ("PT_MIN = 25", "PT_MIN = 30"),  # a module constant it reads
    ("return events.Jet.pt[:, 0]", "return events.Jet.pt[:, 1]"),  # a function it calls
    ("make_cut(300)", "make_cut(400)"),  # a value it closes over
    ("events.HT > threshold", "events.HT >= threshold"),  # a function made by a factory
])
def test_a_change_of_the_code_run_changes_the_hash(tmp_path, old, new):
    assert old in CUTS
    assert fingerprint(tmp_path, CUTS.replace(old, new)) != fingerprint(tmp_path)


def test_installed_libraries_are_not_followed(tmp_path):
    import numpy as np

    assert not job_utils._followed(np.abs) and not job_utils._followed(np.ndarray)
    from pocket_coffea.lib.cut_definition import Cut

    assert job_utils._followed(Cut)


def test_where_the_code_is_does_not_count():
    entry = {"function": {"name": "jet_cut", "f_hash": 1, "src_file": "/a/cuts.py"}, "id": "jets__1"}
    moved = {"function": {"name": "jet_cut", "f_hash": 2, "src_file": "/b/cuts.py"}, "id": "jets__2"}
    assert job_utils._without_object_ids(entry) == job_utils._without_object_ids(moved)
