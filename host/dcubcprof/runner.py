"""Sampling over a connection: sends the commands, receives the results and
notices lost lines, a reset of the target and another program."""

import collections

from . import ProfError
from .connection import real_baud
from .protocol import (BAD_ADDRESS, CLOCK, DISTURBED, LINE, MAX_UNITS,
                       NUMBERS, OK, OTHER_CODE, TICK, TIME_BITS, UNIT,
                       VERSION, AnswerStream, command)

INTERVAL = 0.005                # seconds between two samples
# (commands without a result, factor of the interval) for the serial port.  The
# first pair is the usual one.  The others are for programs that block the
# interrupts for some milliseconds: the target has room for only one command then,
# so there has to be more time between two of them.
PACES = ((4, 1), (2, 2), (2, 4), (2, 8))
MAX_INTERVAL = 0.04             # seconds
WINDOW = 100                    # commands in which the losses are counted
MANY_LOST = 20                  # percent; a slower pace has fewer samples
TRY_AGAIN = 2000                # commands until a faster pace is tried again

# The same for a target that reads one command after each result.  At the end it
# still executes them.
MAX_AHEAD = 3

GIVE_UP = 0.25                  # seconds after which a command is lost
SILENCE = 1.0                   # seconds without an answer: contact is lost
HELLO = 1.0                     # seconds between two attempts to make contact
TICKS_PER_SECOND = CLOCK * 1e6 / TICK
TIME_RESERVE = 1.0              # seconds of error in the time of the target

# Of the first probes, so many tell whether the program is the right one.
MIN_PROBES = 8

DISCONNECTED, CONNECTED = "disconnected", "connected"


def units(seconds):
    """A minimal length in the units of the protocol, at least one."""
    return min(max(round(seconds * 1e6 / UNIT), 1), MAX_UNITS)


def pacing(baud, interval):
    """(interval between commands in seconds, minimal length of a sample in
    units of the protocol) for a serial port."""
    interval = max(interval, 1.1 * LINE * 10 / real_baud(baud))
    # A sample ends when the next command is there, at the latest after twice
    # the minimal length.  So there is no gap if a command is late by half of
    # the interval.
    return interval, units(0.8 * interval)


