/* dc_ubc_prof.h - execution counts of single instruction addresses on the
   SH7091 (Dreamcast), without instrumentation.

   Channel A of the User Break Controller (UBC) compares the address of each
   executed instruction, and performance counter 1 counts the matches (event
   0x19).  In the sequential mode of the UBC no exception is raised.

   The core does nothing until the PC tool sends a command.  Each command is one
   sample: an address or a region that is counted for a short time.  The result
   is sent back, and the next sample starts.  The PC tool decides what is
   counted.

   This file and dc_ubc_prof.c do not depend on an operating system, a timer, an
   interrupt or a library.  They are used through dc_ubc_prof_poll, which is
   called regularly from anywhere, e.g. from an interrupt.  Ready-made
   connections:

     dc_ubc_prof_scif.h		serial port, without an operating system
     dc_ubc_prof_kos.h		KallistiOS

   In use while samples are taken: the UBC and performance counter 1.
   Performance counter 0 is only read.  It is started if it is stopped, and has
   to count elapsed cycles (event 0x23), as it does on KallistiOS.  */

#ifndef DC_UBC_PROF_H
#define DC_UBC_PROF_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ------------------------------------------------------------------------
   Counting.  */

/* Low address bits that are not compared.  The counts of regions are too low,
   since instructions that are executed in pairs can count once.  */
enum dc_ubc_prof_mask
{
  DC_UBC_PROF_ADDR = 0,		/* one instruction */
  DC_UBC_PROF_1K = 1,
  DC_UBC_PROF_4K = 2,
  DC_UBC_PROF_64K = 4,
  DC_UBC_PROF_1M = 5
};

/* Start to count the executions of ADDR.  */
void dc_ubc_prof_start (uint32_t addr, uint32_t mask);

/* Stop and return the number of executions.  *CYCLES is the time since the
   start in CPU cycles, without the time the CPU was asleep.  */
uint32_t dc_ubc_prof_stop (uint32_t *cycles);

/* ------------------------------------------------------------------------
   Commands of the PC tool.  The lines are described in README.md.  */

#define DC_UBC_PROF_VERSION 1

/* Length of the lines with the newline.  A command fits into the receive FIFO of
   the serial port (16 bytes), so it is not lost if the program blocks the
   interrupts for some milliseconds.  */
#define DC_UBC_PROF_COMMAND 15
#define DC_UBC_PROF_LINE 32

/* The connection to the PC.  Both functions return the number of bytes that
   were transferred, which can be less than N, or 0.  READ returns -1 if the
   connection is closed.  */
struct dc_ubc_prof_io
{
  int (*read) (void *data, char *buf, int n);
  int (*write) (void *data, const char *buf, int n);
  void *data;

  /* READ waits for the PC, as a read from stdin with dcload does.  It is then
     called only when a new command is required.  */
  int waits;
};

struct dc_ubc_prof_command
{
  uint32_t addr;
  uint32_t min_cycles;
  uint16_t check;
  uint8_t number;
  uint8_t mask;
  uint8_t type;
};

#define DC_UBC_PROF_QUEUE 16
#define DC_UBC_PROF_OUTPUT (8 * DC_UBC_PROF_LINE)

/* All members are private.  */
struct dc_ubc_prof
{
  const struct dc_ubc_prof_io *io;
  volatile uint32_t busy;
  uint32_t closed;

  uint64_t now;			/* cycles since the start */
  uint32_t last;		/* counter 0 at the last update of NOW */

  uint32_t active;
  uint32_t status;
  uint64_t begin;		/* NOW at the start of the sample */
  struct dc_ubc_prof_command current;

  struct dc_ubc_prof_command queue[DC_UBC_PROF_QUEUE];
  uint32_t first, n_queued;

  char line[DC_UBC_PROF_COMMAND];
  uint32_t n_line;
  char output[DC_UBC_PROF_OUTPUT];
  uint32_t n_output, output_pos;
};

/* Prepare P.  Nothing else happens until the PC sends something.  */
void dc_ubc_prof_init (struct dc_ubc_prof *p, const struct dc_ubc_prof_io *io);

/* Do what is to be done now, and return: read commands, end the sample if it is
   long enough, send the result, start the next sample.  Does not wait, except in
   the functions of IO.

   A sample ends when its minimal length is over and the next command is there,
   so the rate of the commands is the rate of the samples.  The time between two
   calls is the shortest length of a sample.  0.5 to 20 ms are useful.

   A call while another one is running, e.g. from an interrupt, returns
   immediately.  Returns 0 if the connection is closed.  */
int dc_ubc_prof_poll (struct dc_ubc_prof *p);

#ifdef __cplusplus
}
#endif

#endif
