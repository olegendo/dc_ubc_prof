/* profile.c - dc_ubc_prof in a program that has the Shinobi library of the
   Katana SDK, e.g. https://github.com/reshaped/sonic-adventure.

   Add this file, dc_ubc_prof.c and dc_ubc_prof_scif.c to the program, and call
   profile_start once after sbInitSystem / syHwInit have set the vectors.

   Shinobi calls the handler in USER_VECT (code) for an interrupt.  Its entry code
   saves all registers, with both FP register banks, and masks all interrupts.
   The handlers of the serial port are free unless the program uses the port.  No
   timer is used.  */

#include <machine.h>
#include <sg_xpt.h>
#include <shinobi.h>

#include "dc_ubc_prof_scif.h"

/* The highest level, so that samples end in time and no received data is lost
   while other interrupts are handled.  */
#define PRIORITY 15

static void
on_scif (void)
{
  dc_ubc_prof_scif_interrupt ();
}

void
profile_start (void)
{
  int code;

  for (code = 0x700; code <= 0x760; code += 0x20)
    USER_VECT (code) = (Uint32) on_scif;
  dc_ubc_prof_scif_init (115200, PRIORITY);
}
