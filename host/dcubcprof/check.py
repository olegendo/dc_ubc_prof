"""The command test: checks the connection to the target step by step.

The output is complete: it can be sent to somebody who looks for the reason of
a problem."""

import collections
import itertools
import os
import platform
import re

from . import ProfError, __version__, choice
from .protocol import (BAD_ADDRESS, CLOCK, DISTURBED, OK, OTHER_CODE,
                       VERSION, AnswerStream, command)
from .runner import CONNECTED, Runner

ANSWER_TIME = 15                # seconds to wait for the first answer
LOADER_TIME = 120               # the same, with the time to load the program
ROUND_TRIPS = 20
SAMPLE_TIME = 10                # seconds
MAX_BAD = 0.02                  # share of bad samples that is no problem

# The main memory in regions of 1 MB.
MEMORY = [(0x8c000000 + (i << 20), 5) for i in range(16)]


class _Recorder:
    """A connection that remembers what was received."""

    def __init__(self, connection):
        self._connection = connection
        self.is_reliable = connection.is_reliable
        self.now = connection.now
        self.write = connection.write
        self.n_received = 0
        self.first = b""

    def read(self, until):
        data = self._connection.read(until)
        if data:
            self.n_received += len(data)
            self.first = (self.first + data)[:4096]
        return data


class _AllMemory:
    """Scheduler that counts everything in turns."""

    def __init__(self):
        self._points = itertools.cycle(MEMORY)
        self.next = self._points.__next__

    def counted(self, point):
        pass


