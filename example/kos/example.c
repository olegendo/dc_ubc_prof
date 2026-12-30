/* example.c - a program for KallistiOS with dc_ubc_prof.

   It sorts numbers and computes checksums in turns, so that a profile has
   something to show.  It is also the hardware test of the connection to the PC
   tool.

     make					with the serial port
     make CONNECTION=DC_UBC_PROF_STDIO		with stdin and stdout
     make CONNECTION=DC_UBC_PROF_STDIO_THREAD	the same with a thread  */

#include <kos.h>
#include <stdlib.h>

#include "dc_ubc_prof_kos.h"

#ifndef CONNECTION
#define CONNECTION DC_UBC_PROF_SERIAL
#endif

#define N 2000
static uint32_t numbers[N];

static void __attribute__ ((noinline))
fill (uint32_t seed)
{
  for (int i = 0; i < N; i++)
    numbers[i] = seed = seed * 1664525 + 1013904223;
}

static int
compare (const void *a, const void *b)
{
  uint32_t x = *(const uint32_t *) a, y = *(const uint32_t *) b;
  return x < y ? -1 : x > y;
}

static uint32_t __attribute__ ((noinline))
checksum (void)
{
  uint32_t c = ~0u;

  for (int i = 0; i < N; i++)
    {
      c ^= numbers[i];
      for (int k = 0; k < 8; k++)
	c = c >> 1 ^ (c & 1 ? 0xedb88320 : 0);
    }
  return ~c;
}

int
main (int argc, char **argv)
{
  (void) argc;
  (void) argv;

  if (dc_ubc_prof_kos_start (CONNECTION, 0) != 0)
    printf ("example: dc_ubc_prof cannot be used\n");

  for (uint32_t i = 0;; i++)
    {
      uint32_t c;

      fill (i);
      qsort (numbers, N, sizeof numbers[0], compare);
      c = checksum ();
      if (i % 64 == 0)
	printf ("round %lu: %08lx\n", (unsigned long) i, (unsigned long) c);

      /* For DC_UBC_PROF_STDIO.  A game calls it once per frame.  */
      dc_ubc_prof_kos_poll ();
    }
}
