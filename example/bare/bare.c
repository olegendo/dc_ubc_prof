/* bare.c - a program without an operating system and without a library that can
   be measured with dc_ubc_prof over the serial port.

   It does nothing useful: work () sorts numbers and computes a checksum.  */

#include <stdint.h>

#include "dc_ubc_prof_scif.h"

/* Called by start.s with the code of the interrupt, all others are masked.  */
void
on_interrupt (uint32_t intevt)
{
  if (intevt >= 0x700 && intevt <= 0x760)
    dc_ubc_prof_scif_interrupt ();
}

#define N 1000
static uint32_t numbers[N];
volatile uint32_t rounds, result;

static void __attribute__ ((noinline))
fill (uint32_t seed)
{
  for (int i = 0; i < N; i++)
    numbers[i] = seed = seed * 1664525 + 1013904223;
}

static void __attribute__ ((noinline))
sort (void)
{
  for (int gap = N / 2; gap > 0; gap /= 2)
    for (int i = gap; i < N; i++)
      {
	uint32_t x = numbers[i];
	int k = i;
	for (; k >= gap && numbers[k - gap] > x; k -= gap)
	  numbers[k] = numbers[k - gap];
	numbers[k] = x;
      }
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
main (void)
{
  uint32_t sr;

  dc_ubc_prof_scif_init (115200, 15);

  /* Interrupts on.  */
  __asm__ __volatile__ ("stc sr,%0" : "=r" (sr));
  __asm__ __volatile__ ("ldc %0,sr" : : "r" (sr & ~0xf0) : "t", "memory");

  for (;;)
    {
      fill (rounds);
      sort ();
      result = checksum ();
      rounds++;
    }
}
