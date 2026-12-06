#!/usr/bin/env python3
"""Tests for tools/tcc_tool.py using a synthetic PE fixture.

The fixture mimics the relevant parts of nvlddmkm.sys: the tail of the
isTeslaComputeDevice whitelist loop, the `xor sil, sil` initialisation before
the TCCSupported write, and the UTF-16 string with one RIP-relative reference.
It does not contain any NVIDIA code.
"""

import pathlib
import struct
import subprocess
import sys
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]
TOOL = REPO / "tools" / "tcc_tool.py"

GATE_OFFSET = 0x20E
SIL_OFFSET = 0x2F0
EXPECTED_DIFFS = [0x20E, 0x20F, 0x2F1, 0x2F2]


def build_fixture() -> bytes:
    """Return a minimal x64 PE containing both patch signatures."""
    buf = bytearray(0x1200)

    buf[0:2] = b"MZ"
    struct.pack_into("<I", buf, 0x3C, 0x80)
    buf[0x80:0x84] = b"PE\0\0"

    coff = 0x84
    struct.pack_into("<HHIIIHH", buf, coff, 0x8664, 1, 0, 0, 0, 0xF0, 0x2022)

    sect = coff + 20 + 0xF0
    buf[sect:sect + 8] = b".text\0\0\0"
    struct.pack_into("<IIII", buf, sect + 8, 0x1000, 0x1000, 0x1000, 0x200)

    gate = bytes.fromhex(
        "FF C1 48 83 C0 10 81 F9 84 00 00 00 72 ED 32 C0 EB 02"
    )
    buf[0x200:0x200 + len(gate)] = gate
    assert bytes(buf[GATE_OFFSET:GATE_OFFSET + 2]) == b"\x32\xC0"

    buf[SIL_OFFSET:SIL_OFFSET + 3] = bytes.fromhex("40 32 F6")

    lea = 0x300
    rip_next = 0x1000 + (lea - 0x200) + 7
    buf[lea:lea + 3] = bytes.fromhex("48 8D 15")
    struct.pack_into("<i", buf, lea + 3, 0x1300 - rip_next)

    needle = "TCCSupported".encode("utf-16-le")
    buf[0x500:0x500 + len(needle)] = needle
    return bytes(buf)


class TccToolTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self._tmp.name)
        self.src = self.dir / "fixture.sys"
        self.src.write_bytes(build_fixture())

    def tearDown(self):
        self._tmp.cleanup()

    def run_tool(self, *args):
        return subprocess.run(
            [sys.executable, str(TOOL), *map(str, args)],
            capture_output=True,
            text=True,
        )

    def test_locate_reports_both_sites(self):
        proc = self.run_tool(self.src)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("1 hit(s) (tier1 exact signature)", proc.stdout)
        self.assertIn("patch 2 target", proc.stdout)
        self.assertIn(f"0x{SIL_OFFSET:X}", proc.stdout)

    def test_apply_changes_only_the_expected_four_bytes(self):
        out = self.dir / "patched.sys"
        proc = self.run_tool(self.src, out, "--apply")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("OK: only the intended bytes were modified", proc.stdout)

        original = self.src.read_bytes()
        patched = out.read_bytes()
        self.assertEqual(len(original), len(patched))

        diffs = [i for i, (a, b) in enumerate(zip(original, patched)) if a != b]
        self.assertEqual(diffs, EXPECTED_DIFFS)
        self.assertEqual(patched[0x20E:0x210], b"\xB0\x01")
        self.assertEqual(patched[0x2F0:0x2F3], b"\x40\xB6\x01")

    def test_dry_run_writes_nothing(self):
        out = self.dir / "patched.sys"
        proc = self.run_tool(self.src, out)
        self.assertEqual(proc.returncode, 0)
        self.assertFalse(out.exists())
        self.assertIn("nothing written", proc.stdout)

    def test_rejects_non_pe_input(self):
        bad = self.dir / "not-a-driver.bin"
        bad.write_bytes(b"definitely not a PE file")
        proc = self.run_tool(bad)
        self.assertEqual(proc.returncode, 3)
        self.assertIn("not a valid PE file", proc.stdout)


if __name__ == "__main__":
    unittest.main()
