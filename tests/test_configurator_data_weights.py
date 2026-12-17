"""A weight listed for a data sample but defined MC only is dropped: the Configurator must say so."""
import warnings
from types import SimpleNamespace

import pytest

from pocket_coffea.utils.configurator import Configurator


def _configurator(isMC_only):
    cfg = Configurator.__new__(Configurator)
    cfg.samples = ["DATA_SingleMuon", "TT"]
    cfg.subsamples_list = []
    cfg.samples_metadata = {"DATA_SingleMuon": {"isMC": False}, "TT": {"isMC": True}}
    cfg.weights_config = {
        s: {"inclusive": [], "bycategory": {"2jets": []}, "is_split_bycat": False, "by_subsample": {}}
        for s in cfg.samples
    }
    cfg.available_weights = {
        "genWeight": SimpleNamespace(isMC_only=True),
        "data_fake_rate": SimpleNamespace(isMC_only=isMC_only),
    }
    cfg.requested_weights = []
    return cfg


def _weights(where):
    bysample = {"inclusive": ["data_fake_rate"]} if where == "inclusive" else {
        "bycategory": {"2jets": ["data_fake_rate"]}}
    return {"common": {"inclusive": ["genWeight"]}, "bysample": {"DATA_SingleMuon": bysample}}


@pytest.mark.parametrize("where", ["inclusive", "bycategory"])
def test_mc_only_weight_listed_for_data_warns(where):
    cfg = _configurator(isMC_only=True)
    with pytest.warns(UserWarning, match="data_fake_rate.*DATA_SingleMuon.*isMC_only=False"):
        cfg.load_weights_config(_weights(where))
    assert "data_fake_rate" not in cfg.weights_config["DATA_SingleMuon"]["inclusive"]


@pytest.mark.parametrize("where", ["inclusive", "bycategory"])
def test_data_weight_with_ismc_only_false_is_applied_without_warning(where):
    cfg = _configurator(isMC_only=False)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        cfg.load_weights_config(_weights(where))
    wcfg = cfg.weights_config["DATA_SingleMuon"]
    applied = wcfg["inclusive"] if where == "inclusive" else wcfg["bycategory"]["2jets"]
    assert applied == ["data_fake_rate"]
    # genWeight, MC only and listed in common, is dropped for data without a warning
    assert "genWeight" not in wcfg["inclusive"]
