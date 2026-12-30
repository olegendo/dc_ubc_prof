TARGET = rotate.elf
OBJS = rotate.o dc_ubc_prof.o
KOS_CFLAGS += -Wall -Wextra -I../../target
VPATH = ../../target

all: $(TARGET)

include $(KOS_BASE)/Makefile.rules

$(TARGET): $(OBJS)
	kos-cc -o $@ $(OBJS)

run: $(TARGET)
	$(KOS_LOADER) $(TARGET)

clean:
	-rm -f $(TARGET) $(OBJS)
