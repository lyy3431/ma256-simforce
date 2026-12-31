#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MA256 切卡补丁
目标：让设备固定使用物理 SIM 卡槽（slot 1 / AT+ZCARDSWITCH=0）

补丁 B (iccid_check)：屏蔽云控下发的 switchSIM
  0xaca6  beq  #0xad36  (0xd046)  ->  b  #0xad36  (0xe046)
  效果：switchSIM 处理块被无条件跳过，sub_a180 永不从 iccid_check 被调用

补丁 A1 (zte_mifi)：把"配置槽位"钉死为 1
  0x6a496 mov  r5, r0     (0x4605)  ->  movs r5, #1  (0x2501)
  效果：alk_power_on_config 里 r5 不再取 atoi(alk_sim_select)，恒为 1，
        第二轮循环的 mov r4, r5 回退也收敛到 1

补丁 A2 (zte_mifi)：让目标槽 r4 恒为 1
  0x6a4aa cbnz r0, #0x6a4b8 (0xb928) -> b #0x6a4b8 (0xe005)
  效果：不再依赖 internal_card_flag 的运行时值
"""
import struct
import sys
import shutil
import os

PATCHES = {
    'iccid_check.bin': [
        # (vaddr, 期望原半字, 新半字, 说明)
        (0xaca6, 0xd046, 0xe046, 'B: beq -> b  跳过 switchSIM'),
    ],
    'zte_mifi.bin': [
        (0x6a496, 0x4605, 0x2501, 'A1: mov r5,r0 -> movs r5,#1'),
        (0x6a4aa, 0xb928, 0xe005, 'A2: cbnz -> b  r4 恒为 1'),
    ],
}


def load_elf(path):
    d = bytearray(open(path, 'rb').read())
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

    named = {nm(s[0]): s for s in secs}

    def v2o(v):
        for s in secs:
            if s[2] & 0x2:  # SHF_ALLOC
                a, off, size = s[3], s[4], s[5]
                if a <= v < a + size:
                    return off + (v - a)
        return None

    return d, v2o


def main():
    ok = True
    for fname, plist in PATCHES.items():
        if not os.path.exists(fname):
            print('!! 缺少 %s' % fname)
            ok = False
            continue
        d, v2o = load_elf(fname)
        out = fname.replace('.bin', '.patched.bin')
        shutil.copyfile(fname, out)
        d2 = bytearray(open(out, 'rb').read())
        print('=== %s -> %s ===' % (fname, out))
        for va, old, new, desc in plist:
            o = v2o(va)
            if o is None:
                print('  !! %#x 无法映射到文件偏移' % va)
                ok = False
                continue
            cur = struct.unpack_from('<H', d2, o)[0]
            if cur != old:
                print('  !! %#x 原值不符: 期望 %#06x 实际 %#06x  (%s)' % (va, old, cur, desc))
                ok = False
                continue
            struct.pack_into('<H', d2, o, new)
            print('  OK %#08x  %#06x -> %#06x   %s' % (va, old, new, desc))
        open(out, 'wb').write(bytes(d2))
        print('  写入 %s (%d 字节)' % (out, len(d2)))
        print()
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
