"""What a profile says about a program: the counts of all blocks."""

import numpy as np

from . import choice
from .estimate import REGION_SHARE, FlowModel
from .flow import FlowGraph
from .phases import Phases
from .protocol import REGION_BITS


# Fewer samples say nothing about an address, e.g. that it is not executed.
MIN_VISITS = 5

QUICK_STEP = 0.2                # seconds
QUICK_PHASES = 16


class Program:
    """A linked program and its flow graph.  Everything that depends on one
    ELF file is here: code that is loaded at run time could be another one,
    with the same addresses."""

    def __init__(self, elf):
        self.elf = elf
        self._model = None

    @property
    def model(self):
        if self._model is None:
            self._model = FlowModel(FlowGraph(self.elf))
        return self._model

    @property
    def graph(self):
        return self.model.graph


class Analysis:
    """The estimate for one program from the samples.

    counted: block -> count.  estimate: count of all blocks.  known: mask of
    the blocks with a count.  total: executed instructions.  All are for the
    whole time of the profile.  QUICK: with coarse phases, for the choice of
    the next addresses."""

    def __init__(self, program, samples, quick=False):
        self.program = program
        self.phases = (Phases(samples, QUICK_STEP, QUICK_PHASES) if quick
                       else Phases(samples))
        graph, model = program.graph, program.model
        blocks = {a: graph.block_at(a) for a, n in
                  self.phases.visits.items() if n >= MIN_VISITS}
        self.block_of = {a: b for a, b in blocks.items() if b >= 0}
        values = {}
        for addr, block in self.block_of.items():
            values.setdefault(block, []).append(self.phases.addresses[addr])
        # The mean if several addresses of a block are counted.
        self.counted = {b: float(np.mean(v)) for b, v in values.items()}
        self.total = self._total()
        self.estimate, self.known = model.estimate(
            self.counted, self._regions(), self.total)

    def _regions(self):
        """The regions as (first address, end address, instructions), only
        the smallest ones that are counted for an address."""
        sizes = {}
        for (addr, mask), count in self.phases.regions.items():
            sizes.setdefault(1 << REGION_BITS[mask], {})[addr] = count
        result, covered = [], []
        for size in sorted(sizes):
            for addr, count in sorted(sizes[size].items()):
                if not any(addr <= a < addr + size for a in covered):
                    result.append((addr, addr + size, count / REGION_SHARE))
            covered += sizes[size]
        return result

    def _total(self):
        """All executed instructions, from the largest regions, which have
        the whole program."""
        by_size = {}
        for (_, mask), count in self.phases.regions.items():
            by_size[mask] = by_size.get(mask, 0) + count
        in_regions = max(by_size.values(), default=0) / REGION_SHARE
        model = self.program.model
        known, value = model.spread_known(self.counted)
        in_blocks = float((value * model.length)[known].sum())
        return max(in_regions, 1.02 * in_blocks, 1.0)

    @property
    def coverage(self):
        """Share of the instructions in blocks with a count."""
        length = self.program.model.length
        return float((self.estimate * length)[self.known].sum() / self.total)

    def flow(self):
        """One consistent flow for all blocks."""
        return self.program.model.complete(self.counted, self.estimate,
                                           self.total)

    def candidates(self, exclude, number):
        """The NUMBER addresses to be counted next, the most important one
        first.  EXCLUDE: mask of the blocks that are not counted."""
        graph = self.program.graph
        slots = graph.shared_slots()
        blocks = choice.choose_blocks(self.program.model, self.estimate,
                                      self.known, exclude, number)
        addrs = [choice.count_address(graph, b, slots) for b in blocks]
        return [(a, 0) for a in addrs
                if choice.check_word(self.program.elf, a) is not None]
