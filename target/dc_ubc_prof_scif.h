/* dc_ubc_prof_scif.h - the serial port (SCIF) of the Dreamcast as connection
   to the PC tool, without an operating system.

   The port must not be in use by something else, e.g. by dcload-serial.  Text
   that the program writes to the port as well, e.g. with printf, is no problem
   for the PC tool, but it slows the samples down.

   1. dc_ubc_prof_scif_init sets the port up.
   2. The program calls dc_ubc_prof_scif_interrupt for the interrupts of the
      SCIF (INTEVT 0x700, 0x720, 0x740 and 0x760).  How a handler is installed
      depends on the program.  The handler is a normal C function: the entry code
      of the program saves the registers, with the FP registers, and executes the
      rte.

   That is all.  A timer is not required: while a sample is running, the port
   sends NUL characters, and the interrupts for that are the clock that ends the
   sample.  Without samples there are no interrupts.

   Example for a program with the Shinobi library:

     static void
     on_scif (void)
     {
       dc_ubc_prof_scif_interrupt ();
     }
     ...
     dc_ubc_prof_scif_init (115200, 13);
     for (code = 0x700; code <= 0x760; code += 0x20)
       USER_VECT (code) = (Uint32) on_scif;  */

#ifndef DC_UBC_PROF_SCIF_H
#define DC_UBC_PROF_SCIF_H

#include "dc_ubc_prof.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Set up the port with 8 data bits, no parity and 1 stop bit.  BAUD is 9600 to
   1562500.  The real rate is 1562500 / N with an integer N, and the PC tool
   uses the same formula: 115200 is 111607.

   PRIORITY is the level of the interrupts, 1 to 15.  At 0 the interrupts stay
   off, and dc_ubc_prof_scif_interrupt has to be called often enough, at least
   once per 16 bytes (1.4 ms with 115200 baud).  */
void dc_ubc_prof_scif_init (uint32_t baud, uint32_t priority);

/* The interrupt handler: receive, dc_ubc_prof_poll, send.  */
void dc_ubc_prof_scif_interrupt (void);

/* Switch the port and its interrupts off.  */
void dc_ubc_prof_scif_shutdown (void);

#ifdef __cplusplus
}
#endif

#endif
