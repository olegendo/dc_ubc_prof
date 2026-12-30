/* rotate.c - does dc_ubc_prof count exactly while an interrupt switches between
   the addresses, and what does the switching cost?

   For KallistiOS.  Prints one line per result, see INSTRUCTIONS.md.  */

#include <kos.h>
#include <arch/irq.h>
#include <arch/timer.h>
#include <dc/perfctr.h>
#include <dc/ubc.h>

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#include "dc_ubc_prof.h"

/* The workload of ubccount.c.  rot_work (n, m), n even: rp_outer, rp_slot and
   rp_after are executed n times, rp_inner n * m times, rp_half n / 2 times and
   rp_dead never.  */
__asm__ (
"	.text\n"
"	.balign 1024\n"
"	.global _rot_work, _rp_outer, _rp_inner, _rp_half, _rp_slot\n"
"	.global _rp_dead, _rp_after\n"
"_rot_work:\n"
"_rp_outer:\n"
"	mov	r5,r0\n"
"_rp_inner:\n"
"	nop\n"
"	dt	r0\n"
"	bf	_rp_inner\n"
"	mov	r4,r0\n"
"	tst	#1,r0\n"
"	bf	.Lodd\n"
"_rp_half:\n"
"	nop\n"
".Lodd:\n"
"	bra	_rp_after\n"
"_rp_slot:\n"
"	nop\n"
"_rp_dead:\n"
"	nop\n"
"_rp_after:\n"
"	dt	r4\n"
"	bf	_rp_outer\n"
"	rts\n"
"	nop\n"
"	.balign 1024\n"
);

extern void rot_work (uint32_t n, uint32_t m);
extern char rp_outer[], rp_inner[], rp_half[], rp_slot[], rp_dead[],
	    rp_after[];

struct place
{
  const char *name;
  char *addr;
  int kind;
};

static const struct place places[] =
{
  { "outer", rp_outer, 0 },
  { "inner", rp_inner, 1 },
  { "half", rp_half, 2 },
  { "slot", rp_slot, 0 },
  { "after", rp_after, 0 },
  { "dead", rp_dead, 3 },
};

#define N_PLACES (sizeof places / sizeof places[0])

static uint64_t
expected (int kind, uint32_t n, uint32_t m)
{
  switch (kind)
    {
    case 0: return n;
    case 1: return (uint64_t) n * m;
    case 2: return n / 2;
    default: return 0;
    }
}

/* About one second.  */
#define WORK_N 400000
#define WORK_M 160

struct point
{
  uint32_t addr;
  uint32_t mask;
};

struct record
{
  uint32_t point;
  uint32_t count;
  uint32_t cycles;
};

#define MAX_RECORDS 40000
static struct record records[MAX_RECORDS];

static struct
{
  const struct point *points;
  uint32_t n_points;
  volatile uint32_t n_records;
  uint32_t current;
  uint32_t random;
  uint64_t cycles;		/* sum of all slices */
} prof;

static void
start_slice (void)
{
  prof.random = prof.random * 1103515245 + 12345;
  prof.current = (prof.random >> 16) % prof.n_points;
  dc_ubc_prof_start (prof.points[prof.current].addr,
		     prof.points[prof.current].mask);
}

static void
end_slice (void)
{
  uint32_t cycles, count = dc_ubc_prof_stop (&cycles);

  prof.cycles += cycles;
  if (prof.n_records < MAX_RECORDS)
    records[prof.n_records++] = (struct record) { prof.current, count, cycles };
}

static void
on_timer (irq_t code, irq_context_t *context, void *data)
{
  (void) code; (void) context; (void) data;
  timer_clear (TMU1);
  end_slice ();
  start_slice ();
}

static void
run (const struct point *points, uint32_t n_points, unsigned period,
     uint32_t seed)
{
  prof.points = points;
  prof.n_points = n_points;
  prof.n_records = 0;
  prof.random = seed;
  prof.cycles = 0;

  irq_set_handler (EXC_TMU1_TUNI1, on_timer, NULL);
  timer_prime (TMU1, 1000000 / period, 1);
  timer_clear (TMU1);
  start_slice ();
  timer_start (TMU1);
  rot_work (WORK_N, WORK_M);
  timer_stop (TMU1);
  end_slice ();
  irq_set_handler (EXC_TMU1_TUNI1, NULL, NULL);
}

/* The slices of point K: sum of the counts and of the cycles.  */
static uint64_t
sum (uint32_t k, uint64_t *cycles, uint32_t *slices)
{
  uint64_t s = 0;

  *cycles = 0;
  *slices = 0;
  for (uint32_t i = 0; i < prof.n_records; i++)
    if (records[i].point == k)
      {
	s += records[i].count;
	*cycles += records[i].cycles;
	++*slices;
      }
  return s;
}

static void
print_slices (const char *test, unsigned period)
{
  uint32_t lo = ~0u, hi = 0;

  /* The last slice is cut off by the end of the pass.  */
  for (uint32_t i = 0; i + 1 < prof.n_records; i++)
    {
      uint32_t c = records[i].cycles;
      lo = c < lo ? c : lo;
      hi = c > hi ? c : hi;
    }
  printf ("S,%s,period=%u,slices=%lu,cycles=%llu,min=%lu,max=%lu\n",
	  test, period, (unsigned long) prof.n_records,
	  (unsigned long long) prof.cycles, (unsigned long) lo,
	  (unsigned long) hi);
}

