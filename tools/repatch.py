#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
repatch.py —— 品胜 MA256 (MF605LDW) 固件升级后重新打"强制使用卡槽 SIM"补丁

背景
----
设备上打过 3 处补丁（改动共 5 字节，文件大小不变）：

  /bin/iccid_check   B : 跳过云控 switchSIM 处理块
  /sbin/zte_mifi     A1: 配置槽位钉死为 1（不再取 atoi(alk_sim_select)）
  /sbin/zte_mifi     A2: 目标槽恒为 1（不再依赖 internal_card_flag 运行时值）

OTA / 固件升级会把这两个文件换回原版，补丁就没了。升级后跑一遍本脚本即可重打。

为什么不能写死地址
------------------
新固件里 .text 布局、字符串地址、寄存器分配都可能变。所以本脚本不按固定偏移改，
而是按"字符串锚点 + 指令结构"重新定位：

  1. 在代码里找 `ldr rX,[pc,#imm]`（或 movw/movt 对）引用了目标字符串的指令；
  2. 从锚点往后/往前看固定窗口，要求出现**唯一**一个符合模式的指令；
  3. 生成新指令后用 capstone 反汇编**回读校验**，确认助记符和跳转目标都对；
  4. 任何一步不满足（0 个或多个候选、字节数变化、回读不符）→ 立刻中止，不写设备。

安全约定
--------
* 默认只读：analyze / build 不碰设备。
* install 需要显式 --yes；会先在设备上按 md5 命名备份原文件，再覆盖，最后回读 md5。
* install 不重启；reboot 是独立子命令。
* 传输通道沿用已验证可用的 gzip + 八进制 printf 分块（adb push 在该设备上不可用）。
* 回退：rollback 从 /mnt/userdata/bak/ 恢复。

用法
----
    python repatch.py analyze              # 拉取 + 定位 + 报告（只读）
    python repatch.py build                # 拉取 + 生成补丁文件到本地（不写设备）
    python repatch.py install --yes        # 备份 + 上传 + 覆盖（不重启）
    python repatch.py reboot --yes         # 重启设备
    python repatch.py rollback --yes       # 从设备备份恢复
    python repatch.py selftest --dir .     # 用本地原版/补丁版文件验证定位逻辑

    # 定位有告警（只找到部分补丁点）时，build 默认不生成文件；确认后：
    python repatch.py build --force

