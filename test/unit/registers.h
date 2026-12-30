// registers.h - the simulated registers of mock.h, included once per program.
#include <cstdio>
#include <cstdlib>
#include <deque>

#define CHECK(x) \
  do { if (!(x)) { fprintf (stderr, "FAIL %s:%d %s\n", __FILE__, __LINE__, #x); exit (1); } } while (0)

uint32_t BARA, PMCTR1L = 0xfff00000u, PMCTR2L;	// counter 0 wraps soon
uint16_t PMCR1, BBRA, BBRB, BRCR;
uint8_t BASRA, BAMRA;
reg_pmcr2 PMCR2;

void
reg_pmcr2::operator= (uint32_t v)
{
  // The counter is cleared only when it is stopped.
  if (v & 0x2000)
    {
      CHECK (!(v & 0xc000) && !(value & 0xc000));
      PMCTR2L = 0;
    }
  value = v;
}

static uint32_t
mask_bits ()
{
  switch (BAMRA & 0xb)
    {
    case 0: return 0;
    case 1: return 0x3ff;
    case 2: return 0xfff;
    case 8: return 0xffff;
    case 9: return 0xfffff;
    default: CHECK (!"mask"); return 0;
    }
}

// Whether the UBC and counter 1 count at the moment.
static bool
counting ()
{
  return BBRA == 0x16 && BRCR == 0x448 && (PMCR2 & 0xc03f) == 0xc019;
}

// The program executes the instruction at ADDR N times, in CYCLES cycles.
static void
execute (uint32_t addr, uint32_t cycles, uint32_t n = 1)
{
  PMCTR1L += cycles;
  if (counting () && ((addr ^ BARA) & ~mask_bits ()) == 0)
    PMCTR2L += n;
}

// Serial port: FIFOs of 16 bytes.
uint16_t SCSMR2, SCSCR2, SCFCR2, SCSPTR2, IPRC;
uint8_t SCBRR2;
reg_flags SCFSR2, SCLSR2;
reg_tx SCFTDR2;
reg_rx SCFRDR2;
reg_fifo SCFDR2;
static std::deque<uint8_t> rx_fifo, tx_fifo;

void
reg_tx::operator= (uint8_t v)
{
  CHECK (tx_fifo.size () < 16);
  tx_fifo.push_back (v);
}

reg_rx::operator uint8_t () const
{
  CHECK (!rx_fifo.empty ());
  uint8_t v = rx_fifo.front ();
  rx_fifo.pop_front ();
  return v;
}

reg_fifo::operator uint32_t () const
{
  return tx_fifo.size () << 8 | rx_fifo.size ();
}

// A byte arrives.  It is lost if the FIFO is full.
static void
receive_byte (uint8_t v)
{
  if (rx_fifo.size () < 16)
    rx_fifo.push_back (v);
  else
    SCLSR2.value |= 1;
}

// Whether an interrupt of the SCIF is requested.
static bool
scif_interrupt ()
{
  if (rx_fifo.size () >= 8)
    SCFSR2.value |= 2;
  if (tx_fifo.size () <= 8)
    SCFSR2.value |= 0x20;
  return ((SCSCR2 & 0x40) && ((SCFSR2.value & 0x93) || (SCLSR2.value & 1)))
	 || ((SCSCR2 & 0x80) && (SCFSR2.value & 0x20));
}
