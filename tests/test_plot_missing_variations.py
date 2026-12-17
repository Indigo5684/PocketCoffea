"""A sample that lacks a variation another sample has keeps its underflow and overflow."""
import matplotlib

matplotlib.use("Agg")

import hist  # noqa: E402
import numpy as np  # noqa: E402
import pytest  # noqa: E402

CATEGORIES = ["CR", "SR"]
ALL_VARIATIONS = ["nominal", "sf_muDown", "sf_muUp"]
# underflow, three bins, overflow
CONTENTS = {"TT": [2, 10, 20, 30, 8], "DY": [0, 6, 2, 4, 1], "VV": [1, 4, 4, 0, 3]}
FACTOR = {"nominal": 1.0, "sf_muDown": 0.9, "sf_muUp": 1.1}
SCALE = {"CR": 2.0, "SR": 1.0}


def make_hist(sample, variations):
    h = hist.Hist(
        hist.axis.StrCategory(CATEGORIES, name="cat"),
        hist.axis.StrCategory(variations, name="variation"),
        hist.axis.Regular(3, 0, 30, name="x", label="x"),
        storage=hist.storage.Weight(),
    )
    for i, cat in enumerate(CATEGORIES):
        for j, variation in enumerate(variations):
            values = SCALE[cat] * FACTOR[variation] * np.array(CONTENTS[sample], float)
            h.view(flow=True)[i, j, :] = np.stack([values, values / 2], axis=-1)
    return h


@pytest.fixture
def shape(tmp_path):
    from omegaconf import OmegaConf

    from pocket_coffea.parameters import defaults
    from pocket_coffea.utils.plot_utils import Shape

    try:
        style = defaults.get_default_parameters()["plotting_style"]
    except FileNotFoundError as err:
        pytest.skip(f"default parameters not available: {err}")
    style = OmegaConf.to_container(style, resolve=True)
    h_dict, metadata = {}, {}
    for sample in CONTENTS:
        # VV has no sf_mu variation
        variations = ["nominal"] if sample == "VV" else ALL_VARIATIONS
        h_dict[sample] = {f"{sample}_2018": make_hist(sample, variations)}
        metadata[f"{sample}_2018"] = {"sample": sample, "year": "2018", "isMC": "True"}
    return Shape(h_dict, metadata, "x", str(tmp_path), style, has_mcstat=False, verbose=0)


@pytest.mark.parametrize("sample", list(CONTENTS))
def test_flow_bins_are_kept(shape, sample):
    h = shape.h_dict[sample]
    assert list(h.axes["variation"]) == ALL_VARIATIONS
    for cat in CATEGORIES:
        for variation in ALL_VARIATIONS:
            # the missing variations are filled with the nominal
            factor = 1.0 if sample == "VV" else FACTOR[variation]
            expected = SCALE[cat] * factor * np.array(CONTENTS[sample], float)
            view = h[{"cat": cat, "variation": variation}].view(flow=True)
            np.testing.assert_array_equal(view["value"], expected, err_msg=f"{cat} {variation}")
            np.testing.assert_array_equal(view["variance"], expected / 2, err_msg=f"{cat} {variation}")


def test_total_of_the_samples_is_kept(shape):
    total = sum(shape.h_dict[s][{"cat": "SR", "variation": "nominal"}].values(flow=True) for s in CONTENTS)
    np.testing.assert_array_equal(total, np.sum(list(CONTENTS.values()), axis=0))
