// test_core.cc - the target code with simulated registers.
#define DC_UBC_PROF_MOCK
#include "../../target/dc_ubc_prof.c"
#include "../../target/dc_ubc_prof_scif.c"
#include "registers.h"
#include <algorithm>
#include <cstring>
#include <string>
#include <vector>

#define A 0x8c010000u		// executed by work ()
#define B 0x8c010300u		// executed by work (), 2 times
#define DEAD 0x8c010002u

static uint16_t code_a = 0x1234;

uint16_t
READ_INSN (uint32_t addr)
{
  CHECK (addr >= 0x8c000000 && addr < 0x8d000000 && !(addr & 1));
  return addr == A ? code_a : addr & 0xffff;
}

static uint32_t
code (uint32_t addr)
{
  uint32_t v = READ_INSN (addr) * 31u + READ_INSN (addr + 2);
  return (v ^ v >> 14) & 0x3fff;
}

static uint64_t done;		// number of rounds of work

static void
work (int n)
{
  for (int i = 0; i < n; i++, done++)
    {
      execute (A, 7);
      execute (B, 5);
      execute (B, 5);
      execute (0x8c018000, 3);
    }
}

// UNITS: 128 us.
static std::string
command (char type, unsigned number, unsigned mask = 0, uint32_t addr = 0,
	 uint32_t check = 0, unsigned units = 0)
{
  unsigned __int128 v = std::string ("HSNX").find (type);
  v = v << 3 | mask;
  v = v << 8 | (number & 0xff);
  v = v << 31 | addr >> 1;
  v = v << 8 | units;
  v = v << 14 | check;
  std::string s = "~";
  for (int i = 10; i >= 0; i--)
    s += (char) ('0' + (unsigned) (v >> (6 * i) & 63));
  unsigned sum = 0;
  for (char c : s)
    sum = (sum * 31 + c) & 0xffff;
  sum = (sum ^ sum >> 12) & 0xfff;
  s += (char) ('0' + (sum >> 6));
  s += (char) ('0' + (sum & 63));
  s += "\n";
  CHECK (s.size () == DC_UBC_PROF_COMMAND && s.size () <= 16);
  return s;
}

struct result
{
  char type;
  unsigned number, status, count, cycles, time;
};

static std::vector<result>
parse (std::string &s)
{
  std::vector<result> v;
  size_t e;
  while ((e = s.find ('\n')) != std::string::npos)
    {
      std::string l = s.substr (0, e + 1);
      s.erase (0, e + 1);
      CHECK (l.size () == DC_UBC_PROF_LINE && l[0] == '~');
      result r;
      unsigned sum;
      CHECK (sscanf (l.c_str () + 1, "%c%4x%1x%8x%8x%6x%2x", &r.type, &r.number,
		     &r.status, &r.count, &r.cycles, &r.time, &sum) == 7);
      unsigned c = checksum (l.c_str (), 29);
      CHECK (sum == ((c ^ c >> 8) & 0xff));
      v.push_back (r);
    }
  return v;
}

static std::string in, out;
static int chunk = 1000;
static bool closed;

static int
test_read (void *, char *buf, int n)
{
  if (closed)
    return -1;
  n = std::min<int> ({ n, chunk, (int) in.size () });
  memcpy (buf, in.data (), n);
  in.erase (0, n);
  return n;
}

static int
test_write (void *, const char *buf, int n)
{
  n = std::min (n, chunk);
  out.append (buf, n);
  return n;
}

static void
test_counting ()
{
  uint32_t cycles, n = 0, sum = 0;
  uint64_t before = done;

  // No execution is lost between samples.
  dc_ubc_prof_start (B, 0);
  for (int i = 0; i < 100; i++)
    {
      work (i % 7);
      n += dc_ubc_prof_stop (&cycles);
      sum += cycles;
      CHECK (cycles == (unsigned) i % 7 * 20);
      dc_ubc_prof_start (B, 0);
    }
  dc_ubc_prof_stop (&cycles);
  CHECK (n == 2 * (done - before) && sum == 20 * (done - before));
  CHECK (BBRA == 0 && BRCR == 0);
}

