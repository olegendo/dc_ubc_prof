"""A small program for the tests, on a virtual target."""

import atexit
import functools
import os
import shutil
import tempfile

import numpy as np

from dcubcprof import session as session_module
from dcubcprof.elf import Elf
from dcubcprof.estimator import Estimator
from dcubcprof.phases import Phases
from dcubcprof.profile import ProfileFile
from dcubcprof.runner import pacing
from dcubcprof.session import Session
from tests import virtual

# All addresses of the small program are in the first advice.
session_module.GROWTH_STEP = 1.0

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
BASE = 0x8c010000

# Executions of the blocks of flow.s in one round, by the offset of the first
# instruction: the loop of _main runs 10 times, _far is called once more by
# _pointer, _switch takes case 2.
EXECUTED = {
    0x00: 1, 0x06: 1, 0x14: 1, 0x18: 10, 0x1c: 10, 0x22: 10, 0x28: 1,
    0x2c: 1, 0x30: 1, 0x3c: 10, 0x40: 10, 0x44: 0, 0x4c: 0, 0x50: 1, 0x56: 1,
    0x66: 0, 0x6a: 0, 0x6e: 1, 0x70: 1, 0x74: 0, 0x78: 1, 0x80: 1,
    0x8c: 1, 0x90: 11, 0x9c: 11, 0xa0: 1}

PIECES = 40                     # of a pass
ROUNDS = 70000                  # of the program in a pass
PASS = 2.0                      # seconds
SWITCH, FAR = 0x50, 0x90        # _switch and _pointer are in between


def program(order="little"):
    return os.path.join(DATA, "flow-%s.elf" % order)


def counts():
    """Offset of each instruction -> executions in a round."""
    elf = Elf(program())
    result, count = {}, 0
    for offset in range(0, sum(s.size for s in elf.code), 2):
        count = EXECUTED.get(offset, count)
        result[offset] = count
    return result


@functools.cache
def directory():
    path = tempfile.mkdtemp()
    atexit.register(shutil.rmtree, path)
    return path


@functools.cache
def target():
    """The virtual target, compiled once."""
    return virtual.build(os.path.join(directory(), "vtarget"))


@functools.cache
def model(order="little"):
    """The small program as a model: in the first half of a pass the loop of
    _main runs, in the second half _switch and what follows."""
    matrix = np.zeros((PIECES, 0x100), np.int64)
    half = PIECES // 2
    for offset, count in counts().items():
        column = matrix[:, offset // 2]
        number = count * ROUNDS // half
        if offset < SWITCH:
            column[:half] = number
        elif offset < FAR or count == 1:
            column[half:] = number
        else:                           # _far is called in both
            column[:half] = number * 10 // 11
            column[half:] = number // 11
    piece, column = np.nonzero(matrix)
    order_ = np.lexsort((piece, column))
    piece, column = piece[order_], column[order_]
    first = np.searchsorted(column, np.arange(matrix.shape[1] + 1))
    path = os.path.join(directory(), "model-" + order)
    virtual.write_model(path, program(order), first, piece,
                        matrix[piece, column], np.full(PIECES, PASS * 200e6 / 1.4 / PIECES),
                        origin=BASE)
    return path


def connect(order="little", **options):
    return virtual.VirtualConnection(target(), model(order), **options)


class InlineEstimator:
    """Works at once, and the advice is there after DELAY seconds of the time
    of the connection, so that a run does not depend on the speed of the
    PC."""

    def __init__(self, estimator, connection, delay=0.5):
        self._estimator = estimator
        self._connection = connection
        self._delay = delay
        self.busy = False

    def request(self, number):
        self._advice = self._estimator.advise(number)
        self._ready = self._connection.now() + self._delay
        self.busy = True

    def poll(self):
        if not self.busy or self._connection.now() < self._ready:
            return None
        self.busy = False
        return self._advice

    def close(self):
        pass


class Run:
    """A run of the PC tool on the virtual target.  profile: the profile file
    after the run.  notices: messages.  text: output of the program."""

    def __init__(self, seconds, path=None, elf=None, order="little",
                 exclude=(), baud=115200, interval=0.005, **options):
        elf = elf or Elf(program(order))
        self.path = path or os.path.join(tempfile.mkdtemp(dir=directory()),
                                         "p.prof")
        old = os.path.exists(self.path)
        self.profile = (ProfileFile(self.path) if old
                        else ProfileFile.create(self.path, elf))
        self.notices, self.text = [], b""
        connection = connect(order, baud=baud, **options)
        interval, length = pacing(baud, interval)
        session = Session(
            connection, self.profile, elf, InlineEstimator(
                Estimator(self.path, elf, exclude), connection), self._text,
            self.notices.append, seed=1, interval=interval,
            min_length=length)
        self.runner, self.scheduler = session.runner, session.scheduler
        self.coverage = None
        try:
            while connection.now() < seconds:
                session.step(seconds)
            self.coverage = session.coverage
        finally:
            session.finish()
            connection.close()
        self.profile.read()

    def _text(self, data):
        self.text += data

    def counts(self):
        """Offset of each counted address -> executions per round."""
        found = Phases(self.profile.samples).addresses
        exact = counts()
        rounds = (sum(found.values())
                  / sum(exact[a - BASE] for a in found))
        return {a - BASE: n / rounds for a, n in found.items()}
