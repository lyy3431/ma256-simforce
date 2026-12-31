import struct, sys, re
from capstone import *

class ELF:
    def __init__(self, path):
        self.d = open(path, 'rb').read()
        d = self.d
        e_shoff = struct.unpack_from('<I', d, 0x20)[0]
        e_shentsize = struct.unpack_from('<H', d, 0x2e)[0]
        e_shnum = struct.unpack_from('<H', d, 0x30)[0]
        e_shstrndx = struct.unpack_from('<H', d, 0x32)[0]
        secs = []
        for i in range(e_shnum):
            o = e_shoff + i * e_shentsize
            secs.append(struct.unpack_from('<IIIIII', d, o))
        shstr = secs[e_shstrndx]
        def nm(x):
            s = shstr[4] + x
            return d[s:d.index(b'\x00', s)].decode()
        self.secs = {nm(s[0]): s for s in secs}
        self.seg = []   # (vaddr, off, size)
        for s in secs:
            if s[2] & 2:  # SHF_ALLOC
                self.seg.append((s[3], s[4], s[5]))

    def v2o(self, v):
        for a, o, sz in self.seg:
            if a <= v < a + sz:
                return o + (v - a)
        return None

    def o2v(self, o):
        for a, off, sz in self.seg:
            if off <= o < off + sz:
                return a + (o - off)
        return None

    def rdstr(self, v, maxlen=120):
        o = self.v2o(v)
        if o is None:
            return None
        try:
            e = self.d.index(b'\x00', o)
        except ValueError:
            return None
        s = self.d[o:e]
        if 2 <= len(s) <= maxlen and all(32 <= c < 127 for c in s):
            return s.decode()
        return None

    def sec(self, name):
        s = self.secs.get(name)
        return (s[3], s[4], s[5]) if s else None


