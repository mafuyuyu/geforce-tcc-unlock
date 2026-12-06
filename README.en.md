# TCC on GeForce

**Unlock NVIDIA TCC mode on consumer GeForce GPUs.** A reproducible, test-signed
driver patch with a locator tool, end-to-end verification, and a documented rollback.

**English** · [简体中文](README.md) · [Full guide](docs/guide.md) · [Safety & legal notice](DISCLAIMER.md)

> **Status:** verified end-to-end on Windows 11 x64 with NVIDIA driver 581.57 on a
> GeForce RTX 2070 — switched from WDDM to TCC and validated with CUDA.
> Other models and driver versions should work in principle: the patch sites are
> located per driver file, never hardcoded.

> [!WARNING]
> This modifies a signed kernel driver and requires **test-signing enabled** and
> **Secure Boot disabled**. Never apply it to the GPU that drives your display, and
> never run it on a machine you cannot physically recover. Read
> [DISCLAIMER.md](DISCLAIMER.md) before you start.

---

## Why

TCC (Tesla Compute Cluster) is NVIDIA's compute-only Windows driver model. NVIDIA
ships it on Quadro / Tesla / NVS cards, but consumer GeForce cards are refused by a
device whitelist inside `nvlddmkm.sys` — the hardware is not the limitation.

With TCC you get:

| Benefit | Detail |
|---|---|
| More usable VRAM | On the 8 GB test card that also drove desktop composition, ~80% of VRAM was CUDA-visible under WDDM vs ~98–99% under TCC. Cards with more VRAM start higher (a 24 GB card measured ~93% under WDDM) |
| No TDR watchdog | WDDM resets a kernel that runs longer than ~2 s; TCC does not |
| Predictable OOM | No WDDM shared-memory oversubscription |
| Cleaner profiling | Per-process VRAM in `nvidia-smi`; better Nsight fidelity |
| Lower jitter | No contention with desktop composition, DPI scaling, or games |

Throughput gains are usually **single-digit percent**; the VRAM availability and the
absence of TDR are the reliable wins. Record a baseline first.

## How it works

The driver's `isTeslaComputeDevice(deviceId)` walks a professional-card whitelist and
returns its result into the registry value `TCCSupported`. `nvidia-smi -dm 1` reads
that value to decide whether the switch is allowed. Two length-preserving patches are
required — this is the key finding of this project:

| Patch | Original | Patched | Effect |
|---|---|---|---|
| **A** | `32 C0` (`xor al,al`) | `B0 01` (`mov al,1`) | Whitelist check always returns TRUE |
| **B** | `40 32 F6` (`xor sil,sil`) | `40 B6 01` (`mov sil,1`) | Driver writes `TCCSupported = 1` at boot |

**Patch A alone does not work.** A separate `jne` short-circuit still writes `0`, so
TCC initialisation is rejected — confirmed by testing. Patch B closes that path.
Together both patches change only **4 bytes**.

The full chain:

```
patch → self-sign → bcdedit testsigning on
→ replace nvlddmkm.sys at next boot (PendingFileRenameOperations)
→ reboot → TCCSupported = 1
→ nvidia-smi -dm 1 → reboot → TCC active
```

Manually setting `TCCSupported=1` in the registry does **not** work: the driver resets
it on device start. Disabling and re-enabling the GPU in Device Manager is also **not**
enough — a full reboot is required.

## Requirements

| Requirement | Notes |
|---|---|
| Windows 10/11 **x64** | Verified on Windows 11 + driver 581.57; the signatures target x64 drivers |
| **A second GPU / iGPU for display** | The patched card loses all graphics capability; switching the display card leaves a black screen |
| **Secure Boot off** | Test-signing is incompatible with Secure Boot |
| **BitLocker off** | Avoids the recovery-key prompt if a boot fails |
| Administrator rights | Everything |
| Python 3.8+ | Locator and CUDA scripts; standard library only |
| `signtool.exe` | Ships with the Windows SDK |
| `capstone` *(optional)* | Only for the `-v` disassembly report |