static void
test_commands (int io_chunk)
{
  static const dc_ubc_prof_io io = { test_read, test_write, NULL, 0 };
  dc_ubc_prof p;
  chunk = io_chunk;
  dc_ubc_prof_init (&p, &io);
  auto poll = [&] (int n = 1)
    { while (n-- > 0) for (int i = 0; i < 100; i++) CHECK (dc_ubc_prof_poll (&p)); };

  // Without a command nothing happens.
  PMCR2 = 0;
  work (10);
  poll ();
  CHECK (out.empty () && PMCR2 == 0u && BBRA == 0);

  // Other text is ignored, also an echo of the results.
  in = "hello\r\n~~~ x\n" + command ('H', 0xab) + "\r\n~R00000 ~RRRRRRRRRRRRRR~";
  poll ();
  auto r = parse (out);
  CHECK (r.size () == 1 && r[0].type == 'I' && r[0].number == 0xab
	 && r[0].status == 1 && r[0].count == DC_UBC_PROF_QUEUE);

  // A sample ends when the next command is there.
  in = command ('S', 1, 0, A, code (A));
  poll ();
  CHECK (counting () && out.empty ());
  work (100);
  poll ();
  CHECK (out.empty ());
  in = command ('S', 2, 0, B, code (B)) + command ('S', 3, 1, 0x8c010000);
  poll ();
  r = parse (out);
  CHECK (r.size () == 2 && r[1].number == 2);
  CHECK (r[0].type == 'R' && r[0].number == 1 && r[0].status == 0
	 && r[0].count == 100 && r[0].cycles == 2000);
  in += command ('X', 9);
  poll ();
  CHECK (!counting ());
  parse (out);

  // A minimal length.
  in = command ('S', 4, 0, B, code (B), 10) + command ('N', 5, 0, 0, 0, 5)
       + command ('S', 6, 2, 0x8c010000, 0, 10);
  poll ();
  work (12799);			// 10 units are 12800 rounds
  poll ();
  CHECK (out.empty ());
  work (1);
  poll ();
  r = parse (out);
  CHECK (r.size () == 1 && r[0].number == 4 && r[0].count == 25600
	 && r[0].cycles == 256000);
  CHECK (!counting ());
  work (6400);
  poll ();
  r = parse (out);
  CHECK (r.size () == 1 && r[0].number == 5 && r[0].count == 0);
  // Up to twice the length if there is no next command.
  work (25599);
  poll ();
  CHECK (out.empty ());
  work (1);
  poll ();
  r = parse (out);
  CHECK (r.size () == 1 && r[0].number == 6 && r[0].count == 76800);
  CHECK (!counting ());

  // Damaged lines.
  std::string bad = command ('S', 7, 0, A, code (A));
  bad[9] = bad[9] == '1' ? '2' : '1';
  in = bad + bad.substr (0, 10) + command ('S', 8, 0, A, code (A) ^ 1)
       + command ('S', 9, 0, 0x7c010000) + command ('S', 10, 0, 0x90000000)
       + command ('S', 11, 0, 0xa05f8000);
  poll ();
  r = parse (out);
  CHECK (r.size () == 5 && r[0].type == 'E' && r[1].number == 8
	 && r[1].status == STATUS_CODE && r[2].status == STATUS_ADDRESS
	 && r[3].status == STATUS_ADDRESS && r[4].status == STATUS_ADDRESS);

  // The code is replaced, or the program uses the registers.
  in = command ('S', 12, 0, A, code (A), 1);
  poll ();
  code_a++;
  work (2560);
  poll ();
  r = parse (out);
  CHECK (r.size () == 1 && r[0].status == STATUS_CODE);
  in = command ('S', 13, 0, A, code (A), 1);
  poll ();
  PMCR1 = 0xc021;
  work (2560);
  poll ();
  r = parse (out);
  CHECK (r.size () == 1 && r[0].status == STATUS_DISTURBED && BBRA == 0);
  in = command ('S', 14, 0, A, code (A), 1);
  poll ();
  r = parse (out);
  CHECK (r.size () == 1 && r[0].status == STATUS_DISTURBED && PMCR1 == 0xc021);
  PMCR1 = 0;

  // A full queue.  The time increases.
  in.clear ();
  for (int i = 0; i < 12; i++)
    in += command ('S', 100 + i, 0, i & 1 ? A : DEAD,
		   code (i & 1 ? A : DEAD), 1);
  std::vector<result> all;
  for (int i = 0; i < 40; i++)
    {
      poll ();
      work (5000);
      for (auto &x : parse (out))
	all.push_back (x);
    }
  CHECK (all.size () == 12);
  for (int i = 0; i < 12; i++)
    {
      CHECK (all[i].number == 100u + i && all[i].status == 0);
      CHECK (all[i].count == (i & 1 ? all[i].cycles / 20 : 0));
      CHECK (i == 0 || all[i].time > all[i - 1].time);
    }
}

// A connection that waits, as stdin with dcload.
static std::vector<std::string> pending;

static int
waiting_read (void *, char *buf, int)
{
  CHECK (!counting ());
  if (pending.empty ())
    return -1;
  std::string s = pending.front ();
  pending.erase (pending.begin ());
  memcpy (buf, s.data (), s.size ());
  return s.size ();
}

static int
waiting_write (void *, const char *buf, int n)
{
  CHECK (!counting ());
  out.append (buf, n);
  return n;
}

