"""`HistManager.select_weight` takes the weight of each selected entry (offline)."""
import awkward as ak
import numpy as np
import pytest

from pocket_coffea.lib import hist_manager
from pocket_coffea.lib.hist_manager import HistManager

WEIGHT = np.array([0.5, 1.5, -2.0, 3.0], dtype=np.float64)
ENTRIES_EVENT = np.array([0, 0, 2, 3])


def test_numpy_weight_is_indexed_without_awkward(monkeypatch):
    def to_numpy(*args, **kwargs):
        raise AssertionError("a 1-d numpy weight must not go through ak.to_numpy")

    monkeypatch.setattr(hist_manager.ak, "to_numpy", to_numpy)
    out = HistManager.select_weight(WEIGHT, ENTRIES_EVENT, ENTRIES_EVENT)
    assert isinstance(out, np.ndarray) and out.dtype == WEIGHT.dtype
    assert out.tolist() == [0.5, 0.5, -2.0, 3.0]


@pytest.mark.parametrize("dtype", [np.float32, np.float64])
def test_numpy_and_awkward_weights_give_the_same_values(dtype):
    weight = WEIGHT.astype(dtype)
    from_numpy = HistManager.select_weight(weight, ENTRIES_EVENT, ENTRIES_EVENT)
    from_awkward = HistManager.select_weight(ak.Array(weight), ENTRIES_EVENT, ENTRIES_EVENT)
    assert from_numpy.dtype == from_awkward.dtype
    np.testing.assert_array_equal(from_numpy, from_awkward)


def test_per_object_weight_is_taken_from_the_entry():
    weight = ak.Array([[1.0, 2.0], [], [3.0]])
    out = HistManager.select_weight(weight, np.array([1, 2]), np.array([0, 2]))
    assert out.tolist() == [2.0, 3.0]
