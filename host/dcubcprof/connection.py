"""Connections to the target.

All of them have the same functions, so that the tests can have a target with
its own time:

  now()		time in seconds
  write(data)	send bytes
  read(until)	wait for bytes, at most until the given time; b"" if there are
		none, None if the connection is closed
  close()
  is_reliable	nothing is lost, and the target cannot be reset
  note		message for the user about the connection, or None"""

import errno
import os
import queue
import select
import shlex
import struct
import subprocess
import sys
import threading
import time

try:
    import fcntl
    import termios
except ImportError:                     # not a Unix system
    termios = None

from . import ProfError

# Rates of the serial port of the Dreamcast: MAX_BAUD / N.
MAX_BAUD = 1562500

# Rates that every serial port has.
STANDARD_BAUD = (9600, 19200, 38400, 57600, 115200, 230400)

# struct termios2 of Linux, for rates that have no name (asm/termbits.h).
_TERMIOS2 = struct.Struct("4IB19s2I")
_TCGETS2 = 2 << 30 | _TERMIOS2.size << 16 | ord("T") << 8 | 0x2a
_TCSETS2 = 1 << 30 | _TERMIOS2.size << 16 | ord("T") << 8 | 0x2b
_BOTHER = 0o010000
_IBSHIFT = 16


def real_baud(baud):
    """The rate that the Dreamcast has if BAUD is specified."""
    return MAX_BAUD / max(1, (MAX_BAUD + baud // 2) // baud)


def _rate_note(rate, wanted):
    """The message for a port that has another rate than the Dreamcast."""
    difference = 100 * abs(rate - wanted) / wanted
    if difference < 1:
        return None
    note = ("the port has %u baud, not the %u baud of the Dreamcast "
            "(difference %.1f %%)" % (rate, wanted, difference))
    if difference > 2:
        note += ("; if there are damaged lines, 57600 baud fit better, in the "
                 "program and with --baud")
    return note


def open_serial(path, baud):
    """The serial port PATH with the rate that the Dreamcast has for BAUD."""
    if termios and sys.platform.startswith("linux"):
        return SerialConnection(path, baud)
    try:
        import serial
    except ImportError:
        if termios:
            return SerialConnection(path, baud)
        raise ProfError("the Python module 'serial' is not installed, it is "
                        "required for serial ports on this system: "
                        "pip install pyserial") from None
    return PySerialConnection(serial, path, baud)


def _open_error(path, error):
    """The error for a port that cannot be opened, with the likely cause."""
    causes = {
        errno.ENOENT: "there is no such port; the adapter is not plugged in "
                      "or has another name (see 'ls /dev/ttyUSB* "
                      "/dev/ttyACM*')",
        errno.EACCES: "no permission; on most Linux systems the user has to "
                      "be in the group 'dialout' (or 'uucp'): 'sudo usermod "
                      "-a -G dialout $USER', then log out and in again",
        errno.EBUSY: "the port is in use by another program, e.g. a terminal "
                     "program or dc-tool"}
    return ProfError("%s: %s" % (path, causes.get(error.errno)
                                 or error.strerror or error))


class SerialConnection:
    """A serial port of the PC, with the functions of the system."""

    is_reliable = False

    def __init__(self, path, baud):
        self._left = b""
        wanted = round(real_baud(baud))
        try:
            self._fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        except OSError as error:
            raise _open_error(path, error) from error
        try:
            self._set_up(wanted)
            self._lock_port(path)
        except (OSError, termios.error) as error:
            os.close(self._fd)
            number, text = error.args[:2]
            if number == errno.ENOTTY:
                text = "file is not a serial port"
            raise ProfError("%s: %s" % (path, text)) from error

    def _set_up(self, baud):
        """8 data bits, no parity, 1 stop bit, no flow control, and no change
        of the bytes."""
        chars = [0] * len(termios.tcgetattr(self._fd)[6])
        chars[termios.VMIN] = 1
        control = termios.CS8 | termios.CREAD | termios.CLOCAL
        nearest = min(STANDARD_BAUD, key=lambda b: abs(b - baud))
        speed = getattr(termios, "B%u" % nearest)
        termios.tcsetattr(self._fd, termios.TCSANOW, [
            termios.IGNBRK, 0, control, 0, speed, speed, chars])
        try:
            data = bytearray(_TERMIOS2.size)
            fcntl.ioctl(self._fd, _TCGETS2, data)
            fields = list(_TERMIOS2.unpack(data))
            fields[2] = control | _BOTHER | _BOTHER << _IBSHIFT
            fields[6] = fields[7] = baud
            fcntl.ioctl(self._fd, _TCSETS2, _TERMIOS2.pack(*fields))
            fcntl.ioctl(self._fd, _TCGETS2, data)
            rate = _TERMIOS2.unpack(data)[7]
        except OSError:
            rate = nearest
        self.note = _rate_note(rate, baud)
        termios.tcflush(self._fd, termios.TCIOFLUSH)

    def _lock_port(self, path):
        """Keep other programs from opening the port."""
        # A pseudo terminal could stay locked, since the other side is open.
        if not os.path.realpath(path).startswith("/dev/pts/"):
            try:
                fcntl.ioctl(self._fd, termios.TIOCEXCL)
            except OSError:
                pass

    now = staticmethod(time.monotonic)

    def write(self, data):
        self._left += data
        self._flush()

    def _flush(self):
        try:
            while self._left:
                self._left = self._left[os.write(self._fd, self._left):]
        except BlockingIOError:
            pass
        except OSError:                 # the port is gone, see read
            self._left = b""

    def read(self, until):
        """Wait for bytes."""
        while True:
            wait = max(0, until - self.now())
            ready = select.select([self._fd], [self._fd] if self._left
                                  else [], [], wait)
            if ready[1]:
                self._flush()
            if ready[0]:
                try:
                    return os.read(self._fd, 65536) or None
                except BlockingIOError:
                    continue
                except OSError:         # the adapter was unplugged
                    return None
            if self.now() >= until:
                return b""

    def close(self):
        os.close(self._fd)


class PySerialConnection:
    """A serial port with the module 'serial', e.g. on Windows."""

    is_reliable = False
    now = staticmethod(time.monotonic)

    def __init__(self, serial, path, baud):
        self._error = serial.SerialException
        wanted = round(real_baud(baud))
        nearest = min(STANDARD_BAUD, key=lambda b: abs(b - wanted))
        for rate in (wanted, nearest):
            try:
                self._port = serial.Serial(path, rate, timeout=0,
                                           write_timeout=1)
                break
            except (ValueError, serial.SerialException) as error:
                problem = error
        else:
            raise ProfError("%s: port cannot be opened (%s)"
                            % (path, problem)) from problem
        self.note = _rate_note(rate, wanted)
        self._port.reset_input_buffer()

    def write(self, data):
        try:
            self._port.write(data)
        except self._error:             # the port is gone, see read
            pass

    def read(self, until):
        """Wait for bytes."""
        try:
            self._port.timeout = max(0, until - self.now())
            data = self._port.read(1)
            return data + self._port.read(self._port.in_waiting)
        except self._error:
            return None

    def close(self):
        self._port.close()


class ProcessConnection:
    """stdin and stdout of a loader that is started here."""

    is_reliable = True
    note = None
    now = staticmethod(time.monotonic)

    def __init__(self, command):
        try:
            words = shlex.split(command, posix=os.name == "posix")
        except ValueError as error:
            raise ProfError("%s: command is not valid (%s)"
                            % (command, error)) from error
        if not words:
            raise ProfError("command of --run is empty")
        # Separate from this program: Ctrl-C ends the sampling first.
        separate = ({"start_new_session": True} if os.name == "posix" else
                    {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP})
        try:
            self._process = subprocess.Popen(
                words, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                bufsize=0, **separate)
        except OSError as error:
            raise ProfError("%s: command cannot be started (%s)"
                            % (words[0], error.strerror)) from error
        self._data = queue.Queue()
        self._thread = threading.Thread(target=self._receive, daemon=True)
        self._thread.start()

    def _receive(self):
        while True:
            data = self._process.stdout.read(65536)
            self._data.put(data or None)
            if not data:
                return

    def write(self, data):
        try:
            self._process.stdin.write(data)
        except OSError:                 # the loader has ended, see read
            pass

    def read(self, until):
        """Wait for bytes."""
        try:
            return self._data.get(timeout=max(0, until - self.now()))
        except queue.Empty:
            return b""

    def close(self):
        """End the loader."""
        try:
            self._process.stdin.close()
        except OSError:
            pass
        self._process.terminate()
        try:
            self._process.wait(5)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()
        self._thread.join(5)
        self._process.stdout.close()
