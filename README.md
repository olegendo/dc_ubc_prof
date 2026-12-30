# dc_ubc_prof

Measures on a real Dreamcast how often the code of a program is executed,
without doing a full instrumentation build.  The obtained counts can then
be used:

* for placement and ordering of the functions in the linked program, so that functions that
  run together do not evict each other from the instruction cache
  (`-Wl,--order-functions=cache` and `-Wl,--function-weights=FILE` of the SH
  linker), and
* for AutoFDO (`create_gcov --profiler=text`, `-fauto-profile` of GCC).

This uses the User Break Controller (UBC) and performance counters to do the
counting.  A small piece of code is linked into the program and does nothing until
the PC tool connects over the serial port or over stdin and stdout.  The PC tool
then sends one sampling command after the other.  It starts with coarse regions of
the code and goes on with single addresses where the program spends its time.  The
longer the program runs, the more detailed the profile gets.

```
dc_ubc_prof run game.elf --port /dev/ttyUSB0 -o game.w
```

| Directory | Contents |
|---|---|
| `target/` | C code for the Dreamcast |
| `host/` | the PC tool `dc_ubc_prof`, see `host/README.md` |
| `example/kos/` | a program for KallistiOS |
| `example/bare/` | a program without an operating system |
| `example/shinobi/` | use in a program with the Shinobi library, e.g. a game that is built with the Katana SDK |
| `test/unit/` | tests of the target code on the PC |
| `test/rotate/` | hardware test of short samples, see `INSTRUCTIONS.md` there |

## Adding it to a program

| File | Contents |
|---|---|
| `target/dc_ubc_prof.c` | Core.  No operating system, no library, no timer, no memory allocation. |
| `target/dc_ubc_prof_scif.c` | Serial port without an operating system |
| `target/dc_ubc_prof_kos.c` | KallistiOS: serial port, or stdin and stdout |

With KallistiOS, one call at the start of the program is all:

```c
dc_ubc_prof_kos_start (DC_UBC_PROF_SERIAL, 0);
```

| Connection | Use |
|---|---|
| `DC_UBC_PROF_SERIAL` | Programs that are started from a disc or an optical drive emulator, or loaded with dcload-ip.  The serial port is set up and used directly. |
| `DC_UBC_PROF_STDIO` | Programs that are loaded with dcload, over the serial port or the broadband adapter.  The PC tool starts the loader and uses stdin and stdout of it.  The program calls `dc_ubc_prof_kos_poll ()` regularly, e.g. once per frame. |
| `DC_UBC_PROF_STDIO_THREAD` | The same with a thread that takes the samples, without calls in the program |

Only the last one makes a thread.

Without an operating system, `dc_ubc_prof_scif_init` sets the serial port up, and
the program calls `dc_ubc_prof_scif_interrupt` for the interrupts of the port.
For another connection, the program provides two functions to read and write, and
calls `dc_ubc_prof_poll` regularly.  See the header files.

## Requirements

* A program that is not stripped
* The program must not use the UBC and performance counter 1 while it is being
  measured.  Performance counter 0 counts elapsed cycles, as it does by default on
  KallistiOS.  Samples that are disturbed by the program are detected and not used.
* Python 3 and numpy on the PC.

## Protocol

Commands and responses are lines that start with `~`.  Other text on the same
connection, e.g. output of the program, is ignored by both sides.

Commands of the PC are 15 characters long: `~`, 13 characters and a newline.
Each of the 13 characters has 6 bits, value + 0x30 (`0` to `o`).  They are, the
highest bit first:

| Bits | Contents |
|---|---|
| 2 | type: 0 = hello, 1 = sample, 2 = no counting, 3 = stop: end the sample without a result and forget the commands that wait |
| 3 | region: 0 = one address, 1 = 1 KB, 2 = 4 KB, 4 = 64 KB, 5 = 1 MB |
| 8 | number of the command, repeated in the answer |
| 31 | address / 2 |
| 8 | minimal length in units of 128 microseconds |
| 14 | check of the two instructions a, b at the address (not for regions): `v = a * 31 + b`, then `(v ^ v >> 14) & 0x3fff` |
| 12 | checksum of the 12 characters before, with the `~`: `sum = (sum * 31 + character) & 0xffff`, then `(sum ^ sum >> 12) & 0xfff` |

A command fits into the receive buffer of the serial port of the Dreamcast (16
bytes).  So it is not lost if the program blocks the interrupts for some
milliseconds.

Answers are 32 characters long.  Numbers are hexadecimal with small letters and
leading zeros.

| Characters | Contents |
|---|---|
| 1 | `~` |
| 1 | type |
| 4 | number of the command |
| 1 | X |
| 8 | A |
| 8 | B |
| 6 | C |
| 2 | checksum of the 29 characters before: `sum` as above, then `(sum ^ sum >> 8) & 0xff` |
| 1 | newline |

| Type | Meaning | X | A | B | C |
|---|---|---|---|---|---|
| `I` | hello | version, 1 | size of the queue, 16 | 1 if reading waits for the PC (stdin) | time |
| `R` | result of a sample or of no counting | status | count | length in cycles | time of the start |
| `Y` | stopped | | | | |
| `E` | damaged command received | | | | |

The time is in units of 65536 cycles (0.33 ms) and wraps after 24 bits.  Time while
the CPU sleeps is not contained in times and lengths.

| Status | Meaning |
|---|---|
| 0 | ok |
| 1 | Other instructions are at the address: another build, or code that is not loaded at the moment |
| 2 | The program uses the UBC or the performance counters |
| 3 | The address is not in main memory |

* Commands wait in a queue on the target.  A sample ends when its minimal length
  is over and the next command is there, at the latest after twice the minimal
  length (never, if that is 0).  With commands in the queue there are no gaps
  between the samples.
* With the serial port, the interrupts of the port are the clock for the length of
  the samples, so that no timer is required: while a sample is running and there
  is no answer to send, the target sends NUL characters.
* With stdin the target reads one command after each result and stops until it is
  there.  The PC always has the next commands written already.
* The PC does not send more commands than the queue has room for.  While the
  program blocks the interrupts of the serial port, only one command fits into
  the receive buffer.  If commands get lost, the PC sends the next one later.
* A lost or damaged line costs one sample.  The numbers show which one.

## Tests

* `make -C test/unit check`: the target code on the PC with simulated registers.
* `python3 -m unittest` in `host/`: the PC tool.
* `TESTING.md`: tests on a Dreamcast.
