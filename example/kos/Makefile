TARGET = example.elf
OBJS = example.o dc_ubc_prof.o dc_ubc_prof_scif.o dc_ubc_prof_kos.o
KOS_CFLAGS += -Wall -Wextra -I../../target
ifdef CONNECTION
KOS_CFLAGS += -DCONNECTION=$(CONNECTION)
endif
VPATH = ../../target

all: $(TARGET)

include $(KOS_BASE)/Makefile.rules

$(TARGET): $(OBJS)
	kos-cc -o $@ $(OBJS)

clean:
	-rm -f $(TARGET) $(OBJS)