def symtab(e, name='.dynsym'):
    s = e.secs.get(name)
    if not s:
        return []
    ds = e.secs['.dynstr']
    out = []
    for i in range(s[5] // 16):
        o = s[4] + i * 16
        nm, val, size, info, other, shndx = struct.unpack_from('<IIIBBH', e.d, o)
        p = ds[4] + nm
        end = e.d.index(b'\x00', p)
        out.append((e.d[p:end].decode(), val, size, info, shndx))
    return out


def plt_map(e):
    """resolve PLT stub vaddr -> imported symbol name"""
    out = {}
    rel = e.secs.get('.rel.plt')
    dynsym = e.secs.get('.dynsym')
    dynstr = e.secs.get('.dynstr')
    if not (rel and dynsym and dynstr):
        return out
    plt = e.secs.get('.plt')
    if not plt:
        return out
    plt_a, plt_o, plt_s = plt[3], plt[4], plt[5]
    # ARM PLT: 16-byte stubs after 20-byte header
    for i in range(rel[5] // 8):
        o = rel[4] + i * 8
        off, info = struct.unpack_from('<II', e.d, o)
        symidx = info >> 8
        so = dynsym[4] + symidx * 16
        nm = struct.unpack_from('<I', e.d, so)[0]
        p = dynstr[4] + nm
        end = e.d.index(b'\x00', p)
        name = e.d[p:end].decode()
        # stub address: plt header (20) + i*16
        stub = plt_a + 20 + i * 16
        out[stub] = name
    return out


class Dis:
    def __init__(self, e):
        self.e = e
        self.md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
        self.md.detail = False
        self.plt = plt_map(e)

    def at(self, vaddr, size=0x200, annotate=True):
        o = self.e.v2o(vaddr)
        if o is None:
            print('  <unmapped %#x>' % vaddr)
            return
        code = self.e.d[o:o + size]
        last = vaddr
        for ins in self.md.disasm(code, vaddr):
            line = '  %#08x  %-10s %s' % (ins.address, ins.mnemonic, ins.op_str)
            if annotate:
                note = self.note(ins, last)
                if note:
                    line += '   ; ' + note
            print(line)
            last = ins.address

    def note(self, ins, last):
        out = []
        # bl / b to PLT
        if ins.mnemonic in ('bl', 'b', 'blx') and ins.op_str.startswith('#'):
            try:
                tgt = int(ins.op_str[1:], 0)
            except ValueError:
                tgt = None
            if tgt is not None:
                nm = self.plt.get(tgt) or self.plt.get(tgt & ~1)
                if nm:
                    out.append('=> %s' % nm)
        # pc-relative literal: ldr rX,[pc,#imm]  +  add rX,pc
        m = re.match(r'r(\d+), \[pc, #(0x[0-9a-f]+|-?\d+)\]', ins.op_str)
        if m:
            rd = int(m.group(1))
            imm = int(m.group(2), 0)
            pcl = (ins.address + 4) & ~3
            lo = self.e.v2o(pcl + imm)
            if lo is not None and lo + 4 <= len(self.e.d):
                val = struct.unpack_from('<I', self.e.d, lo)[0]
                s = self.e.rdstr(val)
                if s:
                    out.append('lit=%#x "%s"' % (val, s))
                else:
                    out.append('lit=%#x' % val)
        # movw / movt
        m = re.match(r'r(\d+), #(0x[0-9a-f]+|\d+)', ins.op_str)
        if m and ins.mnemonic in ('movw', 'movt'):
            out.append('%s=%s' % (ins.mnemonic, m.group(2)))
        return ' | '.join(out)

    def xrefs(self, vaddr_target):
        """find code that loads a given address (movw/movt pair or literal)"""
        t = self.e.secs['.text']
        a, o, sz = t[3], t[4], t[5]
        code = self.e.d[o:o + sz]
        hits = []
        reg = {}
        for ins in self.md.disasm(code, a):
            if ins.mnemonic == 'movw':
                m = re.match(r'r(\d+), #(0x[0-9a-f]+|\d+)', ins.op_str)
                if m:
                    reg[int(m.group(1))] = int(m.group(2), 0)
            elif ins.mnemonic == 'movt':
                m = re.match(r'r(\d+), #(0x[0-9a-f]+|\d+)', ins.op_str)
                if m:
                    r = int(m.group(1))
                    if r in reg:
                        full = (int(m.group(2), 0) << 16) | reg[r]
                        if full == vaddr_target:
                            hits.append(ins.address)
                        reg[r] = full
        return hits


def find_func_by_str(e, s):
    """return vaddrs of string occurrences"""
    b = s.encode()
    out = []
    i = e.d.find(b)
    while i != -1:
        v = e.o2v(i)
        if v is not None:
            out.append((i, v))
        i = e.d.find(b, i + 1)
    return out


if __name__ == '__main__':
    path = sys.argv[1]
    e = ELF(path)
    print('=== sections ===')
    for k in ('.text', '.rodata', '.data', '.plt', '.rel.plt', '.dynsym'):
        s = e.sec(k)
        if s:
            print('  %-10s addr=%#x off=%#x size=%#x' % (k, s[0], s[1], s[2]))
    print()
    print('=== PLT imports ===')
    pm = plt_map(e)
    for a in sorted(pm):
        print('  %#08x %s' % (a, pm[a]))


def xrefs_rel(e, target):
    """find ldr rX,[pc,#imm] + add rX,pc  pairs that resolve to target.
    also handles movw/movt. returns list of (insn_addr, reg)"""
    t = e.sec('.text')
    a, o, sz = t[0], t[1], t[2]
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    hits = []
    insns = list(md.disasm(e.d[o:o + sz], a))
    pend = []   # (addr, rd, litval)
    reg = {}
    for ins in insns:
        m = re.match(r'r(\d+), \[pc, #(0x[0-9a-f]+|-?\d+)\]', ins.op_str)
        if m and ins.mnemonic.startswith('ldr'):
            rd = int(m.group(1)); imm = int(m.group(2), 0)
            pcl = (ins.address + 4) & ~3
            lo = e.v2o(pcl + imm)
            if lo is not None and lo + 4 <= len(e.d):
                val = struct.unpack_from('<I', e.d, lo)[0]
                pend.append((ins.address, rd, val))
        # add rX, pc
        m2 = re.match(r'r(\d+), pc', ins.op_str)
        if m2 and ins.mnemonic == 'add':
            rd = int(m2.group(1))
            for (pa, prd, pv) in pend:
                if prd == rd:
                    addr = (pv + ins.address + 4) & 0xffffffff
                    if addr == target:
                        hits.append((pa, ins.address, rd))
            pend = [x for x in pend if x[1] != rd]
        if ins.mnemonic == 'movw':
            m3 = re.match(r'r(\d+), #(0x[0-9a-f]+|\d+)', ins.op_str)
            if m3:
                reg[int(m3.group(1))] = int(m3.group(2), 0)
        elif ins.mnemonic == 'movt':
            m3 = re.match(r'r(\d+), #(0x[0-9a-f]+|\d+)', ins.op_str)
            if m3:
                r = int(m3.group(1))
                if r in reg:
                    full = (int(m3.group(2), 0) << 16) | reg[r]
                    if full == target:
                        hits.append((ins.address, ins.address, r))
                    reg[r] = full
    return hits
