"""The lines that are exchanged with the target, see README.md in the top
directory."""

import collections
import re

COMMAND = 15                    # length of a command, with the newline
LINE = 32                       # length of an answer, with the newline
VERSION = 1
CLOCK = 200                     # cycles per microsecond
TICK = 65536                    # cycles, unit of the time of the target
TIME_BITS = 24
NUMBERS = 256                   # the numbers of the commands repeat
UNIT = 128                      # microseconds, unit of the minimal length
MAX_UNITS = 255

# Region masks of the target -> number of address bits that are not compared.
REGION_BITS = {1: 10, 2: 12, 4: 16, 5: 20}

# Status of a result.
OK, OTHER_CODE, DISTURBED, BAD_ADDRESS = range(4)

# An answer of the target.  The names are those of a result (R); in the
# answer to H (I), status is the version, count the size of the queue and
# cycles is 1 if the target waits for the PC.
Answer = collections.namedtuple("Answer",
                                "type number status count cycles time")

_ANSWER = re.compile(rb"~([IRYE])([0-9a-f]{4})([0-9a-f])([0-9a-f]{8})"
                     rb"([0-9a-f]{8})([0-9a-f]{6})([0-9a-f]{2})")
_HEADLESS = re.compile(rb"[^\n]?[IRYE]?[0-9a-f]{28,30}\n")


_TYPES = "HSNX"                 # hello, sample, no counting, stop


def _sum(data):
    value = 0
    for byte in data:
        value = (value * 31 + byte) & 0xffff
    return value


def checksum(data):
    """The checksum of an answer: of the characters in front of it."""
    value = _sum(data)
    return (value ^ value >> 8) & 0xff


def code_check(words):
    """14 bits that depend on two instructions, the first one in the upper
    half of WORDS."""
    value = (words >> 16) * 31 + (words & 0xffff)
    return (value ^ value >> 14) & 0x3fff


def encode(value):
    """The line of a command from its 66 bits."""
    line = b"~" + bytes(48 + (value >> shift & 63)
                        for shift in range(60, -1, -6))
    check = _sum(line)
    check = (check ^ check >> 12) & 0xfff
    return line + bytes((48 + (check >> 6), 48 + (check & 63))) + b"\n"


def command(kind, number, mask=0, addr=0, words=0, units=0):
    """The line of a command.  WORDS: the two instructions at the address, 0
    for a region.  UNITS: minimal length."""
    value = _TYPES.index(kind)
    for field, bits in ((mask, 3), (number, 8), (addr >> 1, 31), (units, 8),
                        (code_check(words), 14)):
        value = value << bits | field
    return encode(value)


def parse_answer(line):
    """The answer in a line without the newline, or None if it is damaged."""
    match = _ANSWER.fullmatch(line)
    if not match or checksum(line[:-2]) != int(match[7], 16):
        return None
    return Answer(match[1].decode(), *(int(x, 16) for x in
                                       match.groups()[1:6]))


class AnswerStream:
    """Separates the answers from all other output of the program.

    damaged: number of lines that look like an answer and are none."""

    def __init__(self):
        self.damaged = 0
        self._rest = b""

    def feed(self, data):
        """(answers, other text) of the bytes that have arrived."""
        # NUL characters are the clock of the target.
        data = self._rest + data.replace(b"\0", b"")
        answers, text = [], []
        pos = 0
        while True:
            start = data.find(b"~", pos)
            if start < 0:
                text.append(data[pos:])
                self._rest = b""
                break
            text.append(data[pos:start])
            line = data[start:start + LINE]
            again = line.find(b"~", 1)
            end = line.find(b"\n")
            if 0 < again and (end < 0 or again < end):
                self._no_answer(line[:again], text)
                pos = start + again
            elif end >= 0 or len(line) == LINE:
                size = end + 1 if end >= 0 else LINE
                answer = parse_answer(line[:-1]) if size == LINE else None
                if answer:
                    answers.append(answer)
                else:
                    self._no_answer(line[:size], text)
                pos = start + size
            else:
                self._rest = line
                break
        text = b"".join(text)
        if b"0" in text:                # an answer without its first character
            text, count = _HEADLESS.subn(b"", text)
            self.damaged += count
        return answers, text

    def _no_answer(self, line, text):
        """LINE starts with ~ and is no answer: a damaged one or text."""
        if re.match(rb"~[IRYE][0-9a-f]{8}", line):
            self.damaged += 1
        else:
            text.append(line)
