import os
import sys
import termios
import types
import unittest
from unittest import mock

from dcubcprof import ProfError, connection
from dcubcprof.connection import (ProcessConnection, SerialConnection,
                                  open_serial, real_baud)


class FakeSerial:
    """The class Serial of pyserial, with the standard rates only."""

    def __init__(self, path, rate, **_):
        if path == "COM9":
            raise OSError("no such port")
        if rate not in connection.STANDARD_BAUD:
            raise ValueError("rate")
        self.data = b""
        self.timeout = None

    @property
    def in_waiting(self):
        return len(self.data)

    def reset_input_buffer(self):
        self.data = b""

    def write(self, data):
        self.data += data.upper()

    def read(self, size):
        data, self.data = self.data[:size], self.data[size:]
        return data

    def close(self):
        pass


class SerialTest(unittest.TestCase):
    def setUp(self):
        self.other, self.port = os.openpty()
        self.path = os.ttyname(self.port)
        self.addCleanup(os.close, self.port)
        self.addCleanup(os.close, self.other)

    def test_rates(self):
        self.assertAlmostEqual(real_baud(115200), 111607.14, 1)
        self.assertEqual(real_baud(1562500), 1562500)

    def check(self, port):
        port.write(b"~\n\r\x03x")
        self.assertEqual(os.read(self.other, 100), b"~\n\r\x03x")
        os.write(self.other, b"\r\n\x11\x00\xff")
        self.assertEqual(port.read(port.now() + 5), b"\r\n\x11\x00\xff")
        begin = port.now()
        self.assertEqual(port.read(begin + 0.02), b"")
        self.assertGreaterEqual(port.now(), begin + 0.02)

    def test_port(self):
        port = open_serial(self.path, 115200)
        self.assertIsNone(port.note)
        self.check(port)
        port.close()

    def test_standard_rate(self):
        """The system has no function for other rates."""
        with mock.patch("dcubcprof.connection.fcntl.ioctl",
                        side_effect=OSError(25, "not possible")):
            port = SerialConnection(self.path, 115200)
            self.assertIn("115200 baud, not the 111607", port.note)
            self.assertEqual(termios.tcgetattr(self.port)[5], termios.B115200)
            self.check(port)
            port.close()

    def test_pyserial(self):
        module = types.SimpleNamespace(Serial=FakeSerial,
                                       SerialException=OSError)
        with (mock.patch.dict(sys.modules, serial=module),
              mock.patch("dcubcprof.connection.termios", None)):
            port = open_serial("COM3", 115200)
            self.assertIn("115200 baud, not the 111607", port.note)
            port.write(b"abc")
            self.assertEqual(port.read(port.now() + 1), b"ABC")
            self.assertEqual(port.read(port.now()), b"")
            port.close()
            with self.assertRaisesRegex(ProfError, "COM9: port cannot be"):
                open_serial("COM9", 57600)

    def test_no_pyserial(self):
        with (mock.patch.dict(sys.modules, serial=None),
              mock.patch("dcubcprof.connection.termios", None),
              self.assertRaisesRegex(ProfError, "pip install pyserial")):
            open_serial("COM3", 57600)

    def test_causes(self):
        for number, reason in ((13, "dialout"), (16, "in use by another"),
                               (2, "no such port")):
            with (mock.patch("os.open", side_effect=OSError(number, "x")),
                  self.assertRaisesRegex(ProfError, reason)):
                SerialConnection("/dev/ttyUSB0", 115200)


class ProcessTest(unittest.TestCase):
    def test_process(self):
        loader = ProcessConnection("cat")
        loader.write(b"abc")
        self.assertEqual(loader.read(loader.now() + 5), b"abc")
        self.assertEqual(loader.read(loader.now() + 0.01), b"")
        loader.close()

    def test_end(self):
        loader = ProcessConnection("echo 'a b'")
        self.assertEqual(loader.read(loader.now() + 5), b"a b\n")
        self.assertIsNone(loader.read(loader.now() + 5))
        loader.write(b"abc")
        loader.close()


if __name__ == "__main__":
    unittest.main()
