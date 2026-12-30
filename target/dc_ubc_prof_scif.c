/* dc_ubc_prof_scif.c - see dc_ubc_prof_scif.h.  */

#include "dc_ubc_prof_scif.h"

#ifdef DC_UBC_PROF_MOCK
#include "mock.h"
#else
#define SCSMR2	(*(volatile uint16_t *) 0xffe80000)
#define SCBRR2	(*(volatile uint8_t *) 0xffe80004)
#define SCSCR2	(*(volatile uint16_t *) 0xffe80008)
#define SCFTDR2	(*(volatile uint8_t *) 0xffe8000c)
#define SCFSR2	(*(volatile uint16_t *) 0xffe80010)
#define SCFRDR2	(*(volatile uint8_t *) 0xffe80014)
#define SCFCR2	(*(volatile uint16_t *) 0xffe80018)
#define SCFDR2	(*(volatile uint16_t *) 0xffe8001c)
#define SCSPTR2	(*(volatile uint16_t *) 0xffe80020)
#define SCLSR2	(*(volatile uint16_t *) 0xffe80024)
#define IPRC	(*(volatile uint16_t *) 0xffd0000c)
#endif

#define SCSCR_TIE	0x80	/* interrupt when the transmit FIFO is empty */
#define SCSCR_RIE	0x40	/* interrupts for received data and errors */
#define SCSCR_TE	0x20
#define SCSCR_RE	0x10

#define SCFSR_ER	0x80
#define SCFSR_TDFE	0x20
#define SCFSR_BRK	0x10
#define SCFSR_RDF	0x02
#define SCFSR_DR	0x01

#define SCLSR_ORER	0x01

#define SCFCR_RESET	0x06
#define SCFCR_TRIGGER	0x80	/* interrupt at 8 received bytes, or at fewer
				   after a pause; at 8 bytes left to send */
#define FIFO_SIZE	16

#define IPRC_SCIF_SHIFT	4

/* The peripheral clock (50 MHz) divided by 32.  */
#define MAX_BAUD	1562500

static int
scif_read (void *data, char *buf, int n)
{
  int i = 0;

  (void) data;
  if (SCLSR2 & SCLSR_ORER)
    SCLSR2 = 0;
  if (SCFSR2 & (SCFSR_ER | SCFSR_BRK))
    SCFSR2 = (uint16_t) ~(SCFSR_ER | SCFSR_BRK);

  while (i < n && (SCFDR2 & 0x1f) != 0)
    buf[i++] = SCFRDR2;
  if (i != 0 && (SCFSR2 & (SCFSR_RDF | SCFSR_DR)))
    SCFSR2 = (uint16_t) ~(SCFSR_RDF | SCFSR_DR);
  return i;
}

static int
scif_write (void *data, const char *buf, int n)
{
  int room = FIFO_SIZE - ((SCFDR2 >> 8) & 0x1f);
  int i = 0;

  (void) data;
  while (i < n && i < room)
    SCFTDR2 = buf[i++];
  if (i != 0 && (SCFSR2 & SCFSR_TDFE))
    SCFSR2 = (uint16_t) ~SCFSR_TDFE;
  return i;
}

static const struct dc_ubc_prof_io scif_io = { scif_read, scif_write, 0, 0 };
static struct dc_ubc_prof scif_prof;
static uint32_t use_interrupts;

void
dc_ubc_prof_scif_init (uint32_t baud, uint32_t priority)
{
  dc_ubc_prof_init (&scif_prof, &scif_io);
  use_interrupts = priority != 0;

  SCSCR2 = 0;
  SCFCR2 = SCFCR_RESET;
  SCSMR2 = 0;			/* 8 bits, no parity, 1 stop bit */
  SCBRR2 = (MAX_BAUD + baud / 2) / baud - 1;

  /* At least the time of one bit.  */
  for (int i = 0; i < 50000; i++)
    (void) SCFSR2;

  SCFCR2 = SCFCR_TRIGGER;
  SCSPTR2 = 0;
  (void) SCFSR2;
  SCFSR2 = (uint16_t) ~(SCFSR_ER | SCFSR_BRK | SCFSR_RDF | SCFSR_DR);
  (void) SCLSR2;
  SCLSR2 = 0;

  IPRC = (IPRC & ~(15 << IPRC_SCIF_SHIFT)) | priority << IPRC_SCIF_SHIFT;
  SCSCR2 = SCSCR_TE | SCSCR_RE | (use_interrupts ? SCSCR_RIE : 0);
}

void
dc_ubc_prof_scif_interrupt (void)
{
  uint32_t sending;

  dc_ubc_prof_poll (&scif_prof);
  if (!use_interrupts)
    return;

  /* The interrupts for sending are the clock for the end of a sample: without a
     result to send, NUL characters are sent while a sample is running.  With
     115200 baud that is an interrupt every 0.7 ms.  */
  sending = scif_prof.n_output != 0;
  if (!sending && scif_prof.active && scif_prof.current.min_cycles != 0)
    {
      static const char fill[FIFO_SIZE] = { 0 };
      scif_write (0, fill, FIFO_SIZE);
      sending = 1;
    }
  SCSCR2 = SCSCR_TE | SCSCR_RE | SCSCR_RIE | (sending ? SCSCR_TIE : 0);
}

void
dc_ubc_prof_scif_shutdown (void)
{
  uint32_t cycles;

  SCSCR2 = 0;
  IPRC = IPRC & ~(15 << IPRC_SCIF_SHIFT);
  dc_ubc_prof_stop (&cycles);
}
