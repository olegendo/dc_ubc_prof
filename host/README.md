# dc_ubc_prof, PC side

Takes samples of a program that runs on a Dreamcast, and turns them into

* a weight file for the function layout of the linker
  (`--order-functions=cache`, `--function-weights=FILE`), and
* address counts for AutoFDO (`create_gcov --profiler=text`).

Python 3 and numpy are required.  Nothing is installed: `dc_ubc_prof` is started
from this directory.  On systems without the serial port functions of Unix, e.g.
Windows, the Python module `serial` is required (`pip install pyserial`).

**State:** the tool is tested with a simulated Dreamcast on Linux, not with a real
one yet.  Windows and macOS are not tested.

## First: test the connection

```sh
dc_ubc_prof test --port /dev/ttyUSB0 game.elf
```

The program is running on the Dreamcast.  The command checks step by step whether
the port can be opened, whether the program answers, how long that takes, whether
samples get lost, whether instructions are counted, and whether the running
program is `game.elf`.  Each problem has a list of likely causes.  For a report of
a problem, the complete output is useful.

## Example with the serial port

For a program that calls `dc_ubc_prof_kos_start (DC_UBC_PROF_SERIAL, 0)` or
`dc_ubc_prof_scif_init (115200, ...)`, e.g. started from a disc:

```sh
dc_ubc_prof run game.elf --port /dev/ttyUSB0 -o game.w
```

The program can be started before or after this command, and it can be reset.  It
is used as usual, e.g. the game is played.  Ctrl-C ends the sampling and writes
the weight file.  The program is then linked again from the same objects:

```sh
sh-elf-gcc ... -Wl,--order-functions=cache \
  -Wl,--icache=size=8192:line=32:ways=1 -Wl,--function-weights=game.w
```

## Example with a loader

For a program that calls `dc_ubc_prof_kos_start (DC_UBC_PROF_STDIO, 0)` or with
`DC_UBC_PROF_STDIO_THREAD`:

```sh
dc_ubc_prof run game.elf --run 'dc-tool-ip -t 192.168.1.5 -x game.elf' -o game.w
```

The tool starts the loader and uses stdin and stdout of it.  Other output of the
program is printed.  At the end the loader is ended as well.

## Example for AutoFDO

```sh
dc_ubc_prof autofdo game.elf.prof -o game.txt
create_gcov --binary=game.elf --profile=game.txt --profiler=text \
  --gcov=game.afdo --gcov_version=3 --symbol_prefix=_ \
  --credit_callsite_counts
sh-elf-gcc ... -fauto-profile=game.afdo -fprofile-partial-training
```

With `-fprofile-partial-training`, functions without counts are compiled as
without a profile, not for size.

## Commands

| Command | |
|---|---|
| `run PROGRAM` | takes samples of the running program |
| `test [PROGRAM]` | tests the connection |
| `weights PROFILE -o FILE` | writes the weight file |
| `autofdo PROFILE -o FILE` | writes the address counts for `create_gcov` |
| `status PROFILE` | shows what is in a profile |

Options of `run` and `test`:

| Option | Default | |
|---|---|---|
| `--port DEV` | | serial port, e.g. `/dev/ttyUSB0` or `COM3` |
| `--run COMMAND` | | loader, in place of `--port` |
| `--baud N` | 115200 | rate of the serial port, the same as in the program |
| `--interval MS` | 5 | time between two samples.  The serial port sets a limit, 3.2 ms with 115200 baud.  With a loader, the length of a sample is given by the program if the option is not used. |

Options of `run`:

| Option | Default | |
|---|---|---|
| `-o FILE` | | weight file, written at the end |
| `--profile FILE` | `PROGRAM.prof` | file for the samples.  If it exists, it is continued. |
| `--time SECONDS` | until Ctrl-C | time of the run |
| `--exclude REGEX` | | functions or source files that are not counted; repeatable |