注意：本脚本内部直接调用 adb.exe（不经过 shell），因此不受 Git Bash 的
MSYS 路径改写影响；设备路径写死在脚本里，不接受命令行传入。
"""
import argparse
import gzip
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import time

try:
    from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
except ImportError:
    sys.stderr.write('缺少 capstone，请先执行: pip install capstone\n')
    sys.exit(2)

# --------------------------------------------------------------------------
# 常量
# --------------------------------------------------------------------------

ADB = 'adb'
DEVICE_FILES = {
    'iccid_check': '/bin/iccid_check',
    'zte_mifi': '/sbin/zte_mifi',
}
BAK_DIR = '/mnt/userdata/bak'
TMP_DIR = '/mnt/userdata/bak'
CHUNK = 800            # 设备 shell 命令行上限约 3600 字符 → 每块 <= 900 字节
MAX_RETRY = 3

# 已知 md5（仅用于"是否已打过补丁"的快速判断，不作为打补丁的依据）
KNOWN = {
    'iccid_check': {'orig': '4d0a5df98410c88d919c21f01a90e2e1',
                    'patched': '9cea66dac7a19f6147bdca4eeb1a51f7'},
    'zte_mifi': {'orig': '76957d997e13f57244a99b6850315bd0',
                 'patched': 'c0a13148fd09f4efbcdb31a69933e8df'},
}

COND_BRANCH = {
    'beq', 'bne', 'bcs', 'bhs', 'bcc', 'blo', 'bmi', 'bpl',
    'bvs', 'bvc', 'bhi', 'bls', 'bge', 'blt', 'bgt', 'ble',
    'cbz', 'cbnz',
}

LDR_PC_RE = re.compile(r'^r(\d+), \[pc, #(-?0x[0-9a-f]+|-?\d+)\]$')
IMM_RE = re.compile(r'^r(\d+), #(0x[0-9a-f]+|\d+)$')
TARGET_RE = re.compile(r'^#(-?0x[0-9a-f]+|-?\d+)$')
REGPAIR_RE = re.compile(r'^r(\d+), r(\d+)$')


# --------------------------------------------------------------------------
# ELF / 反汇编
# --------------------------------------------------------------------------

class ELF:
    def __init__(self, path):
        self.path = path
        self.d = bytearray(open(path, 'rb').read())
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
            return d[s:d.index(b'\x00', s)].decode('latin-1')

        self.named = {nm(s[0]): s for s in secs}
        self.alloc = [(s[3], s[4], s[5]) for s in secs if s[2] & 0x2]
        self.execsecs = [(s[3], s[4], s[5]) for s in secs if s[2] & 0x4]

    def v2o(self, v):
        for a, off, size in self.alloc:
            if a <= v < a + size:
                return off + (v - a)
        return None

    def o2v(self, o):
        for a, off, size in self.alloc:
            if off <= o < off + size:
                return a + (o - off)
        return None

    def cstr(self, v, maxlen=200):
        o = self.v2o(v)
        if o is None:
            return None
        try:
            e = self.d.index(b'\x00', o)
        except ValueError:
            return None
        s = bytes(self.d[o:e])
        if not (1 <= len(s) <= maxlen):
            return None
        if not all(32 <= c < 127 for c in s):
            return None
        return s.decode('latin-1')

    def str_vaddrs(self, needle):
        b = needle.encode()
        out = []
        i = self.d.find(b)
        while i != -1:
            v = self.o2v(i)
            if v is not None:
                out.append(v)
            i = self.d.find(b, i + 1)
        return out


class Code:
    """可执行段访问。

    全段线性反汇编在遇到非法字节时会中断（实测 zte_mifi 只解出 189 条），
    所以这里用两套解码器：
      * self.md       —— 严格解码，用于锚点附近的**局部精确解码**；
      * self.md_scan  —— skipdata 模式，用于全段扫描（找锚点、建地址索引）。
    """

    def __init__(self, elf):
        self.e = elf
        self.md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
        self.md.detail = False
        self.md_scan = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
        self.md_scan.detail = False
        self.md_scan.skipdata = True
        secs = []
        t = elf.named.get('.text')
        if t:
            secs.append((t[3], t[4], t[5]))
        else:
            secs = list(elf.execsecs)
        self.insns = []
        for a, off, size in secs:
            for ins in self.md_scan.disasm(bytes(elf.d[off:off + size]), a):
                self.insns.append(ins)
        self.index = {ins.address: i for i, ins in enumerate(self.insns)}

    # ---- 局部精确解码 ----
    def _decode(self, start, end):
        o = self.e.v2o(start)
        if o is None:
            return []
        size = end - start
        if size <= 0 or o + size > len(self.e.d):
            return []
        code = bytes(self.e.d[o:o + size])
        out = list(self.md.disasm(code, start))
        if not out or out[-1].address + out[-1].size < end:
            # 严格解码中途失败 → 退回 skipdata，保证窗口完整
            out = list(self.md_scan.disasm(code, start))
        return out

    def at(self, addr):
        i = self.index.get(addr)
        if i is None:
            return None
        ins = self.insns[i]
        out = self._decode(ins.address, ins.address + ins.size)
        return out[0] if out else ins

    def window(self, addr, back=0, fwd=0):
        """返回覆盖 [addr-back, addr+fwd] 的精确解码指令序列。"""
        i = self.index.get(addr)
        if i is None:
            return []
        lo_i = max(0, i - back)
        hi_i = min(len(self.insns) - 1, i + fwd)
        lo = self.insns[lo_i].address
        hi = self.insns[hi_i].address + self.insns[hi_i].size
        return self._decode(lo, hi)

    def literal(self, ins):
        """ldr rX,[pc,#imm] 的字面量值。"""
        if not ins.mnemonic.startswith('ldr'):
            return None
        m = LDR_PC_RE.match(ins.op_str.strip())
        if not m:
            return None
        imm = int(m.group(2), 0)
        pcl = (ins.address + 4) & ~3
        o = self.e.v2o(pcl + imm)
        if o is None or o + 4 > len(self.e.d):
            return None
        return struct.unpack_from('<I', self.e.d, o)[0]

    def literal_str(self, ins):
        v = self.literal(ins)
        return self.e.cstr(v) if v is not None else None

    def anchors(self, needle):
        """返回引用了含 needle 字符串的指令（ldr 字面量 + movw/movt 对）。"""
        targets = set(self.e.str_vaddrs(needle))
        hits = []
        for ins in self.insns:
            v = self.literal(ins)
            if v is not None and v in targets:
                hits.append(ins)
        # movw/movt 形式
        reg = {}
        for ins in self.insns:
            base = ins.mnemonic.split('.')[0]
            m = IMM_RE.match(ins.op_str.strip())
            if not m:
                continue
            r = int(m.group(1))
            val = int(m.group(2), 0)
            if base == 'movw':
                reg[r] = val & 0xFFFF
            elif base == 'movt':
                if r in reg:
                    full = ((val & 0xFFFF) << 16) | reg[r]
                    if full in targets:
                        hits.append(ins)
                    reg[r] = full
        hits.sort(key=lambda x: x.address)
        return hits

    def disasm_bytes(self, data, addr):
        out = list(self.md.disasm(bytes(data), addr))
        return out


# --------------------------------------------------------------------------
# 指令编码
# --------------------------------------------------------------------------

def enc_b16(addr, target):
    """Thumb T2 无条件 b（16 位）。"""
    delta = target - (addr + 4)
    if delta % 2 or not (-2048 <= delta <= 2046):
        return None
    return struct.pack('<H', 0xE000 | ((delta // 2) & 0x7FF))


def enc_b32(addr, target):
    """Thumb T4 无条件 b.w（32 位）。"""
    delta = target - (addr + 4)
    if delta % 2 or not (-16777216 <= delta <= 16777214):
        return None
    s = 1 if delta < 0 else 0
    i1 = (delta >> 23) & 1
    i2 = (delta >> 22) & 1
    imm10 = (delta >> 12) & 0x3FF
    imm11 = (delta >> 1) & 0x7FF
    j1 = (~(i1 ^ s)) & 1
    j2 = (~(i2 ^ s)) & 1
    hw1 = 0xF000 | (s << 10) | imm10
    hw2 = 0x9000 | (j1 << 13) | (j2 << 11) | imm11
    return struct.pack('<HH', hw1, hw2)


def enc_movs_imm1(rd):
    """movs rD, #1 （Thumb T1，16 位）。"""
    return struct.pack('<H', 0x2000 | ((rd & 7) << 8) | 1)


def target_of(ins):
    m = TARGET_RE.match(ins.op_str.strip().split(',')[-1].strip())
    return int(m.group(1), 0) if m else None


def base_mn(ins):
    return ins.mnemonic.split('.')[0]


# --------------------------------------------------------------------------
# 补丁定位
# --------------------------------------------------------------------------

class Site:
    def __init__(self, name, desc, addr, old, new, state):
        self.name = name
        self.desc = desc
        self.addr = addr
        self.old = old          # bytes
        self.new = new          # bytes
        self.state = state      # 'pristine' | 'patched'

    def to_dict(self):
        return {
            'name': self.name, 'desc': self.desc,
            'addr': hex(self.addr), 'size': len(self.old),
            'old': self.old.hex(), 'new': self.new.hex(),
            'state': self.state,
        }


def _branch_to_uncond(code, ins, target):
    """把条件跳转换成无条件跳转，字节数保持不变，并回读校验。"""
    if ins.size == 2:
        new = enc_b16(ins.address, target)
    elif ins.size == 4:
        new = enc_b32(ins.address, target)
    else:
        return None
    if new is None or len(new) != ins.size:
        return None
    chk = code.disasm_bytes(new, ins.address)
    if len(chk) != 1 or base_mn(chk[0]) != 'b' or target_of(chk[0]) != target:
        return None
    return new


def plan_iccid(code):
    """补丁 B：iccid_check 里跳过 switchSIM 处理块。"""
    anchors = code.anchors('switchSIM')
    if not anchors:
        return None, '找不到引用 "switchSIM" 字符串的指令'

    cands = []
    for a in anchors:
        win = code.window(a.address, back=0, fwd=10)
        for j, ins in enumerate(win):
            base = base_mn(ins)
            if base not in COND_BRANCH and base != 'b':
                continue
            if j == 0:
                break
            prev = win[j - 1]
            if base_mn(prev) != 'cmp' or not prev.op_str.strip().endswith(', #0'):
                break
            cands.append((a, prev, ins))
            break

    if not cands:
        return None, ('锚点后未找到 "cmp rX,#0 + 条件跳转" 结构；'
                      '新固件可能已改动该逻辑，需要人工分析')
    if len(cands) > 1:
        return None, 'switchSIM 锚点后出现 %d 个候选，无法唯一确定' % len(cands)

    _, prev, ins = cands[0]
    target = target_of(ins)
    if target is None:
        return None, '候选跳转没有立即数目标'
    o = code.e.v2o(ins.address)
    old = bytes(code.e.d[o:o + ins.size])
    base = base_mn(ins)
    if base == 'b':
        return Site('B', 'switchSIM 块已跳过（无条件 b）',
                    ins.address, old, old, 'patched'), None
    new = _branch_to_uncond(code, ins, target)
    if new is None:
        return None, '无法把 %#x 处的 %s 编码为等长无条件跳转' % (ins.address, ins.mnemonic)
    return Site('B', '跳过云控 switchSIM 处理块（%s -> b %#x）'
                % (ins.mnemonic, target), ins.address, old, new, 'pristine'), None


def plan_zte(code):
    """补丁 A1 / A2：zte_mifi 的 alk_power_on_config 两轮循环钉死槽位 1。"""
    anchors = code.anchors('alk_power_on_config')
    if not anchors:
        return None, '找不到引用 "alk_power_on_config" 字符串的指令'

    a1 = []
    for a in anchors:
        win = code.window(a.address, back=12, fwd=1)
        nxt = win[-1]
        if nxt.address == a.address or nxt.size != 2:
            continue
        m = REGPAIR_RE.match(nxt.op_str.strip())
        base = base_mn(nxt)
        if base == 'mov' and m and int(m.group(2)) == 0:
            ctx = any((code.literal_str(x) or '').find('alk_sim_select') >= 0
                      for x in win[:-1])
            if ctx:
                a1.append((a, nxt, int(m.group(1))))
        elif base == 'movs' and IMM_RE.match(nxt.op_str.strip()) and \
                nxt.op_str.strip().endswith('#1'):
            a1.append((a, nxt, None))          # 已打过 A1

    if not a1:
        return None, ('锚点后未找到 "mov rD,r0"（且前文引用 alk_sim_select）结构；'
                      '新固件可能已改动该逻辑，需要人工分析')
    if len(a1) > 1:
        return None, 'alk_power_on_config 锚点出现 %d 个 A1 候选，无法唯一确定' % len(a1)

    anchor, nxt, rd = a1[0]
    o1 = code.e.v2o(nxt.address)
    old1 = bytes(code.e.d[o1:o1 + 2])
    sites = []
    if rd is None:
        sites.append(Site('A1', '配置槽位已钉死为 1', nxt.address, old1, old1, 'patched'))
    else:
        new1 = enc_movs_imm1(rd)
        chk = code.disasm_bytes(new1, nxt.address)
        if len(chk) != 1 or base_mn(chk[0]) != 'movs' or chk[0].op_str.strip() != 'r%d, #1' % rd:
            return None, 'A1 新指令回读校验失败'
        sites.append(Site('A1', '配置槽位钉死为 1（mov r%d,r0 -> movs r%d,#1）' % (rd, rd),
                          nxt.address, old1, new1, 'pristine'))

    # ---- A2：同一区域内的 cbz/cbnz（internal_card_flag 分支）----
    win = code.window(nxt.address, back=0, fwd=16)
    a2 = []
    for j, ins in enumerate(win):
        base = base_mn(ins)
        if base not in ('cbz', 'cbnz', 'b'):
            continue
        if j == 0:
            break
        prev = win[j - 1]
        m = REGPAIR_RE.match(prev.op_str.strip())
        if base_mn(prev) != 'mov' or not m or int(m.group(2)) != 0:
            break
        tgt = target_of(ins)
        if tgt is None or tgt <= ins.address:
            break
        tins = code.at(tgt)
        if tins is None or base_mn(tins) != 'movs' or not tins.op_str.strip().endswith('#1'):
            break
        # 落空路径里应有一次函数调用（原来的 map()）
        fall = win[j + 1:j + 5]
        if not any(base_mn(x) in ('bl', 'blx') for x in fall):
            break
        a2.append((ins, tgt))
        break

    if not a2:
        return sites, ('A1 已定位，但未找到 A2（cbz/cbnz + 目标 movs #1）结构；'
                       '只打 A1 可能不生效，建议人工确认')
    if len(a2) > 1:
        return sites, 'A2 出现 %d 个候选，无法唯一确定；本次不打 A2' % len(a2)

    ins, tgt = a2[0]
    o2 = code.e.v2o(ins.address)
    old2 = bytes(code.e.d[o2:o2 + ins.size])
    if base_mn(ins) == 'b':
        sites.append(Site('A2', '目标槽已恒为 1（无条件 b）', ins.address, old2, old2, 'patched'))
        return sites, None
    new2 = _branch_to_uncond(code, ins, tgt)
    if new2 is None:
        return sites, '无法把 %#x 处的 %s 编码为等长无条件跳转；本次不打 A2' % (ins.address, ins.mnemonic)
    sites.append(Site('A2', '目标槽恒为 1（%s -> b %#x）' % (ins.mnemonic, tgt),
                      ins.address, old2, new2, 'pristine'))
    return sites, None


def plan_all(elf, name):
    """按文件名分派定位器；返回 (sites, warns)。"""
    code = Code(elf)
    if name == 'iccid_check':
        sites, err = plan_iccid(code)
    elif name == 'zte_mifi':
        sites, err = plan_zte(code)
    else:
        return [], ['未知文件 %s' % name]
    if sites is None:
        return [], [err]
    if isinstance(sites, Site):
        sites = [sites]
    return sites, ([err] if err else [])


def apply_sites(elf, sites, out_path):
    """把补丁写进新文件，逐条回读校验；返回 (md5, 明细)。"""
    data = bytearray(elf.d)
    detail = []
    for s in sites:
        if s.state != 'pristine':
            detail.append((s, 'skip'))
            continue
        o = elf.v2o(s.addr)
        if o is None:
            raise RuntimeError('%s 地址 %#x 无法映射' % (s.name, s.addr))
        cur = bytes(data[o:o + len(s.old)])
        if cur != s.old:
            raise RuntimeError('%s 地址 %#x 原字节与预期不符: %s != %s'
                               % (s.name, s.addr, cur.hex(), s.old.hex()))
        data[o:o + len(s.old)] = s.new
        detail.append((s, 'applied'))
    if len(data) != len(elf.d):
        raise RuntimeError('文件大小发生变化，中止')
    open(out_path, 'wb').write(bytes(data))
    return hashlib.md5(bytes(data)).hexdigest(), detail


# --------------------------------------------------------------------------
# 设备交互
# --------------------------------------------------------------------------

def run(args, timeout=120):
    p = subprocess.run([ADB] + args, capture_output=True, timeout=timeout)
    return (p.returncode,
            p.stdout.decode('latin-1', 'replace'),
            p.stderr.decode('latin-1', 'replace'))


def sh(cmd, timeout=120):
    return run(['shell', cmd], timeout=timeout)


def adb_ok():
    rc, out, err = run(['devices'])
    if rc != 0:
        return False, 'adb 不可用: %s' % (err.strip() or out.strip())
    lines = [l for l in out.splitlines()[1:] if l.strip()]
    if not lines:
        return False, '没有连接设备'
    for l in lines:
        if l.split()[-1] == 'device':
            return True, l.strip()
    return False, '设备状态异常: %s' % lines[0].strip()


def dev_md5(path):
    rc, out, err = sh('md5sum %s' % path)
    if rc != 0 or not out.strip():
        return None
    tok = out.split()[0].strip()
    return tok if re.fullmatch(r'[0-9a-f]{32}', tok) else None


def pull(remote, local):
    rc, out, err = run(['pull', remote, local], timeout=300)
    if rc != 0 or not os.path.exists(local):
        return False, (err or out).strip()
    return True, out.strip()


def push_octal(local_path, remote_path, log=print):
    """gzip + 八进制 printf 分块上传；设备端 gunzip 展开后回读 md5。"""
    raw = open(local_path, 'rb').read()
    gz = gzip.compress(raw, 9, mtime=0)
    local_md5 = hashlib.md5(raw).hexdigest()
    gz_remote = remote_path + '.gz'
    tmp_remote = remote_path + '.new'

    sh('rm -f %s %s' % (gz_remote, tmp_remote))
    total = (len(gz) + CHUNK - 1) // CHUNK
    log('  上传 %s: %d 字节(gzip) / %d 块' % (os.path.basename(local_path), len(gz), total))
    t0 = time.time()
    for n, off in enumerate(range(0, len(gz), CHUNK), 1):
        piece = gz[off:off + CHUNK]
        octal = ''.join('\\%03o' % b for b in piece)
        cmd = "printf '%s' >> %s" % (octal, gz_remote)
        ok = False
        for attempt in range(1, MAX_RETRY + 1):
            try:
                rc, out, err = sh(cmd, timeout=120)
            except subprocess.TimeoutExpired:
                log('    第 %d 块超时（第 %d 次）' % (n, attempt))
                continue
            if rc == 0 and not err.strip():
                ok = True
                break
            log('    第 %d 块失败 rc=%d（第 %d 次）: %s'
                % (n, rc, attempt, (out + err)[:160]))
        if not ok:
            return False, '传输中断于第 %d 块' % n
        if n % 20 == 0 or n == total:
            log('    已传 %d/%d 块  %.0fs' % (n, total, time.time() - t0))

    rc, out, err = sh('gunzip -c %s > %s' % (gz_remote, tmp_remote), timeout=180)
    if rc != 0:
        return False, 'gunzip 失败: %s' % (out + err)[:200]
    got = dev_md5(tmp_remote)
    if got != local_md5:
        return False, '设备端 md5 不符: 期望 %s 实际 %s' % (local_md5, got)
    log('    设备端 md5 校验通过 %s' % got)
    return True, tmp_remote


# --------------------------------------------------------------------------
# 子命令
# --------------------------------------------------------------------------

def cmd_analyze(args, do_build=False):
    ok, info = adb_ok()
    if not ok:
        print('!! %s' % info)
        print('   设备重启后 adbd 会退出，需要先拉起：')
        print('   curl "http://192.168.0.1/reqproc/proc_post?'
              'goformId=ALK_EXC_AT_CMD1&AT_CMD1=shell%3D/bin/adbd"')
        return 2

    ver = time.strftime('%Y%m%d-%H%M%S')
    work = os.path.abspath(args.work or os.path.join('repatch_work', ver))
    os.makedirs(work, exist_ok=True)
    print('工作目录: %s' % work)

    manifest = {'time': ver, 'files': {}}
    plan = {}
    warnings = {}
    any_pristine = False
    for name, remote in DEVICE_FILES.items():
        local = os.path.join(work, name + '.bin')
        good, msg = pull(remote, local)
        if not good:
            print('!! 拉取 %s 失败: %s' % (remote, msg))
            return 1
        dmd5 = dev_md5(remote)
        lmd5 = hashlib.md5(open(local, 'rb').read()).hexdigest()
        if dmd5 != lmd5:
            print('!! %s 拉取后 md5 不一致（设备 %s / 本地 %s）' % (name, dmd5, lmd5))
            return 1
        elf = ELF(local)
        sites, warns = plan_all(elf, name)
        tag = ''
        if lmd5 == KNOWN[name]['orig']:
            tag = '  [= 已知原版]'
        elif lmd5 == KNOWN[name]['patched']:
            tag = '  [= 已知补丁版]'
        else:
            tag = '  [新版本/未知 md5]'
        fw = re.findall(rb'MF605LDW[A-Za-z0-9_\-\.]+', bytes(elf.d))
        print('\n=== %s (%s) ===' % (name, remote))
        print('  md5   : %s%s' % (lmd5, tag))
        if fw:
            print('  固件  : %s' % sorted(set(x.decode() for x in fw))[0])
        for w in warns:
            print('  !! %s' % w)
            warnings[name] = w
        for s in sites:
            print('  %-4s %-9s %#08x  %s -> %s  %s'
                  % (s.name, s.state, s.addr, s.old.hex(), s.new.hex(), s.desc))
            if s.state == 'pristine':
                any_pristine = True
        if not sites:
            print('  (未定位到任何补丁点)')
        manifest['files'][name] = {
            'remote': remote, 'local': local, 'md5': lmd5,
            'sites': [s.to_dict() for s in sites],
        }
        plan[name] = (elf, sites)

    print()
    if not any_pristine:
        print('结论: 没有需要新打的补丁点（可能已打过，或结构变化导致无法定位）。')
    else:
        print('结论: 找到待打补丁点。执行 `python repatch.py build` 生成补丁文件，')
        print('      确认无误后再 `python repatch.py install --yes`。')

    json.dump(manifest, open(os.path.join(work, 'manifest.json'), 'w'),
              ensure_ascii=False, indent=2)
    print('清单: %s' % os.path.join(work, 'manifest.json'))

    if not do_build:
        return 0

    print('\n--- 生成补丁文件 ---')
    for name in DEVICE_FILES:
        elf, sites = plan[name]
        todo = [s for s in sites if s.state == 'pristine']
        if not todo:
            print('%s: 无需修改' % name)
            continue
        if warnings.get(name) and not args.force:
            print('%s: 存在定位告警，默认不生成补丁文件：' % name)
            print('   %s' % warnings[name])
            print('   确认可以只打已定位到的补丁点，请加 --force 重新 build。')
            continue
        out = os.path.join(work, name + '.patched.bin')
        md5, detail = apply_sites(elf, sites, out)
        print('%s -> %s' % (name, out))
        for s, how in detail:
            print('   %-4s %s %#08x %s' % (s.name, how, s.addr, s.desc))
        print('   md5 = %s' % md5)
        manifest['files'][name]['patched'] = out
        manifest['files'][name]['patched_md5'] = md5
    json.dump(manifest, open(os.path.join(work, 'manifest.json'), 'w'),
              ensure_ascii=False, indent=2)

    # 记录"最近一次 build"，供 install / rollback 默认使用
    root = os.path.dirname(work)
    json.dump({'work': work, 'time': ver},
              open(os.path.join(root, 'latest.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=2)
    print('\nbuild 完成。确认无误后执行: python repatch.py install --yes')
    return 0


def resolve_work(args):
    """定位 build 产出的工作目录：--work > repatch_work/latest.json。"""
    if args.work:
        return os.path.abspath(args.work)
    latest = os.path.abspath(os.path.join('repatch_work', 'latest.json'))
    if os.path.exists(latest):
        try:
            return os.path.abspath(json.load(open(latest, encoding='utf-8'))['work'])
        except Exception:
            pass
    return os.path.abspath(os.path.join('repatch_work', 'latest'))


def cmd_install(args):
    ok, info = adb_ok()
    if not ok:
        print('!! %s' % info)
        return 2
    work = resolve_work(args)
    man = os.path.join(work, 'manifest.json')
    if not os.path.exists(man):
        print('!! 找不到 %s，请先执行 build' % man)
        return 2
    manifest = json.load(open(man, encoding='utf-8'))

    todo = []
    for name, meta in manifest['files'].items():
        if not meta.get('patched'):
            continue
        if not os.path.exists(meta['patched']):
            print('!! 补丁文件不存在: %s' % meta['patched'])
            return 2
        lmd5 = hashlib.md5(open(meta['patched'], 'rb').read()).hexdigest()
        if lmd5 != meta['patched_md5']:
            print('!! %s 补丁文件与清单 md5 不符（%s != %s），请重新 build'
                  % (name, lmd5, meta['patched_md5']))
            return 2
        todo.append((name, meta))
    if not todo:
        print('没有需要安装的补丁文件。')
        return 0

    print('=== 安装计划（不重启）===')
    stale = []
    for name, meta in todo:
        cur = dev_md5(DEVICE_FILES[name])
        print('  %-12s %s' % (name, DEVICE_FILES[name]))
        print('     build 时设备 md5 : %s' % meta['md5'])
        print('     当前设备 md5     : %s' % cur)
        print('     补丁文件 md5     : %s' % meta['patched_md5'])
        print('     备份目标         : %s/%s.%s.orig'
              % (BAK_DIR, name, (cur or 'unknown')[:8]))
        if cur != meta['md5']:
            stale.append(name)
    if stale:
        print('\n!! 以下文件在 build 之后被改动过（升级/回退/其他操作）：%s' % ', '.join(stale))
        print('   为避免打错版本，请重新执行 analyze / build。')
        return 1
    if not args.yes:
        print('\n这是写设备的操作。确认无误请加 --yes 重新执行。')
        return 0

    # 1) 备份
    print('\n--- 1. 备份设备原文件 ---')
    for name, meta in todo:
        remote = DEVICE_FILES[name]
        cur = dev_md5(remote)
        bak = '%s/%s.%s.orig' % (BAK_DIR, name, (cur or 'unknown')[:8])
        rc, out, err = sh('mkdir -p %s && cp %s %s' % (BAK_DIR, remote, bak))
        if rc != 0:
            print('!! 备份 %s 失败: %s' % (name, (out + err)[:200]))
            return 1
        if dev_md5(bak) != cur:
            print('!! 备份 %s md5 校验失败，中止' % name)
            return 1
        print('  %s -> %s  (md5 %s)' % (remote, bak, cur))
        meta['backup'] = bak

    # 2) 上传
    print('\n--- 2. 上传补丁文件 ---')
    staged = {}
    for name, meta in todo:
        good, msg = push_octal(meta['patched'], '%s/%s' % (TMP_DIR, name))
        if not good:
            print('!! %s 上传失败: %s' % (name, msg))
            return 1
        staged[name] = msg

    # 3) 覆盖
    print('\n--- 3. 覆盖并校验 ---')
    rc, out, err = sh('mount -o remount,rw /')
    print('  remount: rc=%d %s' % (rc, (out + err).strip()[:120]))
    for name, meta in todo:
        remote = DEVICE_FILES[name]
        src = staged[name]
        rc, out, err = sh('cp %s %s && chmod 755 %s && sync' % (src, remote, remote))
        if rc != 0:
            print('!! 覆盖 %s 失败: %s' % (name, (out + err)[:200]))
            return 1
        got = dev_md5(remote)
        if got != meta['patched_md5']:
            print('!! %s 覆盖后 md5 不符（期望 %s 实际 %s）'
                  % (name, meta['patched_md5'], got))
            print('   可执行 rollback 恢复：%s' % meta.get('backup'))
            return 1
        print('  %s  md5 %s  OK' % (remote, got))
        sh('rm -f %s %s.gz' % (src, src))

    json.dump(manifest, open(man, 'w', encoding='utf-8'),
              ensure_ascii=False, indent=2)
    print('\n安装完成，尚未重启。确认后执行: python repatch.py reboot')
    return 0


def cmd_reboot(args):
    ok, info = adb_ok()
    if not ok:
        print('!! %s' % info)
        return 2
    if not args.yes:
        print('将执行设备重启（会断网约 1 分钟）。确认请加 --yes。')
        return 0
    rc, out, err = sh('sync && reboot', timeout=30)
    print('reboot 已下发 (rc=%d) %s' % (rc, (out + err).strip()[:120]))
    print('重启后 adbd 会退出，重新拉起：')
    print('  curl "http://192.168.0.1/reqproc/proc_post?'
          'goformId=ALK_EXC_AT_CMD1&AT_CMD1=shell%3D/bin/adbd"')
    print('然后验证：')
    print('  curl "http://192.168.0.1/reqproc/proc_get?cmd=alk_sim_current,cardType,'
          'ziccid,creg_stat,pdp_status,ppp_status&multi_data=1"')
    print('  期望 alk_sim_current=1、cardType=1、ziccid=实体卡 ICCID、ppp_connected')
    return 0


def cmd_rollback(args):
    ok, info = adb_ok()
    if not ok:
        print('!! %s' % info)
        return 2

    picks = {}
    for item in (args.pick or []):
        if '=' not in item:
            print('!! --pick 格式应为 name=设备路径，例如 iccid_check=/mnt/userdata/bak/iccid_check.orig')
            return 2
        k, v = item.split('=', 1)
        picks[k.strip()] = v.strip()

    # 1) 优先用最近一次 install 记录的备份（内容与当前固件匹配，最安全）
    work = resolve_work(args)
    man = os.path.join(work, 'manifest.json')
    recorded = {}
    if os.path.exists(man):
        try:
            for name, meta in json.load(open(man, encoding='utf-8'))['files'].items():
                if meta.get('backup'):
                    recorded[name] = meta['backup']
        except Exception:
            pass

    rc, out, err = sh('ls %s' % BAK_DIR)
    listing = []
    for x in out.split():
        x = x.strip()
        if not x:
            continue
        listing.append(x if x.startswith('/') else '%s/%s' % (BAK_DIR, x))
    print('设备备份目录 %s:' % BAK_DIR)
    for x in listing:
        print('  %s' % x)

    plan = {}
    ambiguous = []
    for name, remote in DEVICE_FILES.items():
        if name in picks:
            plan[name] = picks[name]
            continue
        if name in recorded:
            plan[name] = recorded[name]
            continue
        cands = [x for x in listing
                 if os.path.basename(x).startswith(name + '.') and x.endswith('.orig')]
        if len(cands) == 1:
            plan[name] = cands[0]
        elif len(cands) > 1:
            ambiguous.append((name, cands))
        else:
            print('!! %s 没有可用备份' % name)

    if ambiguous:
        print('\n!! 以下文件有多个备份，无法自动选择（升级前的 .orig 可能与当前固件不匹配）：')
        for name, cands in ambiguous:
            print('   %s: %s' % (name, ', '.join(cands)))
        print('   请用 --pick name=路径 明确指定，例如：')
        print('   python repatch.py rollback --yes --pick %s=%s'
              % (ambiguous[0][0], ambiguous[0][1][-1]))
        return 1

    print('\n=== 恢复计划 ===')
    for name, remote in DEVICE_FILES.items():
        if name not in plan:
            continue
        bak = plan[name]
        print('  %s' % remote)
        print('     当前 md5 : %s' % dev_md5(remote))
        print('     备份     : %s  (md5 %s)' % (bak, dev_md5(bak)))
        if name not in recorded and name not in picks:
            print('     注意: 该备份不是最近一次 install 记录的，'
                  '若期间升级过固件，它可能属于旧版本')
    if not plan:
        print('没有可恢复的备份。')
        return 1
    if not args.yes:
        print('\n将用上述备份覆盖设备文件。确认请加 --yes。')
        return 0

    sh('mount -o remount,rw /')
    for name, remote in DEVICE_FILES.items():
        if name not in plan:
            continue
        bak = plan[name]
        rc, out, err = sh('cp %s %s && chmod 755 %s && sync' % (bak, remote, remote))
        if rc != 0:
            print('!! 恢复 %s 失败: %s' % (name, (out + err)[:200]))
            return 1
        print('  %s <- %s  md5 %s' % (remote, bak, dev_md5(remote)))
    print('已恢复，重启后生效: python repatch.py reboot --yes')
    return 0


def cmd_selftest(args):
    d = os.path.abspath(args.dir)
    pairs = [
        ('iccid_check', ['iccid_check.bin'], 'iccid_check.patched.bin'),
        ('zte_mifi', ['zte_mifi.bin'], 'zte_mifi.patched.bin'),
    ]
    fail = 0
    for name, origs, patched in pairs:
        for orig in origs:
            po = os.path.join(d, orig)
            pp = os.path.join(d, patched)
            if not os.path.exists(po):
                print('跳过（缺少 %s）' % po)
                continue
            elf = ELF(po)
            got, warns = plan_all(elf, name)
            for w in warns:
                print('  warn %s' % w)
            print('=== %s (%s) ===' % (name, orig))
            for s in got:
                print('  %-4s %-9s %#08x %s -> %s  %s'
                      % (s.name, s.state, s.addr, s.old.hex(), s.new.hex(), s.desc))
            if not got:
                print('  !! 未定位到补丁点')
                fail += 1
                continue
            out = os.path.join(d, '_selftest_%s' % orig)
            md5, detail = apply_sites(elf, got, out)
            print('  生成 md5 = %s' % md5)
            if os.path.exists(pp):
                want = hashlib.md5(open(pp, 'rb').read()).hexdigest()
                same = '一致' if want == md5 else '不一致'
                print('  与已知补丁版 %s 对比: %s (%s)' % (patched, same, want))
                if want != md5:
                    fail += 1
            os.remove(out)
            # 已补丁版应被识别为 patched
            if os.path.exists(pp):
                elf2 = ELF(pp)
                sites2, _ = plan_all(elf2, name)
                states = [(s.name, s.state) for s in sites2]
                print('  补丁版识别: %s' % states)
                if not sites2 or any(st != 'patched' for _, st in states):
                    print('  !! 补丁版未被识别为 patched')
                    fail += 1
    print('\nselftest %s' % ('失败' if fail else '通过'))
    return 1 if fail else 0


def main():
    ap = argparse.ArgumentParser(description='MA256 升级后重打补丁')
    ap.add_argument('cmd', choices=['analyze', 'build', 'install', 'reboot',
                                    'rollback', 'selftest'])
    ap.add_argument('--work', help='工作目录（install 用 build 生成的目录）')
    ap.add_argument('--dir', default='.', help='selftest 用的本地目录')
    ap.add_argument('--yes', action='store_true', help='确认执行写设备/重启操作')
    ap.add_argument('--pick', action='append',
                    help='rollback 时明确指定备份，格式 name=设备路径，可重复')
    ap.add_argument('--force', action='store_true',
                    help='build 时忽略定位告警，仍生成已定位到的补丁点')
    args = ap.parse_args()

    if args.cmd == 'analyze':
        return cmd_analyze(args, do_build=False)
    if args.cmd == 'build':
        return cmd_analyze(args, do_build=True)
    if args.cmd == 'install':
        return cmd_install(args)
    if args.cmd == 'reboot':
        return cmd_reboot(args)
    if args.cmd == 'rollback':
        return cmd_rollback(args)
    if args.cmd == 'selftest':
        return cmd_selftest(args)
    return 2


if __name__ == '__main__':
    sys.exit(main())
