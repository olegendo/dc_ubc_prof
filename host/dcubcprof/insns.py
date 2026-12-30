"""Decoder for the SH instructions that matter to the flow graph: branches,
constants and the general registers that an instruction writes."""

import collections

# Kinds of instructions that end or split a block.
COND = "cond"                   # bt, bf, bt.s, bf.s
JUMP = "jump"                   # bra
CALL = "call"                   # bsr
CALL_REG = "call-reg"           # jsr, bsrf
JUMP_REG = "jump-reg"           # jmp, braf
RETURN = "return"               # rts, rte

# SLOT: whether a delay slot follows.  RELATIVE: the register holds a distance
# from the instruction (bsrf, braf).
Branch = collections.namedtuple("Branch", "kind target reg slot relative")

MAX_WORD = 0x10000


def signed(value, bits):
    """The value of a signed field of BITS bits."""
    return value - (1 << bits) if value >> (bits - 1) else value


def branch(word, addr):
    """The branch that WORD is at ADDR, or None."""
    top = word >> 12
    if top == 0x8:
        op = word >> 8 & 15
        if op in (9, 11, 13, 15):
            return Branch(COND, addr + 4 + 2 * signed(word & 255, 8), None,
                          op >= 13, False)
    elif top == 0xa or top == 0xb:
        return Branch(JUMP if top == 0xa else CALL,
                      addr + 4 + 2 * signed(word & 4095, 12), None, True,
                      False)
    elif top == 0x4:
        if word & 0xff == 0x0b:
            return Branch(CALL_REG, None, word >> 8 & 15, True, False)
        if word & 0xff == 0x2b:
            return Branch(JUMP_REG, None, word >> 8 & 15, True, False)
    elif top == 0x0:
        if word in (0x000b, 0x002b):
            return Branch(RETURN, None, None, True, False)
        if word & 0xff == 0x03:
            return Branch(CALL_REG, None, word >> 8 & 15, True, True)
        if word & 0xff == 0x23:
            return Branch(JUMP_REG, None, word >> 8 & 15, True, True)
    return None


def pool_load(word, addr):
    """(register, address, size) of a PC-relative load of a constant, or
    None."""
    if word >> 12 == 0xd:
        return word >> 8 & 15, (addr & ~3) + 4 + 4 * (word & 255), 4
    if word >> 12 == 0x9:
        return word >> 8 & 15, addr + 4 + 2 * (word & 255), 2
    return None


def _written(word):
    """The general register that WORD writes, or -1."""
    top, low = word >> 12, word & 15
    reg = word >> 8 & 15
    if top == 0x0:
        if low in (0x2, 0xa, 0xc, 0xd, 0xe) or word & 0xff == 0x29:
            return reg
        return 0 if word & 0xff == 0x63 else -1
    if top == 0x2:
        return reg if low in (9, 10, 11, 13) else -1
    if top == 0x3:
        return -1 if low in (0, 2, 3, 5, 6, 7, 13) else reg
    if top == 0x4:
        if low in (12, 13):
            return reg
        return reg if word & 0xff in (
            0x00, 0x01, 0x04, 0x05, 0x08, 0x09, 0x10, 0x18, 0x19, 0x20, 0x21,
            0x24, 0x25, 0x28, 0x29) else -1
    if top in (0x5, 0x6, 0x7, 0x9, 0xd, 0xe):
        return reg
    if top == 0x8:
        return 0 if reg in (4, 5) else -1
    if top == 0xc:
        return 0 if reg in (4, 5, 6, 7, 9, 10, 11) else -1
    return -1


# The general register that each instruction word writes, or -1.  Registers
# changed by @Rn+ and @-Rn are not included.
WRITTEN = [_written(word) for word in range(MAX_WORD)]

# Whether the word is a branch.
IS_BRANCH = bytes(branch(word, 0) is not None for word in range(MAX_WORD))


def post_increment(word):
    """The register that a load of 4 bytes with @Rn+ increments, or -1."""
    if word & 0xf00f == 0x6006:
        return word >> 4 & 15
    if word >> 12 == 4 and word & 15 in (6, 7):
        return word >> 8 & 15
    return -1
