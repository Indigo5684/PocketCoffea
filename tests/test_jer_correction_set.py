"""get_jer_correction_set builds the JER evaluator without the pydantic schema (PERF-005).

The evaluator must be the same as the one built through correctionlib.schemav2, which
validated the whole file first: the same corrections, and the same values for every one
of them, JERSmear included.
"""
import gzip
import json
import os

import numpy as np
import pytest
from correctionlib.schemav2 import Correction, CorrectionSet

from pocket_coffea.lib import jets
from pocket_coffea.parameters import defaults

PTRES, SF, SFUNC = "V1_MC_PtResolution_AK4PFchs", "V1_MC_ScaleFactor_AK4PFchs", "V1_MC_SFUncertainty_AK4PFchs"


def reference_correction_set(jer_json, jer_tags):
    """The loader before PERF-005: parse and validate the file with pydantic."""
    with gzip.open(jer_json) as fin:
        cset = CorrectionSet.parse_raw(fin.read())
    cset.corrections = [c for c in cset.corrections if c.name in jer_tags]
    cset.compound_corrections = []
    cset.corrections.append(Correction.parse_obj(jets.JERSMEAR_SCHEMA))
    return cset.to_evaluator()


def _binned(name, inputs, edges, content, description=""):
    return {"name": name, "description": description, "version": 1, "inputs": inputs,
            "output": {"name": "out", "type": "real"},
            "data": {"nodetype": "binning", "input": inputs[0]["name"], "edges": edges,
                     "content": content, "flow": "clamp"}}


@pytest.fixture
def synthetic_jer_json(tmp_path):
    eta = {"name": "JetEta", "type": "real"}
    syst = {"name": "systematic", "type": "string"}
    sf_by_syst = lambda nom, up, down: {  # noqa: E731
        "nodetype": "category", "input": "systematic",
        "content": [{"key": "nom", "value": nom}, {"key": "up", "value": up},
                    {"key": "down", "value": down}]}
    cset = {
        "schema_version": 2,
        "description": "synthetic JER file",
        "corrections": [
            _binned(PTRES, [eta, {"name": "JetPt", "type": "real"}, {"name": "Rho", "type": "real"}],
                    [-5.0, 0.0, 5.0], [0.12, 0.08]),
            # the SF takes the systematic second, as in the real files
            {**_binned(SF, [eta, syst], [-5.0, 0.0, 5.0],
                       [sf_by_syst(1.10, 1.15, 1.05), sf_by_syst(1.20, 1.30, 1.10)])},
            _binned(SFUNC, [eta], [-5.0, 5.0], [0.05]),
            _binned("Unrelated_Correction", [eta], [-5.0, 5.0], [7.0]),
        ],
        "compound_corrections": [],
    }
    path = tmp_path / "jer.json.gz"
    with gzip.open(path, "wt") as f:
        json.dump(cset, f)
    return str(path)


def _inputs(correction, rng, n=2000):
    """Random inputs for every input of ``correction``, by name."""
    values = {
        "JetPt": rng.uniform(10, 1500, n), "JetEta": rng.uniform(-5.2, 5.2, n),
        "Rho": rng.uniform(0, 60, n), "EventID": rng.integers(0, 2**31, n),
        "GenPt": np.where(rng.random(n) < 0.3, -1.0, rng.uniform(5, 1500, n)),
        "JER": rng.uniform(0.02, 0.4, n), "JERsf": rng.uniform(0.9, 1.4, n),
    }
    out = []
    for inp in correction.inputs:
        if inp.type == "string":
            out.append(None)  # filled per systematic below
        elif inp.name in values:
            out.append(values[inp.name])
        else:
            out.append(rng.uniform(0, 100, n))
    return out


def assert_same_evaluator(new, ref):
    assert sorted(new.keys()) == sorted(ref.keys())
    rng = np.random.default_rng(42)
    for name in ref.keys():
        args = _inputs(ref[name], rng)
        strings = [i for i, inp in enumerate(ref[name].inputs) if inp.type == "string"]
        for syst in (["nom", "up", "down"] if strings else [None]):
            call = [syst if a is None else a for a in args]
            np.testing.assert_array_equal(new[name].evaluate(*call), ref[name].evaluate(*call),
                                          err_msg=f"{name} {syst}")


def test_no_pydantic_parse(synthetic_jer_json, monkeypatch):
    jets.get_jer_correction_set.cache_clear()
    ref = reference_correction_set(synthetic_jer_json, (PTRES, SF, SFUNC))

    def refuse(*args, **kwargs):
        raise AssertionError("the JER file must not be parsed with the pydantic schema")

    monkeypatch.setattr(CorrectionSet, "parse_raw", classmethod(refuse))
    monkeypatch.setattr(CorrectionSet, "parse_obj", classmethod(refuse))
    try:
        new = jets.get_jer_correction_set(synthetic_jer_json, (PTRES, SF, SFUNC))
    finally:
        jets.get_jer_correction_set.cache_clear()
    assert sorted(new.keys()) == sorted([PTRES, SF, SFUNC, "JERSmear"])
    assert_same_evaluator(new, ref)


def _real_jer_files():
    """(json_path, tags) of every JER file named in the default jet calibration."""
    try:
        params = defaults.get_default_parameters()
        factory = params.default_jets_calibration.factory_config_clib
    except Exception:  # no /cvmfs
        return []
    found = {}
    for jet_type, years in factory.items():
        for year, cfg in years.items():
            if "jer" not in cfg:
                continue
            try:
                path = cfg.json_path
            except Exception:
                continue
            if not os.path.exists(path):
                continue
            ptres = f"{cfg.jer}_PtResolution_{jet_type}"
            sf = f"{cfg.jer}_ScaleFactor_{jet_type}"
            found.setdefault((path, (ptres, sf, sf.replace("ScaleFactor", "SFUncertainty"))),
                             f"{jet_type}-{year}")
    return [pytest.param(path, tags, id=label) for (path, tags), label in found.items()]


REAL_FILES = _real_jer_files()


@pytest.mark.skipif(not REAL_FILES, reason="no JER file available under /cvmfs")
@pytest.mark.parametrize("jer_json, jer_tags", REAL_FILES)
def test_same_evaluator_as_pydantic_on_real_files(jer_json, jer_tags):
    jets.get_jer_correction_set.cache_clear()
    try:
        new = jets.get_jer_correction_set(jer_json, jer_tags)
    finally:
        jets.get_jer_correction_set.cache_clear()
    assert_same_evaluator(new, reference_correction_set(jer_json, jer_tags))
