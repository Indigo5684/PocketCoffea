from pocket_coffea.scripts.runner import group_filesets


def _fileset(sample, year):
    return {"files": [f"{sample}_{year}.root"], "metadata": {"sample": sample, "year": year}}


def test_group_samples_gives_one_group_per_period():
    filesets = {
        "ttH_2017": _fileset("ttHTobb", "2017"),
        "ttH_2018": _fileset("ttHTobb", "2018"),
        "ttHsl_2018": _fileset("ttHTobb_ttToSemiLep", "2018"),
        "WJets_2018": _fileset("WJetsToLNu_HT", "2018"),
    }
    groups = group_filesets(filesets, {"signal": ["ttHTobb", "ttHTobb_ttToSemiLep"]}, ["2017", "2018"])

    assert set(groups) == {"signal_2017", "signal_2018", "WJets_2018"}
    assert set(groups["signal_2017"]) == {"ttH_2017"}
    assert set(groups["signal_2018"]) == {"ttH_2018", "ttHsl_2018"}
    # a dataset in no group is processed on its own
    assert groups["WJets_2018"] == {"WJets_2018": filesets["WJets_2018"]}