static void
test_waiting ()
{
  static const dc_ubc_prof_io io = { waiting_read, waiting_write, NULL, 1 };
  dc_ubc_prof p;
  dc_ubc_prof_init (&p, &io);
  std::string s = command ('H', 1);
  pending = { s.substr (0, 10), s.substr (10) };
  for (int i = 0; i < 10; i++)
    pending.push_back (command ('S', i, 0, A, code (A)));
  int n = 0;
  while (dc_ubc_prof_poll (&p))
    {
      CHECK (counting () && ++n < 20);
      work (50);
    }
  auto r = parse (out);
  CHECK (r.size () == 11 && r[0].type == 'I' && r[0].cycles == 1);
  for (int i = 1; i <= 10; i++)
    CHECK (r[i].number == i - 1u && r[i].count == 50 && r[i].status == 0);
}

static void
test_scif ()
{
  dc_ubc_prof_scif_init (115200, 13);
  CHECK (SCBRR2 == 13 && SCSMR2 == 0 && IPRC == 0xd0 && SCSCR2 == 0x70);
  dc_ubc_prof_scif_init (57600, 13);
  CHECK (SCBRR2 == 26);
  dc_ubc_prof_scif_init (1562500, 13);
  CHECK (SCBRR2 == 0);

  // Bytes in both directions at the same rate, 300 cycles each.
  std::string send;
  for (int i = 0; i < 200; i++)
    send += command ('S', i, 0, i & 1 ? B : A, code (i & 1 ? B : A))
	    + std::string (i % 10 == 5 ? 0 : 20 + rand () % 40, ' ');
  send += command ('X', 99);
  size_t pos = 0;
  int idle = 0, interrupts = 0;
  uint64_t first = done;
  for (int i = 0; i < 40000; i++)
    {
      work (15);
      if (pos < send.size ())
	{
	  receive_byte (send[pos++]);
	  idle = 0;
	}
      else if (++idle > 2 && !rx_fifo.empty ())
	SCFSR2.value |= 1;
      if (!tx_fifo.empty ())
	{
	  out += tx_fifo.front ();
	  tx_fifo.pop_front ();
	}
      if (scif_interrupt ())
	{
	  dc_ubc_prof_scif_interrupt ();
	  interrupts++;
	}
    }
  CHECK (!scif_interrupt () && rx_fifo.empty () && tx_fifo.empty ());
  auto r = parse (out);
  // The last sample is ended by X and has no result.
  CHECK (r.size () == 200 && r[199].type == 'Y' && r[199].number == 99);
  uint64_t n = 0;
  for (int i = 0; i < 199; i++)
    {
      CHECK (r[i].type == 'R' && r[i].number == (unsigned) i && r[i].status == 0);
      CHECK (r[i].count == r[i].cycles / 20 * (i & 1 ? 2 : 1));
      n += r[i].cycles / 20;
    }
  CHECK (n < done - first && interrupts < 200 * 12);

  // The clock: all commands are sent at once, and nothing follows.
  out.clear ();
  send.clear ();
  for (int i = 0; i < 8; i++)
    send += command ('S', i, 0, A, code (A), 20);
  pos = 0;
  interrupts = 0;
  for (int i = 0; i < 30000; i++)
    {
      work (18);		// 360 cycles, for one byte in reality 17900
      if (pos < send.size ())
	receive_byte (send[pos++]);
      else if (!rx_fifo.empty ())
	SCFSR2.value |= 1;
      if (!tx_fifo.empty ())
	{
	  if (tx_fifo.front () != 0)
	    out += tx_fifo.front ();
	  tx_fifo.pop_front ();
	}
      if (scif_interrupt ())
	{
	  dc_ubc_prof_scif_interrupt ();
	  interrupts++;
	}
    }
  r = parse (out);
  CHECK (r.size () == 8 && interrupts > 100 && !scif_interrupt ());
  for (int i = 0; i < 8; i++)
    CHECK (r[i].cycles >= 20 * 25600
	   && r[i].cycles < (i == 7 ? 40 : 20) * 25600 + 360 * 20);

  // The interrupts are blocked while a command arrives.  Nothing is lost.
  out.clear ();
  for (int i = 0; i < 50; i++)
    {
      for (char c : command ('S', i, 0, A, code (A)))
	{
	  work (15);
	  receive_byte (c);
	}
      work (3000);
      SCFSR2.value |= 1;
      while (scif_interrupt ())
	{
	  dc_ubc_prof_scif_interrupt ();
	  while (!tx_fifo.empty ())
	    {
	      out += tx_fifo.front ();
	      tx_fifo.pop_front ();
	    }
	  work (1);
	}
    }
  r = parse (out);
  CHECK (r.size () == 49);
  for (int i = 0; i < 49; i++)
    CHECK (r[i].type == 'R' && r[i].number == (unsigned) i && r[i].status == 0);
  dc_ubc_prof_scif_shutdown ();
  CHECK (IPRC == 0 && SCSCR2 == 0);
}

int
main ()
{
  test_counting ();
  test_commands (1000);
  test_commands (7);
  test_commands (1);
  test_waiting ();
  test_scif ();
  puts ("test_core: ok");
}
