"""Reader of linked SH ELF files: sections, symbols, relocations and data."""

import bisect
import collections
import re
import struct
import zlib

import numpy as np

from . import ProfError

SHT_PROGBITS = 1
SHT_SYMTAB = 2
SHT_RELA = 4
SHF_ALLOC = 2
SHF_EXECINSTR = 4
PT_LOAD = 1
PF_X = 1
EM_SH = 42

STB_LOCAL = 0
STT_OBJECT = 1
STT_FUNC = 2
STT_SECTION = 3
STT_FILE = 4

R_SH_CALL = 129

Section = collections.namedtuple(
    "Section", "name type flags addr offset size link info entsize")
Symbol = collections.namedtuple(
    "Symbol", "name addr size type bind file")
Segment = collections.namedtuple("Segment", "addr offset size")
Function = collections.namedtuple("Function", "addr name global_ file")

# Labels of the compiler and the assembler, which are not functions: .L12,
# mapping symbols ($c, $d), numeric labels (L0^A) and the labels of blocks.
_LABEL = re.compile(r"\.|\$|L\d+[\x01\x02]|BB\.|IC\.")


class Elf:
    """A linked SH program, little or big endian."""

    def __init__(self, path):
        self.path = path
        try:
            with open(path, "rb") as file:
                self.data = file.read()
        except OSError as error:
            raise ProfError("%s: %s" % (path, error.strerror)) from error
        try:
            self._read_headers()
            self._read_symbols()
        except (struct.error, IndexError, ValueError) as error:
            raise ProfError("%s: the ELF file is damaged (%s)"
                            % (path, error)) from error
        self.code = [s for s in self.sections
                     if s.type == SHT_PROGBITS and s.flags & SHF_ALLOC
                     and s.flags & SHF_EXECINSTR and s.size]
        if not self.code:
            raise ProfError("%s: the program has no code" % path)
        self.contents = [s for s in self.sections
                         if s.type != 8 and s.flags & SHF_ALLOC and s.size]
        self.contents.sort(key=lambda s: s.addr)
        self._starts = [s.addr for s in self.contents]
        self._read_functions()

    def _read_headers(self):
        """Read the ELF header, the sections and the segments with code."""
        data = self.data
        if data[:4] != b"\x7fELF":
            raise ProfError("%s: file is not an ELF file" % self.path)
        if data[4] != 1 or data[5] not in (1, 2):
            raise ProfError("%s: file is not a 32-bit ELF file" % self.path)
        self.order = "<" if data[5] == 1 else ">"
        kind, machine = struct.unpack_from(self.order + "HH", data, 16)
        if machine != EM_SH:
            raise ProfError("%s: file is not an SH program" % self.path)
        if kind != 2:
            raise ProfError("%s: file is not a linked program" % self.path)
        phoff, shoff = struct.unpack_from(self.order + "II", data, 28)
        phentsize, phnum, shentsize, shnum, shstrndx = struct.unpack_from(
            self.order + "5H", data, 42)
        raw = [struct.unpack_from(self.order + "10I", data,
                                  shoff + i * shentsize)
               for i in range(shnum)]
        names = raw[shstrndx][4] if raw else 0
        self.sections = [
            Section(self._string(names + r[0]), r[1], r[2], r[3], r[4], r[5],
                    r[6], r[7], r[9]) for r in raw]
        self.segments = []
        for i in range(phnum):
            entry = struct.unpack_from(self.order + "8I", data,
                                       phoff + i * phentsize)
            if entry[0] == PT_LOAD and entry[6] & PF_X:
                self.segments.append(Segment(entry[2], entry[1], entry[4]))

    def _string(self, offset):
        end = self.data.index(b"\0", offset)
        return self.data[offset:end].decode("latin-1")

    def _read_symbols(self):
        """Read all symbols, and the source files of the local ones."""
        self.symbols = []
        tables = [s for s in self.sections if s.type == SHT_SYMTAB]
        if not tables:
            raise ProfError("%s: the program has no symbols (stripped)"
                            % self.path)
        table = tables[0]
        strings = self.sections[table.link].offset
        exec_sections = {i for i, s in enumerate(self.sections)
                         if s.flags & SHF_EXECINSTR}
        # Number of the FILE symbol in front of the local symbols, as several
        # source files can have the same name.
        self.files = []
        self.local_marks = []        # (address, file) of local code symbols
        blob = self.data[table.offset:table.offset + table.size]
        for name, value, size, info, _, index in struct.iter_unpack(
                self.order + "IIIBBH", blob):
            kind, bind = info & 15, info >> 4
            if kind == STT_FILE:
                self.files.append(self._string(strings + name))
                continue
            if index == 0 or kind == STT_SECTION or name == 0:
                continue
            file = len(self.files) - 1 if bind == STB_LOCAL else -1
            in_code = index in exec_sections
            if in_code and file >= 0:
                self.local_marks.append((value, file))
            self.symbols.append((Symbol(self._string(strings + name), value,
                                        size, kind, bind, file), in_code))
        self.local_marks.sort()

    def _read_functions(self):
        """All code symbols that can be functions, one per address: a global
        one, then one of type FUNC, then the first name."""
        best = {}
        for symbol, in_code in self.symbols:
            if (not in_code or symbol.addr & 1 or _LABEL.match(symbol.name)
                    or symbol.type not in (0, STT_FUNC)
                    or not self.is_code(symbol.addr)):
                continue
            is_func = symbol.type == STT_FUNC
            rank = (symbol.bind == STB_LOCAL, not is_func, symbol.name)
            old = best.get(symbol.addr)
            if old is None or rank < old[0]:
                best[symbol.addr] = (rank, symbol)
        self.functions = [
            Function(addr, s.name, s.bind != STB_LOCAL, s.file)
            for addr, (_, s) in sorted(best.items())]
        if not self.functions:
            raise ProfError("%s: the program has no function symbols"
                            % self.path)

    def is_code(self, addr):
        return any(s.addr <= addr < s.addr + s.size for s in self.code)

    def section_at(self, addr):
        """The section with contents at the address, or None."""
        i = bisect.bisect_right(self._starts, addr) - 1
        if i >= 0 and addr < self._starts[i] + self.contents[i].size:
            return self.contents[i]
        return None

    def _value(self, addr, size, code):
        section = self.section_at(addr)
        if section is None or addr + size > section.addr + section.size:
            return None
        return struct.unpack_from(self.order + code, self.data,
                                  section.offset + addr - section.addr)[0]

    def u8(self, addr):
        return self._value(addr, 1, "B")

    def u16(self, addr):
        return self._value(addr, 2, "H")

    def s16(self, addr):
        return self._value(addr, 2, "h")

    def u32(self, addr):
        return self._value(addr, 4, "I")

    def file_offset(self, addr):
        """Offset in the file of the code at the address, by the program
        headers, or None."""
        for segment in self.segments:
            if segment.addr <= addr < segment.addr + segment.size:
                return segment.offset + addr - segment.addr
        return None

    def data_words(self):
        """Pairs (address, value) of all aligned words outside the code, as
        two arrays."""
        addrs, values = [], []
        for s in self.contents:
            if s.flags & SHF_EXECINSTR:
                continue
            skip = -s.addr & 3
            count = (s.size - skip) // 4
            if count <= 0:
                continue
            values.append(np.frombuffer(self.data, self.order + "u4", count,
                                        s.offset + skip).astype(np.int64))
            addrs.append(s.addr + skip + 4 * np.arange(count))
        if not addrs:
            return np.zeros(0, np.int64), np.zeros(0, np.int64)
        return np.concatenate(addrs), np.concatenate(values)

    def call_relocations(self):
        """Address of a jsr or jmp -> address of the function that it calls,
        from the relocations of a link with --emit-relocs."""
        calls = {}
        for section in self.sections:
            if (section.type != SHT_RELA
                    or not self.sections[section.info].flags & SHF_EXECINSTR):
                continue
            table = self.sections[section.link]
            blob = self.data[section.offset:section.offset + section.size]
            for offset, info, addend in struct.iter_unpack(
                    self.order + "IIi", blob):
                if info & 0xff != R_SH_CALL:
                    continue
                value = struct.unpack_from(
                    self.order + "I", self.data,
                    table.offset + (info >> 8) * table.entsize + 4)[0]
                calls[offset] = (value + addend) & 0xffffffff
        return calls

    def code_id(self):
        """CRC-32 of the contents of the executable sections, in the order of
        the section headers."""
        crc = 0
        for s in self.code:
            crc = zlib.crc32(self.data[s.offset:s.offset + s.size], crc)
        return crc
