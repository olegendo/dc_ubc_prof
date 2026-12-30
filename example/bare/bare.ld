/* bare.ld - everything at 0x8c010000, the start code first.  */
SECTIONS
{
  .text 0x8c010000 :
  {
    *(.text.start)
    *(.text .text.*)
    . = ALIGN (32);
  }
  .rodata : { *(.rodata .rodata.*) }
  .data : { *(.data .data.*) . = ALIGN (4); }
  .bss :
  {
    __bss_start = .;
    *(.bss .bss.* COMMON)
    . = ALIGN (4);
    _end = .;
  }
  /DISCARD/ : { *(.stack) *(.eh_frame) *(.comment) }
}
ENTRY (_start)
