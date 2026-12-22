"""Tests for the zero-event-chunk sum_genweights recovery mechanism.

Two pieces:
1. `save_skimed_dataset_definition` carries the pre-skim dataset-level totals
   (computed by the skim run before the skim mask, so they include input
   chunks that produced no surviving events) into the new dataset JSON.
2. `apply_skim_sumgenweights_override` reads those totals
   back at postprocess time and overrides the per-chunk-reconstructed totals
   in the accumulator, so the rescaling normalises to the original dataset.
"""
import json

import pytest

from pocket_coffea.utils.skim import (
    apply_skim_sumgenweights_override,
    save_skimed_dataset_definition,
)


# ----------------------- save_skimed_dataset_definition -----------------------

def _make_processing_out(initial=1000, after_skim=400, files=("a.root", "b.root"),
                         sum_gw=12345.6, sum_signof_gw=987.0):
    return {
        "datasets_metadata": {
            "by_dataset": {
                "TT_2018": {
                    "sample": "TT",
                    "year": "2018",
                    "isMC": "True",
                    "nevents": str(initial),
                    "size": "1000",
                }
            }
        },
        "cutflow": {
            "initial": {"TT_2018": initial},
            "skim": {"TT_2018": after_skim},
        },
        "skimmed_files": {"TT_2018": list(files)},
        "nskimmed_events": {"TT_2018": [after_skim // len(files)] * len(files)},
        "sum_genweights": {"TT_2018": sum_gw},
        "sum_signOf_genweights": {"TT_2018": sum_signof_gw},
    }


def test_save_skim_definition_carries_totals(tmp_path):
    """The new dataset JSON must include the pre-skim totals as floats."""
    out_file = tmp_path / "skim_dataset.json"
    save_skimed_dataset_definition(_make_processing_out(), str(out_file))

    written = json.loads(out_file.read_text())
    meta = written["TT_2018"]["metadata"]

    assert meta["isSkim"] == "True"
    assert meta["sum_genweights"] == pytest.approx(12345.6)
    assert meta["sum_signOf_genweights"] == pytest.approx(987.0)


def test_save_skim_definition_no_totals_when_absent(tmp_path):
    """Older skim outputs (no sum_genweights key) keep the legacy schema."""
    proc_out = _make_processing_out()
    proc_out.pop("sum_genweights")
    proc_out.pop("sum_signOf_genweights")

    out_file = tmp_path / "skim_dataset.json"
    save_skimed_dataset_definition(proc_out, str(out_file))

    meta = json.loads(out_file.read_text())["TT_2018"]["metadata"]
    assert "sum_genweights" not in meta
    assert "sum_signOf_genweights" not in meta


# ----------------------- postprocess override helper -----------------------

def _make_accumulator(sum_gw=80.0, sum_signof=60.0):
    """A stub accumulator carrying the per-chunk reconstructed (lossy) totals."""
    return {
        "sum_genweights": {"TT_2018": sum_gw},
        "sum_signOf_genweights": {"TT_2018": sum_signof},
    }


def _make_filesets(meta):
    return {"TT_2018": {"files": ["f.root"], "metadata": meta}}


def test_override_replaces_when_skim_and_totals_present():
    acc = _make_accumulator(sum_gw=80.0, sum_signof=60.0)
    filesets = _make_filesets({
        "sample": "TT", "isSkim": "True",
        "sum_genweights": 100.0, "sum_signOf_genweights": 75.0,
    })

    overridden = apply_skim_sumgenweights_override(acc, filesets)

    assert overridden == ["TT_2018"]
    assert acc["sum_genweights"]["TT_2018"] == pytest.approx(100.0)
    assert acc["sum_signOf_genweights"]["TT_2018"] == pytest.approx(75.0)


def test_override_noop_when_not_skim():
    acc = _make_accumulator()
    filesets = _make_filesets({
        "sample": "TT", "isSkim": "False",
        "sum_genweights": 100.0,
    })

    overridden = apply_skim_sumgenweights_override(acc, filesets)

    assert overridden == []
    assert acc["sum_genweights"]["TT_2018"] == pytest.approx(80.0)


def test_override_noop_when_metadata_missing_totals():
    """Old-style skim datasets (no totals embedded) must fall through silently."""
    acc = _make_accumulator()
    filesets = _make_filesets({"sample": "TT", "isSkim": "True"})

    overridden = apply_skim_sumgenweights_override(acc, filesets)

    assert overridden == []
    assert acc["sum_genweights"]["TT_2018"] == pytest.approx(80.0)
    assert acc["sum_signOf_genweights"]["TT_2018"] == pytest.approx(60.0)


def test_override_accepts_bool_and_string_isSkim_flags():
    """isSkim is historically written as 'True' (string); also accept bool True."""
    for is_skim_value in (True, "True", "true"):
        acc = _make_accumulator()
        filesets = _make_filesets({
            "sample": "TT", "isSkim": is_skim_value,
            "sum_genweights": 200.0,
        })
        apply_skim_sumgenweights_override(acc, filesets)
        assert acc["sum_genweights"]["TT_2018"] == pytest.approx(200.0)


def test_override_only_acts_on_listed_datasets():
    """A dataset present in accumulator but not in filesets is left alone."""
    acc = _make_accumulator()
    acc["sum_genweights"]["UnknownDS"] = 999.0
    filesets = _make_filesets({"sample": "TT", "isSkim": "True", "sum_genweights": 100.0})

    apply_skim_sumgenweights_override(acc, filesets)
    assert acc["sum_genweights"]["UnknownDS"] == pytest.approx(999.0)


# ----------------------- read_skimmed_file -----------------------

def test_read_skimmed_file_local(tmp_path):
    import numpy as np
    import uproot
    from pocket_coffea.utils.skim import read_skimmed_file

    assert read_skimmed_file(str(tmp_path / "missing.root"), True) is None
    empty = tmp_path / "empty.root"
    empty.touch()
    assert read_skimmed_file(str(empty), True) is None
    good = tmp_path / "good.root"
    with uproot.recreate(good) as f:
        f["Events"] = {"genWeight": np.array([1.0, 2.0, -0.5]), "event": np.arange(3)}
    assert read_skimmed_file(str(good), True) == (3, 2.5)
    assert read_skimmed_file(str(good), False) == (3, None)
    # truncated file (killed copy) must be rejected
    trunc = tmp_path / "trunc.root"
    trunc.write_bytes(good.read_bytes()[: good.stat().st_size // 2])
    assert read_skimmed_file(str(trunc), True) is None


def test_read_skimmed_file_sum_has_the_skim_type(tmp_path):
    """A resubmitted job reads sum_genweights_skimmed back from the skimmed
    file; it must have the type export_skimmed_chunk gives it (ak.sum of the
    float32 genWeight), or merge-outputs fails with a type mismatch between
    the outputs of first and resubmitted jobs."""
    import awkward as ak
    import numpy as np
    import uproot
    from pocket_coffea.utils.skim import read_skimmed_file

    weights = np.array([1.5, 2.25, -0.5], dtype=np.float32)
    good = tmp_path / "good.root"
    with uproot.recreate(good) as f:
        f["Events"] = {"genWeight": weights, "event": np.arange(3)}
    nevents, sumw = read_skimmed_file(str(good), True)
    skimmed = ak.sum(ak.Array(weights))
    assert nevents == 3
    assert type(sumw) is type(skimmed) is np.float32
    assert sumw == skimmed


# ----------------------- only part of the skim processed -----------------------

SKIM_META = {"sample": "TT", "isSkim": "True", "nevents": "400",
             "sum_genweights": 100.0, "sum_signOf_genweights": 75.0}


def test_override_skipped_when_only_part_of_the_skim_was_processed(caplog):
    acc = _make_accumulator(sum_gw=50.0, sum_signof=37.0)
    acc["cutflow"] = {"initial": {"TT_2018": 200}}

    with caplog.at_level("WARNING"):
        overridden = apply_skim_sumgenweights_override(acc, _make_filesets(dict(SKIM_META)))

    assert overridden == []
    assert acc["sum_genweights"]["TT_2018"] == 50.0
    assert acc["sum_signOf_genweights"]["TT_2018"] == 37.0
    assert "TT_2018: 200 events processed" in caplog.text and "nevents=400" in caplog.text


def test_override_applied_when_the_whole_skim_was_processed(caplog):
    acc = _make_accumulator()
    acc["cutflow"] = {"initial": {"TT_2018": 400}}

    with caplog.at_level("WARNING"):
        assert apply_skim_sumgenweights_override(acc, _make_filesets(dict(SKIM_META))) == ["TT_2018"]

    assert acc["sum_genweights"]["TT_2018"] == 100.0
    assert acc["sum_signOf_genweights"]["TT_2018"] == 75.0
    assert caplog.text == ""


@pytest.mark.parametrize("method, argument", [("filter_dataset", 1), ("filter_dataset_by_events", 200)])
def test_removing_files_removes_the_stored_totals(method, argument):
    from pocket_coffea.utils.configurator import Configurator

    def filtered(files, argument, **changes):
        config = Configurator.__new__(Configurator)
        config.filesets = {"TT_2018": {"files": files, "metadata": {**SKIM_META, **changes}}}
        getattr(config, method)(argument)
        return config.filesets["TT_2018"]["metadata"]

    partial = filtered(["a.root", "b.root"], argument)
    assert partial["nevents"] == "200"
    assert "sum_genweights" not in partial and "sum_signOf_genweights" not in partial
    assert filtered(["a.root"], argument) == SKIM_META
    # the metadata of a dataset that is not a skim are left alone
    assert filtered(["a.root", "b.root"], argument, isSkim="False")["sum_genweights"] == 100.0


@pytest.mark.parametrize("genweight", ["genWeight", "signOf_genWeight"])
@pytest.mark.parametrize("limit_files", [False, True])
def test_part_of_a_skim_is_normalised_to_the_part_processed(tmp_path, genweight, limit_files):
    """The analysis of one of the two skimmed files gives the yield of the input of that file,
    also when the sum of the signs is used. Needs /cvmfs for the default parameters."""
    import awkward as ak
    import numpy as np
    import uproot
    from coffea import processor
    from coffea.nanoevents import NanoAODSchema
    from pocket_coffea.lib.cut_functions import get_nObj_min
    from pocket_coffea.lib.hist_manager import Axis, HistConf
    from pocket_coffea.lib.weights.common import common_weights
    from pocket_coffea.parameters import defaults
    from pocket_coffea.parameters.cuts import passthrough
    from pocket_coffea.utils.configurator import Configurator
    from pocket_coffea.workflows.base import BaseProcessorABC

    class JetCounter(BaseProcessorABC):
        def apply_object_preselection(self, variation):
            self.events["JetGood"] = self.events.Jet

        def count_objects(self, variation):
            self.events["nJetGood"] = ak.num(self.events.JetGood)

    def write_definition(name, files, nevents):
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps({"TT_2018": {"files": files, "metadata": {
            "sample": "TT", "year": "2018", "isMC": "True", "xsec": "88.29", "nevents": str(nevents)}}}))
        return path

    def run(definition, skimdir=None, nfiles=None):
        cfg = Configurator(
            parameters=defaults.get_default_parameters(),
            datasets={"jsons": [str(definition)],
                      "filter": {"samples": ["TT"], "samples_exclude": [], "year": ["2018"]}},
            workflow=JetCounter, skim=[get_nObj_min(1, minpt=20.0, coll="Jet")], save_skimmed_files=skimdir,
            preselections=[passthrough], categories={"baseline": [passthrough]},
            weights={"common": {"inclusive": [genweight, "lumi", "XS"], "bycategory": {}}, "bysample": {}},
            weights_classes=common_weights, calibrators=[],
            variations={"weights": {"common": {"inclusive": [], "bycategory": {}}, "bysample": {}}},
            variables={"n": HistConf([Axis(coll="events", field="nJetGood", bins=4, start=0, stop=4, label="n")])},
            columns={})
        cfg.load()
        if nfiles:
            cfg.filter_dataset(nfiles)
        runner = processor.Runner(executor=processor.IterativeExecutor(status=False), chunksize=1000,
                                  schema=NanoAODSchema, format="root")
        return runner(cfg.filesets, treename="Events", processor_instance=cfg.processor_instance)

    files = []
    for i, n in enumerate((600, 900)):
        pt = np.where(np.arange(n) % 3 == 0, 50.0, 10.0).astype(np.float32)  # 1/3 passes the skim
        ones = ak.unflatten(np.ones(n, np.float32), np.ones(n, int))
        jets = {"pt": ak.unflatten(pt, np.ones(n, int)), "eta": ones, "phi": ones, "mass": ones}
        files.append(str(tmp_path / f"input_{i}.root"))
        with uproot.recreate(files[-1]) as f:
            f["Events"] = {"Jet": ak.zip(jets), "event": np.arange(n, dtype=np.uint64),
                           "run": np.ones(n, np.uint32), "luminosityBlock": np.ones(n, np.uint32),
                           "genWeight": np.where(np.arange(n) % 5 == 0, -70.0, 70.0).astype(np.float32)}

    skim = run(write_definition("input", files, 1500), skimdir=str(tmp_path / "skim"))
    skimmed = tmp_path / "skimmed.json"
    save_skimed_dataset_definition(skim, str(skimmed))
    if not limit_files:
        definition = json.loads(skimmed.read_text())
        definition["TT_2018"]["files"] = definition["TT_2018"]["files"][:1]
        skimmed.write_text(json.dumps(definition))

    on_skim = run(skimmed, nfiles=1 if limit_files else None)
    direct = run(write_definition("first", files[:1], 600))

    def total(out):
        return out["variables"]["n"]["TT"]["TT_2018"][{"cat": "baseline", "variation": "nominal"}].sum(flow=True).value

    assert total(on_skim) == pytest.approx(total(direct), rel=1e-6)
    for key in ("sum_genweights", "sum_signOf_genweights"):
        assert on_skim[key]["TT_2018"] == pytest.approx(direct[key]["TT_2018"], rel=1e-6)
    assert type(on_skim["sum_signOf_genweights"]["TT_2018"]) is type(direct["sum_signOf_genweights"]["TT_2018"])
