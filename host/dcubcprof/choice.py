"""The choice of what is counted: regions, and the addresses of the blocks that
matter most."""

import re

import numpy as np

from .protocol import REGION_BITS

# Regions of 4 KB cover all code of a program with up to this many of them.
# Else regions of 64 KB do, and those of 4 KB are used in the busy ones only.
MAX_SMALL_REGIONS = 512
SMALL, LARGE = 2, 4             # masks: 4 KB, 64 KB
MIN_REGION_SHARE = 0.004        # regions with less are not divided

# The choice prefers blocks with calls and function entries, since the weight
# file has the calls between functions.  In instructions per execution.
CALL_WEIGHT = 15
ENTRY_WEIGHT = 50

# Functions that run in the interrupt that takes the samples, by name or by
# source file.
INTERRUPT_PATH = [r"_dc_ubc_prof.*", r"dc_ubc_prof.*\.c", r"_irq_.*",
                  r"_timer_clear"]

PROBES = 16


def _regions_in(elf, mask):
    """The regions that have code, as (address, mask)."""
    size = 1 << REGION_BITS[mask]
    found = set()
    for s in elf.code:
        found.update(range(s.addr // size, (s.addr + s.size - 1) // size + 1))
    return [(r * size, mask) for r in sorted(found)]


def first_regions(elf):
    """The regions that are counted from the beginning."""
    small = _regions_in(elf, SMALL)
    return (small if len(small) <= MAX_SMALL_REGIONS
            else _regions_in(elf, LARGE))


def parts_of_regions(elf, rates):
    """The 4 KB regions in the busy ones of the 64 KB regions.  RATES:
    (address, mask) -> executions per cycle."""
    large = {addr: rate for (addr, mask), rate in rates.items()
             if mask == LARGE}
    limit = MIN_REGION_SHARE * sum(large.values())
    size = 1 << REGION_BITS[LARGE]
    return [(addr, mask) for addr, mask in (_regions_in(elf, SMALL)
                                            if large else [])
            if large.get(addr // size * size, 0) > limit]


def check_word(elf, addr):
    """The two instructions at the address, None if there is only one."""
    first, second = elf.u16(addr), elf.u16(addr + 2)
    if first is None or second is None:
        return None
    return first << 16 | second


def probes(elf):
    """Addresses that are spread over the code.  They show whether the program
    on the target is this one."""
    functions = [f.addr for f in elf.functions
                 if check_word(elf, f.addr) is not None]
    step = max(1, len(functions) // PROBES)
    return [(addr, 0) for addr in functions[step // 2::step][:PROBES]]


def count_address(graph, block, slots):
    """The address to count for a block: its first instruction that is in no
    other block (SLOTS: starts of blocks in the delay slot of another
    one)."""
    addr = int(graph.start[block])
    if addr in slots and graph.length[block] > 1:
        addr += 2
    return addr


def excluded_blocks(graph, patterns):
    """Mask of the blocks of functions that match one of the PATTERNS, by
    name or by source file."""
    match = re.compile("|".join("(?:%s)" % p for p in patterns)).fullmatch
    files = graph.elf.files
    result = np.array([
        bool(match(name) or (file >= 0 and match(files[file])))
        for name, file in zip(graph.func_name, graph.func_file)])
    return result[graph.func]


def choose_blocks(model, estimate, known, excluded, number):
    """The NUMBER uncounted blocks with the largest estimated weight, one of
    each chain, in the order of the weight."""
    graph = model.graph
    weight = model.length + ENTRY_WEIGHT * graph.is_entry
    weight[model.call_block] += CALL_WEIGHT
    weight[(graph.callee == -1)] += CALL_WEIGHT
    mass = np.where(known, 0, estimate * weight)
    mass = np.bincount(model.chain, mass, model.n)[model.chain]
    order = np.lexsort((np.arange(model.n), -model.length, -mass))
    chosen, chains = [], set()
    for block in order.tolist():
        if len(chosen) == number or mass[block] <= 0:
            break
        if excluded[block] or known[block] or model.chain[block] in chains:
            continue
        chains.add(model.chain[block])
        chosen.append(block)
    return chosen
