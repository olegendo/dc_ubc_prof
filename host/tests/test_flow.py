import os
import shutil
import tempfile
import unittest

from dcubcprof import ProfError, insns
from dcubcprof.elf import Elf
from dcubcprof.flow import (CALL, NO_CALL, PLAIN, RETURN, STOP, UNKNOWN,
                            FlowGraph)
from tests.support import BASE, program


class InsnsTest(unittest.TestCase):
    def test_branches(self):
        b = insns.branch(0x8bfe, 0x100)                     # bf 0x100
        self.assertEqual((b.kind, b.target, b.slot),
                         (insns.COND, 0x100, False))
        b = insns.branch(0x8d01, 0x100)                     # bt.s
        self.assertEqual((b.target, b.slot), (0x106, True))
        b = insns.branch(0xb800, 0x2000)                    # bsr, backward
        self.assertEqual((b.kind, b.target), (insns.CALL, 0x1004))
        b = insns.branch(0x0323, 0)                         # braf r3
        self.assertEqual((b.kind, b.reg, b.relative),
                         (insns.JUMP_REG, 3, True))
        b = insns.branch(0x410b, 0)                         # jsr @r1
        self.assertEqual((b.kind, b.reg, b.relative),
                         (insns.CALL_REG, 1, False))
        self.assertEqual(insns.branch(0x000b, 0).kind, insns.RETURN)
        self.assertIsNone(insns.branch(0x0009, 0))

    def test_written_registers(self):
        for word, reg in ((0x6123, 1), (0xe5ff, 5), (0x7f04, 15),
                          (0xd100, 1), (0x2122, -1), (0x3120, -1),
                          (0x312c, 1), (0x4310, 3), (0x432b, -1),
                          (0x8451, 0), (0xc701, 0), (0x052a, 5),
                          (0xf12c, -1), (0x4f22, -1), (0x0329, 3)):
            self.assertEqual(insns.WRITTEN[word], reg, hex(word))

    def test_pool(self):
        self.assertEqual(insns.pool_load(0xd102, 0x1002), (1, 0x100c, 4))
        self.assertEqual(insns.pool_load(0x9102, 0x1002), (1, 0x100a, 2))


class FlowTest(unittest.TestCase):
    order = "little"

    @classmethod
    def setUpClass(cls):
        cls.graph = FlowGraph(Elf(program(cls.order)))

    def block(self, offset):
        i = self.graph.block_at(BASE + offset)
        self.assertGreaterEqual(i, 0)
        return i

    def succ(self, offset):
        g = self.graph
        return sorted(int(g.start[x]) - BASE
                      for x in g.succ[self.block(offset)])

    def callee(self, offset):
        g = self.graph
        i = g.callee[self.block(offset)]
        return g.func_name[i] if i >= 0 else i

    def test_functions(self):
        g = self.graph
        self.assertEqual(g.func_name, [
            "start", "_main", "_helper", "_switch", "_pointer", "_abort",
            "_far", "_helper", "_other"])
        # The same name in two files.
        self.assertEqual(g.weight_name[2], "flow.c:_helper")
        self.assertEqual(g.weight_name[7], "other.c:_helper")
        self.assertEqual(g.weight_name[1], "_main")
        self.assertEqual(g.func_size[0], 0x14)

    def test_delay_slot(self):
        g = self.graph
        i = self.block(0x18)
        self.assertEqual(g.end[i] - BASE, 0x1c)
        self.assertEqual(self.block(0x1a), i)
        self.assertEqual(g.length[i], 2)

    def test_calls(self):
        self.assertEqual(self.callee(0x00), "_main")        # jsr
        self.assertEqual(self.callee(0x18), "_helper")      # bsr
        self.assertEqual(self.callee(0x1c), "_far")         # bsrf
        self.assertEqual(self.callee(0x14), NO_CALL)
        self.assertEqual(self.graph.kind[self.block(0x18)], CALL)

    def test_no_return(self):
        i = self.block(0x06)
        self.assertEqual(self.graph.kind[i], STOP)
        self.assertEqual(self.callee(0x06), "_abort")
        self.assertEqual(self.succ(0x06), [])

    def test_loop(self):
        g = self.graph
        self.assertEqual(self.succ(0x22), [0x18, 0x28])
        i = self.block(0x22)
        prob = {int(g.start[d]) - BASE: p for s, d, p in zip(
            g.edge_src, g.edge_dst, g.edge_prob) if s == i}
        self.assertGreater(prob[0x18], 0.8)
        self.assertAlmostEqual(sum(prob.values()), 1)

    def test_switch(self):
        self.assertEqual(self.succ(0x56), [0x66, 0x6a, 0x6e])
        self.assertEqual(self.succ(0x6a), [0x70])
        self.assertEqual(self.succ(0x6e), [0x70])
        self.assertEqual(self.graph.kind[self.block(0x66)], RETURN)

    def test_pool_is_no_code(self):
        # Constants, one of them with the code of rts, and the table.
        for offset in (0x0c, 0x10, 0x38, 0x48, 0x60, 0x64, 0x88, 0x98):
            self.assertEqual(self.graph.block_at(BASE + offset), -1,
                             hex(offset))

    def test_pointers(self):
        g = self.graph
        i = self.block(0x78)
        self.assertEqual(g.callee[i], UNKNOWN)
        far, other = g.func_name.index("_far"), g.func_name.index("_other")
        self.assertEqual(g.stored_at[g.site_key[i][0]], {far})
        self.assertEqual(g.stored_at["field", 8], {other})
        self.assertEqual(set(g.taken), {far, other})
        # The pointer on the stack is loaded from nowhere that is known.
        i = self.block(0x80)
        self.assertEqual((g.kind[i], g.callee[i]), (CALL, UNKNOWN))
        self.assertNotIn(i, g.site_key)

    def test_jump_to_function(self):
        # A copy of the register, and jmp to a local function.
        self.assertEqual(self.graph.kind[self.block(0x90)], PLAIN)
        self.assertEqual(self.succ(0x90), [0x9c])


class BigEndianFlowTest(FlowTest):
    order = "big"


class ElfTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)

    def load(self, data):
        path = os.path.join(self.dir, "x.elf")
        with open(path, "wb") as file:
            file.write(data)
        return Elf(path)

    def test_values(self):
        for order in ("little", "big"):
            elf = Elf(program(order))
            self.assertEqual(elf.u16(BASE + 2), 0x410b)
            self.assertEqual(elf.u32(BASE + 0xc), BASE + 0x14)
            self.assertIsNone(elf.u32(0))
            offset = elf.file_offset(BASE + 2)
            self.assertEqual(sorted(elf.data[offset:offset + 2]),
                             [0x0b, 0x41])

    def test_id(self):
        with open(program(), "rb") as file:
            data = bytearray(file.read())
        first = self.load(data)
        code = first.code[0].offset
        data[-1:] = data[-1:]
        data[code + 4] ^= 1
        self.assertNotEqual(first.code_id(), self.load(data).code_id())

    def test_errors(self):
        with open(program(), "rb") as file:
            data = file.read()
        with self.assertRaisesRegex(ProfError, "x.elf: .*not an ELF"):
            self.load(b"hello")
        with self.assertRaisesRegex(ProfError, "x.elf: .*damaged"):
            self.load(data[:200])
        with self.assertRaisesRegex(ProfError, "x.elf: .*not an SH"):
            self.load(data[:18] + b"\3\0" + data[20:])
        with self.assertRaisesRegex(ProfError, "/no/x.elf: No such file"):
            Elf("/no/x.elf")
