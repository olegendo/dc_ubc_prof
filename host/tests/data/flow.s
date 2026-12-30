! Program of test_flow.py.  Made with, for ENDIAN little and big:
!   sh-elf-as -ENDIAN --isa=sh4 flow.s -o flow.o
!   sh-elf-as -ENDIAN --isa=sh4 other.s -o other.o
!   sh-elf-ld -EL|-EB -e start -Ttext=0x8c010000 flow.o other.o -o flow-ENDIAN.elf
	.file	"flow.c"
	.text
	.align	2
	.global	start
	.type	start,@function
start:
	mov.l	.Lmain_addr,r1
	jsr	@r1
	nop
	mov.l	.Labort_addr,r1
	jsr	@r1
	mov	r0,r4
	.align	2
.Lmain_addr:
	.long	_main
.Labort_addr:
	.long	_abort

! A loop, a call with bsr, a call with bsrf.
	.align	2
	.global	_main
	.type	_main,@function
_main:
	sts.l	pr,@-r15
	mov	#10,r8
.Lloop:
	bsr	_helper
	mov	r8,r4			! delay slot
.Lafter_bsr:
	mov.l	.Lfar_diff,r1
	bsrf	r1
	nop
.Lbsrf_from:
	dt	r8
	bf.s	.Lloop
	nop				! delay slot
	bsr	_switch
	mov	#2,r4
	bsr	_pointer
	nop
	lds.l	@r15+,pr
	rts
	mov	#0,r0
	.align	2
.Lfar_diff:
	.long	_far-.Lbsrf_from

	.type	_helper,@function
_helper:
	tst	r4,r4
	bt	.Lis_zero
	rts
	add	#1,r4
.Lis_zero:
	bra	.Lcommon
	mov	#5,r0
	.align	2
	.long	0x000b000b		! looks like rts, is not reached
.Lcommon:
	rts
	nop

! A switch with a table of 16-bit distances.
	.align	2
	.global	_switch
	.type	_switch,@function
_switch:
	mov	#2,r1
	cmp/hi	r1,r4
	bt	.Ldefault
	mova	.Ltable,r0
	add	r4,r4
	mov.w	@(r0,r4),r1
	braf	r1
	nop
.Lswitch_from:
	.align	2
.Ltable:
	.word	.Lcase0-.Lswitch_from
	.word	.Lcase1-.Lswitch_from
	.word	.Lcase2-.Lswitch_from
	.align	1
.Lcase0:
	rts
	mov	#1,r0
.Lcase1:
	bra	.Lcase2_end
	mov	#2,r0
.Lcase2:
	mov	#3,r0
.Lcase2_end:
	rts
	nop
.Ldefault:
	rts
	mov	#0,r0

! Calls through a table of pointers and through a structure on the stack.
	.align	2
	.global	_pointer
	.type	_pointer,@function
_pointer:
	mov.l	.Lobject_addr,r2
	mov.l	@(4,r2),r1
	jsr	@r1
	nop
	mov.l	@(8,r15),r1
	jmp	@r1
	nop
	.align	2
.Lobject_addr:
	.long	_object

	.global	_abort
	.type	_abort,@function
_abort:
	bra	_abort
	nop

	.data
	.align	2
	.global	_object
	.type	_object,@object
	.size	_object,12
_object:
	.long	0
	.long	_far
	.long	_other
