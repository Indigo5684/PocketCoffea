"""Blinding hides every bin that overlaps the blinded range."""
import matplotlib

matplotlib.use("Agg")

import hist  # noqa: E402
import numpy as np  # noqa: E402
import pytest  # noqa: E402

DATA = [23.0, 19.0, 42.0, 7.0, 3.0, 25.0]  # bins of 10 from 0 to 60


@pytest.fixture
def make_shape(tmp_path):
    from omegaconf import OmegaConf

    from pocket_coffea.parameters import defaults
    from pocket_coffea.utils.plot_utils import Shape

    try:
        style = defaults.get_default_parameters()["plotting_style"]
    except FileNotFoundError as err:
        pytest.skip(f"default parameters not available: {err}")
    style = OmegaConf.to_container(style, resolve=True)

    def make(blind_range):
        h_dict, metadata = {}, {}
        for sample, is_mc in (("TT", True), ("DATA_SingleMuon", False)):
            axes = [hist.axis.StrCategory(["CR", "SR"], name="cat")]
            if is_mc:
                axes.append(hist.axis.StrCategory(["nominal"], name="variation"))
            h = hist.Hist(*axes, hist.axis.Regular(6, 0, 60, name="x", label="x"), storage=hist.storage.Weight())
            h_dict[sample] = {f"{sample}_2018": h}
            metadata[f"{sample}_2018"] = {"sample": sample, "year": "2018", "isMC": str(is_mc)}
        options = {"blind_hists": {"categories": ["SR"], "histograms": {"x": blind_range}}}
        return Shape(h_dict, metadata, "x", str(tmp_path), {**style, **options}, has_mcstat=False, verbose=0)

    return make


@pytest.mark.parametrize("blind_range, blinded", [
    ([25, 45], [2, 3, 4]),   # both limits inside a bin
    ([20, 40], [2, 3]),      # both limits on bin edges
    ([35, 60], [3, 4, 5]),
    ([0, 5], [0]),
    ([60, 70], []),          # outside the axis
])
def test_every_bin_that_overlaps_the_range_is_blinded(make_shape, blind_range, blinded):
    shape = make_shape(blind_range)
    expected = np.array(DATA)
    expected[blinded] = 0
    np.testing.assert_array_equal(shape.blind_hist("SR", np.array(DATA)), expected)
    # categories that are not blinded keep everything
    np.testing.assert_array_equal(shape.blind_hist("CR", np.array(DATA)), DATA)
