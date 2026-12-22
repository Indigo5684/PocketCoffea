"""A blind_hists block that cannot be applied stops the plotting instead of leaving the data on the plots."""
import matplotlib

matplotlib.use("Agg")

import hist  # noqa: E402
import pytest  # noqa: E402

GOOD = {"categories": ["SR"], "histograms": {"mjj": [100, 150]}}


@pytest.fixture
def make_plot_manager(tmp_path):
    from omegaconf import OmegaConf

    from pocket_coffea.parameters import defaults
    from pocket_coffea.utils.plot_utils import PlotManager

    try:
        style = defaults.get_default_parameters()["plotting_style"]
    except FileNotFoundError as err:
        pytest.skip(f"default parameters not available: {err}")

    hist_objs, by_dataset = {}, {}
    by_period = {"2018": {"TT": {"TT_2018"}, "DATA_SingleMuon": {"DATA_SingleMuon_2018"}}}
    for variable in ("mjj", "nJets"):
        hist_objs[variable] = {}
        for sample, is_mc in (("TT", True), ("DATA_SingleMuon", False)):
            axes = [hist.axis.StrCategory(["CR", "SR"], name="cat")]
            if is_mc:
                axes.append(hist.axis.StrCategory(["nominal"], name="variation"))
            h = hist.Hist(*axes, hist.axis.Regular(4, 0, 200, name=variable, label=variable),
                          storage=hist.storage.Weight())
            hist_objs[variable][sample] = {f"{sample}_2018": h}
            by_dataset[f"{sample}_2018"] = {"sample": sample, "year": "2018", "isMC": str(is_mc)}

    def make(variables=("mjj", "nJets"), **options):
        style_cfg = OmegaConf.merge(style, options)
        return PlotManager(list(variables), hist_objs, {"by_datataking_period": by_period, "by_dataset": by_dataset},
                           str(tmp_path), style_cfg, save=False, verbose=0)

    return make


@pytest.mark.parametrize("options, named", [
    ({"blind_hist": GOOD}, "blind_hist"),                                        # top-level key misspelled
    ({"blind_hists": {"category": ["SR"], "histograms": {"mjj": [100, 150]}}}, "category"),
    ({"blind_hists": {"categories": ["SignalRegion"], "histograms": {"mjj": [100, 150]}}}, "SignalRegion"),
    ({"blind_hists": {"categories": ["SR"], "histograms": {"m_jj": [100, 150]}}}, "m_jj"),
    ({"blind_hists": {"categories": ["SR"], "histograms": {"mjj": [100, 150, 200]}}}, "mjj"),
    ({"blind_hists": {"categories": ["SR"], "histograms": {"mjj": [150, 100]}}}, "mjj"),
    ({"blind_hists": {"categories": [], "histograms": {"mjj": [100, 150]}}}, "no categories"),
    ({"blind_hists": {"categories": "SR", "histograms": {"mjj": [100, 150]}}}, "list of categories"),
])
def test_a_block_that_cannot_be_applied_is_refused(make_plot_manager, options, named):
    with pytest.raises(ValueError, match=named):
        make_plot_manager(**options)


def test_a_valid_block_blinds_its_histograms(make_plot_manager):
    manager = make_plot_manager(blind_hists=GOOD)
    assert manager.shape_objects["mjj_2018"].style.has_blind_hists


@pytest.mark.parametrize("block", [
    {"categories": ["SR"], "histograms": {"mjj_2018": [100, 150]}},  # one year only
    {"categories": ["SR"], "histograms": {"mj": [100, 150]}},        # a prefix of several names
    {"categories": [], "histograms": {}},                           # blinds nothing, on purpose
])
def test_other_valid_blocks_are_accepted(make_plot_manager, block):
    make_plot_manager(blind_hists=block)


def test_a_blinded_histogram_that_is_not_plotted_in_this_run_is_accepted(make_plot_manager):
    # make-plots -v nJets with the blinding of mjj in the style
    make_plot_manager(variables=["nJets"], blind_hists=GOOD)


def test_other_blinding_options_are_not_taken_for_a_misspelling(make_plot_manager):
    make_plot_manager(blind_threshold=-1)
