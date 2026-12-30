"""Estimate of the count of every block from the counts of some of them.

FlowModel.estimate is fast and is used to choose the next addresses: the flow
runs from the counted blocks along the static probabilities, which are
corrected until it agrees with the counted blocks behind them.

FlowModel.complete makes one consistent flow for the weight file: what enters
a block leaves it, and calls through pointers are given targets."""

import collections

import numpy as np

from .flow import CALL, STOP, UNKNOWN

# Share of the instructions that the count of a region contains: pairs of
# instructions count once.  Measured on hardware.
REGION_SHARE = 0.66

LOSS = 0.98                     # flow kept per edge, so that loops end
SWEEPS = 2000

# Preferences for the targets of a call through a pointer.
STORED_AT = 1000.0              # address is stored where the call loads it
SAME_FILE = 10.0                # address is taken in the file of the call
SAME_COUNT = 100.0              # nearly the same count


Completed = collections.namedtuple(
    "Completed", "count edge_prob call_block call_func call_share")
Completed.__doc__ = """One consistent flow.  count: per block.  edge_prob:
per edge of the graph.  Calls: block, function and share of the calls of the
block that go to the function."""


class FlowModel:
    def __init__(self, graph):
        self.graph = graph
        self.n = graph.n_blocks
        self.src, self.dst = graph.edge_src, graph.edge_dst
        self.length = graph.length.astype(float)
        known = (graph.callee >= 0) & np.isin(graph.kind, (CALL, STOP))
        block = np.where(known)[0]
        self.call_block = block
        self.call_func = graph.callee[block]
        entry = graph.entry[self.call_func]
        self.call_src, self.call_dst = block[entry >= 0], entry[entry >= 0]
        # In the estimate a recursive call adds nothing: the flow through a
        # cycle of calls would grow without bound.
        forward = ~self._recursive_calls()
        self.fwd_src = self.call_src[forward]
        self.fwd_dst = self.call_dst[forward]
        self.n_calls = np.bincount(self.fwd_src, minlength=self.n)
        self.no_succ = np.bincount(self.src, minlength=self.n) == 0
        n_in = (np.bincount(self.dst, minlength=self.n)
                + np.bincount(self.call_dst, minlength=self.n))
        self.outside = n_in == 0        # blocks with calls from outside
        for func in graph.taken:
            self.outside[graph.entry[func]] = True
        self.chain = self._chains(n_in + self.outside)
        self.static = self._static()

    def _recursive_calls(self):
        """Mask of the calls that close a cycle of calls, by a search from
        the functions that are called first."""
        graph = self.graph
        callees = collections.defaultdict(list)
        caller = graph.func[self.call_src].tolist()
        callee = graph.func[self.call_dst].tolist()
        # Jumps to other functions are part of the cycles as well.
        jumps = graph.func[self.src] != graph.func[self.dst]
        jump_from = graph.func[self.src[jumps]].tolist()
        jump_to = graph.func[self.dst[jumps]].tolist()
        called = set(callee) | set(jump_to)
        for a, b in sorted(set(zip(caller + jump_from, callee + jump_to))):
            callees[a].append(b)
        order = {}
        active = set()
        back = set()
        roots = [f for f in range(graph.n_funcs) if f not in called]
        for root in roots + list(range(graph.n_funcs)):
            if root in order:
                continue
            order[root] = True
            active.add(root)
            work = [(root, iter(callees[root]))]
            while work:
                x, rest = work[-1]
                for y in rest:
                    if y in active:
                        back.add((x, y))
                    elif y not in order:
                        order[y] = True
                        active.add(y)
                        work.append((y, iter(callees[y])))
                        break
                else:
                    active.discard(x)
                    work.pop()
        return np.array([pair in back for pair in zip(caller, callee)], bool)

    def _chains(self, n_in):
        """For each block the first block of its chain.  The blocks of a
        chain have the same count in any case."""
        first = np.arange(self.n)
        single = np.bincount(self.src, minlength=self.n) == 1
        link = single[self.src] & (n_in[self.dst] == 1) & (self.src
                                                           != self.dst)
        first[self.dst[link]] = self.src[link]
        for _ in range(self.n.bit_length()):
            first = first[first]
        # Blocks in a cycle without an entry have no first one.
        return np.where(first[first] == first, first, np.arange(self.n))

    @staticmethod
    def _solve(dst, src, weight, start):
        """x = start + sum of weight * x over the edges.  All weights are
        positive and no cycle has a gain of 1 or more."""
        use = weight > 0
        dst, src, weight = dst[use], src[use], weight[use]
        x = start.copy()
        for sweep in range(SWEEPS):
            new = start + np.bincount(dst, weight * x[src], len(x))
            if sweep % 10 == 9 and np.abs(new - x).sum() <= 1e-7 * new.sum():
                return new
            x = new
        return x

    def _static(self):
        """Estimate without any count, with an arbitrary scale."""
        weight = np.concatenate((0.97 * self.graph.edge_prob,
                                 np.full(len(self.fwd_src), 0.3)))
        return self._solve(np.concatenate((self.dst, self.fwd_dst)),
                           np.concatenate((self.src, self.fwd_src)),
                           weight, np.where(self.outside, 0.1, 0.0)) + 1e-6

    def spread_known(self, counted):
        """(mask, counts) of the blocks in COUNTED, block -> count, and of
        the others of their chains."""
        value = np.full(self.n, -1.0)
        for block, count in counted.items():
            value[self.chain[block]] = count
        value = value[self.chain]
        for block, count in counted.items():
            value[block] = count
        return value >= 0, np.maximum(value, 0)

    def estimate(self, counted, regions, total, rounds=8):
        """Counts of all blocks.  COUNTED: block -> count.  REGIONS: list of
        (first address, end address, instructions).  TOTAL: instructions of
        the whole time.  Returns (counts, mask of the known blocks)."""
        graph, length = self.graph, self.length
        known, value = self.spread_known(counted)
        free = ~known
        prob = graph.edge_prob.copy()
        source = np.where(self.outside, 0.1, 0.0)
        source *= total / (self.static * length).sum()
        spans = [(np.searchsorted(graph.start, a), np.searchsorted(
            graph.start, b), count) for a, b, count in regions]
        dst = np.concatenate((self.dst, self.fwd_dst))
        src = np.concatenate((self.src, self.fwd_src))
        rest = max(total - (value * length)[known].sum(), 0.002 * total)
        tiny = 1e-10 * total
        for i in range(rounds):
            weight = np.concatenate((LOSS * prob, np.full(
                len(self.fwd_src), 0.6 if i == 0 else 0.9)))
            x = self._solve(dst, src, weight * free[dst],
                            np.where(known, value, source))
            inflow = np.bincount(dst, weight * x[src], self.n) + source
            # Factor by which the flow into a counted block is wrong.
            wrong = np.clip((value + tiny) / (inflow + tiny), 1e-3, 1e3)
            missing = self._region_factor(x, known, spans, total)
            factor = self._behind(prob, known, wrong, missing)
            prob *= factor[self.dst]
            prob = np.maximum(prob, 1e-4 * graph.edge_prob)
            prob /= np.bincount(self.src, prob, self.n)[self.src]
            source *= np.where(known, 1, np.clip(
                factor * np.sqrt(np.clip(missing, 0.1, 10)), 0.05, 20))
            source = np.maximum(source, 1e-9 * total)
        y = np.where(known, value, x * np.clip(missing, 0.05, 3))
        mass = (y * length)[free].sum()
        if mass > rest:
            y[free] *= rest / mass
        return y, known

    def _region_factor(self, x, known, spans, total):
        """Per block the factor that is missing to the count of its region."""
        mass = x * self.length
        factor = np.ones(self.n)
        for a, b, count in spans:
            inside = mass[a:b]
            of_known = inside[known[a:b]].sum()
            of_free = inside.sum() - of_known
            factor[a:b] *= np.clip(max(count - of_known, 0.03 * count)
                                   / max(of_free, 1e-9 * total + 1e-9),
                                   1e-2, 1e2)
        return factor

    def _behind(self, prob, known, wrong, missing):
        """Factor by which the flow through each block has to change, from
        the counted blocks and the regions behind it."""
        step = 0.7 / (1 + 0.5 * self.n_calls)
        weight = np.concatenate((prob * step[self.src],
                                 0.5 * step[self.fwd_src]))
        to = np.concatenate((self.src, self.fwd_src))
        of = np.concatenate((self.dst, self.fwd_dst))
        rest = np.where(self.no_succ, 1 - 0.5 * step * self.n_calls,
                        1 - step - 0.5 * step * self.n_calls)
        start = np.where(known, wrong, rest * np.clip(missing, 0.1, 10))
        return np.clip(self._solve(to, of, weight * ~known[to], start),
                       1e-3, 1e3)

    # -- one consistent flow

    def complete(self, counted, estimate, total, rounds=120):
        """Fit the uncounted blocks to one flow.  ESTIMATE: result of
        estimate.  Counted blocks do not change.  The count of any other
        block goes to what flows in and out, with a weak pull to the first
        estimate, and the edges are scaled to the counts at both ends."""
        graph, n = self.graph, self.n
        src, dst = self.src, self.dst
        known, value = self.spread_known(counted)
        start = np.zeros(n)
        start[self.graph.entry[[i for i, name in enumerate(graph.func_name)
                                if name in ("start", "_start")
                                and graph.entry[i] >= 0]]] = 1
        call_dst = np.concatenate((dst, self.fwd_dst))
        flow = self._solve(
            call_dst, np.concatenate((src, self.fwd_src)),
            np.concatenate((LOSS * graph.edge_prob, np.full(
                len(self.fwd_src), LOSS))) * ~known[call_dst],
            np.where(known, value, start))
        first = np.where(known, np.maximum(value, 1e-3), np.sqrt(
            np.maximum(estimate, 1e-3) * np.maximum(flow, 1e-3)))
        r = first.copy()
        edge = r[src] * np.maximum(graph.edge_prob, 1e-4)
        for i in range(rounds):
            if i % 10 == 0:
                call_block, call_func, call_share = self._all_calls(
                    np.where(r < 0.5, 0, r), edge, r)
                to = graph.entry[call_func]
                use = to >= 0
                site, to, share = call_block[use], to[use], call_share[use]
            for _ in range(4):
                edge *= (r / np.maximum(np.bincount(src, edge, n),
                                        1e-12))[src]
                calls = np.bincount(to, r[site] * share, n)
                inflow = np.bincount(dst, edge, n) + calls
                # An entry with hardly any known caller is called from
                # outside.
                explained = (inflow > 1e-9) & ~(graph.is_entry
                                                & (inflow < 0.02 * r))
                edge *= np.where(explained, r / np.maximum(inflow, 1e-12),
                                 1)[dst]
            out = np.log(np.maximum(np.bincount(src, edge, n), 1e-3))
            into = np.log(np.maximum(np.bincount(dst, edge, n) + calls, 1e-3))
            new = np.where(self.no_succ, into,
                           np.where(explained, (into + out) / 2, out))
            # The entry of a function says how often it is called.
            lack = np.where(explained,
                            np.log(np.maximum(r, 1e-3)) - into, 0)
            new += 0.3 * np.bincount(site, share * lack[to], n)
            pull = 0.1 * (1 - i / rounds)
            new = np.exp((1 - pull) * new + pull * np.log(first))
            r = np.where(known, r, np.maximum(np.clip(new, r / 4, r * 4),
                                              1e-3))
            r = self._limit(r, known, total)
        sums = np.bincount(src, edge, n)[src]
        prob = np.where(sums > 1e-3, edge / np.maximum(sums, 1e-12),
                        graph.edge_prob)
        r[r < 0.5] = 0
        return Completed(r, prob, *self._all_calls(r, r[src] * prob, r))

    def _limit(self, r, known, total):
        """Scale the uncounted blocks down if they have more instructions
        than the program has left."""
        mass = r * self.length
        rest = total - mass[known].sum()
        free = mass[~known].sum()
        if 0 < rest < free:
            r = np.where(known, r, np.maximum(1e-3, r * np.sqrt(rest / free)))
        return r

    def _all_calls(self, count, edge, r):
        """The direct calls and the calls through pointers with their targets
        by the present counts, as (block, function, share)."""
        sites, funcs, shares = self._pointer_calls(count, edge)
        return (np.concatenate((self.call_block, sites)),
                np.concatenate((self.call_func, funcs)),
                np.concatenate((np.ones(len(self.call_block)), shares)))

    def _pointer_calls(self, count, edge):
        """Targets of the calls through pointers, from the counts: functions
        whose address is taken and whose count is not explained by the direct
        calls.  Calls that load the pointer from the same place are one group
        with one distribution of the targets."""
        graph = self.graph
        none = np.zeros(0, int), np.zeros(0, int), np.zeros(0)
        sites = np.where((graph.kind == CALL) & (graph.callee == UNKNOWN)
                         & (count > 0))[0]
        entry = graph.entry
        entered = np.where(entry >= 0, count[entry], 0)
        across = ((graph.func[self.src] != graph.func[self.dst])
                  & graph.is_entry[self.dst])
        inflow = (np.bincount(self.call_func, count[self.call_block],
                              graph.n_funcs)
                  + np.bincount(graph.func[self.dst[across]], edge[across]
                                * (count[self.src[across]] > 0),
                                graph.n_funcs))
        lack = entered - inflow
        funcs = np.array([f for f in sorted(graph.taken) if lack[f]
                          > max(0.5, 0.002 * entered[f])], int)
        if not len(sites) or not len(funcs):
            return none
        groups = collections.defaultdict(list)
        for i in sites.tolist():
            groups[graph.site_key.get(i, i)].append(i)
        keys = list(groups)
        need = lack[funcs]
        have = np.array([count[groups[k]].sum() for k in keys])
        prior = np.ones((len(keys), len(funcs)))
        taken = [graph.taken[f] for f in funcs.tolist()]
        for row, key in enumerate(keys):
            file = graph.func_file[graph.func[groups[key][0]]]
            stored = (graph.stored_at.get(key[0], ())
                      if isinstance(key, tuple) else ())
            for col, f in enumerate(funcs.tolist()):
                if f in stored:
                    prior[row, col] = STORED_AT
                if file >= 0 and file in taken[col]:
                    prior[row, col] *= SAME_FILE
        flow = _match(prior, have, need)
        rows, cols = np.where(flow > 1e-3 * have[:, None])
        flow = flow / np.where(flow > 1e-3 * have[:, None], flow, 0).sum(
            1, keepdims=True)
        out = [(i, funcs[c], flow[r, c]) for r, c in zip(rows, cols)
               for i in groups[keys[r]]]
        out = list(zip(*out))
        return np.array(out[0]), np.array(out[1]), np.array(out[2])


def _match(prior, have, need):
    """Distribute the calls HAVE of each group over the functions, which are
    called NEED times, by the preferences PRIOR."""
    distance = np.abs(have[:, None] - need) / np.maximum(have[:, None], need)
    flow = prior * (1 + SAME_COUNT * np.exp(-(distance / 0.05) ** 2))
    flow *= have[:, None] * need

    def to_groups(x):
        return x * (have / np.maximum(x.sum(1), 1e-9))[:, None]
    flow = to_groups(flow)
    for i in range(200):
        factor = need / np.maximum(flow.sum(0), 1e-9)
        # A function is called at most as often as needed.
        flow *= np.minimum(1, factor) if i % 2 else factor
        flow = to_groups(flow)
        if i % 10 == 9 and i < 150:
            flow = to_groups((flow / have[:, None]) ** 1.1)
    return flow
