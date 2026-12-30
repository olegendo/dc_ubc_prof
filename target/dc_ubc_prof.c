/* dc_ubc_prof.c - see dc_ubc_prof.h.  */

#include "dc_ubc_prof.h"

#ifdef DC_UBC_PROF_MOCK
/* Registers of the unit test.  */
#include "mock.h"
#else
/* The access size has to be the size of the register.  */
#define BASRA	(*(volatile uint8_t *) 0xff000014)
#define PMCR1	(*(volatile uint16_t *) 0xff000084)
#define PMCR2	(*(volatile uint16_t *) 0xff000088)
#define PMCTR1L	(*(volatile uint32_t *) 0xff100008)
#define PMCTR2L	(*(volatile uint32_t *) 0xff100010)
#define BARA	(*(volatile uint32_t *) 0xff200000)
#define BAMRA	(*(volatile uint8_t *) 0xff200004)
#define BBRA	(*(volatile uint16_t *) 0xff200008)
#define BBRB	(*(volatile uint16_t *) 0xff200014)
#define BRCR	(*(volatile uint16_t *) 0xff200020)

/* A new value of a UBC register is valid after 11 instructions.  */
#define UBC_SYNC() \
  __asm__ __volatile__ ("nop\n nop\n nop\n nop\n nop\n nop\n" \
			"nop\n nop\n nop\n nop\n nop\n nop" : : : "memory")

#define READ_INSN(addr) (*(const volatile uint16_t *) (addr))
#endif

#define PMCR_RUN	0xc000
#define PMCR_CLEAR	0x2000
#define PMCR_EVENT	0x003f
#define EVENT_UBC_A	0x19
#define EVENT_CYCLES	0x23

#define BAMR_NO_ASID	0x04	/* ASID is not compared */
#define BBR_INSN	0x0016	/* instruction access, read, word */
#define BRCR_COUNT	0x0448	/* A, then B, after execution: no exception */

/* ------------------------------------------------------------------------
   Counting.  */

/* Whether counter 0 counts cycles.  It is started if it is stopped.  */
static int
clock_runs (void)
{
  uint32_t v = PMCR1;

  if ((v & PMCR_RUN) != PMCR_RUN)
    {
      PMCR1 = PMCR_CLEAR | EVENT_CYCLES;
      PMCR1 = PMCR_RUN | EVENT_CYCLES;
      return 1;
    }
  return (v & PMCR_EVENT) == EVENT_CYCLES;
}

static uint32_t start_time;

void
dc_ubc_prof_start (uint32_t addr, uint32_t mask)
{
  clock_runs ();

  BBRA = 0;
  BBRB = 0;
  PMCR2 = EVENT_UBC_A;
  UBC_SYNC ();
  BRCR = BRCR_COUNT;
  BARA = addr;
  BASRA = 0;
  /* The mask field is bits 0, 1 and 3.  */
  BAMRA = (mask & 3) | ((mask & 4) << 1) | BAMR_NO_ASID;
  BBRA = BBR_INSN;
  UBC_SYNC ();

  PMCR2 = PMCR_CLEAR | EVENT_UBC_A;
  start_time = PMCTR1L;
  PMCR2 = PMCR_RUN | EVENT_UBC_A;
}

uint32_t
dc_ubc_prof_stop (uint32_t *cycles)
{
  uint32_t count;

  PMCR2 = EVENT_UBC_A;
  *cycles = PMCTR1L - start_time;
  count = PMCTR2L;
  BBRA = 0;
  UBC_SYNC ();
  BRCR = 0;
  UBC_SYNC ();
  return count;
}

/* Whether the program has changed the registers during a sample.  */
static int
disturbed (const struct dc_ubc_prof_command *c)
{
  return (PMCR2 & (PMCR_RUN | PMCR_EVENT)) != (PMCR_RUN | EVENT_UBC_A)
	 || BARA != c->addr || BBRA != BBR_INSN || BRCR != BRCR_COUNT
	 || (PMCR1 & (PMCR_RUN | PMCR_EVENT)) != (PMCR_RUN | EVENT_CYCLES);
}

/* ------------------------------------------------------------------------
   Lines.  */

/* Types of commands.  */
#define COMMAND_HELLO	0
#define COMMAND_SAMPLE	1
#define COMMAND_NOTHING	2
#define COMMAND_STOP	3

/* Unit of the minimal length.  */
#define CYCLES_PER_UNIT	25600	/* 128 us */

/* Status of a sample.  */
#define STATUS_OK	 0
#define STATUS_CODE	 1	/* another instruction is at the address */
#define STATUS_DISTURBED 2	/* the program uses the UBC or the counters */
#define STATUS_ADDRESS	 3	/* the address is not in main memory */

