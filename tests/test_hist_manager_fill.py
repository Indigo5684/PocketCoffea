"""HistManager.fill_histograms against bin contents worked out by hand (no EOS needed).

The event weights are powers of two, so the content of a bin says which events are in it.
"""
import awkward as ak
import numpy as np
import pytest

from pocket_coffea.lib.hist_manager import Axis, HistConf, HistManager
from pocket_coffea.lib.weights import WeightLambda
from pocket_coffea.lib.weights.weights_manager import WeightsManager

WEIGHT = np.array([1.0, 2.0, 4.0, 8.0, 16.0, 32.0])
MET = [5.0, 15.0, 15.0, 25.0, 35.0, -1.0]
JET_PT = [[15.0, 25.0], [25.0], [], [15.0, 45.0], [5.0], [25.0, -1.0]]
JET_TAG = [[0.2, None], [0.7], [], [None, 0.7], [0.2], [0.7, 0.2]]

ALL = [True] * 6
HIGH = [False, True, True, True, True, False]


def _weight(name, nominal, up, down):
    return WeightLambda.wrap_func(
        name, lambda p, m, e, s, v: [nominal, up, down], has_variations=True
    )


SF = _weight("handfill_sf", WEIGHT, 3 * WEIGHT, WEIGHT / 2)
SUB = _weight("handfill_sub", np.full(6, 10.0), np.full(6, 20.0), np.full(6, 5.0))
DATA = WeightLambda.wrap_func(
    "handfill_data", lambda p, m, e, s, v: [WEIGHT], has_variations=False, isMC_only=False
)


class Calibrators:
    def get_available_variations(self, name):
        return ["JES_Up", "JES_Down"] if name == "JES" else []


class Masks:
    def __init__(self, masks):
        self.masks = {name: ak.Array(mask) for name, mask in masks.items()}

    def get_masks(self):
        return self.masks.items()


def met_axis():
    return Axis(coll="events", field="met", bins=3, start=0, stop=30, label="met")


def pt_axis(**kwargs):
    return Axis(coll="Jet", field="pt", bins=2, start=10, stop=30, label="pt", **kwargs)


def tag_axis():
    return Axis(coll="Jet", field="tag", bins=2, start=0, stop=1, label="tag")


def make_events(jet_shift=0.0):
    return ak.Array({
        "met": MET,
        "Jet": ak.zip({"pt": ak.Array(JET_PT) + jet_shift, "tag": ak.Array(JET_TAG)}),
    })


class Filler:
    """A HistManager for the sample "smp". The variations are requested only in "all"."""

    def __init__(self, histograms, categories, isMC=True, subsamples=None):
        self.categories = categories
        self.subsamples = subsamples or {"smp": ALL}
        weight = SF if isMC else DATA
        # The subsample A has a weight of its own, the others have none
        by_sub = {f"smp__{s}": [SUB.name] if s == "A" else [] for s in subsamples or {}}

        def weights_of(names):
            return {"inclusive": names, "is_split_bycat": False, "bycategory": {}}

        def variations_of(names):
            return {"weights": {c: names if c == "all" else [] for c in categories},
                    "shape": {c: ["JES"] if c == "all" else [] for c in categories}}

        weights_manager = WeightsManager(
            {}, {**weights_of([weight.name]), "by_subsample": {s: weights_of(n) for s, n in by_sub.items()}},
            [weight, SUB], {"sample": "smp", "dataset": "d", "year": "y", "isMC": isMC},
        )
        weights_manager.compute(make_events(), len(WEIGHT))
        self.manager = HistManager(
            histograms, "y", "smp", subsamples is not None, list(self.subsamples),
            {c: None for c in categories},
            {**variations_of([SF.name]), "by_subsample": {s: variations_of(n) for s, n in by_sub.items()}},
            weights_manager, Calibrators(), {}, custom_axes=[], isMC=isMC,
        )

    def fill(self, events=None, **kwargs):
        self.manager.fill_histograms(
            make_events() if events is None else events, Masks(self.categories),
            subsamples=Masks(self.subsamples), metadata={}, **kwargs)
        return self

    def hist(self, name, subsample="smp"):
        return self.manager.get_histogram(subsample, name).hist_obj


def check(histogram, values, variances=None):
    """Compare all the bins, underflow first and overflow last."""
    view = histogram.view(flow=True)
    np.testing.assert_array_equal(view["value"], values)
    if variances is not None:
        np.testing.assert_array_equal(view["variance"], variances)


