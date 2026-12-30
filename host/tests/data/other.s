! See flow.s.
	.file	"other.c"
	.text
	.align	2
	.global	_far
	.type	_far,@function
_far:
	mov.l	.Lhelper_addr,r3
	mov	r3,r1
	jmp	@r1
	nop
	.align	2
.Lhelper_addr:
	.long	_helper

	.type	_helper,@function
_helper:
	rts
	nop

	.global	_other
	.type	_other,@function
_other:
	rts
	nop