class Check:
    """One test.  say: function that prints a line."""

    def __init__(self, say, elf=None):
        self.say = say
        self.elf = elf
        self.problems = []

    def _problem(self, text, *causes):
        self.problems.append(text)
        self.say("  PROBLEM: " + text)
        for cause in causes:
            self.say("    - " + cause)

    def describe(self, port, baud, run):
        """Say what is tested, and on which system."""
        self.say("dc_ubc_prof %s, protocol %u, Python %s, %s %s" % (
            __version__, VERSION, platform.python_version(),
            platform.system(), platform.release()))
        if self.elf:
            self.say("program: %s, id %08x" % (
                os.path.basename(self.elf.path), self.elf.code_id()))
        if run:
            self.say("connection: loader '%s'" % run)
            return
        self.say("connection: %s, %u baud" % (port, baud))
        device = "/sys/class/tty/%s/device/" % os.path.basename(
            os.path.realpath(port))
        driver = os.path.basename(os.path.realpath(device + "driver"))
        if os.path.exists(device + "driver"):
            try:
                with open(device + "latency_timer", encoding="ascii") as file:
                    driver += ", latency timer %s ms" % file.read().strip()
            except OSError:
                pass
            self.say("adapter: " + driver)

    def run(self, connection, interval, min_length):
        """All steps with an open connection.  Returns whether everything is
        all right."""
        if connection.note:
            self.say("  note: " + connection.note)
        recorder = _Recorder(connection)
        if self._hello(recorder):
            self._latency(recorder)
            self._samples(recorder, interval, min_length)
        self.say("")
        if self.problems:
            self.say("RESULT: %u problem%s" % (
                len(self.problems), "s" if len(self.problems) > 1 else ""))
            for text in self.problems:
                self.say("  " + text)
        else:
            self.say("RESULT: everything works")
        return not self.problems

    # -- step 2

    def _hello(self, connection):
        """Wait for the first answer."""
        self.say("step 2: the program answers")
        stream, number = AnswerStream(), 0
        wait = LOADER_TIME if connection.is_reliable else ANSWER_TIME
        self.say("  waiting up to %u seconds" % wait)
        end = connection.now() + wait
        closed = False
        while connection.now() < end and not closed:
            if number == 0 or not connection.is_reliable:
                number = number % 99 + 1
                connection.write(command("H", number))
            until = min(end, connection.now() + 1)
            while connection.now() < until and not closed:
                data = connection.read(until)
                closed = data is None
                for answer in stream.feed(data or b"")[0]:
                    if answer.type == "I":
                        return self._version(answer)
        if closed:
            self._problem("the connection was closed" if not
                          connection.is_reliable else "the loader has ended")
            self._show(connection.first)
        else:
            self._no_answer(connection, wait)
        return False

    def _version(self, answer):
        self.say("  ok: version %u, room for %u commands, %s" % (
            answer.status, answer.count, "one command after the other"
            if answer.cycles else "commands at any time"))
        if answer.status == VERSION:
            return True
        self._problem("the target has version %u of the protocol, the PC tool "
                      "has version %u" % (answer.status, VERSION),
                      "the files of target/ and host/ have to be from the "
                      "same version of dc_ubc_prof")
        return False

    def _no_answer(self, connection, wait):
        """Say why there was no answer, judging by what was received."""
        data = connection.first.replace(b"\0", b"")
        not_running = ("the program does not call dc_ubc_prof_kos_start or "
                       "dc_ubc_prof_scif_init, or did not get there yet")
        loader = ["the program was started with DC_UBC_PROF_SERIAL, not "
                  "DC_UBC_PROF_STDIO",
                  "the program does not call dc_ubc_prof_kos_poll, which is "
                  "required with DC_UBC_PROF_STDIO"]
        if not data:
            self._problem(
                "no answer within %u seconds, nothing was received" % wait,
                "the program is not running", not_running,
                *(loader if connection.is_reliable else
                  ["wrong port, or the cable is not connected",
                   "receive and transmit are exchanged in the cable"]))
            return
        printable = sum(32 <= b < 127 or b in b"\r\n\t" for b in data)
        if re.search(rb"~[0-o]{13}\n", data):
            self._problem("the commands come back as they are",
                          "receive and transmit are connected to each other",
                          "a program on the other side has an echo, e.g. a "
                          "terminal")
        elif printable < 0.8 * len(data):
            self._problem("no answer within %u seconds, %u bytes that are no "
                          "text were received" % (wait, connection.n_received),
                          "wrong baud rate: --baud has to be the rate in the "
                          "call of dc_ubc_prof_kos_start or "
                          "dc_ubc_prof_scif_init, 115200 if that is 0",
                          "bad contact or missing ground in the cable")
        else:
            self._problem("no answer within %u seconds, but text was received"
                          % wait, not_running,
                          *(loader if connection.is_reliable else
                            ["the line from the PC to the Dreamcast is "
                             "interrupted"]))
        self._show(data)

    def _show(self, data):
        """Say what was received."""
        if data:
            self.say("  received: %s%s" % (repr(data[:160])[1:], " ..."
                                           if len(data) > 160 else ""))

    # -- step 3

    def _latency(self, connection):
        """Measure the time from a command to the answer."""
        self.say("step 3: time from a command to the answer")
        times, stream = [], AnswerStream()
        for number in range(100, 100 + ROUND_TRIPS):
            begin = connection.now()
            connection.write(command("H", number))
            while connection.now() < begin + 1:
                data = connection.read(begin + 1)
                if data is None:
                    break
                if any(a.type == "I" and a.number == number
                       for a in stream.feed(data)[0]):
                    times.append(1000 * (connection.now() - begin))
                    break
        if len(times) < ROUND_TRIPS:
            self._problem("%u of %u answers did not arrive"
                          % (ROUND_TRIPS - len(times), ROUND_TRIPS))
        if times:
            times.sort()
            self.say("  %.1f to %.1f ms, median %.1f ms" % (
                times[0], times[-1], times[len(times) // 2]))

    # -- step 4

    def _samples(self, connection, interval, min_length):
        """Take samples as the command run does."""
        self.say("step 4: samples at the usual rate for %u seconds"
                 % SAMPLE_TIME)
        status = collections.Counter()
        count, cycles, other = 0, 0, 0

        def record(_, answer):
            nonlocal count, cycles
            status[answer.status] += 1
            if answer.status == OK:
                count += answer.count
                cycles += answer.cycles

        def text(data):
            nonlocal other
            other += len(data)
        points = choice.probes(self.elf) if self.elf else []
        try:
            runner = Runner(connection, _AllMemory(),
                            lambda a: choice.check_word(self.elf, a), points,
                            record, text, lambda message: self.say(
                                "  " + message),
                            interval=interval, min_length=min_length)
            begin = connection.now()
            while (connection.now() < begin + SAMPLE_TIME
                   and not runner.closed):
                runner.step(begin + SAMPLE_TIME)
        except ProfError as error:
            self._problem(str(error), "the ELF file is not the one that the "
                          "running program was made from")
            connection.write(command("X", 0))
            return
        connected = runner.state == CONNECTED
        time = connection.now() - begin
        if not runner.closed:
            runner.finish()
        self.say("  %u samples, %.0f per second, mean length %.1f ms, %.0f %% "
                 "of the time is measured" % (
                     runner.n_samples, runner.n_samples / time,
                     cycles / (1000 * CLOCK) / max(1, status[OK]),
                     100 * cycles / (CLOCK * 1e6) / time))
        self.say("  lost: %u, damaged lines from the target: %u, to the "
                 "target: %u, other output: %u bytes" % (
                     runner.n_lost, runner.n_damaged, runner.n_rejected,
                     other))
        self.say("  disturbed samples: %u, instructions counted: %u"
                 % (status[DISTURBED], count))
        if runner.closed or not connected:
            self._problem("the connection was lost during the samples",
                          "the program has ended, crashed or was reset")
        self._judge(runner, status, count)
        if runner.wrong_probes() == 0:
            self.say("  the running program is this ELF file")

    def _judge(self, runner, status, count):
        total = max(1, runner.n_samples + runner.n_lost)
        if runner.n_lost > MAX_BAD * total:
            self._problem(
                "%.1f %% of the samples are lost"
                % (100 * runner.n_lost / total),
                "the program blocks its interrupts for many milliseconds at a "
                "time",
                "bad cable; a lower rate can help: --baud 57600, and the same "
                "in the program")
        if status[DISTURBED] > MAX_BAD * total:
            self._problem(
                "%.0f %% of the samples are disturbed"
                % (100 * status[DISTURBED] / total),
                "the program uses the User Break Controller or the "
                "performance counters")
        elif runner.n_samples == 0:
            self._problem("no sample was taken")
        elif count == 0:
            self._problem(
                "no instruction was counted",
                "the User Break Controller does not count: an emulator, or "
                "a debugger that uses it")
        if status[BAD_ADDRESS] or status[OTHER_CODE]:
            self._problem("the target rejects addresses of the main memory")
