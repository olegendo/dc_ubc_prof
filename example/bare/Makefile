CC = sh-elf-gcc
CFLAGS = -O2 -g -ml -m4-single-only -ffreestanding -Wall -Wextra -I../../target
OBJS = start.o bare.o dc_ubc_prof.o dc_ubc_prof_scif.o
VPATH = ../../target

all: bare.elf bare.bin

bare.elf: $(OBJS) bare.ld
	$(CC) $(CFLAGS) -nostdlib -Wl,-T,bare.ld \
	  -o $@ $(OBJS) -lc -lgcc

# For loaders that require a plain file.
bare.bin: bare.elf
	sh-elf-objcopy -O binary $< $@

start.o: start.s
	$(CC) $(CFLAGS) -x assembler -c -o $@ $<

clean:
	-rm -f bare.elf bare.bin $(OBJS)
