"""The whole PC tool with the virtual target."""

import unittest
from unittest import mock

from dcubcprof import ProfError
from dcubcprof.analysis import Analysis, Program
from dcubcprof.autofdo import afdo_lines
from dcubcprof.elf import Elf
from dcubcprof.weights import weight_lines
from tests.support import BASE, PASS, ROUNDS, Run, counts, program


class RunTest(unittest.TestCase):
    def check_counts(self, run, delta=0.35):
        """The counts are those of the program."""
        exact = counts()
        found = run.counts()
        self.assertGreater(len(found), 12)
        for offset, count in found.items():
            self.assertAlmostEqual(count, exact[offset],
                                   delta=max(0.3, delta * exact[offset]),
                                   msg=hex(offset))

    def test_all_blocks(self):
        run = Run(20)
        self.assertEqual(run.notices, ["connected"])
        self.assertEqual((run.runner.n_lost, run.runner.n_bad), (0, 0))
        self.assertAlmostEqual(run.runner.n_samples, 20 / 0.005, delta=60)
        # There are no gaps between the samples.
        self.assertGreater(run.profile.samples.total / 200e6, 19.8)
        self.check_counts(run)

    def test_repeatable(self):
        runs = [Run(3, lose=0.001, text=0.1) for _ in range(2)]
        data = []
        for run in runs:
            with open(run.path, "rb") as file:
                data.append(file.read())
        self.assertEqual(data[0], data[1])

    def test_fast_port(self):
        run = Run(5, baud=1562500, interval=0.001)
        self.assertGreater(run.runner.n_samples, 4800)
        self.assertGreater(run.profile.samples.total / 200e6, 4.7)
        self.assertGreater(run.profile.samples.cycles.min(), 100000)

    def test_slow_port(self):
        # 32 characters are 33 ms.
        run = Run(10, baud=9600)
        self.assertAlmostEqual(run.runner.n_samples, 270, delta=20)
        self.assertEqual(run.runner.n_lost, 0)

    def test_latency(self):
        run = Run(10, latency=0.016)
        self.assertEqual(run.runner.n_lost, 0)
        self.assertGreater(run.runner.n_samples, 1800)
        self.assertGreater(run.profile.samples.total / 200e6, 9.8)

    def test_damage(self):
        for options in ({"lose": 0.002}, {"damage": 0.002},
                        {"lose": 0.001, "damage": 0.001, "text": 0.05,
                         "latency": 0.016}):
            run = Run(12, **options)
            self.assertGreater(run.runner.n_lost, 60)
            self.assertGreater(run.runner.n_samples, 0.7 * 2400)
            self.assertNotIn("target was reset, going on", run.notices)
            self.check_counts(run, 0.45)

    def test_blocked_interrupts(self):
        for block, gap, latency, number in (
                (0.003, 0.0002, 0, 1500), (0.003, 0.0002, 0.016, 550),
                (0.008, 0.001, 0, 500), (0.016, 0.0005, 0, 250)):
            run = Run(10, block=block, gap=gap, latency=latency)
            self.assertLess(run.runner.n_lost, 40)
            self.assertGreater(run.runner.n_samples, number)
            self.assertEqual(run.notices, ["connected"])

    def test_text(self):
        run = Run(5, text=0.02)
        self.assertEqual(run.runner.n_lost, 0)
        lines = run.text.decode().splitlines()
        self.assertGreater(len(lines), 150)
        self.assertEqual(lines[:4], ["frame 0 ~ 60 fps", "~R0000 is text",
                                     "frame 1 ~ 60 fps", "frame 2 ~ 60 fps"])

    def test_reset(self):
        for reset, boot in ((8, 0.001), (8, 5), (3, 2)):
            run = Run(20, reset=reset, boot=boot)
            self.assertEqual([n for n in run.notices if "answer" not in n][:2],
                             ["connected", "target was reset, going on"])
            self.assertLess(run.runner.n_lost, 20)
            self.assertGreater(run.runner.n_samples, (18 - 2 * boot) * 190)
            self.check_counts(run)

    def test_late_start(self):
        run = Run(12, boot=6)
        self.assertEqual(run.notices, [
            "no answer from the target, waiting for the program",
            "connected"])
        self.assertGreater(run.runner.n_samples, 900)

    def test_continue(self):
        first = Run(5)
        number = len(first.profile.samples.point)
        addresses = set(first.scheduler.addresses)
        second = Run(5, first.path)
        self.assertGreater(len(second.profile.samples.point), number + 900)
        self.assertLessEqual(addresses, set(second.scheduler.addresses))

    def test_other_build(self):
        with open(program(), "rb") as file:
            data = bytearray(file.read())
        for section in Elf(program()).code:
            for i in range(section.offset, section.offset + section.size, 2):
                data[i] ^= 1
        elf = Elf(program())
        elf.data = bytes(data)
        with self.assertRaisesRegex(ProfError, "another build: . of . addr"):
            Run(3, elf=elf)

    def test_big_endian(self):
        run = Run(10, order="big")
        self.check_counts(run, 0.45)

    def test_large_program(self):
        """Regions of 64 KB first, then those of 4 KB in the busy ones."""
        with mock.patch("dcubcprof.choice.MAX_SMALL_REGIONS", 0):
            run = Run(12)
        self.assertEqual(run.scheduler.regions, [(BASE & ~0xffff, 4),
                                                 (BASE, 2)])
        self.assertEqual(run.profile.samples.points[0], (BASE, 4))
        self.check_counts(run, 0.45)

    def test_exclude(self):
        run = Run(5, exclude=["_switch|_far", r"other\.c"])
        offsets = {a - BASE for a, _ in run.scheduler.addresses}
        self.assertIn(0x40, offsets)
        self.assertFalse(offsets & set(range(0x50, 0x78)))
        self.assertFalse(offsets & set(range(0x90, 0xa0)))


class OutputTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        run = Run(60)
        cls.program = Program(Elf(program()))
        cls.analysis = Analysis(cls.program, run.profile.samples)
        cls.rounds = 60 / PASS * ROUNDS
        cls.flow = cls.analysis.flow()
        cls.lines = [line.split() for line in weight_lines(cls.analysis,
                                                           cls.flow)]

    def check(self, value, rounds):
        self.assertAlmostEqual(int(value) / self.rounds, rounds,
                               delta=0.15 * rounds + 0.2)

    def test_coverage(self):
        self.assertGreater(self.analysis.coverage, 0.6)

    def test_entries(self):
        self.assertIn(["size", "flow.c:_helper", "20"], self.lines)
        entries = {w[1]: w[2] for w in self.lines if w[0] == "entries"}
        self.check(entries["flow.c:_helper"], 10)
        self.check(entries["_far"], 11)

    def test_calls(self):
        calls = {(w[1], w[2]): w[3] for w in self.lines if w[0] == "call"}
        self.check(calls["_main", "_far"], 10)
        self.check(calls["_pointer", "_far"], 1)
        self.check(calls["_main", "flow.c:_helper"], 10)

    def test_fetches(self):
        fetches = [w for w in self.lines
                   if w[:2] == ["fetches", "flow.c:_helper"]]
        self.assertEqual(fetches[0][2], "0")
        # tst and bt, rts and add, 10 times each.
        self.check(fetches[0][3], 20)
        self.check(fetches[0][4], 20)

    def test_conflicts(self):
        conflicts = {}
        for w in self.lines:
            if w[0] == "conflicts":
                self.assertEqual(len(w) % 2, 0)
                self.assertTrue(all(int(o) % 32 == 0
                                    for o in [w[2]] + w[4::2]))
                key = frozenset((w[1], w[3]))
                self.assertEqual(len(key), 2)
                conflicts[key] = conflicts.get(key, 0) + sum(map(int, w[5::2]))
        self.assertGreater(conflicts[frozenset(("_main", "_far"))],
                           5 * self.rounds)
        # The loop of _main does not run together with _switch.
        self.assertLess(conflicts.get(frozenset(("flow.c:_helper",
                                                 "_switch")), 0),
                        0.6 * self.rounds)

    def test_lines_fit_the_linker(self):
        for w in self.lines:
            self.assertIn(w[0], ("entries", "size", "fetches", "call",
                                 "conflicts"))
            if w[0] == "fetches":
                self.assertEqual(int(w[2]) % 4, 0)
                self.assertLessEqual(len(w) - 3, 64)

    def test_autofdo(self):
        lines = list(afdo_lines(self.program.graph, self.flow,
                                self.analysis.known, self.analysis.estimate))
        self.assertEqual(int(lines[0]), len(lines) - 4)
        self.assertEqual(lines[-3:], ["0", "0", "0"])
        found = {}
        for line in lines[1:-3]:
            place, count = line.split(":")
            first, last = place.split("-")
            self.assertEqual(first, last)
            found[int(first, 16)] = count
        offset = self.program.elf.file_offset
        self.check(found[offset(BASE + 0x1a)], 10)
        self.assertNotIn(offset(BASE + 0x44), found)


if __name__ == "__main__":
    unittest.main()
