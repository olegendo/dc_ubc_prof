// vtarget.cc - a Dreamcast for the tests of the PC tool: the target code with
// simulated registers, and a program whose exact counts are known.
//
// vtarget MODEL [NAME=VALUE ...]
//
// MODEL is a directory made by host/tests/virtual.py: the instructions of the
// program, and for one pass of it the count of each address in short pieces of
// time.  Time is virtual.  It is given by the PC tool or by the samples, so that
// runs are repeatable and do not depend on the speed of the PC.
//
//   link=step	 serial port.  stdin: time in seconds (double), size (uint32), bytes
//		 that the PC sends now.  The answer on stdout is the same: the time
//		 when a line was received by the PC, at most the time given.
//   link=pty	 serial port, a pseudo terminal in real time.  Its name is printed.
//   link=stdio	 commands on stdin, results on stdout, as with dcload.
//
//   baud=N seed=N
//   length=S	 one pass of S seconds, 0 (default): pass after pass
//   drift=X	 the speed of the passes differs by this share (0.02)
//   boot=S	 silence at the start and after a reset
//   reset=S	 reset at this time
//   end=S	 link=stdio: end of the program
//   lose=X damage=X	 share of the bytes, both directions
//   latency=S	 the PC receives bytes in bursts with this distance
//   block=S gap=S  the program blocks the interrupts for BLOCK seconds, again and
//		 again with a gap in between
//   text=S	 the program writes a line of text about every S seconds
#define DC_UBC_PROF_MOCK
#include "../../target/dc_ubc_prof.c"
#include "../../target/dc_ubc_prof_scif.c"
#include "registers.h"
#include <algorithm>
#include <cmath>
#include <map>
#include <random>
#include <string>
#include <vector>
#include <fcntl.h>
#include <poll.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

#define HZ 200e6
#define POLL_TIME 0.010		// link=stdio: the thread sleeps so long

static std::map<std::string, double> option =
  { { "baud", 115200 }, { "seed", 1 }, { "length", 0 }, { "drift", 0.02 },
    { "boot", 0 }, { "reset", 0 }, { "end", 1e30 },
    { "lose", 0 }, { "damage", 0 }, { "latency", 0 },
    { "block", 0 }, { "gap", 0.001 }, { "text", 0 } };
static std::string link_name = "step";
static std::mt19937_64 rng;

static double
uniform ()
{
  return std::uniform_real_distribution<double> () (rng);
}

// ---------------------------------------------------------------------------
// The program.

template <typename T> struct array
{
  const T *data;
  size_t n;

  array (const std::string &path)
  {
    int fd = open (path.c_str (), O_RDONLY);
    struct stat st;
    CHECK (fd >= 0 && fstat (fd, &st) == 0);
    n = st.st_size / sizeof (T);
    data = (const T *) mmap (NULL, st.st_size, PROT_READ, MAP_PRIVATE, fd, 0);
    CHECK (data != MAP_FAILED);
    close (fd);
  }
  const T &operator[] (size_t i) const { return data[i]; }
};

struct program
{
  array<uint32_t> base;		// address of the first instruction
  array<uint16_t> code;
  array<double> time;		// start of each piece in seconds, and the end
  // For each address the pieces in which it is executed, and the count up to
  // the end of each.
  array<int64_t> first;
  array<uint32_t> piece, total;
  array<double> region;		// [start of piece][4 KB from BASE & ~0xffff]
  size_t n_pieces, n_regions;
  double pass_begin = 0, pass_length = 0;

  program (const std::string &d)
    : base (d + "/base"), code (d + "/code"), time (d + "/time"),
      first (d + "/first"), piece (d + "/piece"), total (d + "/total"),
      region (d + "/region"), n_pieces (time.n - 1),
      n_regions (region.n / time.n)
  {
  }

