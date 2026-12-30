import unittest

from dcubcprof.check import Check
from dcubcprof.elf import Elf
from dcubcprof.protocol import checksum
from dcubcprof.runner import pacing
from tests.support import connect, program


class FakeConnection:
    """REPLY: function, bytes that were written -> bytes that come back."""

    note = None

    def __init__(self, reply, is_reliable=False):
        self._reply = reply
        self.is_reliable = is_reliable
        self._time = 0.0
        self._data = b""

    def now(self):
        return self._time

    def close(self):
        pass

    def write(self, data):
        self._data += self._reply(data) or b""

    def read(self, until):
        if self._data == b"closed":
            return None
        data, self._data = self._data, b""
        self._time = min(until, self._time + 0.01) if data else until
        return data


def old_version(_):
    line = b"~I000110000001000000000" + b"000000"
    line = line.replace(b"I00011", b"I00017")
    return line + b"%02x\n" % checksum(line)


class CheckTest(unittest.TestCase):
    def check(self, connection, elf=None):
        lines = []
        self.addCleanup(connection.close)
        good = Check(lines.append, elf).run(connection, *pacing(115200,
                                                                0.005))
        return good, "\n".join(lines)

    def test_good(self):
        good, text = self.check(connect(), Elf(program()))
        self.assertTrue(good, text)
        self.assertIn("RESULT: everything works", text)
        self.assertIn("the running program is this ELF file", text)
        self.assertRegex(text, "20.. samples, 20. per second|19.. samples")

    def test_losses(self):
        good, text = self.check(connect(lose=0.002))
        self.assertFalse(good)
        self.assertRegex(text, "PROBLEM: .* % of the samples are lost")

    def test_other_program(self):
        elf = Elf(program())
        elf.data = bytes(b ^ 1 for b in elf.data)
        good, text = self.check(connect(), elf)
        self.assertFalse(good)
        self.assertIn("another build", text)

    def test_no_contact(self):
        for reply, reliable, reason in (
                (lambda d: b"", False, "nothing was received\n"
                 "    - the program is not running"),
                (lambda d: b"", True, "DC_UBC_PROF_SERIAL"),
                (lambda d: b"\x80\xff\x00\xe0" * 8, False, "wrong baud rate"),
                (lambda d: d, False, "commands come back"),
                (lambda d: b"hello world\n", False, "but text was received"),
                (lambda d: b"closed", True, "the loader has ended"),
                (old_version, False, "version 7 of the protocol")):
            good, text = self.check(FakeConnection(reply, reliable))
            self.assertFalse(good)
            self.assertIn(reason, text)
            self.assertIn("RESULT: 1 problem", text)


if __name__ == "__main__":
    unittest.main()