static int bad;

/* Test 1: all points of the batch are the same address.  The counter is
   stopped and started at each switch, but no execution may be lost or counted
   twice: the sum of all slices is exact.  */
static void
test_same (unsigned period)
{
  for (uint32_t k = 0; k < N_PLACES; k++)
    {
      struct point p[4];
      uint64_t s = 0;
      const uint64_t x = expected (places[k].kind, WORK_N, WORK_M);

      for (int i = 0; i < 4; i++)
	p[i] = (struct point) { (uint32_t) places[k].addr, 0 };
      run (p, 4, period, k);
      for (uint32_t i = 0; i < prof.n_records; i++)
	s += records[i].count;
      bad += s != x;
      printf ("R,1-same,%s,period=%u,expect=%llu,sum=%llu,%s\n",
	      places[k].name, period, (unsigned long long) x,
	      (unsigned long long) s, s == x ? "ok" : "DIFFERENT");
    }
  print_slices ("1-same", period);
}

/* Test 2: a real batch.  The count of an address is estimated from its slices.
   The address that is never executed has to be 0 exactly.  */
static void
test_batch (unsigned period, uint32_t seed)
{
  struct point p[20];

  for (uint32_t i = 0; i < 20; i++)
    p[i] = (struct point) { (uint32_t) places[i % N_PLACES].addr,
					0 };
  run (p, 20, period, seed);
  for (uint32_t k = 0; k < 20; k++)
    {
      const struct place *q = &places[k % N_PLACES];
      const uint64_t x = expected (q->kind, WORK_N, WORK_M);
      uint64_t cycles, s;
      uint32_t slices;

      s = sum (k, &cycles, &slices);
      double e = cycles ? (double) s * prof.cycles / cycles : -1;
      if (q->kind == 3)
	bad += s != 0;
      printf ("R,2-batch,%lu-%s,period=%u,seed=%lu,slices=%lu,expect=%llu,"
	      "count=%llu,estimate=%.0f,error=%.2f%%\n",
	      (unsigned long) k, q->name, period, (unsigned long) seed,
	      (unsigned long) slices, (unsigned long long) x,
	      (unsigned long long) s, e, x ? (e / x - 1) * 100 : 0.0);
    }
  print_slices ("2-batch", period);
}

/* Test 3: the cost.  Cycles of the workload without and with switching.  */
static void
test_cost (void)
{
  static const unsigned periods[] = { 0, 4000, 2000, 1000, 500, 250, 0 };
  struct point p[20];

  for (uint32_t i = 0; i < 20; i++)
    p[i] = (struct point) { (uint32_t) places[i % N_PLACES].addr,
					0 };
  for (unsigned i = 0; i < sizeof periods / sizeof periods[0]; i++)
    {
      uint64_t t = perf_cntr_timer_ns ();
      if (periods[i])
	run (p, 20, periods[i], i);
      else
	rot_work (WORK_N, WORK_M);
      t = perf_cntr_timer_ns () - t;
      printf ("R,3-cost,period=%u,ns=%llu,slices=%lu\n", periods[i],
	      (unsigned long long) t,
	      (unsigned long) (periods[i] ? prof.n_records : 0));
    }
}

/* Test 4: a region and single addresses in one batch.  The count of a region
   may be too low, the single addresses must not be affected.  */
static void
test_region (void)
{
  const struct point p[4] =
    { { (uint32_t) rot_work, DC_UBC_PROF_1K },
      { (uint32_t) rp_inner, DC_UBC_PROF_ADDR },
      { (uint32_t) rot_work, DC_UBC_PROF_64K },
      { (uint32_t) rp_dead, DC_UBC_PROF_ADDR } };
  static const char *const names[4] = { "1K", "inner", "64K", "dead" };

  run (p, 4, 1000, 7);
  for (uint32_t k = 0; k < 4; k++)
    {
      uint64_t cycles, s = sum (k, &cycles, &(uint32_t) { 0 });
      printf ("R,4-region,%s,count=%llu,estimate=%.0f\n", names[k],
	      (unsigned long long) s,
	      cycles ? (double) s * prof.cycles / cycles : -1.0);
      if (k == 3)
	bad += s != 0;
    }
  printf ("R,4-region,instructions,%llu\n",
	  (unsigned long long) WORK_N * (3 * WORK_M + 8) + WORK_N / 2 + 2);
}

int
main (int argc, char **argv)
{
  (void) argc;
  (void) argv;

  ubc_clear_breakpoints ();
  if (!perf_cntr_timer_enabled ())
    perf_cntr_timer_enable ();

  printf ("\nrotate 2, work=%p stop=%p\n", (void *) rot_work,
	  (void *) dc_ubc_prof_stop);

  test_same (1000);
  test_same (250);
  test_batch (1000, 1);
  test_batch (1000, 2);
  test_batch (500, 3);
  test_cost ();
  test_region ();

  printf ("rotate: end, %d failures\n", bad);

  /* Give the UBC back to KallistiOS.  */
  ubc_init ();
  return 0;
}
