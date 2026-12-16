"""Over XRootD, the branches of a chunk are requested together, not one by one.

Offline: a local file is read through a source that counts the requests, with the
vector read of XRootD replaced by a read of the local file.
"""
from types import SimpleNamespace

import awkward as ak
import numpy as np
import pytest
import uproot
from coffea.nanoevents import NanoAODSchema, NanoEventsFactory

from pocket_coffea.utils import preload
from pocket_coffea.workflows.base import BaseProcessorABC

BRANCHES = ["genWeight", "nJet", "Jet_pt", "Jet_eta", "Jet_phi", "Jet_mass"]
N_EVENTS = 1000
CHUNK = 250


@pytest.fixture
def nano_file(tmp_path):
    rng = np.random.default_rng(1)
    counts = rng.integers(1, 6, N_EVENTS)
    jets = ak.unflatten(
        ak.zip({f: rng.uniform(0, 100, counts.sum()) for f in ("pt", "eta", "phi", "mass")}), counts)
    gen_weight = rng.normal(size=N_EVENTS)
    fname = str(tmp_path / "nano.root")
    with uproot.recreate(fname) as f:
        for start in range(0, N_EVENTS, 100):  # one basket per 100 events
            data = {"genWeight": gen_weight[start:start + 100], "Jet": ak.packed(jets[start:start + 100])}
            if start == 0:
                f["Events"] = data
            else:
                f["Events"].extend(data)
    return fname


class Remote:
    """Makes the sources look remote and records what is requested from them."""

    def __init__(self, fname):
        self.fname = fname
        self.fail = False
        self.ahead = []  # ranges of each vector read of the preloading
        self.normal = []  # ranges of each read made when a branch is used

    def vector_read(self, source, ranges, request):
        self.ahead.append(ranges)
        if not self.fail:
            with open(self.fname, "rb") as f:
                for start, stop in ranges:
                    f.seek(start)
                    request.data[start, stop] = f.read(stop - start)
        request.done.set()

    def open(self, entry_start=0, entry_stop=CHUNK):
        file = uproot.open(self.fname)
        source = file.file.source
        source._max_num_elements, source._max_element_size = 1024, 2**21
        read = source.chunks

        def chunks(ranges, notifications):
            self.normal.append(list(ranges))
            return read(ranges, notifications)

        source.chunks = chunks
        events = NanoEventsFactory.from_root(
            file, entry_start=entry_start, entry_stop=entry_stop, schemaclass=NanoAODSchema,
        ).events()
        self.ahead.clear()
        self.normal.clear()
        return events


@pytest.fixture
def remote(nano_file, monkeypatch):
    remote = Remote(nano_file)
    monkeypatch.setattr(preload, "_is_remote", lambda source: True)
    monkeypatch.setattr(preload, "_vector_read", remote.vector_read)
    monkeypatch.setattr(preload, "_used_branches", {})
    return remote


def tree_of(events):
    factory = events.behavior["__events_factory__"]
    uuid, treepath, _ = preload.key_to_tuple(factory._partition_key)
    return factory._mapping._column_source(uuid, treepath)


def use(events):
    jets = events.Jet
    return [ak.to_list(x) for x in (events.genWeight, jets.pt, jets.eta, jets.phi, jets.mass)]


def expected(fname, entry_start=0, entry_stop=CHUNK):
    return use(NanoEventsFactory.from_root(
        fname, entry_start=entry_start, entry_stop=entry_stop, schemaclass=NanoAODSchema).events())


def test_later_chunks_read_the_used_branches_in_one_request(remote):
    events = remote.open()
    preload.preload_branches(events, key="a")
    assert use(events) == expected(remote.fname)
    assert remote.ahead == []
    assert len(remote.normal) >= 5  # one per branch

    for start in range(CHUNK, N_EVENTS, CHUNK):
        events = remote.open(start, start + CHUNK)
        preload.preload_branches(events, key="a")
        assert use(events) == expected(remote.fname, start, start + CHUNK)
        assert len(remote.ahead) == 1
        assert remote.normal == []

    # another key has not learned anything
    events = remote.open()
    preload.preload_branches(events, key="b")
    assert remote.ahead == []


