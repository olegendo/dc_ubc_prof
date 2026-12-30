# Hardware test: switching between addresses while a program runs

The first experiment (`ubccount`) showed that the UBC and event 0x19 of a
performance counter count the executions of one instruction address exactly,
without an exception.  Only one address can be counted at a time.  This test
checks the next step: an interrupt (here of timer TMU1) switches between up to 20
addresses about every millisecond.

Questions:

1. Are executions lost or counted twice at a switch?
2. How good is the count of an address that is measured in a part of the time?
3. What does the switching cost?

## Steps

1. Build and run on a Dreamcast.  A dcload connection (serial or network) and a
   current KallistiOS are required.

   ```
   cd test/rotate
   make
   make run > run1.txt
   ```

2. Turn the console off and on, and run it once more (`run2.txt`).
3. Send back both complete outputs, the versions of KallistiOS and of the
   compiler, and the output of `sh-elf-objdump -d rotate.elf` for the functions
   `_dc_ubc_prof_start` and `_dc_ubc_prof_stop`.

The test takes about one minute.  The last line is `rotate: end, 0 failures`
when the exact tests are passed.  If the program hangs or crashes, the output up
to that point and the text on the screen are the result.

`target/dc_ubc_prof.c` is the code that is tested.  It is not to be
changed for the test.  If something has to be changed to make it work, a diff is
part of the result.

## Output

| line | meaning |
|---|---|
| `R,1-same` | All addresses of the batch are the same one.  `sum` has to be equal to `expect` (`ok`).  This answers question 1. |
| `R,2-batch` | 20 different entries.  `estimate` is made from the slices of an address, `error` is the difference to the exact number.  A few percent are expected.  `count` of `dead` has to be 0. |
| `R,3-cost` | Time of the same work without (`period=0`) and with switching.  This answers question 3. |
| `R,4-region` | A 1 KB and a 64 KB region together with single addresses.  Region counts can be too low. |
| `S,...` | The slices of the last run: number, shortest and longest in CPU cycles.  1000 us are about 200000 cycles. |

## What the results mean

| result | consequence |
|---|---|
| test 1 is `ok` everywhere | The code can be used as it is. |
| test 1 has small differences (a few executions per switch) | Counts are good enough, the reason is of interest. |
| test 1 has large differences or 0 | The order of the register accesses in `dc_ubc_prof_start` has to be changed. |
| `dead` is not 0 | Matches of the address before a switch are counted for the next one.  More instructions are needed before the counter is started. |
| test 3 has less than 1 % at 1000 us | Samples of 1 ms are possible.  Otherwise they are made longer. |