  // Count of the point up to POSITION (in pieces) of a pass.
  double count (uint32_t addr, uint32_t mask, double position) const
  {
    size_t k = std::min ((size_t) position, n_pieces - 1);
    double part = position - k;
    if (mask != 0)
      {
	int64_t r = ((int64_t) addr - (base[0] & ~0xffffu)) >> 12;
	int64_t end = std::min<int64_t> (r + ((mask + 1) >> 12), n_regions);
	double sum = 0;
	for (int64_t i = std::max<int64_t> (r, 0); i < end; i++)
	  sum += region[k * n_regions + i] * (1 - part)
		 + region[(k + 1) * n_regions + i] * part;
	return sum;
      }
    size_t i = (addr - base[0]) / 2;
    if (addr < base[0] || i >= code.n)
      return 0;
    const uint32_t *b = piece.data + first[i], *e = piece.data + first[i + 1];
    const uint32_t *p = std::lower_bound (b, e, k);
    const uint32_t *t = total.data + (p - piece.data);
    double before = p == b ? 0 : t[-1];
    return p != e && *p == k ? before + part * (t[0] - before) : before;
  }

  void start_pass (double begin)
  {
    double length = option["length"];
    pass_begin = begin;
    pass_length = length > 0 ? length
		  : time[n_pieces] * std::max (0.5, 1 + option["drift"]
			* std::normal_distribution<double> () (rng));
  }

  // Executions between two times.
  double executed (uint32_t addr, uint32_t mask, double from, double to)
  {
    double sum = 0;
    bool once = option["length"] > 0;
    if (pass_length == 0)
      start_pass (from);
    while (from < to)
      {
	double end = pass_begin + pass_length;
	if (from >= end)
	  {
	    if (once)
	      break;
	    start_pass (end);
	    continue;
	  }
	double t = std::min (to, end);
	double scale = once ? pass_length / time[n_pieces] : 1;
	sum += scale * (count (addr, mask, position (t))
			- count (addr, mask, position (from)));
	from = t;
      }
    return sum;
  }

  double position (double t) const
  {
    double x = (t - pass_begin) / pass_length * time[n_pieces];
    x = std::min (std::max (x, 0.0), time[n_pieces]);
    size_t k = std::upper_bound (time.data, time.data + n_pieces, x)
	       - time.data - 1;
    return k + (x - time[k]) / (time[k + 1] - time[k]);
  }
};

static program *prog;
static double cpu_time;		// up to here the program has been executed
static double fraction;		// of an execution that is not counted yet

uint16_t
READ_INSN (uint32_t addr)
{
  size_t i = (addr - prog->base[0]) / 2;
  return addr >= prog->base[0] && i < prog->code.n ? prog->code[i] : 0;
}

static void
run_program (double until)
{
  if (until <= cpu_time)
    return;
  double n = 0;
  if (counting ())
    n = prog->executed (BARA, mask_bits (), cpu_time, until) + fraction;
  else
    prog->executed (0, 0, cpu_time, until);
  fraction = n - floor (n);
  uint32_t cycles = (uint64_t) (until * HZ) - (uint64_t) (cpu_time * HZ);
  execute (BARA, cycles, (uint32_t) n);
  cpu_time = until;
}

static std::string
text ()
{
  static int number;
  char s[100];
  snprintf (s, sizeof s, "frame %d ~ 60 fps%s", number,
	    number % 3 ? "\n" : "\r\n~R0000 is text\n");
  number++;
  return s;
}

static double
next_text (double t)
{
  return option["text"] > 0 ? t + option["text"] * (0.5 + uniform ()) : 1e30;
}

// ---------------------------------------------------------------------------
// Serial port.

struct serial
{
  double now = 0, byte_time;
  std::deque<std::pair<double, uint8_t>> to_target, to_pc;
  double last_rx = 0, tx_done = 0, text_at, reset_at, boot_at;
  bool shifting = false, idle_seen = true, running = false;
  uint8_t shifter = 0;
  std::string text_left;

  serial ()
  {
    uint32_t n = lround (1562500 / option["baud"]);
    byte_time = 10 * n / 1562500.0;
    text_at = next_text (0);
    reset_at = option["reset"] > 0 ? option["reset"] : 1e30;
    boot_at = option["boot"];
  }