For remote machines, set up RDP and read **Step 0** in the [full guide](docs/guide.md#32-step-0--safety-preparation-mandatory-for-remote-machines)
before touching anything.

## Quick start

Run everything **as administrator** from a clone of this repository.

```powershell
git clone https://github.com/mafuyuyu/geforce-tcc-unlock.git
cd geforce-tcc-unlock

# Working directory (the guide uses C:\tcc throughout)
New-Item -ItemType Directory -Force C:\tcc | Out-Null
Copy-Item .\tools\tcc_tool.py, .\tools\cuda_check.py, .\tools\cuda_mem.py C:\tcc\ -Force

# 1. Back up the exact driver that is loaded right now
$drv = (Get-CimInstance Win32_SystemDriver -Filter "Name='nvlddmkm'").PathName
Copy-Item $drv C:\tcc\nvlddmkm_orig.sys -Force
Get-FileHash C:\tcc\nvlddmkm_orig.sys -Algorithm SHA256

# 2. Locate the two patch sites (writes nothing)
python C:\tcc\tcc_tool.py C:\tcc\nvlddmkm_orig.sys
```

The locator should report **exactly 1 hit** for patch A and a `sil` initialisation site
for patch B. If it reports "not found", stop and use Appendix B of the guide.

```powershell
# 3. Generate the patched driver; the tool verifies that only 4 bytes changed
python C:\tcc\tcc_tool.py C:\tcc\nvlddmkm_orig.sys C:\tcc\nvlddmkm_patched.sys --apply
```

Then follow the guide:

| Step | What happens | Guide |
|---|---|---|
| 4 | Create a test certificate, sign the driver | [Step 4](docs/guide.md#step-4--create-a-test-certificate-and-sign) |
| 5 | `bcdedit /set testsigning on` | [Step 5](docs/guide.md#step-5--enable-test-signing) |
| 6 | Queue the driver replacement for next boot | [Step 6](docs/guide.md#step-6--queue-the-driver-replacement-for-next-boot) |
| 7 | **Reboot #1**, verify the patched driver is loaded and `TCCSupported=1` | [Step 7](docs/guide.md#step-7--reboot-1-load-the-patched-driver) |
| 8 | `nvidia-smi -dm 1 -i <target>` | [Step 8](docs/guide.md#step-8--switch-to-tcc) |
| 9 | **Reboot #2**, verify TCC and run the CUDA check | [Step 9](docs/guide.md#step-9--reboot-2-and-verify) |

> [!IMPORTANT]
> Stop at Step 7 if `TCCSupported` is still `0`, or if the driver signature is not
> `Valid`. Roll back instead of continuing.

## Verify

`nvidia-smi` showing `TCC` is necessary but not sufficient. Prove CUDA really works:

```powershell
python C:\tcc\cuda_check.py
python C:\tcc\cuda_mem.py
```

`cuda_check.py` creates a context and allocates 64 MiB on every GPU.
`cuda_mem.py` reports the CUDA-visible VRAM — on a TCC card it should approach the
nominal value. Neither script needs the CUDA Toolkit; they call `nvcuda.dll` through
`ctypes`.

## Rollback

Single card back to WDDM (driver patch stays):

```powershell
nvidia-smi -dm 0 -i <bus_id or index>
# reboot
```

Full restore of the original driver, test-signing off, test certificate removed:
see [Section 6.2](docs/guide.md#62-full-restore-of-the-original-driver).
The original file is preserved at `C:\tcc\nvlddmkm_orig.sys`, so recovery does not
depend on this tool.

## FAQ

**Does this make my GPU faster?**
Sometimes, modestly. The reliable gains are VRAM availability (~80% → ~98–99% on the
8 GB test card that also drove the desktop; a 24 GB card already reports ~93% under
WDDM), no TDR limit, and predictable OOM behaviour. LLM / CUDA throughput gains are
usually single-digit percent.

**Why not just set the registry value?**
The driver overwrites `TCCSupported` on every device start. This was tested and ruled out.

**Why are two patches needed?**
Patch A only fixes the whitelist function. A `jne` earlier in the call chain still
writes `0`, so TCC is never initialised. Patch B forces that write to `1`.

**Can I switch the GPU that drives my monitor?**
No. TCC has no display output. Use a second card or the iGPU for display.

**Does it survive a driver update?**
No. Every NVIDIA driver update replaces the file, and offsets change, so re-run the
locator. The guide shows how to block Windows Update from replacing the driver.

**Is it safe with anti-cheat games?**
No. Test-signing and a modified kernel driver are commonly rejected by EAC, BattlEye,
Vanguard and similar. Dual-boot or roll back for gaming.

**Will it work on my model / driver version?**
The method targets driver logic, not a model, and the locator works by byte signature,
so it is version-independent in principle. Verified on RTX 2070 + 581.57 only. If the
signature misses, Appendix B explains manual location.

**Laptop dGPU?**
Not recommended: the internal panel is usually wired to the dGPU, and the machine may
have no other display adapter.

## Repository layout

```
.
├── README.en.md            # English README (this page)
├── README.md               # 简体中文主页
├── docs/
│   ├── guide.md            # full English walkthrough
│   └── guide.zh-CN.md      # full Chinese walkthrough
├── tools/
│   ├── tcc_tool.py         # locator + patcher (English messages)
│   ├── tcc_tool_zh.py      # same logic, Chinese messages
│   ├── cuda_check.py       # functional CUDA check
│   └── cuda_mem.py         # usable-VRAM measurement
├── tests/                  # synthetic-PE tests, no GPU or driver needed
├── DISCLAIMER.md
└── LICENSE
```

## Related work

This project builds on public reverse-engineering work, and is not the first attempt at
TCC on consumer cards. Credit where it is due:

- **[GreenDamTan — 启用 NVIDIA 非专业卡的 TCC 模式](https://greendamtan.github.io/2024/01/280637_force_tcc_in_geforce_card/)**
  (2024, Chinese): public description of both the whitelist-table patch (method 1) and
  the `xor al,al → mov al,1` patch (method 2). This repository's patch A is that same
  site; the guide here adds the required patch B, signing/staging, validation and rollback.
- **[LesterLyu/windows-tcc-patcher](https://github.com/LesterLyu/windows-tcc-patcher)**:
  a C# WinForms GUI that patches the whitelist table (method 1) with one-click
  test-signing and CUDA VMM experiments.
- **[雨糖科技 (RainCandy) 魔改驱动](https://raincandy.tech/nvcmpgpu_troubleshoot/)**:
  pre-patched driver distributions that lift the TCC restriction.
- **[Superuser: switching consumer GPUs to TCC/MCDM](https://superuser.com/questions/1929620/)**:
  discussion of why the driver-level block exists.

What is different here: the two-patch method (A + B) rather than whitelist injection,
a locator that finds the sites in any x64 driver build, a complete signed/replaced
procedure, CUDA-level verification, and an explicit rollback path. Binaries are never
redistributed.

## Contributing

Issues and PRs are welcome, especially:

- a new driver version where the locator misses — include the driver version, the
  original file's SHA-256, and the full tool output (never upload the `.sys` itself);
- confirmation on other GeForce generations (Turing / Ampere / Ada / Blackwell);
- corrections to the guide.

Do **not** attach NVIDIA driver binaries, signed drivers, certificates, or private keys
to issues or pull requests.

Run the tests locally — they build a synthetic PE fixture, so no GPU or NVIDIA driver is
needed:

```bash
python -m unittest discover -s tests -v
```

## License

[MIT](LICENSE) for the code and documentation in this repository. It grants no rights
to NVIDIA software, drivers, or trademarks. NVIDIA, GeForce, Quadro, Tesla and NVS are
trademarks of NVIDIA Corporation. This project is unofficial and not affiliated with or
endorsed by NVIDIA. See [DISCLAIMER.md](DISCLAIMER.md).
