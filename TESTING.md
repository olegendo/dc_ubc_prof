# Testing on a Dreamcast

Three short tests, about 15 minutes in total.  Each one is useful alone.  Please
send back the output files, also if something does not work.

Required on the PC: Python 3 with numpy (`pip install numpy`), on Windows also
`pip install pyserial`.  A toolchain is not required for the programs in
`prebuilt/` of the test package.  Without the package, they are built with
KallistiOS: `make` in `test/rotate` and `example/kos`.

`dc-tool-ip -t 192.168.1.5` stands for the loader below, with the address of the
Dreamcast.  With the serial loader it is `dc-tool-ser -t /dev/ttyUSB0`.  Newer
versions of the loader have other names.

## Test 1: short samples

Any loader.  No PC tool.  Takes about one minute.

```sh
dc-tool-ip -t 192.168.1.5 -x prebuilt/rotate.elf > rotate.txt
```

The last line is `rotate: end, 0 failures` if everything is right.

## Test 2: stdin and stdout

Any loader.  The PC tool starts the loader.

```sh
host/dc_ubc_prof test prebuilt/example-stdio.elf \
  --run 'dc-tool-ip -t 192.168.1.5 -x prebuilt/example-stdio.elf' > stdio.txt 2>&1
```

Then a profile for two minutes:

```sh
host/dc_ubc_prof run prebuilt/example-stdio.elf \
  --run 'dc-tool-ip -t 192.168.1.5 -x prebuilt/example-stdio.elf' \
  --time 120 --profile stdio.prof -o stdio.w > stdio-run.txt 2>&1
```

## Test 3: serial port

A serial cable ("coder's cable") or USB adapter for the serial port of the
Dreamcast.  The program must not be loaded over the same port: it is loaded with
the broadband adapter, or started from a disc or an optical drive emulator.  The
name of the port is e.g. `/dev/ttyUSB0` or `COM3`.

```sh
dc-tool-ip -t 192.168.1.5 -x prebuilt/example-serial.elf
```

and at the same time in a second terminal:

```sh
host/dc_ubc_prof test prebuilt/example-serial.elf --port /dev/ttyUSB0 > serial.txt 2>&1
host/dc_ubc_prof run prebuilt/example-serial.elf --port /dev/ttyUSB0 \
  --time 120 --profile serial.prof -o serial.w > serial-run.txt 2>&1
```

`prebuilt/bare.elf` and `prebuilt/bare.bin` (load and start address 0x8c010000) are
the same test without KallistiOS.  It shows nothing on the screen.

## What to send back

* `rotate.txt`, `stdio.txt`, `stdio-run.txt`, `stdio.prof`, `serial.txt`,
  `serial-run.txt`, `serial.prof`, as far as they exist
* model of the Dreamcast, loader and version, broadband adapter or serial adapter,
  operating system of the PC
* what was on the screen if a program stopped

`dc_ubc_prof test` prints `RESULT: everything works`, or a problem with its likely
causes.

## Other programs

See "Adding it to a program" in `README.md`.
