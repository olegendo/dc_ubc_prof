"""The weight file for the linker option --function-weights: entries, size,
fetches, call and conflicts lines.

A piece is the code of one cache line of 32 bytes, counted from the start of
its function."""

import collections

import numpy as np

from .flow import CALL

LINE = 32
MAX_FETCHES = 64                # counts in one fetches line
MAX_GAP = 3                     # chunks without a count inside a line

SPREAD_ROUNDS = 150

MIN_CONFLICT = 1e-4             # share of all line entries
MAX_CONFLICTS = 400000


class Pieces:
    """Numbering of the pieces of all functions."""

    def __init__(self, graph):
        count = (graph.func_size + LINE - 1) // LINE + 1
        self.first = np.concatenate(([0], np.cumsum(count)))
        self.total = int(self.first[-1])
        self.func = np.repeat(np.arange(graph.n_funcs), count)
        self.offset = (np.arange(self.total) - self.first[self.func]) * LINE
        begin = graph.start - graph.func_start[graph.func]
        end = np.minimum(graph.end - graph.func_start[graph.func],
                         graph.func_size[graph.func])
        base = self.first[graph.func]
        self.block_first = base + begin // LINE
        self.block_last = base + np.maximum(begin, end - 1) // LINE


def line_entries(graph, flow, pieces):
    """How often the execution enters each piece from another one."""
    entries = np.zeros(pieces.total)
    first, last, count = pieces.block_first, pieces.block_last, flow.count
    for i in np.where((count > 0) & (last > first))[0]:
        entries[first[i] + 1:last[i] + 1] += count[i]
    src, dst = graph.edge_src, graph.edge_dst
    enters = (graph.kind[src] == CALL) | (last[src] != first[dst])
    np.add.at(entries, first[dst[enters]],
              (count[src] * flow.edge_prob)[enters])
    to = graph.entry[flow.call_func]
    use = to >= 0
    np.add.at(entries, first[to[use]],
              (count[flow.call_block] * flow.call_share)[use])
    return entries


def block_profiles(graph, flow, phases, block_of):
    """Distribution of each block over the phases of the program.  Blocks
    without a count have the mean of their neighbours in the flow."""
    n, n_bins = graph.n_blocks, phases.n_bins
    profile = np.zeros((n, n_bins), np.float32)
    known = np.zeros(n, bool)
    for addr, block in block_of.items():
        own = phases.profile(addr)
        if own is not None and flow.count[block] > 0:
            profile[block] += own
            known[block] = True
    profile[known] /= profile[known].sum(1, keepdims=True)
    edge = flow.count[graph.edge_src] * flow.edge_prob
    call = flow.count[flow.call_block] * flow.call_share
    to = graph.entry[flow.call_func]
    a = np.concatenate((graph.edge_src, flow.call_block))
    b = np.concatenate((graph.edge_dst, to))
    w = np.concatenate((edge, call))
    use = (w > 0.01) & (b >= 0)
    a, b, w = a[use], b[use], w[use]
    a, b, w = (np.concatenate((a, b)), np.concatenate((b, a)),
               np.concatenate((w, w)))
    degree = np.bincount(a, w, n)
    free = ~known & (degree > 0)
    profile[~known] = phases.share
    _average(profile, free, a, b, (w / np.maximum(degree, 1e-9)[a]))
    return profile


def _average(profile, free, a, b, share):
    """Replace the rows FREE by the mean of their neighbours, many times.
    Edge: row A has SHARE of row B."""
    use = free[a]
    a, b, share = a[use], b[use], share[use].astype(np.float32)
    if not len(a):
        return
    # Rows sorted by the number of neighbours: the first neighbour of all
    # rows, then the second one of those that have it, and so on.
    order = np.lexsort((b, a))
    a, b, share = a[order], b[order], share[order]
    rows, begin, count = np.unique(a, return_index=True, return_counts=True)
    by_count = np.argsort(-count, kind="stable")
    rows, begin, count = rows[by_count], begin[by_count], count[by_count]
    steps = []
    for k in range(count[0]):
        having = int(np.searchsorted(-count, -k, "left"))
        steps.append((having, b[begin[:having] + k],
                      share[begin[:having] + k, None]))
    for _ in range(SPREAD_ROUNDS):
        new = np.zeros((len(rows), profile.shape[1]), np.float32)
        for having, source, weight in steps:
            new[:having] += weight * profile[source]
        profile[rows] = new


