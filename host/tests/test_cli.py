"""The commands, with real connections."""

import contextlib
import io
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from dcubcprof.cli import main
from dcubcprof.elf import Elf
from tests.support import DATA, Run, directory, model, program, target

SCRIPT = os.path.join(DATA, "..", "..", "dc_ubc_prof")


class CliTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(dir=directory())
        self.elf = self.path("game.elf")
        shutil.copyfile(program(), self.elf)
        self.loader = "%s %s link=stdio text=1 end=" % (target(), model())

    def path(self, name):
        return os.path.join(self.dir, name)

    def tool(self, *arguments, code=0):
        """Start the tool.  Returns (stdout, stderr)."""
        result = subprocess.run(
            [sys.executable, SCRIPT, *arguments], capture_output=True,
            text=True, timeout=60, check=False)
        self.assertEqual(result.returncode, code, result.stderr)
        return result.stdout, result.stderr

    def test_loader(self):
        out, err = self.tool("run", self.elf, "--run", self.loader + "20")
        self.assertIn("frame 1 ~ 60 fps\n", out)
        self.assertNotIn("~R0001", out)
        self.assertIn("game.elf.prof: new profile", err)
        self.assertIn("the loader has ended", err)
        self.assertNotIn("reset", err)
        self.assertRegex(err, r"(19\d\d|2000) samples of .*, \d bad")
        _, err = self.tool("run", self.elf, "--run", self.loader + "5",
                           "--time", "60")
        self.assertRegex(err, r"profile with \d+ samples is continued")

    def test_outputs(self):
        profile = Run(12, elf=Elf(self.elf)).path
        out, _ = self.tool("status", profile)
        self.assertRegex(out, r"addresses: \d+, \d+ samples each")
        self.assertIn("coverage: ", out)
        for command, text in (("weights", "call _main _far "),
                              ("autofdo", "\n0\n0\n0\n")):
            self.tool(command, profile, "-o", self.path("out"))
            with open(self.path("out"), encoding="ascii") as file:
                self.assertIn(text, file.read())
            os.unlink(self.path("out"))
        os.rename(self.elf, self.path("moved.elf"))
        _, err = self.tool("weights", profile, "-o", self.path("out"), code=1)
        self.assertIn("game.elf: No such file", err)
        self.tool("weights", profile, "-o", self.path("out"), "--program",
                  self.path("moved.elf"))

    def test_serial(self):
        """A pseudo terminal, in real time, and Ctrl-C."""
        with subprocess.Popen([target(), model(), "link=pty"], text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE
                              ) as console:
            port = console.stdout.readline().strip()
            for _ in range(2):
                with subprocess.Popen(
                        [sys.executable, SCRIPT, "run", self.elf, "--port",
                         port], stderr=subprocess.PIPE, text=True) as run:
                    while "connected" not in (line := run.stderr.readline()):
                        self.assertTrue(line)
                    time.sleep(0.5)
                    run.send_signal(signal.SIGINT)
                    self.assertRegex(run.stderr.read(), r"\d+ samples of")
                self.assertEqual(run.returncode, 0)
        out, _ = self.tool("status", self.elf + ".prof")
        self.assertGreater(int(out.split("samples: ")[1].split()[0]), 40)

    def test_errors(self):
        text = self.path("text")
        with open(text, "w", encoding="ascii") as file:
            file.write("no profile\n")
        for arguments, reason in (
                (["run", self.elf, "--port", self.path("tty")],
                 "there is no such port"),
                (["run", self.elf, "--port", text], "is not a serial port"),
                (["run", self.elf, "--run", self.path("dc-tool")],
                 "command cannot be started"),
                (["run", text, "--port", text], "file is not an ELF file"),
                (["run", self.elf, "--port", text, "--profile", text],
                 "file is not a profile"),
                (["weights", text, "-o", self.path("w")],
                 "file is not a profile")):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(main(arguments), 1)
            self.assertIn(reason, err.getvalue())
        self.assertFalse(os.path.exists(self.elf + ".prof"))

    def test_command_test(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["test", "--port", self.path("tty")]), 1)
        self.assertIn("RESULT: 1 problem", out.getvalue())


if __name__ == "__main__":
    unittest.main()
