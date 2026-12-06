#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tcc_tool_zh.py — 在 nvlddmkm.sys 中定位并修补 TCC 支持校验点

与 tools/tcc_tool.py 逻辑完全相同，仅面向用户的输出为中文。

用途:
    让消费级 GeForce 显卡被驱动识别为"支持 TCC 的设备"，从而允许
    `nvidia-smi -dm 1` 切换到 TCC 驱动模型。

原理:
    驱动内 isTeslaComputeDevice(deviceId) 会查一张专业卡白名单，
    返回值被写入注册表 TCCSupported，nvidia-smi 据此决定是否允许切 TCC。
    本工具做两处修改：
      (1) 让该函数恒返回 TRUE
      (2) 让驱动在设备启动时直接把 TCCSupported 写成 1

用法:
    python tcc_tool_zh.py <原始 nvlddmkm.sys> [输出文件] [--apply] [-v]

    # 只定位，不写文件（推荐先跑这个）
    python tcc_tool_zh.py nvlddmkm.sys

    # 生成补丁文件
    python tcc_tool_zh.py nvlddmkm.sys nvlddmkm_patched.sys --apply

依赖:
    仅标准库。(-v 需要 capstone，可选)

注意:
    偏移量随驱动版本变化，每次升级驱动都必须重新定位。
    模式仅适用于 x64 驱动。
