import unittest

from dcubcprof.protocol import (COMMAND, LINE, Answer, AnswerStream, checksum, command,
                                parse_answer)


def answer(kind="R", number=1, status=0, count=0, cycles=0, time=0):
    line = b"~%s%04x%x%08x%08x%06x" % (kind.encode(), number, status, count,
                                       cycles, time)
    return line + b"%02x\n" % checksum(line)


class ProtocolTest(unittest.TestCase):
    def test_command(self):
        """All fields, as the table in README.md describes them."""
        line = command("S", 0xab, 2, 0x8c010002, 0xd0046103, 39)
        self.assertEqual((len(line), line[:1], line[-1:]),
                         (COMMAND, b"~", b"\n"))
        self.assertTrue(all(0x30 <= c <= 0x6f for c in line[1:-1]))
        bits = "".join(format(c - 0x30, "06b") for c in line[1:-1])
        fields = []
        for size in 2, 3, 8, 31, 8, 14, 12:
            fields.append(int(bits[:size], 2))
            bits = bits[size:]
        value = 0xd004 * 31 + 0x6103
        total = 0
        for c in line[:12]:
            total = (total * 31 + c) & 0xffff
        self.assertEqual(fields, [1, 2, 0xab, 0x8c010002 >> 1, 39,
                                  (value ^ value >> 14) & 0x3fff,
                                  (total ^ total >> 12) & 0xfff])

    def test_types(self):
        self.assertEqual([command(t, 0)[1] - 0x30 >> 4 for t in "HSNX"],
                         [0, 1, 2, 3])

    def test_checksum(self):
        # README.md: sum * 31 + character, folded.
        self.assertEqual(checksum(b"~H"), 0x40 ^ 0x40 ^ (
            (126 * 31 + 72) & 0xff) ^ (126 * 31 + 72) >> 8)

    def test_answer(self):
        line = answer("R", 0xffff, 1, 5, 1000000, 77)
        self.assertEqual(parse_answer(line[:-1]),
                         Answer("R", 0xffff, 1, 5, 1000000, 77))
        for i in range(LINE - 1):
            bad = bytearray(line[:-1])
            bad[i] ^= 1
            self.assertIsNone(parse_answer(bytes(bad)))

    def test_stream(self):
        one, two = answer(number=1), answer(number=2)
        cases = (
            (one + two, [1, 2], b"", 0),
            (b"hello ~ x\n" + one + b"a\nb" + two, [1, 2],
             b"hello ~ x\na\nb", 0),
            (one[:20] + two, [2], b"", 1),              # rest is lost
            (one[:9] + one[10:] + two, [2], b"", 1),    # a byte is lost
            (one[1:] + two, [2], b"", 1),               # ~ is lost
            (one[:-1] + two, [2], b"", 1),              # newline is lost
            (b"\0\0" + one + b"\0" + two + b"\0", [1, 2], b"", 0),
            (b"60 ~" + one + b"~" + two, [1, 2], b"60 ~~", 0),
            (b"~R0000 is text\n~~" + two, [2], b"~R0000 is text\n~~", 0))
        for data, numbers, text, damaged in cases:
            for size in (1, 7, 1000):
                stream = AnswerStream()
                found, rest = [], b""
                for i in range(0, len(data), size):
                    answers, more = stream.feed(data[i:i + size])
                    found += [a.number for a in answers]
                    rest += more
                self.assertEqual(found, numbers, (data, size))
                if size == 1000:
                    self.assertEqual((rest, stream.damaged), (text, damaged),
                                     data)


if __name__ == "__main__":
    unittest.main()
