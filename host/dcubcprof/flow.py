"""Flow graph of a linked SH program: blocks, edges, calls, switch tables and
what is known about calls through pointers.

A block ends at a branch, behind a call and in front of the target of a
branch.  The code is found from the function symbols on, so constants between
the functions are not taken for code."""

import bisect
import collections

import numpy as np

from . import insns
from .elf import STT_OBJECT

# Kinds of blocks.
PLAIN, CALL, RETURN, STOP = range(4)

# Values of FlowGraph.callee without a known function.
NO_CALL, UNKNOWN = -2, -1

# Functions that do not return.  Others are found from the calls to them.
NO_RETURN = {"_abort", "_exit", "__exit", "_longjmp", "___assert_func",
             "___assert", "__exit_r", "_raise_never", "_arch_exit",
             "_arch_abort", "_arch_reboot", "_arch_menu"}

# Probabilities of the static estimate.
P_FORWARD = 0.35                # a forward branch is taken
P_BACKWARD = 0.6                # a backward branch outside of loops
P_LOOP_EXIT = 0.12
P_COLD = 0.002                  # a path to a function that does not return

MAX_LOOP_DEPTH = 8
MAX_TRACE = 200                 # instructions searched for a register value

# The value of a register: a constant, OFFSET from an unknown address, OFFSET
# from the stack pointer, or loaded from OFFSET of the object at BASE.  LOAD is
# the address of the instruction that loads a constant.
Value = collections.namedtuple("Value", "kind offset base load",
                               defaults=(None, None))
CONST, ADDRESS, STACK, LOADED = "const", "address", "stack", "loaded"


