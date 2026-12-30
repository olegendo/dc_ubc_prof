"""Chooses the next addresses from the profile file while the sampling goes
on."""

import collections
import multiprocessing
import os
import signal

from . import ProfError, choice
from .analysis import Analysis, Program
from .elf import Elf
from .profile import ProfileFile

# regions, addresses: points to be counted as well, the most important ones
# first.  coverage: share of the instructions in counted blocks.
Advice = collections.namedtuple("Advice", "regions addresses coverage")


class Estimator:
    """Reads the profile file and works on it when it is asked."""

    def __init__(self, path, elf, exclude=()):
        self._file = ProfileFile(path)
        self._program = Program(elf)
        self._patterns = [*choice.INTERRUPT_PATH, *exclude]
        self._excluded = None

    def prepare(self):
        """Make the flow graph.  This takes some seconds."""
        self._excluded = choice.excluded_blocks(self._program.graph,
                                                self._patterns)

    def advise(self, number):
        """The advice, with at most NUMBER addresses."""
        if self._excluded is None:
            self.prepare()
        self._file.read()
        analysis = Analysis(self._program, self._file.samples, quick=True)
        return Advice(choice.parts_of_regions(self._program.elf,
                                              analysis.phases.regions),
                      analysis.candidates(self._excluded, number),
                      analysis.coverage)


def _work(pipe, path, program, exclude):
    """The process of an EstimatorProcess."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    if hasattr(os, "nice"):
        os.nice(5)
    estimator = Estimator(path, Elf(program), exclude)
    estimator.prepare()
    while True:
        try:
            pipe.send(estimator.advise(pipe.recv()))
        except (EOFError, OSError):     # the PC tool has ended
            return


class EstimatorProcess:
    """An estimator in a separate process, so that the connection does not
    wait for it."""

    def __init__(self, path, program, exclude=()):
        context = multiprocessing.get_context("spawn")
        self._pipe, other = context.Pipe()
        self._process = context.Process(
            target=_work, args=(other, path, program, exclude), daemon=True)
        # Ctrl-C is for the PC tool only, also while the process starts, which
        # inherits the blocked signal.
        if hasattr(signal, "pthread_sigmask"):
            signal.pthread_sigmask(signal.SIG_BLOCK, [signal.SIGINT])
        self._process.start()
        if hasattr(signal, "pthread_sigmask"):
            signal.pthread_sigmask(signal.SIG_UNBLOCK, [signal.SIGINT])
        other.close()
        self.busy = False

    def request(self, number):
        """Start to work."""
        self.busy = True
        try:
            self._pipe.send(number)
        except OSError:
            self._failed()

    @staticmethod
    def _failed():
        raise ProfError("the process that chooses the addresses has ended")

    def poll(self):
        """The advice if it is there, else None."""
        if not self.busy or not self._pipe.poll():
            return None
        self.busy = False
        try:
            return self._pipe.recv()
        except (EOFError, OSError):
            return self._failed()

    def close(self):
        self._pipe.close()
        self._process.terminate()
        self._process.join()
