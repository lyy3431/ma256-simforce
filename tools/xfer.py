#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把本地文件通过 adb shell 的 printf 八进制分块写到设备上。
设备没有 dd/tail/cut(二进制安全)/nc/wget，adb push 与 stdin 重定向均不可用，
这是唯一免权限、免驱动的二进制传输通道。

用法:
    python xfer.py <本地文件> <设备目标路径> [每块字节数]
"""
import subprocess
import sys
import os
import hashlib
import time

ADB = 'adb'
DEFAULT_CHUNK = 3072          # 每块数据字节数 -> 约 12KB 命令行
MAX_RETRY = 3


def sh(cmd, timeout=60):
    p = subprocess.run([ADB, 'shell', cmd], capture_output=True, timeout=timeout)
    return p.returncode, p.stdout.decode('latin-1'), p.stderr.decode('latin-1')


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    src = sys.argv[1]
    dst = sys.argv[2]
    chunk = int(sys.argv[3]) if len(sys.argv) > 3 else DEFAULT_CHUNK

    data = open(src, 'rb').read()
    local_md5 = hashlib.md5(data).hexdigest()
    print('本地: %s  %d 字节  md5=%s' % (src, len(data), local_md5))
    print('目标: %s  每块 %d 字节  共 %d 块' % (dst, chunk, (len(data) + chunk - 1) // chunk))

    # 先清空目标
    rc, out, err = sh('rm -f %s' % dst)
    if rc != 0:
        print('!! rm 失败: %s%s' % (out, err))
        return 1

    t0 = time.time()
    n = 0
    for off in range(0, len(data), chunk):
        piece = data[off:off + chunk]
        octal = ''.join('\\%03o' % b for b in piece)
        cmd = "printf '%s' >> %s" % (octal, dst)
        ok = False
        for attempt in range(1, MAX_RETRY + 1):
            try:
                rc, out, err = sh(cmd, timeout=90)
            except subprocess.TimeoutExpired:
                print('  !! 第 %d 块超时 (第 %d 次)' % (n + 1, attempt), flush=True)
                continue
            if rc == 0 and not err.strip():
                ok = True
                break
            print('  !! 第 %d 块失败 rc=%d (第 %d 次): %s%s'
                  % (n + 1, rc, attempt, out[:200], err[:200]), flush=True)
        if not ok:
            print('!! 传输中断于第 %d 块' % (n + 1))
            return 1
        n += 1
        if n % 10 == 0 or n == (len(data) + chunk - 1) // chunk:
            el = time.time() - t0
            print('  已传 %d/%d 块  %.1fs' % (n, (len(data) + chunk - 1) // chunk, el), flush=True)

    # 校验
    rc, out, err = sh('md5sum %s' % dst)
    print('设备 md5: %s' % out.strip())
    if local_md5 in out:
        print('[OK] 校验通过')
        return 0
    print('[!!] 校验失败，期望 %s' % local_md5)
    return 1


if __name__ == '__main__':
    sys.exit(main())
