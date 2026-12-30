"""The commands of dc_ubc_prof."""

import argparse
import os
import re
import signal
import sys

from . import ProfError
from .analysis import Analysis, Program
from .autofdo import afdo_lines
from .check import Check
from .connection import ProcessConnection, open_serial
from .elf import Elf
from .estimator import EstimatorProcess
from .profile import ProfileFile
from .runner import CONNECTED, INTERVAL, pacing, units
from .session import Session
from .weights import weight_lines

BAUD = 115200


def _number(kind, first, last):
    def parse(text):
        value = kind(text)
        if not first <= value <= last:
            raise argparse.ArgumentTypeError("%s is not between %s and %s"
                                             % (text, first, last))
        return value
    parse.__name__ = "number"
    return parse


def _pattern(text):
    try:
        re.compile(text)
    except re.error as error:
        raise argparse.ArgumentTypeError("%s is not valid: %s"
                                         % (text, error)) from error
    return text


def _add_connection(parser):
    """The options for the connection."""
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--port", metavar="DEV", help="serial port, e.g. "
                       "/dev/ttyUSB0 or COM3")
    group.add_argument("--run", metavar="COMMAND", help="command that loads "
                       "and starts the program, e.g. 'dc-tool-ip -t "
                       "192.168.1.5 -x game.elf'; stdin and stdout of it are "
                       "the connection")
    parser.add_argument("--baud", type=_number(int, 9600, 1562500),
                        default=BAUD, metavar="N", help="rate of the serial "
                        "port, the same as in the program (default: "
                        "%(default)s)")
    parser.add_argument("--interval", type=_number(float, 0.5, 40),
                        metavar="MS", help="time between two samples in "
                        "milliseconds (default: %g, not less than the serial "
                        "port allows)" % (1000 * INTERVAL))


def _parser():
    parser = argparse.ArgumentParser(
        prog="dc_ubc_prof", description="Execution counts of single "
        "addresses, measured on a Dreamcast, as input for the function "
        "layout of the linker and for AutoFDO.")
    commands = parser.add_subparsers(dest="command", required=True,
                                     metavar="COMMAND")

    def command(name, text):
        return commands.add_parser(name, help=text, description=text + ".")
    run = command("run", "take samples of a running program")
    run.add_argument("program", metavar="PROGRAM", help="ELF file of the "
                     "program, with symbols")
    _add_connection(run)
    run.add_argument("--profile", metavar="FILE", help="file for the samples; "
                     "an existing profile of the same program is continued "
                     "(default: PROGRAM.prof)")
    run.add_argument("-o", "--output", metavar="FILE", help="weight file for "
                     "the linker, written at the end")
    run.add_argument("--time", type=_number(float, 0.1, 1e6),
                     metavar="SECONDS", help="time of the run (default: until "
                     "Ctrl-C)")
    run.add_argument("--exclude", action="append", default=[], type=_pattern,
                     metavar="REGEX", help="functions or source files that "
                     "are not counted, e.g. those of interrupts; repeatable")
    test = command("test", "test the connection to a running program")
    test.add_argument("program", metavar="PROGRAM", nargs="?", help="ELF file "
                      "of the program, to test if it is the running one")
    _add_connection(test)
    for name, text in (
            ("weights", "write the weight file for the linker option "
             "--function-weights"),
            ("autofdo", "write the address counts for create_gcov "
             "--profiler=text"),
            ("status", "show what is in a profile")):
        sub = command(name, text)
        sub.add_argument("profile", metavar="PROFILE")
        if name != "status":
            sub.add_argument("-o", "--output", required=True, metavar="FILE")
        sub.add_argument("--program", metavar="FILE", help="ELF file of the "
                         "program, if it is not where it was")
    return parser


def _write_lines(path, lines):
    """Write a file; it is complete or it is not there."""
    temporary = "%s.%u.tmp" % (path, os.getpid())
    try:
        with open(temporary, "w", encoding="latin-1") as file:
            for line in lines:
                file.write(line + "\n")
        os.replace(temporary, path)
    except OSError as error:
        raise ProfError("%s: %s" % (path, error.strerror)) from error
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _connect(options):
    """(connection, options for the Runner)"""
    interval = (options.interval or 1000 * INTERVAL) / 1000
    if options.run:
        # The length of the samples is given by the target.
        length = units(interval) if options.interval else 0
        return ProcessConnection(options.run), {
            "interval": interval, "min_length": length}
    interval, length = pacing(options.baud, interval)
    return open_serial(options.port, options.baud), {
        "interval": interval, "min_length": length}


class _Screen:
    """The terminal: output of the program, messages and one status line."""

    def __init__(self, any_bytes):
        self._any_bytes = any_bytes
        self._is_terminal = sys.stderr.isatty()
        self._line_is_open = False

    def _clear(self):
        if self._line_is_open:
            sys.stderr.write("\r\x1b[K")
            sys.stderr.flush()
            self._line_is_open = False

    def text(self, data):
        """Output of the program."""
        if not self._any_bytes:
            # The serial port can have anything, e.g. with a wrong baud rate.
            data = bytes(b for b in data if 32 <= b < 127 or b in b"\n\t")
        self._clear()
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()

    def notice(self, message):
        self._clear()
        print("dc_ubc_prof: " + message, file=sys.stderr, flush=True)

    def status(self, line):
        """Show the status line, only on a terminal."""
        if self._is_terminal:
            sys.stderr.write("\r\x1b[K" + line)
            sys.stderr.flush()
            self._line_is_open = True


