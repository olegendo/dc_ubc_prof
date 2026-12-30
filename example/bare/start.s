! start.s - start and interrupt entry of a program without an operating system.
!
! The program is loaded to 0x8c010000 and started there.

	.section .text.start,"ax"
	.global	_start
_start:
	! Privileged mode, register bank 0, all interrupts masked, FPU on.
	mov.l	.Lsr,r0
	ldc	r0,sr
	mov.l	.Lstack,r15
	mov.l	.Lvectors,r0
	ldc	r0,vbr
	mov.l	.Lfpscr,r0
	lds	r0,fpscr

	mov.l	.Lbss,r1
	mov.l	.Lend,r2
	mov	#0,r0
.Lclear:
	cmp/hs	r2,r1
	bt	.Lcleared
	mov.l	r0,@r1
	bra	.Lclear
	add	#4,r1
.Lcleared:
	mov.l	.Lmain,r0
	jsr	@r0
	nop
.Lhang:
	bra	.Lhang
	nop

	.align 2
.Lsr:		.long	0x400000f0
.Lstack:	.long	0x8cff0000
.Lvectors:	.long	vectors
.Lfpscr:	.long	0x00040001
.Lbss:		.long	__bss_start
.Lend:		.long	_end
.Lmain:		.long	_main

! Exceptions stop here.  Interrupts call on_interrupt (INTEVT) in register bank
! 0 with all other interrupts masked.

	.section .text.vectors,"ax"
	.balign	0x800
vectors:
	.org	vectors + 0x100
	bra	.
	nop
	.org	vectors + 0x400
	bra	.
	nop
	.org	vectors + 0x600
	! Bank 1 is active, r0-r7 of the program are in bank 0.
	stc.l	ssr,@-r15
	stc.l	spc,@-r15
	sts.l	pr,@-r15
	sts.l	mach,@-r15
	sts.l	macl,@-r15
	sts.l	fpscr,@-r15
	sts.l	fpul,@-r15
	stc.l	r0_bank,@-r15
	stc.l	r1_bank,@-r15
	stc.l	r2_bank,@-r15
	stc.l	r3_bank,@-r15
	stc.l	r4_bank,@-r15
	stc.l	r5_bank,@-r15
	stc.l	r6_bank,@-r15
	stc.l	r7_bank,@-r15
	mov.l	.Lfpscr2,r0
	lds	r0,fpscr
	fmov.s	fr0,@-r15
	fmov.s	fr1,@-r15
	fmov.s	fr2,@-r15
	fmov.s	fr3,@-r15
	fmov.s	fr4,@-r15
	fmov.s	fr5,@-r15
	fmov.s	fr6,@-r15
	fmov.s	fr7,@-r15
	fmov.s	fr8,@-r15
	fmov.s	fr9,@-r15
	fmov.s	fr10,@-r15
	fmov.s	fr11,@-r15

	! Bank 0, exceptions possible, interrupts masked.
	mov.l	.Lsr2,r0
	ldc	r0,sr
	mov.l	.Lintevt,r1
	mov.l	.Lhandler,r0
	jsr	@r0
	mov.l	@r1,r4

	! Bank 1, exceptions blocked.
	mov.l	.Lsr3,r0
	ldc	r0,sr
	mov.l	.Lfpscr2,r0
	lds	r0,fpscr
	fmov.s	@r15+,fr11
	fmov.s	@r15+,fr10
	fmov.s	@r15+,fr9
	fmov.s	@r15+,fr8
	fmov.s	@r15+,fr7
	fmov.s	@r15+,fr6
	fmov.s	@r15+,fr5
	fmov.s	@r15+,fr4
	fmov.s	@r15+,fr3
	fmov.s	@r15+,fr2
	fmov.s	@r15+,fr1
	fmov.s	@r15+,fr0
	ldc.l	@r15+,r7_bank
	ldc.l	@r15+,r6_bank
	ldc.l	@r15+,r5_bank
	ldc.l	@r15+,r4_bank
	ldc.l	@r15+,r3_bank
	ldc.l	@r15+,r2_bank
	ldc.l	@r15+,r1_bank
	ldc.l	@r15+,r0_bank
	lds.l	@r15+,fpul
	lds.l	@r15+,fpscr
	lds.l	@r15+,macl
	lds.l	@r15+,mach
	lds.l	@r15+,pr
	ldc.l	@r15+,spc
	ldc.l	@r15+,ssr
	rte
	nop

	.align 2
.Lfpscr2:	.long	0x00040001
.Lsr2:		.long	0x400000f0
.Lsr3:		.long	0x700000f0
.Lintevt:	.long	0xff000028
.Lhandler:	.long	_on_interrupt
