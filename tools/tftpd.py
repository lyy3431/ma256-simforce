#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""极简 TFTP 服务端（只读），用于把补丁后的二进制传给 MA256 设备。"""
import os
import socket
import struct
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
BLOCK = 512
PORT = 69

RRQ, WRQ, DATA, ACK, ERROR = 1, 2, 3, 4, 5


def serve_file(remote_name, addr, sock):
    path = os.path.join(ROOT, os.path.basename(remote_name))
    if not os.path.isfile(path):
        print('[!] 文件不存在: %s' % path, flush=True)
        sock.sendto(struct.pack('>HH', ERROR, 1) + b'File not found\x00', addr)
        return
    data = open(path, 'rb').read()
    total = len(data)
    print('[+] 传输 %s (%d 字节) -> %s' % (os.path.basename(path), total, addr), flush=True)
    # 协商一个新的临时端口
    tsock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    tsock.settimeout(10.0)
    blk = 1
    off = 0
    while True:
        chunk = data[off:off + BLOCK]
        pkt = struct.pack('>HH', DATA, blk) + chunk
        for attempt in range(5):
            tsock.sendto(pkt, addr)
            try:
                rx, raddr = tsock.recvfrom(1024)
                op, rblk = struct.unpack_from('>HH', rx, 0)
                if op == ACK and rblk == blk:
                    break
                if op == ERROR:
                    print('[!] 客户端报错: %r' % rx[4:], flush=True)
                    tsock.close()
                    return
            except socket.timeout:
                print('    重传 block %d (第 %d 次)' % (blk, attempt + 1), flush=True)
        else:
            print('[!] block %d 无应答，放弃' % blk, flush=True)
            tsock.close()
            return
        off += len(chunk)
        if len(chunk) < BLOCK:
            break
        blk = (blk + 1) & 0xFFFF
    print('[+] 完成 %s' % os.path.basename(path), flush=True)
    tsock.close()


def main():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(('0.0.0.0', PORT))
    print('TFTP 服务端已启动，根目录 %s，端口 %d' % (ROOT, PORT), flush=True)
    while True:
        try:
            rx, addr = sock.recvfrom(2048)
        except KeyboardInterrupt:
            break
        op = struct.unpack_from('>H', rx, 0)[0]
        if op == RRQ:
            parts = rx[2:].split(b'\x00')
            name = parts[0].decode('latin-1')
            mode = parts[1].decode('latin-1') if len(parts) > 1 else 'octet'
            print('[<] RRQ %s mode=%s from %s' % (name, mode, addr), flush=True)
            serve_file(name, addr, sock)
        elif op == WRQ:
            print('[!] 拒绝 WRQ（只读服务端）', flush=True)
            sock.sendto(struct.pack('>HH', ERROR, 2) + b'Read only\x00', addr)
        else:
            print('[?] 未知 opcode %d' % op, flush=True)


if __name__ == '__main__':
    main()
