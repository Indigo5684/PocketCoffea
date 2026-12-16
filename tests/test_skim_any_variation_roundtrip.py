"""An analysis run on a ``presel_any_variation`` skim selects the events of a direct run.

That skim mode keeps the events that pass the preselection in at least one calibration
variation. The promise holds only if the calibrators give each object the same corrected
pT when they run again on the skimmed file, which has another file UUID, other entry
ranges and other chunks. The electron smearing is the calibration that draws random numbers.

Offline: synthetic NanoAOD written with uproot, coffea's iterative executor. The default
parameters and the EGM correction file need /cvmfs.
"""
import json
import os

import awkward as ak
import numpy as np
import pytest
import uproot
from coffea import processor
from coffea.nanoevents import NanoAODSchema

from pocket_coffea.lib.calibrators.common.common import ElectronsScaleCalibrator
from pocket_coffea.lib.cut_functions import get_nObj_min
from pocket_coffea.lib.weights.common import common_weights
from pocket_coffea.parameters import defaults
from pocket_coffea.parameters.cuts import passthrough
from pocket_coffea.utils.configurator import Configurator
from pocket_coffea.utils.skim import save_skimed_dataset_definition
from pocket_coffea.workflows.base import BaseProcessorABC

YEAR = "2022_preEE"
DATASET = f"DY_{YEAR}"
N_EVENTS = 4000
PT_CUT = 30.0
VARIATIONS = {"nominal", "ele_scaleUp", "ele_scaleDown", "ele_smearUp", "ele_smearDown"}


class SelectedEvents(BaseProcessorABC):
    """Select on the calibrated electron pT and record the selected events of each variation."""

    def apply_object_preselection(self, variation):
        self.events["ElectronGood"] = self.events.Electron[self.events.Electron.pt > PT_CUT]

    def count_objects(self, variation):
        self.events["nElectronGood"] = ak.num(self.events.ElectronGood)

    def process_extra_after_presel(self, variation):
        selected = self.output.setdefault("selected_events", {})
        selected[variation] = set(ak.to_list(self.events.event))


def write_nano(path):
    """Electrons within a few smearing widths of the cut, so that many events can cross it."""
    rng = np.random.default_rng(1)
    n_ele = rng.integers(0, 3, N_EVENTS)

    def electrons(low, high):
        return ak.unflatten(rng.uniform(low, high, n_ele.sum()).astype(np.float32), n_ele)

    eta = electrons(-2.4, 2.4)
    with uproot.recreate(path) as f:
        f["Events"] = {
            "run": np.ones(N_EVENTS, np.uint32),
            "luminosityBlock": rng.integers(1, 500, N_EVENTS).astype(np.uint32),
            "event": np.arange(N_EVENTS, dtype=np.uint64) + np.uint64(3_000_000_000),
            "genWeight": np.ones(N_EVENTS, np.float32),
            "Electron": ak.zip({
                "pt": electrons(PT_CUT - 5, PT_CUT + 5),
                "eta": eta,
                "phi": electrons(-3.1, 3.1),
                "mass": ak.zeros_like(eta),
                "deltaEtaSC": electrons(-0.01, 0.01),
                "r9": electrons(0.5, 1.0),
                "energyErr": electrons(0.5, 3.0),
                "seedGain": ak.values_astype(ak.full_like(eta, 12), np.uint8),
            }),
        }


def run(params, dataset, chunksize, skimdir=None):
    cfg = Configurator(
        parameters=params,
        datasets={"jsons": [dataset], "filter": {"samples": ["DY"], "samples_exclude": [], "year": [YEAR]}},
        workflow=SelectedEvents,
        workflow_options={"skim_mode": "presel_any_variation"} if skimdir else {},
        skim=[passthrough],
        save_skimmed_files=skimdir,
        preselections=[get_nObj_min(1, coll="ElectronGood")],
        categories={"baseline": [passthrough]},
        weights={"common": {"inclusive": ["genWeight", "lumi", "XS"], "bycategory": {}}, "bysample": {}},
        weights_classes=common_weights,
        calibrators=[ElectronsScaleCalibrator],
        variations={"weights": {"common": {"inclusive": [], "bycategory": {}}, "bysample": {}},
                    "shape": {"common": {"inclusive": [ElectronsScaleCalibrator.name]}}},
        variables={},
        columns={},
    )
    cfg.load()
    runner = processor.Runner(executor=processor.IterativeExecutor(status=False), chunksize=chunksize,
                              schema=NanoAODSchema, format="root")
    return runner(cfg.filesets, treename="Events", processor_instance=cfg.processor_instance)


def test_rerun_on_presel_any_variation_skim_selects_the_same_events(tmp_path):
    try:
        params = defaults.get_default_parameters()
    except FileNotFoundError as err:
        pytest.skip(f"default parameters need /cvmfs: {err}")
    egm_file = params.lepton_scale_factors.electron_sf.scale_and_smearing.correctionlib_config[YEAR].file
    if not os.path.exists(egm_file):
        pytest.skip(f"{egm_file} not available")

    nano, dataset, skim_dataset = (str(tmp_path / name) for name in ("nano.root", "input.json", "skimmed.json"))
    write_nano(nano)
    with open(dataset, "w") as f:
        json.dump({DATASET: {"metadata": {"sample": "DY", "year": YEAR, "isMC": "True", "xsec": "1.0",
                                          "nevents": str(N_EVENTS)},
                             "files": [nano]}}, f)

    direct = run(params, dataset, chunksize=1000)["selected_events"]
    skim = run(params, dataset, chunksize=1000, skimdir=str(tmp_path / "skim"))
    save_skimed_dataset_definition(skim, skim_dataset)
    # another chunk size, so that the chunks of the skim are not those of the input
    on_skim = run(params, skim_dataset, chunksize=700)["selected_events"]

    assert set(direct) == set(on_skim) == VARIATIONS
    # The comparison is not trivial: the skim drops events, and the variations select different ones
    n_skimmed = sum(skim["nskimmed_events"][DATASET])
    assert len(direct["nominal"]) < n_skimmed < N_EVENTS
    assert n_skimmed == len(set().union(*direct.values()))

    for variation in sorted(VARIATIONS):
        lost = direct[variation] - on_skim[variation]
        gained = on_skim[variation] - direct[variation]
        assert not lost and not gained, (
            f"{variation}: of {len(direct[variation])} events selected in the direct run, {len(lost)} are not "
            f"selected on the skim, and {len(gained)} others are")