  // The error of a byte on the wire: false if it is lost.
  static bool wire (uint8_t &v)
  {
    if (uniform () < option["lose"])
      return false;
    if (uniform () < option["damage"])
      v ^= 1 << (rng () % 8);
    return true;
  }

  // The time when the interrupts are not blocked any more.
  static double unblocked (double t)
  {
    double block = option["block"], period = block + option["gap"];
    double at = fmod (t, period);
    return block > 0 && at < block ? t - at + block + 1e-9 : t;
  }

  void send (const std::string &s)	// PC -> target
  {
    for (uint8_t v : s)
      {
	last_rx = std::max (last_rx, now) + byte_time;
	if (wire (v))
	  to_target.push_back ({ last_rx, v });
      }
  }

  // Run until T, or until the PC has a complete line.
  std::string run (double t, bool stop_at_line)
  {
    double latency = option["latency"];
    while (true)
      {
	double next = std::min ({ t, text_at, reset_at, boot_at });
	if (!to_target.empty ())
	  next = std::min (next, to_target.front ().first);
	if (shifting)
	  next = std::min (next, tx_done);
	if (!idle_seen)
	  next = std::min (next, last_byte + 1.5 * byte_time);
	if (running && scif_interrupt ())
	  next = std::min (next, unblocked (now));
	if (stop_at_line && line_at <= next)
	  {
	    now = std::max (now, line_at);
	    break;
	  }
	now = std::max (now, next);
	if (now >= t)
	  break;
	if (now >= reset_at)
	  {
	    reset_at = 1e30;
	    running = false;
	    boot_at = now + option["boot"];
	    text_left.clear ();
	    tx_fifo.clear ();
	    rx_fifo.clear ();
	    BBRA = 0;
	    PMCR2 = 0;
	    PMCR1 = 0;
	    continue;
	  }
	if (now >= boot_at)
	  {
	    boot_at = 1e30;
	    running = true;
	    run_program (now);
	    PMCTR1L = 0;
	    prog->start_pass (now);
	    dc_ubc_prof_scif_init (option["baud"], 13);
	    CHECK (SCBRR2 == lround (byte_time * 156250) - 1);
	  }
	if (now >= text_at)
	  {
	    text_left += text ();
	    text_at = next_text (now);
	  }
	if (!to_target.empty () && now >= to_target.front ().first)
	  {
	    if (running)
	      receive_byte (to_target.front ().second);
	    to_target.pop_front ();
	    last_byte = now;
	    idle_seen = false;
	  }
	if (!idle_seen && now >= last_byte + 1.5 * byte_time)
	  {
	    idle_seen = true;
	    if (!rx_fifo.empty ())
	      SCFSR2.value |= 1;
	  }
	if (shifting && now >= tx_done)
	  {
	    shifting = false;
	    uint8_t v = shifter;
	    if (wire (v))
	      {
		double at = latency > 0 ? ceil (now / latency) * latency : now;
		to_pc.push_back ({ at, v });
		if (v == '\n')
		  line_at = std::min (line_at, at);
	      }
	  }
	if (running && unblocked (now) <= now && scif_interrupt ())
	  {
	    run_program (now);
	    dc_ubc_prof_scif_interrupt ();
	  }
	if (!shifting)
	  {
	    // The program writes its text when there is room, but not into a
	    // line of the target code.
	    if (!text_left.empty () && tx_fifo.size () < 16
		&& scif_prof.n_output == 0)
	      {
		tx_fifo.push_back (text_left[0]);
		text_left.erase (0, 1);
	      }
	    if (tx_fifo.empty ())
	      continue;
	    shifter = tx_fifo.front ();
	    tx_fifo.pop_front ();
	    shifting = true;
	    tx_done = now + byte_time;
	  }
      }
    std::string s;
    line_at = 1e30;
    while (!to_pc.empty ())
      {
	if (to_pc.front ().first > now)
	  {
	    for (auto &b : to_pc)
	      if (b.second == '\n')
		line_at = std::min (line_at, b.first);
	    break;
	  }
	s += to_pc.front ().second;
	to_pc.pop_front ();
      }
    return s;
  }

private:
  double last_byte = 0, line_at = 1e30;
};