static inline char
to_hex_nibble (uint8_t val)
{
  val &= 0x0f;
  return val > 9 ? val + ('a' - 10) : val + '0';
}

static char *
put_hex (char *s, uint32_t value, int digits)
{
  for (int i = digits - 1; i >= 0; i--)
    *s++ = to_hex_nibble (value >> (4 * i));
  return s;
}

/* The next N bits of the characters at S, each of which has 6 bits.  */
static uint32_t
get_bits (const char *s, uint32_t *pos, uint32_t n)
{
  uint32_t v = 0;

  while (n-- > 0)
    {
      uint32_t c = (uint32_t) (s[*pos / 6] - '0');
      v = v << 1 | (c >> (5 - *pos % 6) & 1);
      ++*pos;
    }
  return v;
}

/* Checksum of the first N characters.  */
static uint32_t
checksum (const char *line, int n)
{
  uint32_t sum = 0;

  for (int i = 0; i < n; i++)
    sum = (sum * 31 + (uint8_t) line[i]) & 0xffff;
  return sum;
}

static int
output_has_room (const struct dc_ubc_prof *p)
{
  return p->n_output + DC_UBC_PROF_LINE <= DC_UBC_PROF_OUTPUT;
}

/* Send ~TYPE NUMBER X A B C.  There has to be room for a line.  */
static void
put_line (struct dc_ubc_prof *p, char type, uint32_t number, uint32_t x,
	  uint32_t a, uint32_t b, uint32_t c)
{
  char *line = &p->output[p->n_output], *s = line;

  *s++ = '~';
  *s++ = type;
  s = put_hex (s, number, 4);
  s = put_hex (s, x, 1);
  s = put_hex (s, a, 8);
  s = put_hex (s, b, 8);
  s = put_hex (s, c, 6);
  a = checksum (line, DC_UBC_PROF_LINE - 3);
  s = put_hex (s, (a ^ a >> 8) & 0xff, 2);
  *s = '\n';
  p->n_output += DC_UBC_PROF_LINE;
}

static void
send_output (struct dc_ubc_prof *p)
{
  while (p->output_pos < p->n_output)
    {
      int n = p->io->write (p->io->data, &p->output[p->output_pos],
			    p->n_output - p->output_pos);
      if (n <= 0)
	return;
      p->output_pos += n;
    }
  p->n_output = 0;
  p->output_pos = 0;
}

/* ------------------------------------------------------------------------
   Samples.  */

static void
update_time (struct dc_ubc_prof *p)
{
  uint32_t t = PMCTR1L;

  p->now += t - p->last;
  p->last = t;
}

/* Main memory in the views P0, P1 and P2.  */
static int
valid_address (uint32_t addr)
{
  uint32_t view = addr >> 29;

  return (addr & 0x1c000001) == 0x0c000000
	 && (view == 0 || view == 4 || view == 5);
}

/* 14 bits that depend on the two instructions at ADDR.  */
static uint32_t
code_check (uint32_t addr)
{
  uint32_t v = READ_INSN (addr) * 31u + READ_INSN (addr + 2);

  return (v ^ v >> 14) & 0x3fff;
}

static void
begin_sample (struct dc_ubc_prof *p)
{
  const struct dc_ubc_prof_command *c = &p->current;

  p->active = 1;
  p->status = STATUS_OK;
  if (c->type == COMMAND_SAMPLE)
    {
      if (!clock_runs ())
	p->status = STATUS_DISTURBED;
      else if (!valid_address (c->addr))
	p->status = STATUS_ADDRESS;
      else if (c->mask == 0 && code_check (c->addr) != c->check)
	p->status = STATUS_CODE;
    }
  update_time (p);
  p->begin = p->now;
  if (c->type == COMMAND_SAMPLE && p->status == STATUS_OK)
    dc_ubc_prof_start (c->addr, c->mask);
}

static void
end_sample (struct dc_ubc_prof *p)
{
  const struct dc_ubc_prof_command *c = &p->current;
  uint32_t count = 0, cycles = 0;

  if (c->type == COMMAND_SAMPLE && p->status == STATUS_OK)
    {
      if (disturbed (c))
	p->status = STATUS_DISTURBED;
      count = dc_ubc_prof_stop (&cycles);
      if (p->status == STATUS_OK && c->mask == 0
	  && code_check (c->addr) != c->check)
	p->status = STATUS_CODE;
    }
  p->active = 0;
  put_line (p, 'R', c->number, p->status, count, cycles,
	    (uint32_t) (p->begin >> 16) & 0xffffff);
}

/* A sample that cannot be taken ends at once.  Without a next command it goes on
   up to twice the minimal length, so that there is no gap if the command is a
   bit late.  */
