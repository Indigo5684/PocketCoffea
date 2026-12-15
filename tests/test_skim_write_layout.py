"""Skimmed chunks must keep the flat NanoAOD branch layout, so that they can be read
back with NanoAODSchema (test_skimming reprocesses its own skims).

With uproot 5, assigning a dict of jagged records (``fout["Events"] = {...}``) writes
structured branches (``Jet``, ``Jet.pt``); the skim must use ``nJet`` / ``Jet_pt``.
Offline: the input file is synthetic.
"""
import awkward as ak
import numpy as np
import uproot
from coffea.nanoevents import NanoAODSchema, NanoEventsFactory

from pocket_coffea.utils.skim import write_events_tree


def _write_input(path):
    # Three events: Jet with a genJetIdx cross-reference, GenJet, and a GenPart
    # tree (mother indices) so that NanoAODSchema builds its derived index fields.
    jets = ak.zip({
        "pt": ak.Array([[50.0, 30.0], [], [40.0]]),
        "eta": ak.Array([[0.1, -1.0], [], [2.0]]),
        "phi": ak.Array([[0.5, 1.0], [], [-2.0]]),
        "mass": ak.Array([[5.0, 3.0], [], [4.0]]),
        "genJetIdx": ak.Array([[0, -1], [], [0]]),
    })
    genjets = ak.zip({
        "pt": ak.Array([[48.0], [20.0], [39.0]]),
        "eta": ak.Array([[0.1], [0.0], [2.0]]),
        "phi": ak.Array([[0.5], [0.0], [-2.0]]),
        "mass": ak.Array([[5.0], [1.0], [4.0]]),
    })
    genpart = ak.zip({
        "pt": ak.Array([[0.0, 0.0, 30.0], [0.0, 10.0], [0.0, 0.0, 5.0]]),
        "eta": ak.Array([[0.0, 0.0, 0.5], [0.0, 1.0], [0.0, 0.0, -1.0]]),
        "phi": ak.Array([[0.0, 0.0, 1.0], [0.0, 2.0], [0.0, 0.0, -1.0]]),
        "mass": ak.Array([[173.0, 173.0, 0.1], [91.0, 0.1], [125.0, 125.0, 4.8]]),
        "pdgId": ak.Array([[6, 6, 5], [23, 13], [25, 25, 5]]),
        "status": ak.Array([[22, 52, 23], [62, 1], [22, 62, 23]]),
        "statusFlags": ak.Array([[0, 0, 0], [0, 0], [0, 0, 0]]),
        "genPartIdxMother": ak.Array([[-1, 0, 1], [-1, 0], [-1, 0, 1]]),
    })
    with uproot.recreate(path) as f:
        f.mktree("Events", {
            "run": np.ones(3, dtype=np.uint32),
            "luminosityBlock": np.ones(3, dtype=np.uint32),
            "event": np.arange(3, dtype=np.uint64),
            "genWeight": np.ones(3, dtype=np.float32),
            "Jet": jets,
            "GenJet": genjets,
            "GenPart": genpart,
        })


def test_skim_keeps_nanoaod_layout_and_reads_back(tmp_path):
    src = str(tmp_path / "nano.root")
    _write_input(src)
    events = NanoEventsFactory.from_root({src: "Events"}, schemaclass=NanoAODSchema).events()

    skim = str(tmp_path / "skim.root")
    with uproot.recreate(skim) as fout:
        write_events_tree(fout, events)

    keys = uproot.open(skim)["Events"].keys()
    for branch in ("nJet", "Jet_pt", "Jet_genJetIdx", "nGenPart", "GenPart_genPartIdxMother", "genWeight"):
        assert branch in keys, f"{branch} missing from the skim: {keys}"
    assert not any("." in k for k in keys), f"structured (non-NanoAOD) branches written: {keys}"

    # Read the skim back as the second pass of test_skimming does: NanoAODSchema on a
    # chunk that does not start at entry 0, touching the derived parent indices.
    back = NanoEventsFactory.from_root(
        {skim: "Events"}, schemaclass=NanoAODSchema, entry_start=1, entry_stop=3
    ).events()
    assert ak.to_list(back.Jet.pt) == [[], [40.0]]
    assert ak.to_list(back.Jet.matched_gen.pt) == [[], [39.0]]
    assert ak.to_list(back.GenPart.distinctParent.pdgId) == [[None, 23], [None, None, 25]]