def nominal(category):
    return {"cat": category, "variation": "nominal"}


def test_event_variable():
    h = Filler({"met": HistConf([met_axis()])}, {"all": ALL, "high": HIGH, "empty": [False] * 6}).fill().hist("met")
    check(h[nominal("all")], [32, 1, 2 + 4, 8, 16], [32**2, 1, 2**2 + 4**2, 8**2, 16**2])
    check(h[nominal("high")], [0, 0, 2 + 4, 8, 16], [0, 0, 2**2 + 4**2, 8**2, 16**2])
    check(h[nominal("empty")], [0] * 5, [0] * 5)


def test_object_variable_gets_the_weight_of_its_event():
    h = Filler({"pt": HistConf([pt_axis()])}, {"all": ALL, "high": HIGH}).fill().hist("pt")
    check(h[nominal("all")], [16 + 32, 1 + 8, 1 + 2 + 32, 8],
          [16**2 + 32**2, 1 + 8**2, 1 + 2**2 + 32**2, 8**2])
    check(h[nominal("high")], [16, 8, 2, 8], [16**2, 8**2, 2**2, 8**2])


def test_missing_values_are_not_filled():
    histograms = {
        "pt_tag": HistConf([pt_axis(), tag_axis()]),
        "tag": HistConf([tag_axis()]),
        "second": HistConf([pt_axis(pos=1)]),
    }
    filler = Filler(histograms, {"all": ALL}).fill()
    expected = np.zeros((4, 4))  # (pt, tag), with flow
    expected[0, 1] = 16 + 32
    expected[1, 1] = 1
    expected[2, 2] = 2 + 32
    expected[3, 2] = 8
    check(filler.hist("pt_tag")[nominal("all")], expected)
    check(filler.hist("tag")[nominal("all")], [0, 1 + 16 + 32, 2 + 8 + 32, 0])
    # Only the events 0, 3 and 5 have a second jet
    check(filler.hist("second")[nominal("all")], [32, 0, 1, 8], [32**2, 0, 1, 8**2])


# Not strict: #625 replaces the cache behind this, and the test passes with it
@pytest.mark.xfail(strict=False, reason="the weights cached for a field with missing values are reused")
def test_content_does_not_depend_on_the_order_of_the_histograms():
    filler = Filler({"tag": HistConf([tag_axis()]), "pt": HistConf([pt_axis()])}, {"all": ALL}).fill()
    check(filler.hist("pt")[nominal("all")], [16 + 32, 1 + 8, 1 + 2 + 32, 8])


def test_weight_variations():
    filler = Filler({"met": HistConf([met_axis()]), "fixed": HistConf([met_axis()], variations=False)},
                    {"all": ALL, "high": HIGH}).fill()
    h = filler.hist("met")
    content = np.array([32, 1, 6, 8, 16])
    variance = np.array([32**2, 1, 20, 8**2, 16**2])
    assert set(h.axes["variation"]) == {
        "nominal", "handfill_sfUp", "handfill_sfDown", "JES_Up", "JES_Down"}
    for variation, factor in {"nominal": 1, "handfill_sfUp": 3, "handfill_sfDown": 0.5}.items():
        check(h[{"cat": "all", "variation": variation}], factor * content, factor**2 * variance)
        # "high" does not ask for the variation: it gets the nominal weight
        check(h[{"cat": "high", "variation": variation}], [0, 0, 6, 8, 16])
    assert list(filler.hist("fixed").axes["variation"]) == ["nominal"]
    check(filler.hist("fixed")[nominal("all")], content, variance)


def test_shape_variation_fills_only_its_own_bin():
    filler = Filler({"pt": HistConf([pt_axis()])}, {"all": ALL, "high": HIGH})
    h = filler.fill().fill(make_events(jet_shift=10.0), shape_variation="JES_Up").hist("pt")
    check(h[{"cat": "all", "variation": "JES_Up"}], [32, 16, 1 + 8, 1 + 2 + 8 + 32],
          [32**2, 16**2, 1 + 8**2, 1 + 2**2 + 8**2 + 32**2])
    check(h[nominal("all")], [48, 9, 35, 8])
    check(h[{"cat": "all", "variation": "handfill_sfUp"}], [144, 27, 105, 24])
    check(h[{"cat": "all", "variation": "JES_Down"}], [0] * 4)
    # "high" does not ask for the variation: nothing is filled
    check(h[{"cat": "high", "variation": "JES_Up"}], [0] * 4)