class _Decoder:
    """The branches of a program and their targets."""

    def __init__(self, elf):
        self.elf = elf
        self.base = min(s.addr for s in elf.code) & ~1
        self.limit = max(s.addr + s.size for s in elf.code)
        self.words = [-1] * ((self.limit - self.base) // 2)
        for s in elf.code:
            count = s.size // 2
            first = (s.addr - self.base) // 2
            self.words[first:first + count] = np.frombuffer(
                elf.data, elf.order + "u2", count, s.offset).tolist()
        self.starts = [f.addr for f in elf.functions]
        self.start_set = set(self.starts)
        self.relocated = elf.call_relocations()
        self.reached = bytearray(len(self.words))
        self.leaders = set(self.starts)
        self.ends = {}          # branch -> (kind, successors, callee)
        self.labels = collections.defaultdict(list)
        self.loads = {}
        self.call_loads = set()
        self._scan_data()
        self._run()

    def _scan_data(self):
        """Function addresses and labels of functions in data."""
        addrs, values = self.elf.data_words()
        keep = (values >= self.base) & (values < self.limit) & (values % 2
                                                                == 0)
        self.stored = []        # (address, function start)
        for addr, value in zip(addrs[keep].tolist(), values[keep].tolist()):
            if value in self.start_set:
                self.stored.append((addr, value))
            elif self.word(value) >= 0:
                self.labels[self.function(value)].append(value)

    def word(self, addr):
        """The instruction word at ADDR, -1 outside of the code."""
        i = (addr - self.base) >> 1
        return self.words[i] if 0 <= i < len(self.words) else -1

    def is_reached(self, addr):
        i = (addr - self.base) >> 1
        return 0 <= i < len(self.words) and self.reached[i] != 0

    def function(self, addr):
        """Index of the function at ADDR."""
        return max(0, bisect.bisect_right(self.starts, addr) - 1)

    def _run(self):
        """Follow the code from the function symbols.  Branches through
        registers are resolved when all code in front of them is known."""
        todo = [a for a in self.starts if self.word(a) >= 0]
        through_register = []
        while todo:
            self._follow(todo, through_register)
            self.loads.clear()
            for addr, target in through_register:
                if addr not in self.ends:
                    self._resolve(addr, target, todo)
            through_register = [
                x for x in through_register
                if self.ends[x[0]][2] == UNKNOWN] if todo else []
            for x in through_register:
                del self.ends[x[0]]

    def _follow(self, todo, through_register):
        """Follow the code from the addresses TODO on.  Branches through
        registers are added to THROUGH_REGISTER."""
        words, reached, base = self.words, self.reached, self.base
        is_branch, count = insns.IS_BRANCH, len(self.words)
        while todo:
            i = (todo.pop() - base) >> 1
            while 0 <= i < count and reached[i] != 1 and words[i] >= 0:
                reached[i] = 1
                if not is_branch[words[i]]:
                    i += 1
                    continue
                addr = base + 2 * i
                branch = insns.branch(words[i], addr)
                after = addr + (4 if branch.slot else 2)
                if branch.slot and i + 1 < count and not reached[i + 1]:
                    reached[i + 1] = 2      # the code behind it is not
                if branch.kind == insns.COND:
                    self.ends[addr] = (PLAIN, [after, branch.target], NO_CALL)
                    self.leaders.update((after, branch.target))
                    todo += [after, branch.target]
                elif branch.kind == insns.JUMP:
                    self.ends[addr] = (PLAIN, [branch.target], NO_CALL)
                    self.leaders.add(branch.target)
                    todo.append(branch.target)
                elif branch.kind == insns.RETURN:
                    self.ends[addr] = (RETURN, [], NO_CALL)
                else:
                    if branch.kind == insns.CALL:
                        self.ends[addr] = (CALL, [after],
                                           self._callee(branch.target))
                    else:
                        through_register.append((addr, branch))
                    if branch.kind != insns.JUMP_REG:
                        self.leaders.add(after)
                        todo.append(after)
                break

    def _callee(self, addr):
        if addr is None or not self.base <= addr < self.limit:
            return UNKNOWN
        return self.function(addr)

    def _resolve(self, addr, branch, todo):
        """Find the targets of the branch through a register at ADDR."""
        target = self.relocated.get(addr)
        value = self.trace(addr, branch.reg)
        if target is None:
            if value.kind == CONST:
                target = value.offset
                if branch.relative:
                    target = target + addr + 4 & 0xffffffff
                if self.word(target) < 0 or target & 1:
                    target = None
        if branch.kind == insns.CALL_REG:
            if target is None and not branch.relative:
                target = self._only_function(addr, branch.reg)
            self._mark_loads(addr, branch.reg, target, value)
            self.ends[addr] = (CALL, [addr + 4], self._callee(target))
            return
        if target is None:
            targets = (self._table(addr, branch.reg) if branch.relative
                       else self.labels.get(self.function(addr)))
            if targets:
                targets = sorted(set(targets))
                self.ends[addr] = (PLAIN, targets, NO_CALL)
                self.leaders.update(targets)
                todo += targets
            else:
                self.ends[addr] = (CALL, [], UNKNOWN)
            return
        self._mark_loads(addr, branch.reg, target, value)
        self.ends[addr] = (PLAIN, [target], NO_CALL)
        self.leaders.add(target)
        todo.append(target)

    def _mark_loads(self, addr, reg, target, value):
        """Note the loads of the address TARGET that are for the call at
        ADDR.  Any other load of a function address makes a pointer.  With
        relocations a call without one can have several targets."""
        if self.relocated and addr not in self.relocated:
            return
        self.call_loads.update(self._loads_in(addr)[reg].get(target, ()))
        if value.kind == CONST and value.offset == target:
            self.call_loads.add(value.load)

    def _loads_in(self, addr):
        """register -> function address -> loads of the address into the
        register, for the function at ADDR."""
        index = self.function(addr)
        if index not in self.loads:
            first = self.starts[index]
            last = (self.starts[index + 1] if index + 1 < len(self.starts)
                    else self.limit)
            found = self.loads[index] = collections.defaultdict(
                lambda: collections.defaultdict(list))
            for x in range(first, last, 2):
                word = self.word(x)
                if word >> 12 == 0xd and self.is_reached(x):
                    value = self.elf.u32(insns.pool_load(word, x)[1])
                    if value in self.start_set:
                        found[word >> 8 & 15][value].append(x)
        return self.loads[index]

    def _only_function(self, addr, reg):
        """The function whose address is loaded into REG in the function at
        ADDR, if it is only one, or None.  It is loaded on another path."""
        found = self._loads_in(addr)[reg]
        return next(iter(found)) if len(found) == 1 else None

    def trace(self, addr, reg, depth=0):
        """The value of register REG in front of the instruction at ADDR, by
        the instructions in front of it in the function."""
        if reg == 15:
            return Value(STACK, 0)
        first = self.starts[self.function(addr)]
        offset = 0
        addr -= 2
        for _ in range(MAX_TRACE):
            if addr < first or depth >= 8:
                break
            word = self.word(addr)
            here = addr
            addr -= 2
            if not self.is_reached(here):
                continue
            if insns.IS_BRANCH[word]:
                if reg < 8 and insns.branch(word, here).kind in (
                        insns.CALL, insns.CALL_REG):
                    return Value(ADDRESS, offset)
                continue
            if insns.WRITTEN[word] != reg:
                if insns.post_increment(word) == reg:
                    offset += 4
                continue
            return self._written_value(here, word, reg, offset, depth)
        return Value(ADDRESS, offset)

    def _written_value(self, addr, word, reg, offset, depth):
        """The value that WORD writes, plus OFFSET."""
        top, low = word >> 12, word & 15
        source = word >> 4 & 15
        load = insns.pool_load(word, addr)
        if load:
            value = (self.elf.u32(load[1]) if load[2] == 4
                     else self.elf.s16(load[1]))
            if value is None:
                return Value(ADDRESS, 0)
            return Value(CONST, value + offset & 0xffffffff, None, addr)
        if top == 0xe:
            return Value(CONST, insns.signed(word & 255, 8) + offset
                         & 0xffffffff)
        if top == 0x7:
            value = self.trace(addr, reg, depth + 1)
            offset += insns.signed(word & 255, 8)
        elif top == 0x6 and low == 3:
            value = self.trace(addr, source, depth + 1)
        elif top == 0x5 or top == 0x6 and low in (2, 6):
            base = self.trace(addr, source, depth + 1)
            disp = 4 * low if top == 0x5 else 0
            return self._loaded(disp, base)
        elif top == 0x0 and low == 0xe:
            index = self.trace(addr, 0, depth + 1)
            base = self.trace(addr, source, depth + 1)
            for x, y in ((index, base), (base, index)):
                if x.kind == CONST:
                    return self._loaded(insns.signed(x.offset, 32), y)
            return Value(ADDRESS, 0)
        else:
            return Value(ADDRESS, offset)
        if value.kind == LOADED:
            return value
        return value._replace(offset=value.offset + offset & 0xffffffff
                              if value.kind == CONST
                              else value.offset + offset)

    @staticmethod
    def _loaded(disp, base):
        if base.kind == ADDRESS:
            disp += base.offset
        return Value(LOADED, disp, base)

    def _table(self, addr, reg):
        """Targets of a switch: braf at ADDR through a table of distances
        that is loaded with mova and mov.b, mov.w or mov.l @(r0,Rm)."""
        table = width = None
        x = addr - 2
        while x > addr - 30 and (table is None or width is None):
            word = self.word(x)
            if word >> 8 == 0xc7 and table is None:
                table = (x & ~3) + 4 + 4 * (word & 255)
            elif width is None and word >= 0:
                if word >> 12 == 0 and word & 15 in (0xc, 0xd, 0xe):
                    width = 1 << (word & 15) - 0xc
                elif word & 0xf0ff in (0x6000, 0x6001, 0x6002):
                    width = 1 << (word & 15)
            x -= 2
        if table is None or width is None:
            return None
        unsigned = twice = loaded = False
        for y in range(x, addr + 2, 2):
            word = self.word(y)
            if word >> 12 == 6 and word & 15 in (0xc, 0xd):
                unsigned = True
            if word >> 12 == 0 and word & 15 == 0xc or word & 0xf0ff == 0x6000:
                loaded = True
            elif loaded and (word & 0xf00f == 0x300c
                             and word >> 8 & 15 == word >> 4 & 15
                             or word & 0xf0ff == 0x4000):
                twice = True
        return self._read_table(addr, table, width, unsigned,
                                twice and width == 1)

    def _read_table(self, addr, table, width, unsigned, twice):
        """Read the entries up to the first one that is no code address of
        the function, or up to the first target behind the table."""
        index = self.function(addr)
        name = self.elf.functions[index].name.split(".")[0]
        targets = []
        limit = None
        x = table
        while (limit is None or x < limit) and len(targets) < 4096:
            if width == 4:
                value = self.elf.u32(x)
            elif width == 2:
                value = self.elf.u16(x)
            else:
                value = self.elf.u8(x)
            if value is None:
                break
            if not unsigned:
                value = insns.signed(value, 8 * width)
            target = addr + 4 + (2 * value if twice else value)
            if target & 1 or self.word(target) < 0:
                break
            owner = self.function(target)
            if (owner != index and self.elf.functions[owner].name
                    .split(".")[0] != name):
                break
            targets.append(target)
            if target > table and (limit is None or target < limit):
                limit = target
            x += width
        return targets


class FlowGraph:
    """Blocks and edges as arrays.

    Per block: start, end, length (instructions), func, kind, callee (index
    of a function, NO_CALL or UNKNOWN), site (address of the call).
    Per edge, sorted by the source: edge_src, edge_dst, edge_prob.
    Per function: func_start, func_size, func_name, func_file (-1 if not
    known), entry (block or -1)."""

    def __init__(self, elf):
        self.elf = elf
        decoder = _Decoder(elf)
        self._decoder = decoder
        self.func_start = np.array(decoder.starts, np.int64)
        self.func_name = [f.name for f in elf.functions]
        self.n_funcs = len(self.func_name)
        self.func_size = self._sizes()
        self.func_file = self._files()
        blocks = self._blocks(decoder)
        self._no_return(blocks)
        self._store(blocks)
        self._probabilities()
        self._pointers(decoder)
        self._names()
        del self._decoder

    # -- functions

    def _sizes(self):
        """The distance to the next function or to the end of the section."""
        end = np.append(self.func_start[1:], self._decoder.limit)
        for i, start in enumerate(self.func_start.tolist()):
            s = self.elf.section_at(start)
            end[i] = min(end[i], s.addr + s.size)
        return end - self.func_start

    def _files(self):
        """The source file of each function: that of its symbol, or of local
        symbols inside of it, or of those in front of and behind it if both
        are of the same file."""
        marks = self.elf.local_marks
        addrs = [m[0] for m in marks]
        result = []
        for f, size in zip(self.elf.functions, self.func_size.tolist()):
            file = f.file
            if file < 0 and marks:
                i = bisect.bisect_left(addrs, f.addr)
                j = bisect.bisect_left(addrs, f.addr + size)
                inside = {m[1] for m in marks[i:j]}
                around = {m[1] for m in marks[max(0, i - 1):j + 1]}
                if len(inside) == 1:
                    file = inside.pop()
                elif not inside and 0 < i and j < len(marks) and len(
                        around) == 1:
                    file = around.pop()
            result.append(file)
        return result

    def _names(self):
        """The names in the weight file: FILE:NAME for a local symbol whose
        name is not unique, None if there is no unique name."""
        count = collections.Counter(self.func_name)
        full = []
        for f in self.elf.functions:
            if count[f.name] == 1 or f.global_:
                full.append(f.name)
            elif f.file >= 0:
                full.append("%s:%s" % (self.elf.files[f.file], f.name))
            else:
                full.append(None)
        count = collections.Counter(full)
        self.weight_name = [
            n if n and count[n] == 1 and not any(c.isspace() or c == "#"
                                                 for c in n) else None
            for n in full]

    # -- blocks

    @staticmethod
    def _blocks(decoder):
        """start -> [end, kind, successors, callee, address of the branch]"""
        blocks = {}
        for start in decoder.leaders:
            if not decoder.is_reached(start):
                continue
            addr = start
            while True:
                if addr in decoder.ends:
                    kind, succ, callee = decoder.ends[addr]
                    slot = insns.branch(decoder.word(addr), addr).slot
                    end = addr + (4 if slot else 2)
                    blocks[start] = [end, kind, succ, callee, addr]
                    break
                addr += 2
                if not decoder.is_reached(addr):
                    blocks[start] = [addr, STOP, [], NO_CALL, -1]
                    break
                if addr in decoder.leaders:
                    blocks[start] = [addr, PLAIN, [addr], NO_CALL, -1]
                    break
        for block in blocks.values():
            block[2] = [x for x in block[2] if x in blocks]
        return blocks

    def _no_return(self, blocks):
        """Find the functions that do not return, end the blocks that call
        them, and drop the blocks that are not reached then.  Sets doomed: the
        blocks from which every path ends in such a call."""
        starts = self.func_start.tolist()
        index = {a: i for i, a in enumerate(starts)}
        no_return = {i for i, n in enumerate(self.func_name)
                     if n in NO_RETURN}
        new = no_return
        while True:
            for block in blocks.values():
                callee = block[3]
                if block[1] == PLAIN and block[4] >= 0 and len(block[2]) == 1:
                    # a jump to a function
                    callee = index.get(block[2][0], NO_CALL)
                    if callee in new:
                        block[1:4] = [STOP, [], callee]
                elif block[1] == CALL and callee in new:
                    block[1:3] = [STOP, []]
            reached = set()
            todo = [a for a in starts if a in blocks]
            while todo:
                x = todo.pop()
                if x not in reached:
                    reached.add(x)
                    todo += blocks[x][2]
            for x in [x for x in blocks if x not in reached]:
                del blocks[x]
            preds = collections.defaultdict(list)
            for x, block in blocks.items():
                for y in block[2]:
                    preds[y].append(x)

            def closure(seeds):
                found, work = set(), list(seeds)
                while work:
                    y = work.pop()
                    if y not in found:
                        found.add(y)
                        work += preds[y]
                return found
            returns = closure(
                x for x, b in blocks.items()
                if b[1] == RETURN or b[1] == CALL and not b[2])
            stops = closure(x for x, b in blocks.items()
                            if b[1] == STOP and b[3] != NO_CALL)
            self.doomed = stops - returns
            new = {index[x] for x in self.doomed if x in index} - no_return
            if not new:
                break
            no_return |= new
        # Labels of code that is not reached split no blocks.
        for x in sorted(blocks):
            block = blocks.get(x)
            while block and block[1] == PLAIN and block[4] < 0 and block[2]:
                y = block[2][0]
                if len(preds[y]) > 1 or y in index:
                    break
                blocks[x] = block = blocks.pop(y)

    def _store(self, blocks):
        """Number the blocks by address and make the arrays."""
        order = sorted(blocks)
        number = {a: i for i, a in enumerate(order)}
        rows = [blocks[a] for a in order]
        self.n_blocks = len(order)
        self.start = np.array(order, np.int64)
        self.end = np.array([r[0] for r in rows], np.int64)
        self.length = np.maximum(1, (self.end - self.start) // 2)
        self.kind = np.array([r[1] for r in rows])
        self.callee = np.array([r[3] for r in rows])
        self.site = np.array([r[4] for r in rows], np.int64)
        self.func = np.searchsorted(self.func_start, self.start, "right") - 1
        self.succ = [[number[x] for x in dict.fromkeys(r[2])] for r in rows]
        self.entry = np.array([number.get(a, -1)
                               for a in self.func_start.tolist()])
        self.is_doomed = np.array([a in self.doomed for a in order])
        self.edge_src = np.repeat(np.arange(self.n_blocks),
                                  [len(s) for s in self.succ])
        self.edge_dst = np.array([x for s in self.succ for x in s], np.int64)
        self.is_entry = np.zeros(self.n_blocks, bool)
        self.is_entry[self.entry[self.entry >= 0]] = True

    def block_at(self, addr):
        """The block with the instruction at ADDR, or -1.  Blocks can overlap
        in a delay slot; then it is the later one."""
        i = int(np.searchsorted(self.start, addr, "right")) - 1
        return i if i >= 0 and addr < self.end[i] else -1

    def shared_slots(self):
        """Starts of blocks that are the delay slot of another block."""
        ends = set((self.end[(self.site >= 0)] - 2).tolist())
        return ends.intersection(self.start.tolist())

    # -- static probabilities

    def _loops(self):
        """Loop nest: strongly connected blocks, and those inside without the
        edges to the head.  Returns the innermost loop of each block, and the
        parent and the blocks of each loop."""
        inner = [-1] * self.n_blocks
        parents, members = [], []
        preds = collections.defaultdict(list)
        for a, b in zip(self.edge_src.tolist(), self.edge_dst.tolist()):
            preds[b].append(a)
        first = np.searchsorted(self.func, np.arange(self.n_funcs + 1))
        work = [(range(first[f], first[f + 1]), frozenset(), -1, 1)
                for f in range(self.n_funcs)]
        while work:
            nodes, cut, parent, depth = work.pop()
            for part in _components(nodes, self.succ, cut):
                inside = set(part)
                if len(part) == 1 and (part[0] not in self.succ[part[0]]
                                       or part[0] in cut):
                    continue
                entries = collections.Counter()
                for x in part:
                    entries[x] = (sum(p not in inside for p in preds[x])
                                  + bool(self.is_entry[x]))
                head = min(part, key=lambda x: (-entries[x], x))
                loop = len(parents)
                parents.append(parent)
                members.append(inside)
                for x in part:
                    inner[x] = loop
                if depth < MAX_LOOP_DEPTH and len(part) > 1:
                    work.append((part, cut | {head}, loop, depth + 1))
        return inner, parents, members

    def _probabilities(self):
        """Static probability of each edge."""
        inner, parents, members = self._loops()
        prob = []
        for i, succ in enumerate(self.succ):
            if len(succ) == 2 and self.site[i] >= 0 and insns.branch(
                    self._decoder.word(int(self.site[i])),
                    int(self.site[i])).kind == insns.COND:
                fall, taken = succ
                if self.start[fall] != self.end[i]:
                    fall, taken = taken, fall
                p = self._taken(i, fall, taken, inner, parents, members)
                prob += [1 - p, p] if succ[0] == fall else [p, 1 - p]
            elif succ:
                weight = [P_COLD if self.is_doomed[x] else 1.0 for x in succ]
                prob += [w / sum(weight) for w in weight]
        self.edge_prob = np.array(prob)

    def _taken(self, block, fall, taken, inner, parents, members):
        """Probability that the branch at the end of BLOCK is taken."""
        if self.is_doomed[fall] != self.is_doomed[taken]:
            return P_COLD if self.is_doomed[taken] else 1 - P_COLD
        loop = inner[block]
        while loop >= 0:
            if (fall in members[loop]) != (taken in members[loop]):
                return (P_LOOP_EXIT if fall in members[loop]
                        else 1 - P_LOOP_EXIT)
            loop = parents[loop]
        return P_FORWARD if taken > block else P_BACKWARD

    # -- pointers

    def _pointers(self, decoder):
        """What the code says about calls through pointers.

        taken: function -> files in which its address is taken.
        site_key: block of a call with an unknown target -> (offset in a
        structure or address of a variable the pointer is loaded from, file).
        stored_at: the same offset or address -> functions stored there."""
        index = {a: i for i, a in enumerate(decoder.starts)}
        self.taken = collections.defaultdict(set)
        self.stored_at = collections.defaultdict(set)
        self.site_key = {}
        objects = sorted((s.addr, s.size, s.name) for s, _ in
                         self.elf.symbols if s.type == STT_OBJECT)
        object_addrs = [o[0] for o in objects]
        for addr, value in decoder.stored:
            f = index[value]
            self.taken[f].add(self.func_file[f])
            self.stored_at["variable", addr].add(f)
            i = bisect.bisect_right(object_addrs, addr) - 1
            if i >= 0 and addr < objects[i][0] + max(4, objects[i][1]):
                self.stored_at["field", addr - objects[i][0]].add(f)
        for i in range(self.n_blocks):
            if self.kind[i] == CALL and self.callee[i] == UNKNOWN:
                site = int(self.site[i])
                reg = insns.branch(decoder.word(site), site).reg
                key = _location(decoder.trace(site, reg))
                if key:
                    self.site_key[i] = key, self.func_file[self.func[i]]
        self._taken_in_code(decoder, index)
        self.taken = {f: files for f, files in self.taken.items()
                      if self.entry[f] >= 0
                      and not self.is_doomed[self.entry[f]]}

    def _taken_in_code(self, decoder, index):
        """Function addresses that the code loads for something else than a
        call, and where it stores them."""
        for i in range(self.n_blocks):
            f = self.func[i]
            for addr in range(int(self.start[i]), int(self.end[i]), 2):
                word = decoder.word(addr)
                top = word >> 12
                if top == 0xd:
                    value = self.elf.u32(insns.pool_load(word, addr)[1])
                    target = index.get(value)
                    if target is not None and addr not in decoder.call_loads:
                        self.taken[target] |= {self.func_file[f],
                                               self.func_file[target]}
                elif (top == 1 or word & 0xf00f == 0x2002
                      or top == 0 and word & 15 == 6):
                    self._store_of_function(decoder, index, addr, word)

    def _store_of_function(self, decoder, index, addr, word):
        """Note where the store at ADDR puts the address of a function."""
        value = decoder.trace(addr, word >> 4 & 15)
        target = index.get(value.offset) if value.kind == CONST else None
        base_reg = word >> 8 & 15
        if target is None or base_reg == 15:
            return
        disp = 4 * (word & 15) if word >> 12 == 1 else 0
        if word >> 12 == 0:
            r0 = decoder.trace(addr, 0)
            if r0.kind != CONST:
                return
            disp = insns.signed(r0.offset, 32)
        key = _location(_Decoder._loaded(disp, decoder.trace(addr, base_reg)))
        if key:
            self.stored_at[key].add(target)


def _location(value):
    """The place a pointer is loaded from, or None if that is not known."""
    if value.kind != LOADED or value.base.kind == STACK:
        return None
    if value.base.kind == CONST and value.base.offset > 4096:
        return "variable", value.base.offset + value.offset
    return "field", value.offset


def _components(nodes, succ, cut):
    """Strongly connected components of NODES, without the edges to the
    blocks CUT (Tarjan, without recursion)."""
    nodes = sorted(nodes)
    inside = set(nodes)
    number, low, stack, on_stack, result = {}, {}, [], set(), []
    for root in nodes:
        if root in number:
            continue
        number[root] = low[root] = len(number)
        stack.append(root)
        on_stack.add(root)
        work = [(root, iter(succ[root]))]
        while work:
            x, successors = work[-1]
            for y in successors:
                if y not in inside or y in cut:
                    continue
                if y not in number:
                    number[y] = low[y] = len(number)
                    stack.append(y)
                    on_stack.add(y)
                    work.append((y, iter(succ[y])))
                    break
                if y in on_stack:
                    low[x] = min(low[x], number[y])
            else:
                work.pop()
                if work:
                    parent = work[-1][0]
                    low[parent] = min(low[parent], low[x])
                if low[x] == number[x]:
                    part = []
                    while not part or part[-1] != x:
                        part.append(stack.pop())
                        on_stack.discard(part[-1])
                    result.append(part)
    return result
