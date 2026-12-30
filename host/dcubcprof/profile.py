"""The profile file: the program and all samples, as text.

  dc_ubc_prof profile 1
  program ID PATH
  s ADDRESS MASK STATUS COUNT CYCLES
  ...

One line per sample, in the order in which they were taken."""

import os
import re

import numpy as np

from . import ProfError
from .elf import Elf
from .protocol import OK

FIRST_LINE = "dc_ubc_prof profile 1"

_HEADER = re.compile(rb"dc_ubc_prof profile 1\nprogram ([0-9a-f]{8}) (.+)\n")
_SAMPLE = re.compile(rb"^s ([0-9a-f]{8}) ([01245]) ([0-3]) (\d{1,10}) "
                     rb"(\d{1,10})$", re.MULTILINE)


class Samples:
    """The samples of a profile as arrays.

    points: list of (address, mask).  Per sample: point, an index into it,
    count, cycles and begin.  The time axis is the time in which something was
    counted: BEGIN is the sum of the cycles of all samples before."""

    def __init__(self):
        self.points = []
        self._index = {}
        self._parts = []
        self._add([], [], [])
        self.n_bad = 0

    def _add(self, point, count, cycles):
        self._parts.append((np.array(point, np.int64),
                            np.array(count, np.int64),
                            np.array(cycles, np.int64)))
        self._parts = [tuple(np.concatenate(x) for x in zip(*self._parts))]
        self.point, self.count, self.cycles = self._parts[0]
        self.begin = np.cumsum(self.cycles) - self.cycles
        self.total = int(self.cycles.sum())

    def parse(self, data):
        """Add the lines of DATA.  Anything else in it is ignored."""
        point, count, cycles = [], [], []
        for addr, mask, status, number, length in _SAMPLE.findall(data):
            key = int(addr, 16), int(mask)
            if int(status) != OK or length == b"0":
                self.n_bad += 1
                continue
            index = self._index.get(key)
            if index is None:
                index = self._index[key] = len(self.points)
                self.points.append(key)
            point.append(index)
            count.append(int(number))
            cycles.append(int(length))
        if point:
            self._add(point, count, cycles)

    def visits(self):
        """Number of samples of each point."""
        return np.bincount(self.point, minlength=len(self.points))


def sample_line(point, answer):
    """The line of one sample.  POINT: (address, mask)."""
    return "s %08x %u %u %u %u\n" % (point[0], point[1], answer.status,
                                     answer.count, answer.cycles)


class ProfileFile:
    """An existing profile file.  samples: what read has found so far."""

    def __init__(self, path):
        self.path = path
        self.samples = Samples()
        with self._open(path, "rb") as file:
            match = _HEADER.match(file.readline() + file.readline())
        if not match:
            raise ProfError("%s: file is not a profile of version 1" % path)
        self.id = int(match[1], 16)
        self.program = os.fsdecode(match[2])
        self.end = match.end()          # behind the last complete line
        self.read()

    @staticmethod
    def _open(path, mode):
        try:
            return open(path, mode)
        except OSError as error:
            raise ProfError("%s: %s" % (path, error.strerror)) from error

    @classmethod
    def create(cls, path, elf):
        """Write the head of a new file."""
        with cls._open(path, "xb") as file:
            file.write(b"%s\nprogram %08x %s\n" % (
                FIRST_LINE.encode(), elf.code_id(),
                os.fsencode(os.path.abspath(elf.path))))
        return cls(path)

    def read(self):
        """Read the lines that were added to the file.  An incomplete line at
        the end is not used."""
        with self._open(self.path, "rb") as file:
            file.seek(self.end)
            data = file.read()
        data = data[:data.rfind(b"\n") + 1]
        self.end += len(data)
        self.samples.parse(data)

    def append(self):
        """Open the file for more samples.  An incomplete line is removed."""
        file = self._open(self.path, "r+b")
        file.truncate(self.end)
        file.seek(self.end)
        return file

    def open_program(self, path=None):
        """The program, from PATH or from where it was."""
        elf = Elf(path or self.program)
        if elf.code_id() != self.id:
            raise ProfError("%s: program has other code than the one that was "
                            "measured (id %08x, not %08x)"
                            % (elf.path, elf.code_id(), self.id))
        return elf