static bool
read_all (void *p, size_t n)
{
  return fread (p, 1, n, stdin) == n;
}

static void
step_link ()
{
  serial port;
  double until;
  uint32_t n;
  while (read_all (&until, sizeof until) && read_all (&n, sizeof n))
    {
      std::string s (n, 0);
      CHECK (read_all (&s[0], n));
      port.send (s);
      s = port.run (until, true);
      n = s.size ();
      fwrite (&port.now, sizeof port.now, 1, stdout);
      fwrite (&n, sizeof n, 1, stdout);
      fwrite (s.data (), 1, n, stdout);
      fflush (stdout);
    }
}

static double
real_time ()
{
  struct timespec t;
  clock_gettime (CLOCK_MONOTONIC, &t);
  return t.tv_sec + t.tv_nsec * 1e-9;
}

static void
pty_link ()
{
  int fd = posix_openpt (O_RDWR | O_NOCTTY);
  CHECK (fd >= 0 && grantpt (fd) == 0 && unlockpt (fd) == 0);
  const char *name = ptsname (fd);
  // Open, so that the PC tool can come and go.
  int other = open (name, O_RDWR | O_NOCTTY);
  struct termios raw;
  tcgetattr (other, &raw);
  cfmakeraw (&raw);
  tcsetattr (other, TCSANOW, &raw);
  puts (name);
  fflush (stdout);
  serial port;
  double begin = real_time ();
  struct pollfd p[2] = { { fd, POLLIN, 0 }, { 0, 0, 0 } };
  while (poll (p, 2, 1) >= 0 && !(p[1].revents & POLLHUP))
    {
      std::string s = port.run (real_time () - begin, false);
      if (!s.empty () && write (fd, s.data (), s.size ()) < 0)
	break;
      char buf[4096];
      ssize_t n = p[0].revents & POLLIN ? read (fd, buf, sizeof buf) : 0;
      if (n > 0)
	port.send (std::string (buf, n));
    }
}

// ---------------------------------------------------------------------------
// stdin and stdout, as in dc_ubc_prof_kos.c.

static int
stdio_read (void *, char *buf, int n)
{
  static bool connected;
  int k = read (0, buf, n);
  if (k <= 0 || (!connected && buf[0] != '~'))
    return -1;
  connected = true;
  return k;
}

static int
stdio_write (void *, const char *buf, int n)
{
  return write (1, buf, n);
}

static void
stdio_link ()
{
  static const dc_ubc_prof_io io = { stdio_read, stdio_write, NULL, 1 };
  dc_ubc_prof p;
  double t = 0, text_at = next_text (0);
  dc_ubc_prof_init (&p, &io);
  while (t < option["end"] && dc_ubc_prof_poll (&p))
    {
      if (t >= text_at)
	{
	  std::string s = text ();
	  CHECK (write (1, s.data (), s.size ()) > 0);
	  text_at = next_text (t);
	}
      t += POLL_TIME;
      run_program (t);
    }
}

int
main (int argc, char **argv)
{
  CHECK (argc >= 2);
  for (int i = 2; i < argc; i++)
    {
      std::string s = argv[i];
      size_t e = s.find ('=');
      CHECK (e != std::string::npos);
      if (s.substr (0, e) == "link")
	link_name = s.substr (e + 1);
      else
	{
	  CHECK (option.count (s.substr (0, e)));
	  option[s.substr (0, e)] = atof (s.c_str () + e + 1);
	}
    }
  rng.seed (option["seed"]);
  prog = new program (argv[1]);
  if (link_name == "step")
    step_link ();
  else if (link_name == "pty")
    pty_link ();
  else
    stdio_link ();
}
