"""Address counts in the text format of create_gcov --profiler=text."""

import numpy as np


def afdo_lines(graph, flow, known, value):
    """The number of addresses, a line START-END:COUNT per address, and the
    numbers of branches (0) and other entries (0) of the format.  Addresses
    are offsets in the ELF file.

    Only functions with a counted block that was executed have lines: small
    wrong estimates would make the others cold."""
    executed = np.bincount(graph.func, known & (value > 0),
                           graph.n_funcs) > 0
    count = np.where(known, value, flow.count)
    lines = {}
    for i in np.where(executed[graph.func])[0]:
        number = int(round(count[i]))
        if number < 1:
            continue
        for addr in range(int(graph.start[i]), int(graph.end[i]), 2):
            offset = graph.elf.file_offset(addr)
            if offset is not None:
                lines[offset] = max(lines.get(offset, 0), number)
    yield "%d" % len(lines)
    for offset, number in sorted(lines.items()):
        yield "%x-%x:%d" % (offset, offset, number)
    yield from ("0", "0", "0")
