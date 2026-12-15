"""Checks that statements and examples of the documentation under docs/ agree with the code.

Each test reads the page it checks, so that a later change of the code or of the page
that makes them disagree again fails here.
"""
import re
from pathlib import Path

import pytest

DOCS = Path(__file__).resolve().parent.parent / "docs"


def read_page(name):
    return (DOCS / name).read_text()


def test_documented_default_calibrator_sequence_matches_code():
    from pocket_coffea.lib.calibrators.common import default_calibrators_sequence

    names = [c.__name__ for c in default_calibrators_sequence]
    page = read_page("calibrators.md")
    match = re.search(r"`default_calibrators_sequence` runs these in the order `\[([^\]]*)\]`", page)
    assert match, "the calibrators page no longer states the default order"
    assert [n.strip() for n in match.group(1).split(",")] == names

    conf = read_page("configuration.md")
    block = re.search(r"default_calibrators_sequence = \[(.*?)\]", conf, re.S)
    assert [n.strip() for n in block.group(1).split(",") if n.strip()] == names


def _year_group(year):
    if year.startswith("20") and int(year[:4]) >= 2022:
        return "run3"
    return "v15" if year.endswith("_v15") else "v9"


def test_lepton_calibrator_year_table_matches_parameters():
    import yaml

    params = yaml.safe_load(
        (DOCS.parent / "pocket_coffea/parameters/lepton_scale_factors.yaml").read_text()
    )["lepton_scale_factors"]
    switches = {
        "ElectronsScaleCalibrator": params["electron_sf"]["scale_and_smearing"]["apply"],
        "MuonsCalibrator": params["muon_sf"]["scale_and_resolution"]["apply"],
        "MuonsRochesterCalibrator": params["muon_sf"]["rochester"]["apply"],
    }
    page = read_page("calibrators.md")
    for calibrator, apply in switches.items():
        row = re.search(rf"^\| `{calibrator}` \|[^|]*\|([^|]*)\|([^|]*)\|([^|]*)\|$", page, re.M)
        assert row, f"no row for {calibrator}"
        documented = dict(zip(["v9", "v15", "run3"], [c.strip() for c in row.groups()]))
        for year, on in apply.items():
            assert documented[_year_group(year)] == ("on" if on else "off"), (calibrator, year)
