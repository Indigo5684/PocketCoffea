"""A dataset defined twice, or a file listed twice for a sample and year, is refused when the datasets are loaded."""
import json
import warnings

import pytest

from pocket_coffea.utils.configurator import Configurator

LFN = "/store/data/Run2018A/SingleMuon/NANOAOD/v1/{}.root"
A, B, C = ("root://xrootd-cms.infn.it/" + LFN.format(name) for name in "abc")


def dataset(files, sample="DATA_SingleMuon", year="2018", isMC="False"):
    return {"metadata": {"sample": sample, "year": year, "isMC": isMC}, "files": files}


def load(tmp_path, *definitions, **filters):
    """Load one JSON file per definition; any warning is an error unless the test expects it."""
    paths = []
    for i, definition in enumerate(definitions):
        paths.append(tmp_path / f"datasets_{i}.json")
        paths[-1].write_text(json.dumps(definition))
    config = Configurator.__new__(Configurator)
    config.filesets = {}
    config.datasets_cfg = {"jsons": [str(p) for p in paths]}
    if filters:
        config.datasets_cfg["filter"] = filters
    config.load_datasets()
    return config


@pytest.fixture(autouse=True)
def warnings_are_errors():
    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        yield


@pytest.mark.parametrize("filters", [{}, {"year": ["2018"]}])
def test_same_name_with_different_files_is_refused(tmp_path, filters):
    with pytest.raises(ValueError, match="(?s)Dataset D is defined in .*datasets_0.json.*datasets_1.json"):
        load(tmp_path, {"D": dataset([A])}, {"D": dataset([B])}, **filters)


def test_same_definition_read_twice_is_accepted(tmp_path):
    config = load(tmp_path, {"D": dataset([A])}, {"D": dataset([A])})
    assert config.filesets == {"D": dataset([A])}


@pytest.mark.parametrize("filters", [{}, {"year": ["2018"]}])
def test_file_in_two_datasets_of_a_sample_is_refused(tmp_path, filters):
    with pytest.raises(ValueError, match="1 file.s. in both datasets old and new"):
        load(tmp_path, {"old": dataset([A, B])}, {"new": dataset([B, C])}, **filters)


def test_same_cms_file_at_another_site_is_refused(tmp_path):
    other_site = "root://eoscms.cern.ch//eos/cms" + LFN.format("a")
    with pytest.raises(ValueError, match="in both datasets"):
        load(tmp_path, {"old": dataset([A]), "new": dataset([other_site])})


def test_private_files_are_compared_by_their_full_path(tmp_path):
    load(tmp_path, {"one": dataset(["root://t2-a//store/user/me/1.root"]),
                    "two": dataset(["root://t2-b//store/user/me/1.root"])})


def test_file_twice_in_a_dataset_is_refused(tmp_path):
    with pytest.raises(ValueError, match="1 file.s. twice in dataset D"):
        load(tmp_path, {"D": dataset([A, B, A])})


def test_file_in_two_samples_warns(tmp_path):
    with pytest.warns(UserWarning, match="samples SingleMu and DoubleMu"):
        config = load(tmp_path, {"one": dataset([A], "SingleMu"), "two": dataset([A], "DoubleMu")})
    assert list(config.filesets) == ["one", "two"]


def test_files_of_another_year(tmp_path):
    """MC files are reused for more years; the same data in two years is suspicious."""
    load(tmp_path, {y: dataset([A], "TT", y, "True") for y in ("2024", "2025", "2026")})
    with pytest.warns(UserWarning, match="data, years 2024 and 2025"):
        load(tmp_path, {y: dataset([A], year=y) for y in ("2024", "2025")})


def test_filtered_out_datasets_are_not_checked(tmp_path):
    config = load(tmp_path, {"old": dataset([A], "Old"), "new": dataset([A], "New")}, samples=["New"])
    assert list(config.filesets) == ["new"]


def test_datasets_can_be_loaded_again_from_other_files(tmp_path):
    """The datasets of a configuration can be replaced by their skim, which has the same names."""
    config = load(tmp_path, {"D": dataset([A])})
    skim = tmp_path / "skim.json"
    skim.write_text(json.dumps({"D": dataset(["skim.root"])}))
    config.datasets_cfg["jsons"] = [str(skim)]
    config.load_datasets()
    assert config.filesets["D"]["files"] == ["skim.root"]
