/* mock.h - the registers of the UBC, the performance counters and the SCIF for
   the unit test.  Compiled as C++, so that a read or write can have an
   effect.  */
#ifndef MOCK_H
#define MOCK_H
#include <stdint.h>

struct reg_pmcr2
{
  uint32_t value;
  void operator= (uint32_t v);
  operator uint32_t () const { return value; }
};

struct reg_flags		/* a written 0 clears a flag */
{
  uint32_t value;
  void operator= (uint32_t v) { value &= v; }
  operator uint32_t () const { return value; }
};

struct reg_tx
{
  void operator= (uint8_t v);
};

struct reg_rx
{
  operator uint8_t () const;
};

struct reg_fifo
{
  operator uint32_t () const;
};

extern uint32_t BARA, PMCTR1L, PMCTR2L;
extern uint16_t PMCR1, BBRA, BBRB, BRCR;
extern uint8_t BASRA, BAMRA;
extern reg_pmcr2 PMCR2;
#define UBC_SYNC() ((void) 0)
uint16_t READ_INSN (uint32_t addr);

extern uint16_t SCSMR2, SCSCR2, SCFCR2, SCSPTR2, IPRC;
extern uint8_t SCBRR2;
extern reg_flags SCFSR2, SCLSR2;
extern reg_tx SCFTDR2;
extern reg_rx SCFRDR2;
extern reg_fifo SCFDR2;
#endif
