"""A Dreamcast with its own time, for the tests of the PC tool.

The target is test/unit/vtarget.cc.  It executes a model: the exact counts of
all addresses in short pieces of one pass of a program."""

import os
import struct
import subprocess

import numpy as np

from dcubcprof import insns, protocol
from dcubcprof.elf import Elf
from dcubcprof.flow import FlowGraph

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCE = os.path.join(HERE, "..", "..", "test", "unit", "vtarget.cc")


def build(path, *options):
    """Compile the target."""
    subprocess.run(["g++", "-std=gnu++17", "-O1", "-Wall", "-Wextra",
                    "-Werror", *options, "-I", os.path.dirname(SOURCE),
                    "-o", path, SOURCE], check=True)
    return path


def _issue_group(word):
    """Group of the instruction for the parallel execution on the SH4."""
    top, low = word >> 12, word & 15
    if word in (0x0009, 0x0008, 0x0018) or top == 6 and low == 3:
        return "MT"
    if top == 2 and low in (8, 12) or top == 3 and low in (0, 2, 3, 6, 7):
        return "MT"
    if top == 14 or word >> 8 in (0x88, 0xc8) or word & 0xf0fb == 0x4011:
        return "MT"
    if top == 8 and word >> 8 & 15 in (9, 11, 13, 15) or top in (10, 11):
        return "BR"
    if top in (1, 5, 9, 13) or top == 6 and low in (0, 1, 2, 4, 5, 6):
        return "LS"
    if (top == 2 and low in (0, 1, 2, 4, 5, 6)
            or top == 0 and low in (4, 5, 6, 12, 13, 14)
            or top == 8 or word >> 8 in (0xc0, 0xc1, 0xc2, 0xc4, 0xc5, 0xc6,
                                         0xc7)):
        return "LS"
    if top == 15:
        return ("LS" if low in (6, 7, 8, 9, 10, 11, 12)
                or low == 13 and word >> 4 & 15 in (0, 1, 4, 5, 8, 9)
                else "FE")
    if (top == 0 or top == 4 and low in (2, 3, 6, 7, 10, 11, 14, 15)
            or top == 2 and low in (14, 15) or top == 3 and low in (5, 13)):
        return "CO"
    return "EX"


def _region_weights(elf, base, size):
    """Per instruction 1 if it counts in a region, 0 if it is the second one
    of a pair."""
    graph = FlowGraph(elf)
    weight = np.ones(size)
    for block in range(graph.n_blocks):
        previous = None
        for addr in range(int(graph.start[block]), int(graph.end[block]), 2):
            word = elf.u16(addr)
            group = _issue_group(word)
            if previous is not None:
                old, written = previous
                pairs = (group != "CO" and old != "CO"
                         and (group != old or group == "MT"))
                depends = written >= 0 and written in (
                    word >> 8 & 15, word >> 4 & 15)
                if pairs and not depends:
                    weight[(addr - base) // 2] = 0
                    previous = None
                    continue
            previous = group, insns.WRITTEN[word]
    return weight


def write_model(directory, program, first, piece, count, instructions,
                origin=0, bias=0):
    """Write a model.  FIRST, PIECE, COUNT: counts as a sparse matrix (CSC),
    a column per 2 bytes from the address ORIGIN on.  INSTRUCTIONS: of each piece.
    BIAS is added to all addresses; the program is not linked for the main
    memory then."""
    elf = Elf(program)
    base = min(s.addr for s in elf.code)
    size = (max(s.addr + s.size for s in elf.code) - base + 1) // 2
    start = (base - origin) // 2
    first = first[start:start + size + 1].astype(np.int64)
    piece = piece[first[0]:first[-1]].astype(np.uint32)
    count = count[first[0]:first[-1]]
    first = first - first[0]
    n = len(instructions)
    weight = _region_weights(elf, base, size)
    # The sums of each 4 KB, and for each address the sum up to each piece.
    region = (2 * np.arange(size) + (base & 0xffff)) >> 12
    sums = np.zeros((n + 1, region[-1] + 1))
    total = np.zeros(len(piece), np.uint32)
    for r in np.unique(region).tolist():
        a, b = np.searchsorted(region, (r, r + 1))
        part = slice(first[a], first[b])
        column = np.repeat(np.arange(a, b), np.diff(first[a:b + 1]))
        up_to = np.concatenate(([0], np.cumsum(count[part], dtype=np.int64)))
        up_to = up_to[1:] - up_to[first[column] - first[a]]
        assert up_to.max(initial=0) < 1 << 32
        total[part] = up_to
        sums[1:, r] = np.cumsum(np.bincount(
            piece[part], count[part] * weight[column], n))
    # Pieces that run through more code have more cache misses.
    distinct = np.bincount(piece, minlength=n)
    cpi = 0.8 + 0.6 * distinct / distinct.mean()
    time = np.concatenate(([0], np.cumsum(instructions * cpi))) / 200e6
    code = np.zeros(size, np.uint16)
    for s in elf.code:
        words = np.frombuffer(elf.data, elf.order + "u2", s.size // 2,
                              s.offset)
        code[(s.addr - base) // 2:][:len(words)] = words
    os.makedirs(directory, exist_ok=True)
    for name, data, kind in (
            ("base", [base + bias], np.uint32), ("code", code, np.uint16),
            ("time", time, float), ("first", first, np.int64),
            ("piece", piece, np.uint32), ("total", total, np.uint32),
            ("region", sums, float)):
        np.asarray(data, kind).tofile(os.path.join(directory, name))


class VirtualConnection:
    """The serial port of a virtual target.  Time passes only in read."""

    is_reliable = False
    note = None

    def __init__(self, target, model, bias=0, **options):
        self._time = 0.0
        self._bias = bias
        self._left = b""
        self._process = subprocess.Popen(
            [target, model] + ["%s=%s" % x for x in options.items()],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def now(self):
        return self._time

    def write(self, data):
        if self._bias:
            data = b"".join(map(self._move, data.splitlines()))
        self._left += data

    def _move(self, line):
        """The command with BIAS added to the address."""
        value = 0
        for byte in line[1:12]:
            value = value << 6 | byte - 48
        if value >> 64 == 1:            # a sample
            value += self._bias >> 1 << 22
        return protocol.encode(value)

    def read(self, until):
        self._process.stdin.write(struct.pack("<dI", until, len(self._left))
                                  + self._left)
        self._process.stdin.flush()
        self._left = b""
        self._time, size = struct.unpack("<dI", self._process.stdout.read(12))
        return self._process.stdout.read(size)

    def close(self):
        self._process.stdin.close()
        self._process.stdout.close()
        self._process.wait()
