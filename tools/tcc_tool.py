#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tcc_tool.py — Locate and patch the TCC capability check inside nvlddmkm.sys

Purpose:
    Make a consumer GeForce GPU be reported by the driver as a "TCC-capable
    device", so that `nvidia-smi -dm 1` is allowed to switch it to the TCC
    driver model.

How it works:
    The driver's isTeslaComputeDevice(deviceId) walks a whitelist of
    professional cards and returns true on a match. That return value is
    written to the registry value TCCSupported, and nvidia-smi uses it to
    decide whether a switch to TCC is permitted. This tool applies two edits:
      (1) force that function to always return TRUE
      (2) make the driver write TCCSupported = 1 at device start

Usage:
    python tcc_tool.py <original nvlddmkm.sys> [output file] [--apply] [-v]

    # locate only, write nothing (recommended first step)
    python tcc_tool.py nvlddmkm.sys

    # produce the patched file
    python tcc_tool.py nvlddmkm.sys nvlddmkm_patched.sys --apply

Dependencies:
    Standard library only. (-v needs capstone, optional)

Notes:
    Offsets change with every driver version; re-locate after each upgrade.
    The signatures only apply to x64 drivers.
"""

import struct
import sys
import os
import re
import hashlib
import argparse

# ---------------------------------------------------------------- PE parsing

def parse_sections(data):
    if data[:2] != b'MZ':
        raise ValueError("not a valid PE file (missing MZ)")
    e = struct.unpack_from('<I', data, 0x3C)[0]
    if data[e:e+4] != b'PE\0\0':
        raise ValueError("not a valid PE file (missing PE signature)")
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

# ---------------------------------------------------------------- discovery

# Tail of the isTeslaComputeDevice loop plus its "return false" path:
#   FF C1                  inc ecx
#   48 83 C0 10            add rax, 0x10
#   81 F9 xx xx xx xx      cmp ecx, <whitelist entry count>
#   72 xx                  jb  <loop start>
#   32 C0                  xor al, al        <-- change this to mov al,1
GATE_PATTERNS = [
    (b'\xFF\xC1\x48\x83\xC0\x10\x81\xF9....\x72\xED\x32\xC0', 'tier1 exact signature'),
    (b'\xFF\xC1\x48\x83\xC0\x10\x81\xF9....\x72.\x32\xC0',    'tier2 relaxed jump displacement'),
    (b'\x81\xF9....\x72.\x32\xC0',                            'tier3 compare+jump only'),
]

# Initialisation of sil before TCCSupported is written
SIL_INIT_PATTERNS = [
    (b'\x40\x32\xF6', 'xor sil, sil (with REX)'),
    (b'\x32\xF6',     'xor sil, sil (no REX)'),
]


def find_gate(data):
    """Return [(file offset, note)] pointing at the two bytes `32 C0`."""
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
            out.append((end - 2, f'{label}, followed by {sanity}'))
        if out:
            return out, label
    return [], None


def find_tcc_string(data):
    """Return [file offset] of every UTF-16LE 'TCCSupported'."""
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
    """Scan for `48/4C 8D modrm(rip) disp32` referencing target_rva."""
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
    """Find the last sil init within `window` bytes before the string reference."""
    lo = max(0, ref_file_off - window)
    seg = data[lo:ref_file_off]
    best = None
    for pat, label in SIL_INIT_PATTERNS:
        j = seg.rfind(pat)
        if j >= 0:
            best = (lo + j, pat, label)
            break
    return best

# ---------------------------------------------------------------- utilities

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
        print("      (capstone not installed, skipping disassembly)")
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

# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('source', help='original nvlddmkm.sys')
    ap.add_argument('output', nargs='?', help='output patched file (required with --apply)')
    ap.add_argument('--apply', action='store_true', help='write the patched file')
    ap.add_argument('-v', '--verbose', action='store_true', help='disassemble the patch sites')
    args = ap.parse_args()

    try:
        data = open(args.source, 'rb').read()
        sects = parse_sections(data)
    except OSError as e:
        print(f"!! cannot read {args.source}: {e}")
        return 3
    except ValueError as e:
        print(f"!! {e}")
        return 3
    o2r, r2o = make_converters(sects)

    print(f"file    : {args.source}")
    print(f"size    : {len(data):,} bytes")
    print(f"SHA-256 : {sha256(args.source)}")
    print()

    # ---- gate (patch 1)
    gates, tier = find_gate(data)
    print(f"[1] isTeslaComputeDevice return-false site : {len(gates)} hit(s) ({tier})")
    if not gates:
        print("    !! Not found. The pattern changed in this driver version; manual work needed.")
        return 2
    if len(gates) > 1:
        print("    !! Multiple hits, confirm manually which one to patch:")
    for off, note in gates:
        print(f"    file offset 0x{off:X}  (rva 0x{o2r(off):X}, section {section_of(sects, o2r(off))})  {note}")
    patch1_off = gates[0][0]

    # ---- TCCSupported write site (patch 2)
    print()
    strs = find_tcc_string(data)
    print(f"[2] UTF-16 'TCCSupported' string : {len(strs)} hit(s)")
    sil_hit = None
    for s in strs:
        srva = o2r(s)
        print(f"    string rva 0x{srva:X} (section {section_of(sects, srva)})")
        refs = find_rip_refs(data, srva, sects)
        print(f"      RIP-relative references: {len(refs)}")
        for r in refs:
            cand = find_sil_init(data, r)
            tag = ''
            if cand:
                tag = f"  -> preceded by {cand[2]} @ 0x{cand[0]:X}"
                if sil_hit is None:
                    sil_hit = cand
            print(f"        ref 0x{r:X} (rva 0x{o2r(r):X}){tag}")

    if sil_hit is None:
        print("    !! No sil initialisation found; only patch 1 can be applied (likely insufficient).")
        patch2_off = None
    else:
        patch2_off = sil_hit[0]
        print(f"    patch 2 target: file offset 0x{patch2_off:X}")

    # ---- apply
    print()
    buf = bytearray(data)
    changes = []

    exp1 = b'\x32\xC0'
    if bytes(buf[patch1_off:patch1_off+2]) != exp1:
        print("!! patch1 bytes do not match, aborted")
        return 3
    buf[patch1_off:patch1_off+2] = b'\xB0\x01'
    changes.append((patch1_off, exp1, b'\xB0\x01', 'xor al,al -> mov al,1'))

    if patch2_off is not None:
        pat, rep = sil_hit[1], sil_hit[1].replace(b'\x32\xF6', b'\xB6\x01')
        # 40 32 F6 -> 40 B6 01 ;  32 F6 -> B6 01
        if bytes(buf[patch2_off:patch2_off+len(pat)]) != pat:
            print("!! patch2 bytes do not match, aborted")
            return 3
        buf[patch2_off:patch2_off+len(pat)] = rep
        changes.append((patch2_off, pat, rep, 'xor sil,sil -> mov sil,1'))

    print("Intent to change:")
    for off, a, b, desc in changes:
        print(f"  0x{off:X}: {a.hex(' ').upper()}  ->  {b.hex(' ').upper()}   ({desc})")

    if args.verbose:
        for off, _a, _b, _d in changes:
            print(f"\n  -- after patch @ 0x{off:X} --")
            verbose_disasm(bytes(buf), off, sects)

    if not args.apply:
        print("\n(no --apply given, nothing written)")
        return 0

    if not args.output:
        print("!! --apply requires an output file")
        return 3

    open(args.output, 'wb').write(bytes(buf))
    print(f"\nwritten: {args.output}")
    print(f"SHA-256: {sha256(args.output)}")

    diffs = [i for i in range(len(data)) if data[i] != buf[i]]
    expected = sorted(off + i for off, a, _b, _d in changes
                      for i in range(len(a)) if a[i] != _b[i])
    print(f"bytes changed: {len(diffs)} (expected {len(expected)})")
    if sorted(diffs) != expected:
        print("!! Unexpected modifications detected - DO NOT USE this file")
        return 4
    print("OK: only the intended bytes were modified")
    return 0


if __name__ == '__main__':
    sys.exit(main())
