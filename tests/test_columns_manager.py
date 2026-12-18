from types import SimpleNamespace

import awkward as ak
import numpy as np
import pytest

from pocket_coffea.lib import columns_manager
from pocket_coffea.lib.columns_manager import ColOut, ColumnsManager

PT = [[50.0, 40.0], [], [30.0], [25.0, 20.0, 15.0]]
MASK = np.array([True, True, False, True])


def make_events():
    jets = ak.zip(
        {
            "pt": ak.Array(PT),
            "idx": ak.Array([[0, None], [], [2], [None, 4, 5]]),
            "flag": ak.Array([[True, False], [], [True], [False, True, True]]),
        }
    )
    return ak.Array({"Jet": jets, "run": np.array([1, 2, 3, 4])})


def export(*columns):
    manager = ColumnsManager({"cat": list(columns)}, {"cat": None}, {})
    masks = SimpleNamespace(get_mask=lambda category: MASK)
    output = manager.fill_columns_accumulators(make_events(), masks, "nominal")
    return {name: col.value for name, col in output["cat"]["nominal"].items()}


def test_collection_is_flattened_once(monkeypatch):
    calls = []
    flatten = ak.flatten

    def counting_flatten(*args, **kwargs):
        calls.append(args)
        return flatten(*args, **kwargs)

    monkeypatch.setattr(columns_manager.ak, "flatten", counting_flatten)
    export(ColOut("Jet", ["pt", "idx", "flag"]))
    assert len(calls) == 1


def test_flattened_columns():
    out = export(ColOut("Jet", ["pt", "idx", "flag"]), ColOut("events", ["run"]))
    assert out["Jet_N"].tolist() == [2, 0, 3]
    assert out["Jet_pt"].tolist() == [50.0, 40.0, 25.0, 20.0, 15.0]
    assert out["Jet_idx"].tolist() == [0, -999, -999, 4, 5]
    assert out["Jet_flag"].tolist() == [True, False, False, True, True]
    assert out["events_run"].tolist() == [1, 2, 4]


def test_positions_are_applied_before_flattening():
    out = export(ColOut("Jet", ["pt"], pos_end=1))
    assert out["Jet_pt"].tolist() == [50.0, 25.0]


def test_missing_values_are_kept_without_fill_none():
    out = export(ColOut("Jet", ["pt"], fill_none=False))
    assert out["Jet_pt"].tolist() == [50.0, 40.0, 25.0, 20.0, 15.0]
    with pytest.raises(ValueError):
        export(ColOut("Jet", ["idx"], fill_none=False))