def test_histogram_restricted_to_a_category():
    h = Filler({"met": HistConf([met_axis()], only_categories=["high"])},
               {"all": ALL, "high": HIGH}).fill().hist("met")
    assert list(h.axes["cat"]) == ["high"]
    check(h[nominal("high")], [0, 0, 6, 8, 16])
    # The events of the other category are not in the overflow of the category axis
    assert h[{"variation": "nominal"}].sum(flow=True).value == 30


def test_no_weights():
    h = Filler({"pt": HistConf([pt_axis()], no_weights=True)}, {"all": ALL}).fill().hist("pt")
    check(h[nominal("all")], [2, 2, 3, 1], [2, 2, 3, 1])


@pytest.mark.parametrize("no_weights", [False, True])
def test_data(no_weights):
    h = Filler({"met": HistConf([met_axis()], no_weights=no_weights)}, {"all": ALL, "high": HIGH},
               isMC=False).fill().hist("met")
    assert [axis.name for axis in h.axes] == ["cat", "events.met"]
    check(h[{"cat": "all"}], [1, 1, 2, 1, 1] if no_weights else [32, 1, 6, 8, 16])
    check(h[{"cat": "high"}], [0, 0, 2, 1, 1] if no_weights else [0, 0, 6, 8, 16])


def test_custom_weight_multiplies_only_its_histogram():
    histograms = {"met": HistConf([met_axis()]), "other": HistConf([met_axis()]), "pt": HistConf([pt_axis()])}
    custom = ak.Array([1.0, 1.0, 10.0, 1.0, 1.0, 2.0])
    filler = Filler(histograms, {"all": ALL}).fill(custom_weight={"met": custom, "pt": custom})
    check(filler.hist("met")[nominal("all")], [64, 1, 2 + 40, 8, 16], [64**2, 1, 2**2 + 40**2, 8**2, 16**2])
    check(filler.hist("pt")[nominal("all")], [16 + 64, 9, 1 + 2 + 64, 8])
    check(filler.hist("other")[nominal("all")], [32, 1, 6, 8, 16])


def test_subsamples():
    subsamples = {"A": [True] * 3 + [False] * 3, "B": [False] * 3 + [True] * 3}
    filler = Filler({"met": HistConf([met_axis()])}, {"all": ALL}, subsamples=subsamples).fill()
    filler.fill(shape_variation="JES_Up")
    a, b = filler.hist("met", "A"), filler.hist("met", "B")
    in_a, in_b = np.array([0, 1, 6, 0, 0]), np.array([32, 0, 0, 8, 16])
    # weight of the sample x weight of the subsample
    for variation, factor in {"nominal": 10, "handfill_sfUp": 3 * 10, "handfill_subUp": 20,
                              "handfill_subDown": 5, "JES_Up": 10}.items():
        check(a[{"cat": "all", "variation": variation}], factor * in_a)
    check(b[nominal("all")], in_b)
    check(b[{"cat": "all", "variation": "handfill_sfUp"}], 3 * in_b)
    assert "handfill_subUp" not in b.axes["variation"]


def test_category_that_selects_objects():
    collapse_or, collapse_and = HistConf([met_axis()]), HistConf([met_axis()])
    collapse_or.collapse_2D_masks = collapse_and.collapse_2D_masks = True
    collapse_and.collapse_2D_masks_mode = "AND"
    jets = make_events().Jet.pt > 20  # events 0, 1, 3 and 5 have one such jet
    filler = Filler({"pt": HistConf([pt_axis()]), "or": collapse_or, "and": collapse_and}, {"all": jets}).fill()
    check(filler.hist("pt")[nominal("all")], [0, 0, 1 + 2 + 32, 8], [0, 0, 1 + 2**2 + 32**2, 8**2])
    check(filler.hist("or")[nominal("all")], [32, 1, 2, 8, 0])
    # All the jets of event 1 pass, and event 2 has none that fails
    check(filler.hist("and")[nominal("all")], [0, 0, 2 + 4, 0, 0])


def test_event_variable_with_an_object_mask_must_be_collapsed_explicitly():
    filler = Filler({"met": HistConf([met_axis()])}, {"all": make_events().Jet.pt > 20})
    with pytest.raises(Exception, match="collapse_2D_masks"):
        filler.fill()