class Runner:
    """Takes samples.

    scheduler: has next () and counted (point).
    code: function, address -> the two instructions there.
    record: function, called with (point, answer) for each result.
    text: function, called with the other output of the program.
    notice: function, called with messages for the user."""

    def __init__(self, connection, scheduler, code, probes, record, text,
                 notice, interval=INTERVAL, min_length=0):
        self.connection = connection
        self.scheduler = scheduler
        self.interval = interval
        self.min_length = min_length
        self._code, self._probes = code, probes
        self._record, self._text, self._notice = record, text, notice
        self._stream = AnswerStream()
        # number -> (point, time)
        self._open = collections.OrderedDict()
        self._pace = 0
        self._closed = self._silent = self._explained = 0
        self._window = WINDOW
        self._number = 0
        self.state = DISCONNECTED
        self.closed = False
        self._waits = False
        self._next_send = 0.0
        self._next_hello = 0.0
        self._last_answer = connection.now()
        self._last_time = None          # of the target, in its units
        self._probes_left = []
        self._probe_results = collections.Counter()
        self._told_silence = False
        self._recent = collections.deque(maxlen=200)
        self._told_disturbed = False
        self.n_samples = 0
        self.n_lost = 0
        self.n_rejected = 0             # lines that arrived damaged there
        self.n_status = collections.Counter()

    @property
    def n_bad(self):
        """Samples without a usable result."""
        return self.n_lost + sum(n for status, n in self.n_status.items()
                                 if status != OK)

    @property
    def n_damaged(self):
        return self._stream.damaged

    # -- sending

    def _next_number(self):
        self._number = (self._number + 1) % NUMBERS
        return self._number

    def _hello(self, now):
        """Try to make contact."""
        self._next_hello = (float("inf") if self.connection.is_reliable
                            else now + HELLO)
        self.connection.write(command("H", self._next_number()))

    def _send_sample(self):
        """Send the next command."""
        point = (self._probes_left.pop() if self._probes_left
                 else self.scheduler.next())
        addr, mask = point
        number = self._next_number()
        self._open[number] = point, self.connection.now()
        self.connection.write(command(
            "S", number, mask, addr, 0 if mask else self._code(addr),
            self._length()))

    def _length(self):
        """The minimal length of a sample."""
        factor = self._pause / self.interval
        return min(round(self.min_length * factor), MAX_UNITS)

    # -- the loop

    def step(self, until):
        """Send what is to be sent, and handle the answers that arrive until
        UNTIL or until the next command has to be sent."""
        now = self.connection.now()
        wake = until
        if self.state == DISCONNECTED:
            if now >= self._next_hello:
                self._hello(now)
            wake = min(wake, self._next_hello)
            if now - self._last_answer > 3 and not self._told_silence:
                self._told_silence = True
                self._notice("no answer from the target, waiting for the "
                             "program")
        elif self._waits:
            while len(self._open) < MAX_AHEAD:
                self._send_sample()
        else:
            self._give_up(now)
            if now >= self._next_send and len(self._open) < self._max_open:
                self._send_sample()
                # After a delay of the PC the lines are not made up for.
                if self._pace == 0:
                    self._next_send = max(self._next_send + self.interval,
                                          now + self.interval / 2)
                else:
                    self._next_send = now + self._pause
            if len(self._open) < self._max_open:
                wake = min(wake, self._next_send)
            else:
                oldest = next(iter(self._open.values()))[1]
                wake = min(wake, oldest + 1.01 * GIVE_UP)
            if now - self._last_answer > SILENCE:
                self._disconnect(now)
                return
            wake = min(wake, self._last_answer + 1.01 * SILENCE)
        data = self.connection.read(max(wake, now))
        if data is None:
            self.closed = True
        elif data:
            answers, text = self._stream.feed(data)
            if text:
                self._text(text)
            for answer in answers:
                self._handle(answer)

    def _give_up(self, now):
        """Forget the commands that have no result for too long."""
        while self._open:
            number, (_, sent) = next(iter(self._open.items()))
            if now - sent <= GIVE_UP:
                break
            # This says nothing about the pace: the program does not answer.
            del self._open[number]
            self.n_lost += 1

    def _lost(self):
        """A command has no result, and a later one has."""
        self.n_lost += 1
        damaged = self.n_rejected + self.n_damaged
        if damaged > self._explained:
            self._explained += 1        # a bad cable: fewer would not help
        else:
            self._silent += 1
        self._adapt()

    def _adapt(self):
        """Choose the pace by the losses."""
        self._closed += 1
        many = self._silent > MANY_LOST * max(self._closed, WINDOW) / WINDOW
        if self._closed < self._window and not (many and
                                                self._window == WINDOW):
            return
        self._window = WINDOW
        if many and self._pace < len(PACES) - 1:
            self._pace += 1
        elif many:                      # more time does not help
            self._pace = 0
            self._window = TRY_AGAIN
        elif self._pace > 0 and self._closed >= TRY_AGAIN:
            self._pace -= 1
        elif self._pace > 0:
            self._window = TRY_AGAIN
            return
        self._closed = self._silent = 0

    @property
    def _max_open(self):
        return PACES[self._pace][0]

    @property
    def _pause(self):
        """The time between two commands."""
        return max(self.interval, min(self.interval * PACES[self._pace][1],
                                      MAX_INTERVAL))

    def _disconnect(self, now):
        """Forget the open commands and look for the target."""
        self.n_lost += len(self._open)
        self._open.clear()
        self.state = DISCONNECTED
        self._next_hello = now

    # -- answers

    def _plausible_time(self, answer, now):
        """Whether the time of the target fits to the last one.  It stops
        while the CPU sleeps, so it is not faster than the time of the PC."""
        if self._last_time is None or self.connection.is_reliable:
            return True
        ticks = (answer.time - self._last_time) & ((1 << TIME_BITS) - 1)
        elapsed = now - self._last_answer + TIME_RESERVE
        return (ticks <= 1.05 * elapsed * TICKS_PER_SECOND
                and answer.cycles <= 1.05 * elapsed * CLOCK * 1e6)

    def _handle(self, answer):
        now = self.connection.now()
        if answer.type == "E":
            self.n_rejected += 1
        elif answer.type == "I":
            self._contact(answer, now)
        elif answer.type == "R" and self.state == CONNECTED:
            self._result(answer, now)

    def _contact(self, answer, now):
        """The answer to H."""
        if answer.status != VERSION:
            raise ProfError("the program on the target has version %u of "
                            "dc_ubc_prof, not %u" % (answer.status, VERSION))
        reset = not self._plausible_time(answer, now)
        if reset or self._last_time is None:
            self._probes_left = list(self._probes)
            self._probe_results.clear()
            self._notice("target was reset, going on" if reset
                         else "connected")
        elif self._told_silence:
            self._notice("connected again")
        self._last_answer, self._last_time = now, answer.time
        self._waits = bool(answer.cycles)
        self._told_silence = False
        if self.state == DISCONNECTED:
            self.state = CONNECTED
            self._next_send = now
            if not self.connection.is_reliable:
                # Remove what is left of an earlier run.  A separate line: the
                # target may have room for one command only.
                self.connection.write(command("X", self._next_number()))
                self._next_send = now + self.interval

    def _result(self, answer, now):
        """The result of a sample."""
        if answer.number not in self._open:
            return
        # Results are sent in the order of the commands: those before are lost.
        while True:
            number, (point, _) = self._open.popitem(last=False)
            if number == answer.number:
                self._adapt()
                break
            self._lost()
        if (answer.count > 2 * answer.cycles + 32
                or answer.status > BAD_ADDRESS
                or not self._plausible_time(answer, now)):
            # A damaged line, or the target was reset: the answer to H tells.
            self.n_lost += 1
            self._disconnect(now)
            return
        self._last_answer, self._last_time = now, answer.time
        if point in self._probes and self._probe_results.total() < len(
                self._probes):
            self._probe_result(answer)
            return
        self.n_samples += 1
        self.n_status[answer.status] += 1
        self._recent.append(answer.status)
        self._record(point, answer)
        self.scheduler.counted(point)
        if answer.status == DISTURBED:
            self._check_disturbed()

    def _probe_result(self, answer):
        """Find out if the program on the target is the right one."""
        self._probe_results[answer.status] += 1
        total = self._probe_results.total()
        if total < min(MIN_PROBES, len(self._probes)):
            return
        for status, text in (
                (OTHER_CODE, "the program on the target is another build: "
                 "%u of %u addresses have other instructions"),
                (BAD_ADDRESS, "the program is not linked for the main memory "
                 "of the Dreamcast: the target rejects %u of %u addresses")):
            if 2 * self._probe_results[status] > total:
                raise ProfError(text % (self._probe_results[status], total))

    def wrong_probes(self):
        """Number of probes that did not find the instructions of the
        program, or None if there was no result yet."""
        total = self._probe_results.total()
        return total - self._probe_results[OK] if total else None

    def _check_disturbed(self):
        """Tell the user if many samples are disturbed."""
        if (not self._told_disturbed and len(self._recent) == 200
                and self._recent.count(DISTURBED) > 40):
            self._told_disturbed = True
            self._notice("the program uses the UBC or the performance "
                         "counters, many samples are not usable")

    def finish(self):
        """End the sampling on the target."""
        self.connection.write(command("X", self._next_number()))
        deadline = self.connection.now() + 0.3
        while self.connection.now() < deadline and not self.closed:
            data = self.connection.read(deadline)
            if data is None:
                break
            answers, text = self._stream.feed(data)
            if text:
                self._text(text)
            if any(a.type == "Y" for a in answers):
                break