static int
is_finished (struct dc_ubc_prof *p)
{
  uint64_t length = p->now - p->begin;
  uint32_t min = p->current.min_cycles;

  if (p->status != STATUS_OK)
    return 1;
  if (length < min)
    return 0;
  if (p->n_queued != 0 || p->io->waits)
    return 1;
  return min != 0 && length >= 2 * (uint64_t) min;
}

/* A complete line is in P->line.  */
static void
handle_line (struct dc_ubc_prof *p)
{
  const char *s = p->line + 1;
  struct dc_ubc_prof_command c;
  uint32_t pos = 0, sum;

  c.type = get_bits (s, &pos, 2);
  c.mask = get_bits (s, &pos, 3);
  c.number = get_bits (s, &pos, 8);
  c.addr = get_bits (s, &pos, 31) << 1;
  c.min_cycles = get_bits (s, &pos, 8) * CYCLES_PER_UNIT;
  c.check = get_bits (s, &pos, 14);
  sum = checksum (p->line, DC_UBC_PROF_COMMAND - 3);
  if (get_bits (s, &pos, 12) != ((sum ^ sum >> 12) & 0xfff))
    {
      if (output_has_room (p))
	put_line (p, 'E', 0, 0, 0, 0, 0);
      return;
    }

  switch (c.type)
    {
    case COMMAND_HELLO:
      if (output_has_room (p))
	put_line (p, 'I', c.number, DC_UBC_PROF_VERSION, DC_UBC_PROF_QUEUE,
		  p->io->waits, (uint32_t) (p->now >> 16) & 0xffffff);
      break;

    case COMMAND_SAMPLE:
    case COMMAND_NOTHING:
      /* The PC tool does not send more than the queue has room for.  */
      if (p->n_queued < DC_UBC_PROF_QUEUE)
	p->queue[(p->first + p->n_queued++) % DC_UBC_PROF_QUEUE] = c;
      break;

    case COMMAND_STOP:
      if (p->active && p->current.type == COMMAND_SAMPLE && p->status == STATUS_OK)
	{
	  uint32_t cycles;
	  dc_ubc_prof_stop (&cycles);
	}
      p->active = 0;
      p->n_queued = 0;
      if (output_has_room (p))
	put_line (p, 'Y', c.number, 0, 0, 0, 0);
      break;
    }
}

/* Read what is there.  Everything that is not a line of the right length with
   characters from '0' to 'o' behind a '~' is ignored.  */
static void
read_input (struct dc_ubc_prof *p)
{
  char buf[DC_UBC_PROF_LINE];

  while (p->n_queued < DC_UBC_PROF_QUEUE && !p->closed)
    {
      int n;

      if (p->io->waits && (p->active || p->n_queued != 0))
	return;
      n = p->io->read (p->io->data, buf, sizeof buf);
      if (n < 0)
	p->closed = 1;
      if (n <= 0)
	return;
      for (int i = 0; i < n; i++)
	{
	  char c = buf[i];

	  if (c == '~')
	    p->n_line = 0;
	  else if (p->n_line == 0)
	    continue;
	  else if (p->n_line == DC_UBC_PROF_COMMAND - 1)
	    {
	      if (c == '\n')
		handle_line (p);
	      p->n_line = 0;
	      continue;
	    }
	  else if (c < '0' || c > 'o')
	    {
	      p->n_line = 0;
	      continue;
	    }
	  p->line[p->n_line++] = c;
	}
      if (p->io->waits)
	send_output (p);
    }
}

void
dc_ubc_prof_init (struct dc_ubc_prof *p, const struct dc_ubc_prof_io *io)
{
  char *s = (char *) p;

  for (uint32_t i = 0; i < sizeof *p; i++)
    s[i] = 0;
  p->io = io;
}

int
dc_ubc_prof_poll (struct dc_ubc_prof *p)
{
  if (p->busy)
    return !p->closed;
  p->busy = 1;

  send_output (p);
  read_input (p);
  update_time (p);

  /* The next sample starts only when the result of the last one is on its way,
     so that sending is not a part of a sample if IO waits.  */
  while (output_has_room (p))
    {
      if (p->active)
	{
	  if (!is_finished (p))
	    break;
	  end_sample (p);
	  send_output (p);
	  if (p->io->waits)
	    read_input (p);
	}
      if (p->n_queued == 0)
	break;
      p->current = p->queue[p->first];
      p->first = (p->first + 1) % DC_UBC_PROF_QUEUE;
      p->n_queued--;
      begin_sample (p);
      if (p->status == STATUS_OK)
	break;
    }
  send_output (p);

  p->busy = 0;
  return !p->closed;
}
