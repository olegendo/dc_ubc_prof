/* dc_ubc_prof_kos.c - see dc_ubc_prof_kos.h.  */

#include "dc_ubc_prof_kos.h"
#include "dc_ubc_prof_scif.h"

#include <kos/thread.h>
#include <arch/irq.h>
#include <dc/fs_dcload.h>

#include <stdint.h>
#include <unistd.h>

#define DEFAULT_BAUD	115200
#define DEFAULT_MS	10
#define SCIF_PRIORITY	13
#define THREAD_PRIORITY	1	/* a low number is a high priority */

/* ------------------------------------------------------------------------
   Serial port.  */

static void
on_scif (irq_t code, irq_context_t *context, void *data)
{
  (void) code;
  (void) context;
  (void) data;
  dc_ubc_prof_scif_interrupt ();
}

static int
start_serial (unsigned baud)
{
  static const irq_t codes[] =
    { EXC_SCIF_ERI, EXC_SCIF_RXI, EXC_SCIF_BRI, EXC_SCIF_TXI };

  if (dcload_type == DCLOAD_TYPE_SER)
    return -1;
  for (unsigned i = 0; i < sizeof codes / sizeof codes[0]; i++)
    irq_set_handler (codes[i], on_scif, NULL);
  dc_ubc_prof_scif_init (baud, SCIF_PRIORITY);
  return 0;
}

/* ------------------------------------------------------------------------
   stdin and stdout.  */

/* Input that is not from the PC tool or the end of the input closes the
   connection.  */
static int
stdio_read (void *data, char *buf, int n)
{
  static int connected;
  int k = read (STDIN_FILENO, buf, n);

  (void) data;
  if (k <= 0 || (!connected && buf[0] != '~'))
    return -1;
  connected = 1;
  return k;
}

static int
stdio_write (void *data, const char *buf, int n)
{
  (void) data;
  return write (STDOUT_FILENO, buf, n);
}

static const struct dc_ubc_prof_io stdio_io = { stdio_read, stdio_write, NULL, 1 };
static struct dc_ubc_prof stdio_prof;
static int stdio_open;		/* used by dc_ubc_prof_kos_poll */

void
dc_ubc_prof_kos_poll (void)
{
  if (stdio_open)
    stdio_open = dc_ubc_prof_poll (&stdio_prof);
}

static void *
stdio_thread (void *arg)
{
  unsigned ms = (uintptr_t) arg;

  while (dc_ubc_prof_poll (&stdio_prof))
    thd_sleep (ms);
  return NULL;
}

static int
start_thread (unsigned ms)
{
  kthread_t *t = thd_create (1, stdio_thread, (void *) (uintptr_t) ms);

  if (t == NULL)
    return -1;
  thd_set_prio (t, THREAD_PRIORITY);
  return 0;
}

int
dc_ubc_prof_kos_start (enum dc_ubc_prof_kos_connection connection, unsigned arg)
{
  if (connection == DC_UBC_PROF_SERIAL)
    return start_serial (arg != 0 ? arg : DEFAULT_BAUD);

  dc_ubc_prof_init (&stdio_prof, &stdio_io);
  if (connection == DC_UBC_PROF_STDIO_THREAD)
    return start_thread (arg != 0 ? arg : DEFAULT_MS);
  stdio_open = 1;
  return 0;
}