def test_listed_branches_are_requested_in_the_first_chunk(remote):
    events = remote.open()
    preload.preload_branches(events, key="a", names=BRANCHES + ["HLT_NotInThisFile"], learn=False)
    assert use(events) == expected(remote.fname)
    assert len(remote.ahead) == 1
    assert remote.normal == []
    assert preload._used_branches == {}


def test_unlisted_branches_and_second_reads_are_read_normally(remote):
    events = remote.open()
    preload.preload_branches(events, key="a", names=["Jet_pt"])
    assert use(events) == expected(remote.fname)
    assert len(remote.normal) >= 3
    # read again when coffea's cache has dropped the array
    again = tree_of(events)["Jet_pt"].array(entry_stop=CHUNK)
    assert ak.to_list(again) == ak.to_list(events.Jet.pt)


def test_vector_reads_are_split_at_the_limit_of_the_server(remote):
    events = remote.open()
    tree_of(events).file.source._max_num_elements = 4
    preload.preload_branches(events, key="a", names=BRANCHES)
    assert len(remote.ahead) > 1
    assert max(len(ranges) for ranges in remote.ahead) == 4
    assert use(events) == expected(remote.fname)
    assert remote.normal == []


def test_failed_request_falls_back_to_the_normal_read(remote):
    remote.fail = True
    events = remote.open()
    preload.preload_branches(events, key="a", names=BRANCHES)
    assert use(events) == expected(remote.fname)
    assert len(remote.ahead) == 1
    assert len(remote.normal) >= 5


@pytest.mark.parametrize("start_error,reply_error", [(True, False), (False, True), (False, False)])
def test_xrootd_vector_read(start_error, reply_error):
    """The callback always releases the readers, and keeps the data by byte range."""
    def vector_read(chunks, timeout, callback):
        assert chunks == [(10, 5), (40, 2)]
        assert timeout == 60
        if not start_error:
            callback(SimpleNamespace(error=reply_error, message="expired"), SimpleNamespace(chunks=[
                SimpleNamespace(offset=10, length=5, buffer=b"abcde"),
                SimpleNamespace(offset=40, length=2, buffer=b"fg")]), None)
        return SimpleNamespace(error=start_error, message="no connection")

    source = SimpleNamespace(timeout=60, file=SimpleNamespace(vector_read=vector_read))
    request = preload._Request()
    preload._vector_read(source, [(10, 15), (40, 42)], request)
    assert request.done.is_set()
    assert request.data == ({} if start_error or reply_error else {(10, 15): b"abcde", (40, 42): b"fg"})


def test_local_files_are_not_preloaded(nano_file, monkeypatch):
    monkeypatch.setattr(preload, "_vector_read", lambda *args: pytest.fail("local file preloaded"))
    events = NanoEventsFactory.from_root(nano_file, schemaclass=NanoAODSchema).events()
    preload.preload_branches(events, key="local", names=BRANCHES)
    assert use(events) == expected(nano_file, 0, N_EVENTS)
    # events that do not come from a file
    preload.preload_branches(ak.Array({"x": [1, 2]}), key="local", names=["x"])


@pytest.mark.parametrize("options,save_skims,called", [
    ({}, None, {"names": (), "learn": True}),
    (None, None, {"names": (), "learn": True}),
    ({"preload_branches": ["Jet_pt"]}, None, {"names": ["Jet_pt"], "learn": True}),
    ({"preload_branches": ["Jet_pt"]}, "skims", {"names": ["Jet_pt"], "learn": False}),
    ({"preload_branches": False}, None, None),
])
def test_workflow_option(monkeypatch, options, save_skims, called):
    calls = []
    monkeypatch.setattr("pocket_coffea.workflows.base.preload_branches",
                        lambda events, key, **kwargs: calls.append(kwargs))
    processor = SimpleNamespace(workflow_options=options, events=None, _isMC=True,
                                cfg=SimpleNamespace(save_skimmed_files=save_skims))
    BaseProcessorABC.preload_branches(processor)
    assert calls == ([] if called is None else [called])