def piece_profiles(graph, flow, pieces, entries, profile):
    """The pieces with many line entries, and their entries per phase."""
    hot = np.where(entries > MIN_CONFLICT / 2 * entries.sum())[0]
    row = np.full(pieces.total, -1)
    row[hot] = np.arange(len(hot))
    result = np.zeros((len(hot), profile.shape[1]), np.float32)
    for i in np.where(flow.count > 0)[0]:
        for piece in range(pieces.block_first[i], pieces.block_last[i] + 1):
            if row[piece] >= 0:
                result[row[piece]] += np.float32(flow.count[i]) * profile[i]
    scale = entries[hot] / np.maximum(result.sum(1), 1e-9)
    return hot, (result * scale[:, None]).astype(np.float32)


def conflicts(pieces, entries, hot, in_time):
    """How often two pieces evict each other if they share a cache set, as
    (piece, piece, number).  Inside of a phase they are taken as
    independent: 2 a b / (a + b)."""
    limit = MIN_CONFLICT * entries.sum()
    func = pieces.func[hot]
    found = []
    for i in range(len(hot) - 1):
        bins = in_time[i] > 0
        a = in_time[i, bins]
        b = in_time[i + 1:, bins]
        number = (2 * a * b / (a + b)).sum(1)
        for j in np.where((number > limit)
                          & (func[i + 1:] != func[i]))[0].tolist():
            found.append((int(hot[i]), int(hot[i + 1 + j]),
                          float(number[j])))
    found.sort(key=lambda x: (-x[2], x[0], x[1]))
    return found[:MAX_CONFLICTS]


def fetches(graph, flow):
    """function -> chunk of 4 bytes -> executed instructions."""
    result = collections.defaultdict(lambda: collections.defaultdict(float))
    for i in np.where(flow.count > 0)[0]:
        func = int(graph.func[i])
        base = int(graph.func_start[func])
        chunks = result[func]
        end = min(int(graph.end[i]) - base, int(graph.func_size[func]))
        for offset in range(int(graph.start[i]) - base, end, 2):
            chunks[offset // 4] += flow.count[i]
    return result


def _fetch_lines(name, chunks):
    """The fetches lines of one function."""
    chunks = {k: v for k, v in chunks.items() if v >= 0.5}
    keys = sorted(chunks)
    i = 0
    while i < len(keys):
        j = i
        while (j + 1 < len(keys) and keys[j + 1] - keys[j] <= MAX_GAP
               and keys[j + 1] - keys[i] < MAX_FETCHES):
            j += 1
        values = [str(round(chunks.get(k, 0)))
                  for k in range(keys[i], keys[j] + 1)]
        yield "fetches %s %d %s" % (name, 4 * keys[i], " ".join(values))
        i = j + 1


def _function_calls(graph, flow):
    """(caller, callee) -> calls, without the calls inside a function."""
    calls = collections.Counter()
    number = flow.count[flow.call_block] * flow.call_share
    for block, callee, n in zip(flow.call_block.tolist(),
                                flow.call_func.tolist(), number.tolist()):
        caller = int(graph.func[block])
        if callee != caller and n > 0:
            calls[caller, callee] += n
    return calls


def weight_lines(analysis, flow):
    """The lines of the weight file."""
    graph = analysis.program.graph
    pieces = Pieces(graph)
    entries = line_entries(graph, flow, pieces)
    per_func = np.bincount(pieces.func, entries, graph.n_funcs)
    names = graph.weight_name
    by_func = fetches(graph, flow)
    rank = {}
    for func in np.argsort(-per_func, kind="stable").tolist():
        if per_func[func] < 0.5:
            break
        name = names[func]
        if name is None:
            continue
        rank[func] = len(rank)
        yield "entries %s %d" % (name, round(per_func[func]))
        yield "size %s %d" % (name, graph.func_size[func])
        yield from _fetch_lines(name, by_func.get(func, {}))
    calls = _function_calls(graph, flow)
    for (a, b), n in sorted(calls.items(), key=lambda x: (-x[1], x[0])):
        if n >= 0.5 and names[a] and names[b]:
            yield "call %s %s %d" % (names[a], names[b], round(n))
    profile = block_profiles(graph, flow, analysis.phases,
                             analysis.block_of)
    hot, in_time = piece_profiles(graph, flow, pieces, entries, profile)
    del profile
    lines = collections.defaultdict(list)
    for a, b, n in conflicts(pieces, entries, hot, in_time):
        if pieces.func[a] not in rank or pieces.func[b] not in rank:
            continue
        if rank[pieces.func[a]] > rank[pieces.func[b]]:
            a, b = b, a
        lines[rank[pieces.func[a]], int(pieces.offset[a]),
              rank[pieces.func[b]]].append((int(pieces.offset[b]), n))
    order = list(rank)
    for (a, offset, b), others in sorted(lines.items()):
        yield "conflicts %s %d %s %s" % (
            names[order[a]], offset, names[order[b]],
            " ".join("%d %d" % (o, round(n)) for o, n in sorted(others)))
