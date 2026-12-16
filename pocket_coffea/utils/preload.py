"""Read the branches of a remote chunk together instead of one after the other.

NanoEvents reads a branch when the processor first uses it, and waits for it: over
XRootD, that is one round trip to the storage per branch. Most chunks of a job use the
same branches, so ``preload_branches`` requests the ones already used by earlier chunks
of the process at the start of the chunk, without waiting for them.

Only the compressed bytes are requested ahead and they are dropped when they are used:
what is decompressed, and when, does not change.
"""
import logging
import threading

import uproot
from coffea.nanoevents.util import key_to_tuple
from uproot.source.chunk import Chunk
from uproot.source.futures import TrivialFuture

logger = logging.getLogger(__name__)

# Branches used so far in this process, for each key given to preload_branches
_used_branches = {}


class _Request:
    """One vector read in progress."""

    def __init__(self):
        self.done = threading.Event()
        self.data = {}  # (start, stop) -> bytes, empty if the read failed


def _is_remote(source):
    return isinstance(source, uproot.source.xrootd.XRootDSource)


def _vector_read(source, ranges, request):
    """Start an XRootD vector read of ``ranges``, filling ``request`` when it arrives.

    ``source.chunks`` is not used because it closes the file if the request fails, and
    the branches could then not be read in the normal way."""

    def callback(status, response, hosts):
        try:
            if status.error:
                logger.warning("Preloading branches failed, they are read one by one: %s", status.message)
            else:
                request.data = {(c.offset, c.offset + c.length): c.buffer for c in response.chunks}
        finally:
            request.done.set()

    status = source.file.vector_read(
        chunks=[(start, stop - start) for start, stop in ranges],
        timeout=int(source.timeout or 0),
        callback=callback,
    )
    if status.error:
        logger.warning("Preloading branches failed, they are read one by one: %s", status.message)
        request.done.set()


def _basket_ranges(tree, names, entry_start, entry_stop, max_size):
    branches = {branch.name: branch for branch in tree.branches}
    ranges = set()
    for name in names:
        if name not in branches:
            # e.g. a trigger path that is not in this file
            continue
        for _, item in branches[name].entries_to_ranges_or_baskets(entry_start, entry_stop):
            # the last basket can be stored in the tree itself: nothing to read
            if isinstance(item, tuple) and item[1] - item[0] <= max_size:
                ranges.add((int(item[0]), int(item[1])))
    return sorted(ranges)


def _start_reading(tree, names, entry_start, entry_stop):
    source = tree.file.source
    ranges = _basket_ranges(tree, names, entry_start, entry_stop, source._max_element_size)
    if not ranges:
        return
    pending = {}
    for i in range(0, len(ranges), source._max_num_elements):
        batch = ranges[i:i + source._max_num_elements]
        request = _Request()
        pending.update(dict.fromkeys(batch, request))
        _vector_read(source, batch, request)
        # coffea reports these as the bytes read
        source._num_requests += 1
        source._num_requested_chunks += len(batch)
        source._num_requested_bytes += sum(stop - start for start, stop in batch)

    read_normally = source.chunks

    def chunks(ranges, notifications):
        out, missing = {}, []
        for start, stop in ranges:
            request = pending.pop((int(start), int(stop)), None)
            data = None
            if request is not None:
                request.done.wait()
                data = request.data.pop((int(start), int(stop)), None)
            if data is None:
                missing.append((start, stop))
            else:
                out[start, stop] = Chunk(source, start, stop, TrivialFuture(data))
                notifications.put(out[start, stop])
        if missing:
            out.update(zip(missing, read_normally(missing, notifications)))
        return [out[start, stop] for start, stop in ranges]

    source.chunks = chunks


def preload_branches(events, key, names=(), learn=True):
    """Request the branches that this chunk is expected to use.

    These are ``names``, plus with ``learn`` the branches used by the earlier chunks of
    this process with the same ``key``. Does nothing if the file is not read over XRootD.

    Parameters
    ----------
    events : NanoEvents
        The events of the chunk, as given by coffea to the processor.
    key : hashable
        Chunks with the same key are expected to use the same branches.
    names : iterable of str
        Branches to request also in the first chunk. Those not in the file are ignored.
    learn : bool
        Record the branches used by this chunk and request those of the earlier ones.
    """
    factory = (getattr(events, "behavior", None) or {}).get("__events_factory__")
    mapping = getattr(factory, "_mapping", None)
    if not hasattr(mapping, "_column_source") or not hasattr(mapping, "get_column_handle"):
        # events not read from a file by coffea 0.7
        return
    uuid, treepath, entries = key_to_tuple(factory._partition_key)
    tree = mapping._column_source(uuid, treepath)
    if not isinstance(tree, uproot.TTree) or not _is_remote(tree.file.source):
        return

    names = set(names)
    if learn:
        used = _used_branches.setdefault(key, set())
        names |= used
        get_column_handle = mapping.get_column_handle

        def recording_get_column_handle(columnsource, name):
            used.add(name)
            return get_column_handle(columnsource, name)

        mapping.get_column_handle = recording_get_column_handle

    if names:
        entry_start, entry_stop = (int(x) for x in entries.split("-"))
        _start_reading(tree, names, entry_start, entry_stop)