"""

import struct
import sys
import os
import re
import hashlib
import argparse

# ---------------------------------------------------------------- PE 解析

def parse_sections(data):
    if data[:2] != b'MZ':
        raise ValueError("不是有效的 PE 文件 (缺少 MZ)")
    e = struct.unpack_from('<I', data, 0x3C)[0]
    if data[e:e+4] != b'PE\0\0':
        raise ValueError("不是有效的 PE 文件 (缺少 PE 签名)")
    coff = e + 4
    nsec = struct.unpack_from('<H', data, coff + 2)[0]
    optsz = struct.unpack_from('<H', data, coff + 16)[0]
    st = coff + 20 + optsz
    secs = []
    for i in range(nsec):
        o = st + i * 40
        name = data[o:o+8].rstrip(b'\0').decode('latin-1', 'replace')
        vs, va, rs, rp = struct.unpack_from('<IIII', data, o + 8)
        secs.append((name, va, vs, rp, rs))
    return secs


def make_converters(secs):
    def o2r(o):
        for _n, va, _vs, rp, rs in secs:
            if rp <= o < rp + rs:
                return va + (o - rp)
        return None

    def r2o(r):
        for _n, va, _vs, rp, rs in secs:
            if va <= r < va + rs:
                return rp + (r - va)
        return None

    return o2r, r2o


def section_of(secs, rva):
    for n, va, _vs, _rp, rs in secs:
        if va <= rva < va + rs:
            return n
    return '?'

# ---------------------------------------------------------------- 发现

# isTeslaComputeDevice 的循环尾部 + "返回 false" 路径
#   FF C1                  inc ecx
#   48 83 C0 10            add rax, 0x10
#   81 F9 xx xx xx xx      cmp ecx, <白名单条目数>
#   72 xx                  jb  <循环开始>
#   32 C0                  xor al, al        <-- 要改成 mov al,1
GATE_PATTERNS = [
    (b'\xFF\xC1\x48\x83\xC0\x10\x81\xF9....\x72\xED\x32\xC0', 'tier1 完整签名'),
    (b'\xFF\xC1\x48\x83\xC0\x10\x81\xF9....\x72.\x32\xC0',    'tier2 跳转位移放宽'),
    (b'\x81\xF9....\x72.\x32\xC0',                            'tier3 仅比较+跳转'),
]

# 写入 TCCSupported 之前对 sil 的初始化
SIL_INIT_PATTERNS = [
    (b'\x40\x32\xF6', 'xor sil, sil (带 REX)'),
    (b'\x32\xF6',     'xor sil, sil (无 REX)'),
]


def find_gate(data):
    """返回 [(文件偏移, 说明)], 指向 `32 C0` 两个字节。用正则做通配匹配。"""
    for pat, label in GATE_PATTERNS:
        out = []
        for m in re.finditer(pat, data, re.S):
            end = m.end()
            if data[end-2:end] != b'\x32\xC0':
                continue
            nxt = data[end:end + 7]
            sanity = ('add rsp' if nxt.startswith(b'\x48\x81\xC4')
                      else 'ret' if nxt[:1] in (b'\xC3', b'\x5D')
                      else 'other')
            out.append((end - 2, f'{label}, 后接 {sanity}'))
        if out:
            return out, label
    return [], None


def find_tcc_string(data):
    """返回 [文件偏移]，UTF-16LE 的 'TCCSupported'。"""
    needle = 'TCCSupported'.encode('utf-16-le')
    offs, start = [], 0
    while True:
        i = data.find(needle, start)
        if i < 0:
            break
        offs.append(i)
        start = i + 1
    return offs


def find_rip_refs(data, target_rva, sects):
    """扫描 `48/4C 8D modrm(rip) disp32`，返回引用 target_rva 的文件偏移。"""
    o2r, _ = make_converters(sects)
    refs = []
    for i in range(0, len(data) - 7):
        if data[i] not in (0x48, 0x4C):
            continue
        if data[i+1] != 0x8D:
            continue
        if (data[i+2] & 0xC7) != 0x05:
            continue
        rva = o2r(i)
        if rva is None:
            continue
        disp = struct.unpack_from('<i', data, i + 3)[0]
        if rva + 7 + disp == target_rva:
            refs.append(i)
    return refs


def find_sil_init(data, ref_file_off, window=0x400):
    """在字符串引用点之前 window 字节内，找最后的 sil 初始化。"""
    lo = max(0, ref_file_off - window)
    seg = data[lo:ref_file_off]
    best = None
    for pat, label in SIL_INIT_PATTERNS:
        j = seg.rfind(pat)
        if j >= 0:
            best = (lo + j, pat, label)
            break
    return best

# ---------------------------------------------------------------- 工具

def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for c in iter(lambda: f.read(1 << 20), b''):
            h.update(c)
    return h.hexdigest()


def verbose_disasm(data, off, sects, n=12):
    try:
        from capstone import Cs, CS_ARCH_X86, CS_MODE_64
    except ImportError:
        print("      (未安装 capstone，跳过反汇编)")
        return
    _, r2o = make_converters(sects)
    rva = None
    for _name, va, _vs, rp, rs in sects:
        if rp <= off < rp + rs:
            rva = va + (off - rp)
    if rva is None:
        return
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    for ins in md.disasm(data[off:off + 48], rva):
        print(f"      0x{ins.address:08X}  {ins.bytes.hex():<16} {ins.mnemonic:<7} {ins.op_str}")
        n -= 1
        if n <= 0:
            break

# ---------------------------------------------------------------- 主流程

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('source', help='原始 nvlddmkm.sys')
    ap.add_argument('output', nargs='?', help='输出补丁文件 (--apply 时必填)')
    ap.add_argument('--apply', action='store_true', help='写入补丁文件')
    ap.add_argument('-v', '--verbose', action='store_true', help='反汇编补丁点')
    args = ap.parse_args()

    try:
        data = open(args.source, 'rb').read()
        sects = parse_sections(data)
    except OSError as e:
        print(f"!! 无法读取 {args.source}: {e}")
        return 3
    except ValueError as e:
        print(f"!! {e}")
        return 3
    o2r, r2o = make_converters(sects)

    print(f"文件    : {args.source}")
    print(f"大小    : {len(data):,} 字节")
    print(f"SHA-256 : {sha256(args.source)}")
    print()

    # ---- 闸门 (patch 1)
    gates, tier = find_gate(data)
    print(f"[1] isTeslaComputeDevice 返回 false 处 : 命中 {len(gates)} 处 ({tier})")
    if not gates:
        print("    !! 未找到。该驱动版本的模式可能已改变，需要人工定位。")
        return 2
    if len(gates) > 1:
        print("    !! 多处命中，请人工确认应改哪一处：")
    for off, note in gates:
        print(f"    文件偏移 0x{off:X}  (rva 0x{o2r(off):X}, 节 {section_of(sects, o2r(off))})  {note}")
        if args.verbose:
            print("      修改后应为:")
    patch1_off = gates[0][0]

    # ---- TCCSupported 写入点 (patch 2)
    print()
    strs = find_tcc_string(data)
    print(f"[2] UTF-16 'TCCSupported' 字符串 : {len(strs)} 处")
    sil_hit = None
    for s in strs:
        srva = o2r(s)
        print(f"    字符串 rva 0x{srva:X} (节 {section_of(sects, srva)})")
        refs = find_rip_refs(data, srva, sects)
        print(f"      被 RIP-relative 引用 {len(refs)} 次")
        for r in refs:
            cand = find_sil_init(data, r)
            tag = ''
            if cand:
                tag = f"  -> 之前有 {cand[2]} @ 0x{cand[0]:X}"
                if sil_hit is None:
                    sil_hit = cand
            print(f"        引用 0x{r:X} (rva 0x{o2r(r):X}){tag}")

    if sil_hit is None:
        print("    !! 未找到 sil 初始化点，只能应用 patch 1（可能不足以生效）。")
        patch2_off = None
    else:
        patch2_off = sil_hit[0]
        print(f"    patch 2 目标: 文件偏移 0x{patch2_off:X}")

    # ---- 应用
    print()
    buf = bytearray(data)
    changes = []

    exp1 = b'\x32\xC0'
    if bytes(buf[patch1_off:patch1_off+2]) != exp1:
        print("!! patch1 位置字节不符，已中止")
        return 3
    buf[patch1_off:patch1_off+2] = b'\xB0\x01'
    changes.append((patch1_off, exp1, b'\xB0\x01', 'xor al,al -> mov al,1'))

    if patch2_off is not None:
        pat, rep = sil_hit[1], sil_hit[1].replace(b'\x32\xF6', b'\xB6\x01')
        # 40 32 F6 -> 40 B6 01 ;  32 F6 -> B6 01
        if bytes(buf[patch2_off:patch2_off+len(pat)]) != pat:
            print("!! patch2 位置字节不符，已中止")
            return 3
        buf[patch2_off:patch2_off+len(pat)] = rep
        changes.append((patch2_off, pat, rep, 'xor sil,sil -> mov sil,1'))

    print("将要修改:")
    for off, a, b, desc in changes:
        print(f"  0x{off:X}: {a.hex(' ').upper()}  ->  {b.hex(' ').upper()}   ({desc})")

    if args.verbose:
        for off, _a, _b, _d in changes:
            print(f"\n  -- 0x{off:X} 修改后 --")
            verbose_disasm(bytes(buf), off, sects)

    if not args.apply:
        print("\n(未加 --apply，未写入文件)")
        return 0

    if not args.output:
        print("!! --apply 需要指定输出文件")
        return 3

    open(args.output, 'wb').write(bytes(buf))
    print(f"\n已写入: {args.output}")
    print(f"SHA-256: {sha256(args.output)}")

    diffs = [i for i in range(len(data)) if data[i] != buf[i]]
    expected = sorted(off + i for off, a, _b, _d in changes
                      for i in range(len(a)) if a[i] != _b[i])
    print(f"变更字节数: {len(diffs)} (期望 {len(expected)})")
    if sorted(diffs) != expected:
        print("!! 出现了预期之外的修改，请勿使用该文件")
        return 4
    print("校验通过：只有预期的字节被修改")
    return 0


if __name__ == '__main__':
    sys.exit(main())
