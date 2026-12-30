import os
import unittest

from dcubcprof import ProfError
from dcubcprof.elf import Elf
from dcubcprof.profile import ProfileFile, sample_line
from dcubcprof.protocol import Answer
from tests.support import BASE, directory, program


class ProfileTest(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(directory(), "file.prof")
        self.addCleanup(lambda: os.path.exists(self.path)
                        and os.unlink(self.path))
        self.profile = ProfileFile.create(self.path, Elf(program()))

    def add(self, text):
        with open(self.path, "a", encoding="ascii") as file:
            file.write(text)

    @staticmethod
    def line(count, point=(BASE, 0), status=0):
        return sample_line(point, Answer("R", 1, status, count, 1000, 5))

    def test_head(self):
        with open(self.path, encoding="utf-8") as file:
            self.assertEqual(file.read(), "dc_ubc_prof profile 1\nprogram "
                             "%08x %s\n" % (Elf(program()).code_id(),
                                            program()))

    def test_samples(self):
        self.add(self.line(7) + self.line(9, (BASE, 2)))
        self.add(self.line(0, status=1) + self.line(8))
        self.profile.read()
        samples = self.profile.samples
        self.assertEqual(samples.points, [(BASE, 0), (BASE, 2)])
        self.assertEqual(samples.point.tolist(), [0, 1, 0])
        self.assertEqual(samples.count.tolist(), [7, 9, 8])
        self.assertEqual(samples.begin.tolist(), [0, 1000, 2000])
        self.assertEqual((samples.total, samples.n_bad), (3000, 1))
        self.assertEqual(samples.visits().tolist(), [2, 1])

    def test_damaged_end(self):
        self.add(self.line(7) + "s 8c010000 0 0 12")
        profile = ProfileFile(self.path)
        self.assertEqual(profile.samples.count.tolist(), [7])
        # The next run removes the rest of the line.
        with profile.append() as file:
            file.write(self.line(8).encode())
        profile.read()
        self.assertEqual(ProfileFile(self.path).samples.count.tolist(),
                         [7, 8])
        self.assertEqual(profile.samples.count.tolist(), [7, 8])

    def test_damaged_line(self):
        self.add(self.line(7) + "s 8c01\0\0\0 0\nx\n" + self.line(8))
        self.assertEqual(ProfileFile(self.path).samples.count.tolist(),
                         [7, 8])

    def test_errors(self):
        for text, reason in ((b"", "file is not a profile"),
                             (b"dc_ubc_prof profile 2\n", "is not a profile")):
            with open(self.path, "wb") as file:
                file.write(text)
            with self.assertRaisesRegex(ProfError, reason):
                ProfileFile(self.path)
        with self.assertRaisesRegex(ProfError, "no.such: No such file"):
            ProfileFile(os.path.join(directory(), "no.such"))

    def test_program(self):
        self.assertEqual(self.profile.open_program().path, program())
        with self.assertRaisesRegex(ProfError, "has other code"):
            self.profile.open_program(program("big"))


if __name__ == "__main__":
    unittest.main()
