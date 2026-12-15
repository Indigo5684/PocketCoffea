"""Datacard options of the statistical-analysis page: mcstat, column layout, observation."""
import hist
import pytest

from pocket_coffea.utils.stat.combine import Datacard
from pocket_coffea.utils.stat.processes import MCProcess, MCProcesses
from pocket_coffea.utils.stat.systematics import Systematics, SystematicUncertainty


def _histogram(categories=("SR", "CR1", "CR2")):
    h = hist.Hist(
        hist.axis.StrCategory(list(categories), name="cat"),
        hist.axis.StrCategory(["nominal"], name="variation"),
        hist.axis.Regular(4, 0, 1, name="x"),
        storage=hist.storage.Weight(),
    )
    h.view()["value"][...] = 10.0
    h.view()["variance"][...] = 10.0
    return h


def _datacard(category="SR", processes=(("signal", True, False), ("ttbar", False, True)),
              years=("2018",), **kwargs):
    histograms, by_period, presel = {}, {year: {} for year in years}, {}
    for name, _, _ in processes:
        histograms[name] = {}
        for year in years:
            dataset = f"{name}_{year}_dataset"
            histograms[name][dataset] = _histogram()
            by_period[year][name] = [dataset]
            presel[dataset] = {"nominal": 100}
    return Datacard(
        histograms=histograms,
        datasets_metadata={"by_datataking_period": by_period},
        cutflow={"presel": presel},
        years=list(years),
        mc_processes=MCProcesses([
            MCProcess(name=name, samples=[name], is_signal=signal, years=list(years), has_rateParam=rate_param)
            for name, signal, rate_param in processes
        ]),
        systematics=Systematics([
            SystematicUncertainty(name="lumi", typ="lnN", processes=[p[0] for p in processes],
                                  years=list(years), value=1.02),
        ]),
        category=category,
        verbose=False,
        **kwargs,
    )


def _line(content, start):
    return next(line for line in content.splitlines() if line.startswith(start))


def test_mcstat_dict_is_not_consumed_by_the_first_card():
    mcstat = {"threshold": 10, "include_signal": 1, "hist_mode": 1}
    for category in ["SR", "CR1", "CR2"]:
        card = _datacard(category, mcstat=mcstat).content("shapes.root")
        assert _line(card, category).endswith("autoMCStats 10 1 1")
    assert mcstat == {"threshold": 10, "include_signal": 1, "hist_mode": 1}


def test_mcstat_false_writes_no_automcstats_line():
    card = _datacard(mcstat=False).content("shapes.root")
    assert "autoMCStats" not in card


def test_mcstat_rejects_other_types():
    with pytest.raises(TypeError):
        _datacard(mcstat="yes")