def _status_line(session, seconds, rate):
    runner, scheduler = session.runner, session.scheduler
    if runner.state != CONNECTED:
        return "%u:%02u  waiting for the program" % divmod(int(seconds), 60)
    line = "%u:%02u  %.0f samples/s  %u addresses" % (
        *divmod(int(seconds), 60), rate, len(scheduler.addresses))
    if session.coverage is not None:
        line += "  coverage %.0f %%" % (100 * session.coverage)
    total = runner.n_samples + runner.n_lost
    return line + "  bad %u (%.1f %%)" % (runner.n_bad, 100 * runner.n_bad
                                          / max(1, total))


def _old_profile(path, elf):
    """The existing profile at PATH, or None."""
    if not os.path.exists(path):
        return None
    profile = ProfileFile(path)
    if profile.id != elf.code_id():
        raise ProfError("%s: profile is of another build of the program (id "
                        "%08x, not %08x); another file is specified with "
                        "--profile, or this one is deleted"
                        % (path, profile.id, elf.code_id()))
    return profile


def _run(options):
    """The command run."""
    elf = Elf(options.program)
    path = options.profile or options.program + ".prof"
    profile = _old_profile(path, elf)
    screen = _Screen(any_bytes=bool(options.run))
    stop = []

    def on_interrupt(*_):
        stop.append(True)
        signal.signal(signal.SIGINT, old_handler)
    old_handler = signal.signal(signal.SIGINT, on_interrupt)
    connection, pace = _connect(options)
    estimator = session = None
    try:
        profile = profile or ProfileFile.create(path, elf)
        if connection.note:
            screen.notice(connection.note)
        estimator = EstimatorProcess(profile.path, elf.path, options.exclude)
        before = len(profile.samples.point)
        screen.notice("%s: %s" % (profile.path, "profile with %u samples is "
                                  "continued" % before if before
                                  else "new profile"))
        session = Session(connection, profile, elf, estimator, screen.text,
                          screen.notice, **pace)
        _sample(session, screen, stop, options.time)
        session.finish()
        if session.runner.closed:
            screen.notice("the loader has ended" if options.run
                          else "the serial port was closed")
        screen.notice("%u samples of %u addresses, %u bad"
                      % (session.runner.n_samples,
                         len(session.scheduler.addresses),
                         session.runner.n_bad))
    except OSError as error:
        raise ProfError("%s: %s" % (error.filename or path,
                                    error.strerror)) from error
    finally:
        signal.signal(signal.SIGINT, old_handler)
        if estimator:
            estimator.close()
        connection.close()
    if options.output:
        profile.read()
        _write_weights(profile, elf, options.output)
        screen.notice("%s: weight file is written" % options.output)


def _sample(session, screen, stop, seconds):
    """Take samples until the time is over, Ctrl-C, or the end of the
    program."""
    runner, now = session.runner, session.runner.connection.now
    begin = tick = now()
    end = begin + seconds if seconds else float("inf")
    samples = 0
    while not stop and not runner.closed and now() < end:
        session.step(min(end, tick + 1, now() + 0.2))
        if now() >= tick + 1:
            rate = (runner.n_samples - samples) / (now() - tick)
            tick, samples = now(), runner.n_samples
            session.flush()
            screen.status(_status_line(session, tick - begin, rate))


def _test(options):
    """The command test.  Returns whether everything works."""
    def say(line):
        print(line, flush=True)
    check = Check(say, Elf(options.program) if options.program else None)
    check.describe(options.port, options.baud, options.run)
    say("step 1: the connection can be opened")
    try:
        connection, pace = _connect(options)
    except ProfError as error:
        say("  PROBLEM: %s" % error)
        say("\nRESULT: 1 problem\n  the connection cannot be opened")
        return False
    say("  ok")
    try:
        return check.run(connection, **pace)
    finally:
        connection.close()


def _write_weights(profile, elf, path):
    analysis = _analysis(profile, elf)
    _write_lines(path, weight_lines(analysis, analysis.flow()))


def _analysis(profile, elf):
    analysis = Analysis(Program(elf), profile.samples)
    if not analysis.counted:
        raise ProfError("%s: profile has no counted addresses yet, a longer "
                        "run is needed" % profile.path)
    return analysis


def _weights(options):
    profile = ProfileFile(options.profile)
    _write_weights(profile, profile.open_program(options.program),
                   options.output)


def _autofdo(options):
    profile = ProfileFile(options.profile)
    analysis = _analysis(profile, profile.open_program(options.program))
    _write_lines(options.output, afdo_lines(
        analysis.program.graph, analysis.flow(), analysis.known,
        analysis.estimate))


def _status(options):
    """The command status."""
    profile = ProfileFile(options.profile)
    samples = profile.samples
    print("program: %s, id %08x" % (profile.program, profile.id))
    visits = sorted(n for (_, mask), n in zip(samples.points,
                                              samples.visits().tolist())
                    if not mask)
    print("samples: %u in %.0f s, %u not usable" % (
        len(samples.point), samples.total / 200e6, samples.n_bad))
    print("regions: %u" % (len(samples.points) - len(visits)))
    if not visits:
        print("addresses: none yet")
        return
    print("addresses: %u, %u samples each (median)" % (
        len(visits), visits[len(visits) // 2]))
    analysis = _analysis(profile, profile.open_program(options.program))
    print("coverage: counted blocks have %.0f %% of the instructions "
          "(estimate)" % (100 * analysis.coverage))


def main(arguments=None):
    options = _parser().parse_args(arguments)
    try:
        result = {"run": _run, "test": _test, "weights": _weights,
                  "autofdo": _autofdo, "status": _status}[options.command](
                      options)
    except ProfError as error:
        print("dc_ubc_prof: %s" % error, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("dc_ubc_prof: interrupted", file=sys.stderr)
        return 130
    return 1 if result is False else 0
