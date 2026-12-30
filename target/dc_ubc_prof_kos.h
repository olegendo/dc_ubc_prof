/* dc_ubc_prof_kos.h - dc_ubc_prof for KallistiOS.

   One call at the start of the program is all:

     dc_ubc_prof_kos_start (DC_UBC_PROF_SERIAL, 0);

   The program then runs as usual.  Samples are taken while the PC tool is
   connected.  Only DC_UBC_PROF_STDIO_THREAD makes a thread.  */

#ifndef DC_UBC_PROF_KOS_H
#define DC_UBC_PROF_KOS_H

#include "dc_ubc_prof.h"

#ifdef __cplusplus
extern "C" {
#endif

enum dc_ubc_prof_kos_connection
{
  /* The serial port, with interrupts and without a thread.  For programs that are started from a
     disc, or loaded with dcload-ip.  Not possible with dcload-serial, which uses
     the port itself.  ARG is the baud rate, 0 is 115200.  */
  DC_UBC_PROF_SERIAL,

  /* stdin and stdout, e.g. redirected by dcload to the program that has loaded
     this one, over the serial port or the broadband adapter.  The PC tool starts
     the loader itself (option --run).

     A read from stdin with dcload stops the console until there is input.  So
     this connection is for programs that are started by the PC tool only.
     Without it, the program stops at the first read until enter is pressed, and
     runs without samples afterwards.

     The program calls dc_ubc_prof_kos_poll regularly, e.g. once per frame.  ARG
     is not used.  */
  DC_UBC_PROF_STDIO,

  /* The same, but a thread with a high priority takes the samples, and the
     program does not have to call anything.  ARG is the length of a sample in
     milliseconds, 0 is 10.  */
  DC_UBC_PROF_STDIO_THREAD
};

/* Returns 0, or -1 if the connection is not possible.  */
int dc_ubc_prof_kos_start (enum dc_ubc_prof_kos_connection connection,
			   unsigned arg);

/* For DC_UBC_PROF_STDIO: end the sample, send the result and start the next
   sample.  The time between two calls is the length of a sample, 1 to 20 ms are
   useful.  Not to be called from an interrupt.  Does nothing with the other
   connections, or if the connection is closed.  */
void dc_ubc_prof_kos_poll (void);

#ifdef __cplusplus
}
#endif

#endif