`weights`, `autofdo` and `status` read the ELF file that is named in the profile.
If it is not there any more, e.g. because the program was built again under the
same name, a copy is specified with `--program FILE`.

Functions of dc_ubc_prof, `_irq_*` and `_timer_clear` are never counted, since they
run in the interrupt that takes the samples.  Other functions that are called from
there are specified with `--exclude`.  The expression has to match the whole name,
e.g. `--exclude '_snd_.*'`.

## The status line

```
12:05  200 samples/s  1088 addresses  coverage 84 %  bad 3 (0.0 %)
```

*Coverage* is the share of the executed instructions in blocks with a count.  The
rest is estimated.  The number is an estimate as well.  *Bad* samples were lost or
disturbed.  A few percent do no harm.  The rate is lower if the program blocks the
interrupts for many milliseconds at a time: the tool then sends the commands more
slowly, so that they are not lost.

## Hints

* All parts of the program that should become faster are run while samples are
  taken, for about as long as they matter in normal use.  The time spent in a part
  is its weight in the result.  Menus and loading screens are better kept short.
* Repeating the same work, e.g. a demo that runs again and again, is not required.
* The longer the run, the better.  In a simulation with three programs (JavaScript
  and Lua interpreters and SQLite), the counted blocks had 25 to 62 % of the
  executed instructions after 1 minute, 53 to 80 % after 5 minutes, 64 to 87 %
  after 10 minutes and 74 to 93 % after 20 minutes.  Function orders were measured
  with runs of 10 minutes only.
* More samples in the same time have the same effect.  If the serial adapter has
  higher rates, e.g. 460800 baud in the program and with `--baud`, then a shorter
  `--interval` is possible, down to about 3 ms with a USB adapter.  This is not
  tested on hardware.
* A run can be stopped and continued later with the same command, also with another
  part of the program.
* The profile is for this one binary.  After a change of the code, a new profile is
  made.  Debug information does not matter: a binary with other debug information
  but the same code has the same id.
* The program is not stripped.
* Code that is loaded at run time is not in the ELF file and is not counted.

## How the samples are used

One address or region is counted at a time.  Regions of 4 KB come first (64 KB for
programs with more than 2 MB of code), then single addresses where the program
spends its time, more and more of them.  All of them are counted again and again in
random order, regions in every fifth sample.

A block without a count has an estimate from the flow graph of the program.  To
find out which code runs at the same time, the tool divides the time into phases,
in which the program does similar things, from all samples together
(`dcubcprof/phases.py`).  Addresses that were counted late are corrected for the
early time by the counts of their region.

## The profile file

Text, one line per item:

```
dc_ubc_prof profile 1
program 5f3a91c2 /home/me/game/game.elf
s 8c010000 2 0 184233 1000121
s 8c01a2f4 0 0 52 999870
```

The second line has the id of the program (CRC-32 of the executable sections) and
the path of the ELF file.  Each `s` line is a sample, in the order in which they
were taken:

| Word | |
|---|---|
| 1 | address, hexadecimal |
| 2 | mask: 0 = one address, 2 = 4 KB, 4 = 64 KB |
| 3 | status: 0 = ok, others as in the protocol, see `../README.md` |
| 4 | number of executions |
| 5 | length of the sample in CPU cycles |

Lines are added while the tool runs.  An incomplete line at the end, e.g. after a
crash of the PC, is ignored, and removed when the profile is continued.  Other
damaged lines are ignored.  200 samples per second are about 18 MB per hour.

## Tests

```sh
python3 -m unittest                      # in this directory
```

The tests need a C++ compiler: `../test/unit/vtarget.cc` is a simulated Dreamcast
with the code of `../target/`, a serial port with lost and damaged bytes, and a
program with known counts.  It has its own time, and the results do not depend on
the speed of the PC.  The tests of `tests/test_cli.py` and
`tests/test_connection.py` are exceptions: they use real processes and pseudo
terminals.
