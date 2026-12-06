# Forcing TCC Mode on Consumer GeForce GPUs (Reproducible Guide)

> Audience: engineers who need to reproduce this operation
> Validated on: Windows 11 x64 + NVIDIA driver 581.57 (x64 kernel driver)
> Document version: 2026-12 | Confirmed end-to-end on a GeForce RTX 2070
> (switched WDDM → TCC and verified functional via CUDA)
>
> This is the full guide of the [geforce-tcc-unlock](../README.en.md) repository.
> The tools live in [`tools/`](../tools).

---

# 0. How to Use This Guide

This guide is **self-contained in content** — everything you need to reproduce the
procedure is on this page. The scripts are shipped as ordinary files:

| What you need | Where it is |
|---|---|
| Patch locator | [`tools/tcc_tool.py`](../tools/tcc_tool.py) (English) · [`tools/tcc_tool_zh.py`](../tools/tcc_tool_zh.py) (Chinese) |
| CUDA verification scripts | [`tools/cuda_check.py`](../tools/cuda_check.py) · [`tools/cuda_mem.py`](../tools/cuda_mem.py) |
| All PowerShell commands | Steps 1–9 and Section 6 below |

On the target machine you only need: **this guide + administrator rights + Python 3 +
`signtool.exe` from the Windows SDK**.

## ⚠️ Never distribute these files

| Do NOT share | Why |
|---|---|
| `nvlddmkm_*.sys` (especially patched ones) | Tightly bound to one driver version and one GPU. On another machine the signature check will fail, and the GPU may fail to start |
| Self-signed `.cer` / private keys | Leaking a private key leaks signing capability; the target machine should mint its own certificate |
| Backed-up original driver files | Same reason — a version mismatch makes them useless |

**Everything on the target machine must be regenerated locally.** In particular the
patch offsets change with every driver version — copying any hex offset that appears
in this guide will fail. The locator re-locates them automatically.

---

# 1. Read This First: Risks and Benefits

TCC (Tesla Compute Cluster) is a Windows driver model that NVIDIA exposes only on
Quadro / Tesla professional cards. Consumer GeForce cards are excluded **purely by a
device whitelist inside the driver** (`isTeslaComputeDevice(deviceId)`) — this is not a
hardware capability gap. This guide removes that restriction by patching the check.

**This is a binary modification of a signed kernel driver. Read this entire section before proceeding.**

## 1.1 Benefits

| Benefit | Detail | Certainty |
|---|---|---|
| **Higher usable VRAM** | Measured here: a WDDM card that also drives desktop composition exposes ~80% of its VRAM to CUDA; a TCC card exposes ~98–99%. Gains are smaller for a pure compute card that drives no display | High (measurable) |
| **No WDDM submission overhead** | Commands are submitted directly from kernel mode, avoiding user→kernel round trips; benefits small-kernel-heavy workloads | Medium |
| **No TDR watchdog** | Under WDDM a single kernel exceeding ~2 s is reset; TCC has no such limit — good for long kernels and debugging | High |
| **Predictable memory behaviour** | Not subject to WDDM's "shared memory" oversubscription; OOM boundaries are clear | High |
| **P2P / GPUDirect possible** | Depends on model and PCIe topology; lets cards access each other's memory | Conditional |
| **Less performance jitter** | No contention with desktop composition, DPI scaling, or games | Medium |
| **Better profiling fidelity** | `nvidia-smi` can report per-process VRAM (shows "Not available in WDDM driver model" under WDDM); Nsight accuracy improves | High |

**Warning: performance gains are NOT guaranteed.** For most LLM / CUDA inference workloads
the throughput improvement is typically single-digit percent. The VRAM availability gain is
the more reliable benefit. **Always record a baseline first so you can evaluate the result.**

## 1.2 Costs and Risks

| # | Risk | Detail | Mitigation |
|---|---|---|---|
| 1 | **Test-signing must stay enabled** | `bcdedit /set testsigning on`. A "Test Mode" watermark appears in the desktop corner | Unavoidable; turn off when done |
| 2 | **Secure Boot must be disabled** | Test-signing is incompatible with Secure Boot | Requires BIOS access |
| 3 | **Anti-cheat refuses to run** | EAC / BattlEye / Vanguard and some protected games/apps will not launch | Dual-boot, or roll back for gaming |
| 4 | **GPU loses all graphics capability** | No display output, no DirectX, no games / desktop composition, some video decode paths unavailable | By design of TCC |
| 5 | **Must never be the only display GPU** | If the machine has a single GPU that also drives the display, switching it will leave a black screen after reboot | A second card must drive the display |
| 6 | **Lost on every driver update** | Each NVIDIA driver upgrade overwrites the patch, and offsets change so it must be re-located | Disable driver auto-update |
| 7 | **Broken signature** | The vendor signature is invalidated; the driver package integrity check is affected | Covered by the procedure below |
| 8 | **May enable untested code paths** | The patch makes the function return true for **all** devices, potentially activating other "professional-only" branches | Risk is confined to the card you switch |
| 9 | **Data / work loss** | Several reboots are required | Save your work first |
| 10 | **Remote machines may become unreachable** | If display or network breaks you need physical intervention | See Step 0 |
| 11 | **Warranty / EULA** | Modifying a kernel driver and bypassing vendor feature gating may violate the NVIDIA EULA and void warranty | Assess yourself |
| 12 | **No vendor support** | NVIDIA will not respond to any issue arising from this | — |

## 1.3 Decision Checklist

Confirm **all** of these are true before starting:

- [ ] The target GPU **does not drive a display** (another card handles display output)
- [ ] You accept permanent test-signing (or are willing to roll back when needed)
- [ ] You have administrator rights, Secure Boot is off, and BitLocker is off
- [ ] For remote machines, an out-of-band recovery path exists (see Step 0)
- [ ] A performance baseline has been recorded (otherwise you cannot judge the benefit)
- [ ] You have confirmed the card actually needs the patch (see below)

## 1.4 First: Does Your Card Actually Need the Patch?

```powershell
nvidia-smi --query-gpu=index,name,compute_mode --format=csv
```

Try switching directly first:

```powershell
nvidia-smi -dm 1 -i <target GPU index>
```

- `Set driver model to TCC ... Reboot required.` → **natively supported; none of the patches in this guide are needed.** Just reboot. Most Quadro / Tesla / NVS cards fall here.
- `Not Supported` / `Unknown Error` → this is the target case for this guide (typically GeForce / TITAN consumer cards).

> Do not patch a card that already supports TCC — it only adds risk for zero benefit.

---

# 2. How It Works

## 2.1 Two Key Facts

1. The driver's `isTeslaComputeDevice(USHORT deviceId)` walks a professional-card whitelist and returns `true` on a match.
2. That return value is written to the registry value `TCCSupported` (`REG_DWORD`, under
   `HKLM\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}\<NNNN>`).
   `nvidia-smi -dm 1` uses it to decide whether the switch is permitted.

**The registry-only approach has been empirically ruled out**: after manually setting
`TCCSupported` to `1` and restarting the device, the driver immediately reset it to `0`.
The binary must be modified.

## 2.2 The Actual Call Chain (from disassembly)

The UTF-16 string `TCCSupported` appears exactly once in the driver. Following its
RIP-relative cross-references leads to the write site:

```
call  <query device info>
cmp   [rsp+44], 1
jne   → write 0 directly    ; ← consumer cards short-circuit here, never reaching the call below
call  <isTeslaComputeDevice>
lea   rdx, "TCCSupported"
call  <write registry DWORD>
```

## 2.3 Two Patches Are Required (critical — neither works alone)

| Patch | Original bytes | Changed to | Effect |
|---|---|---|---|
| **A** | `32 C0` (`xor al,al`) | `B0 01` (`mov al,1`) | Whitelist function always returns TRUE |
| **B** | `40 32 F6` (`xor sil,sil`) | `40 B6 01` (`mov sil,1`) | Driver writes `TCCSupported` = 1 at boot |

**Patch A alone fails**: the `jne` short-circuit above still writes 0, so TCC
initialisation is rejected. This was confirmed empirically in this project.

Both patches together change only **4 bytes**; nothing else is touched.

## 2.4 How It Takes Effect

```
patch → self-sign → bcdedit testsigning on
→ replace nvlddmkm.sys at next boot via PendingFileRenameOperations
→ reboot (patched driver loads, TCCSupported = 1)
→ nvidia-smi -dm 1 → reboot → TCC active
```

> **Important**: disabling/re-enabling the GPU in Device Manager is **not sufficient**
> (verified) — a full reboot is required. Some online tutorials claim otherwise; they
> do not hold on current drivers.

---

# 3. Preparation

## 3.1 Dependencies

| Dependency | Purpose | How to get it |
|---|---|---|
| Administrator rights | Everything | — |
| Python 3.8+ | Run the locator tool | python.org |
| `signtool.exe` | Sign the driver | Windows SDK (`Windows Kits\10\bin\<ver>\x64\signtool.exe`) |
| `capstone` (optional) | `-v` disassembly report | `pip install capstone` |

`tcc_tool.py` itself uses **only the standard library** and does not require capstone.

## 3.2 Step 0 — Safety Preparation (mandatory for remote machines)

If you are operating this machine remotely and are not physically present, do these first:

**(1) Rule out any "must press a key" screen**

```powershell
Confirm-SecureBootUEFI          # must be False
Get-BitLockerVolume             # all volumes must have ProtectionStatus = Off
```

The BitLocker recovery-key prompt is the number one cause of a lost remote reboot.
As long as it is Off, it cannot appear.

**(2) Stop Windows from falling into the recovery menu on boot failure**

```powershell
bcdedit /set "{current}" bootstatuspolicy IgnoreAllFailures
```

**(3) Confirm a recovery channel**

Prefer RDP (the `RdpIdd_IndirectDisplay` indirect display adapter **does not depend on
the NVIDIA driver**). Even if the GPU driver fails completely, Windows still reaches the
desktop and RDP still works — this is the most important safety net.
If the machine only has a local display and no RDP / out-of-band KVM, **do not run this
procedure without someone physically present**.

---

# 4. Procedure

All commands below run **as administrator**.
The example working directory is `C:\tcc`; substitute as needed.

## Step 1 — Back Up the Original Driver and Capture Baseline

```powershell
New-Item -ItemType Directory -Force C:\tcc | Out-Null

# From the repository root: copy the bundled tools into the working directory
# (adjust the source path if your clone lives elsewhere)
Copy-Item .\tools\tcc_tool.py, .\tools\cuda_check.py, .\tools\cuda_mem.py C:\tcc\ -Force

# Resolve the currently loaded driver path dynamically (never hardcode a version)
$drv = (Get-CimInstance Win32_SystemDriver -Filter "Name='nvlddmkm'").PathName
Write-Host "current driver: $drv"

Copy-Item $drv C:\tcc\nvlddmkm_orig.sys -Force
Get-FileHash C:\tcc\nvlddmkm_orig.sys -Algorithm SHA256 | Format-List
Get-AuthenticodeSignature C:\tcc\nvlddmkm_orig.sys | Select-Object Status, SignerCertificate
```

Record the baseline as well:

```powershell
nvidia-smi --query-gpu=index,name,driver_model.current,memory.total,memory.free --format=csv
```

## Step 2 — Locate the Patch Sites

```cmd
python C:\tcc\tcc_tool.py C:\tcc\nvlddmkm_orig.sys
```

Example output (**offsets change per version — always trust the actual output, not this example**):

```
[1] isTeslaComputeDevice return-false site : 1 hit(s) (tier1 exact signature)
    file offset 0x17CB153  (rva 0x19C1953, section PAGE_K)  tier1 exact signature, followed by add rsp

[2] UTF-16 'TCCSupported' string : 1 hit(s)
    string rva 0x1A7BD40 (section PAGE_K)
      RIP-relative references: 2
        ref 0x1767E1A (rva 0x195E61A)  -> preceded by xor sil, sil (with REX) @ 0x1767D9E
        ...
    patch 2 target: file offset 0x1767D9E
```

**How to read it:**

- `[1]` should report **exactly 1 hit**. Zero hits → the pattern changed and you need the
  manual approach in Appendix B.
- `[1]` reporting multiple hits → confirm manually; prefer the one "followed by add rsp / ret".
- `[2]` may list two references. The tool automatically picks **the first one preceded by
  `xor sil,sil`** — that is the correct one.
- If it says "No sil initialisation found", only patch A can be applied, which is
  **likely insufficient** — fall back to manual location.

Optionally re-check with disassembly:

```cmd
python C:\tcc\tcc_tool.py C:\tcc\nvlddmkm_orig.sys -v
```

You should see `mov al, 1` and `mov sil, 1` at the patched sites.

## Step 3 — Generate the Patched File

```cmd
python C:\tcc\tcc_tool.py C:\tcc\nvlddmkm_orig.sys C:\tcc\nvlddmkm_patched.sys --apply
```

The tool self-validates and confirms **only the intended bytes changed**, printing
`OK: only the intended bytes were modified`. If it prints any warning, **stop**.

## Step 4 — Create a Test Certificate and Sign

```powershell
$signtool = Get-ChildItem 'C:\Program Files (x86)\Windows Kits\10\bin\*\x64\signtool.exe' -ErrorAction SilentlyContinue |
            Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
if (-not $signtool) { throw 'signtool.exe not found - install the Windows SDK' }
Write-Host "signtool: $signtool"

$subject = 'CN=NVIDIA TCC Test Signing'
$patched = 'C:\tcc\nvlddmkm_patched.sys'

# 1) Create a code-signing certificate in the machine store
$cert = New-SelfSignedCertificate -Type CodeSigningCert -Subject $subject `
          -KeyUsage DigitalSignature -CertStoreLocation Cert:\LocalMachine\My `
          -NotAfter (Get-Date).AddYears(5) `
          -TextExtension @("2.5.29.37={text}1.3.6.1.5.5.7.3.3")

# 2) Export and trust it (Root is required for the kernel driver trust chain)
Export-Certificate -Cert $cert -FilePath C:\tcc\tcc-test.cer -Force | Out-Null
Import-Certificate -FilePath C:\tcc\tcc-test.cer -CertStoreLocation Cert:\LocalMachine\Root | Out-Null
Import-Certificate -FilePath C:\tcc\tcc-test.cer -CertStoreLocation Cert:\LocalMachine\TrustedPublisher | Out-Null

# 3) Sign - note /sm means "machine store"; omitting it fails with "No certificates were found"
& $signtool sign /v /fd sha256 /ph /sm /s My /n "NVIDIA TCC Test Signing" $patched

# 4) Verify
Get-AuthenticodeSignature $patched | Select-Object Status, SignerCertificate
```

`Status` must be `Valid`. Signing appends the certificate and signature to the file
(about 0.9 MB), so **the file hash differs from the pre-signing state — that is normal**.

> **Common trap**: `signtool` searches the **user** certificate store by default. Because the
> certificate lives in `LocalMachine\My`, you must pass `/sm`, otherwise it errors with
> `No certificates were found that met all the given criteria`.

## Step 5 — Enable Test-Signing

```powershell
bcdedit /set testsigning on
bcdedit /enum "{current}" | Select-String testsigning   # should show Yes
```

Requires Secure Boot to already be `False`; otherwise the setting has no effect.

## Step 6 — Queue the Driver Replacement for Next Boot

The running `nvlddmkm.sys` is locked by the kernel and cannot be overwritten in place.
Use the system's own delayed-replacement mechanism:

```powershell
$target = (Get-CimInstance Win32_SystemDriver -Filter "Name='nvlddmkm'").PathName
$stage  = 'C:\Windows\Temp\nvlddmkm_new.sys'
Copy-Item C:\tcc\nvlddmkm_patched.sys $stage -Force

$code = @"
using System;
using System.Runtime.InteropServices;
public class PendingRename {
  [DllImport("kernel32.dll", SetLastError=true, CharSet=CharSet.Unicode)]
  public static extern bool MoveFileEx(string a, string b, int f);
}
"@
if (-not ("PendingRename" -as [type])) { Add-Type -TypeDefinition $code }

# REPLACE_EXISTING(0x1) | DELAY_UNTIL_REBOOT(0x4)
[PendingRename]::MoveFileEx($stage, $target, 0x5)

# Confirm it is queued
(Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager' `
  -Name PendingFileRenameOperations).PendingFileRenameOperations |
  Select-String nvlddmkm
```

**Also block Windows Update from overwriting the GPU driver** (otherwise all work is undone):

```powershell
New-Item -Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\DriverSearching' -Force | Out-Null
Set-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\DriverSearching' `
  -Name 'SearchOrderConfig' -Value 0 -Type DWord -Force

New-Item -Path 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate' -Force | Out-Null
Set-ItemProperty -Path 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate' `
  -Name 'ExcludeWUDriversInQualityUpdate' -Value 1 -Type DWord -Force
```

> Also note: **do not update drivers via NVIDIA App / GeForce Experience** — it overwrites the patch.

## Step 7 — Reboot #1: Load the Patched Driver

After rebooting, do **not** switch to TCC yet. First verify the patched driver is loaded:

```powershell
$drv = (Get-CimInstance Win32_SystemDriver -Filter "Name='nvlddmkm'").PathName
Get-AuthenticodeSignature $drv | Select-Object Status, @{n='Signer';e={$_.SignerCertificate.Subject}}
nvidia-smi --query-gpu=index,name,driver_model.current --format=csv
```

Expected:

- Signer is your test certificate `CN=NVIDIA TCC Test Signing`, `Status = Valid`
- `nvidia-smi` lists all GPUs normally (proving the driver loaded)

Then confirm `TCCSupported` was written as 1:

```powershell
$base = 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}'
Get-ChildItem $base -ErrorAction SilentlyContinue | ForEach-Object {
  $k = Get-ItemProperty $_.PSPath -ErrorAction SilentlyContinue
  if ($k.MatchingDeviceId -match 'ven_10de') {
    "{0} | {1,-28} | TCCSupported={2}" -f $_.PSChildName, $k.DriverDesc, $k.TCCSupported
  }
}
```

The target card should show `TCCSupported=1`. If it is still `0`, patch B did not take
effect — **do not continue**; roll back instead.

## Step 8 — Switch to TCC

```powershell
# Identify the target card's bus id
nvidia-smi --query-gpu=index,name,pci.bus_id --format=csv

# Switch to TCC
nvidia-smi -dm 1 -i <target bus_id or index>

# Confirm pending state
nvidia-smi --query-gpu=index,name,driver_model.current,driver_model.pending --format=csv
```

Expect `Set driver model to TCC ... Reboot required.` and `driver_model.pending` becoming `TCC`.

> Before switching, confirm the target card **does not drive a display**. If you accidentally
> switch the display card, you will get a black screen after reboot (RDP usually still works,
> so you can roll back through it).

## Step 9 — Reboot #2 and Verify

```powershell
nvidia-smi --query-gpu=index,name,driver_model.current,driver_model.pending --format=csv
```

`driver_model.current` showing **TCC** means success.

**Functional verification (mandatory)** — confirm CUDA actually works, not just that
`nvidia-smi` reports the right string:

```cmd
python C:\tcc\cuda_check.py
```

Every device should create a context and allocate memory successfully. You can also measure
usable VRAM:

```cmd
python C:\tcc\cuda_mem.py
```

A TCC card's CUDA-visible VRAM should be close to its nominal value (measured here: 98–99%).

---

# 5. Other GPU Models / Other Machines

## 5.1 Generality

This approach targets **driver logic**, not a specific model, so it applies across the
GeForce range (Turing / Ampere / Ada, etc.). Caveats:

| Item | Note |
|---|---|
| **Offsets always change** | Every driver version changes both offsets. **Always re-run `tcc_tool.py`** — never copy the numbers from this document |
| **Pattern may change** | If NVIDIA alters code generation, `tier1` will miss; the tool automatically falls back to `tier2`/`tier3` and says so |
| **Architecture-sensitive** | The overall approach holds; if the driver moves to arm64 or changes calling conventions, re-analysis is required |
| **Natively supported cards** | Quadro / Tesla / NVS / professional mining cards usually need no patch — just `nvidia-smi -dm 1` |

## 5.2 Variant: Whitelist Insertion Instead of Patch B

In theory you could skip patch B and instead insert the target device id into the whitelist
array (a "narrower" change). However, this project found that the whitelist **does not contain
all natively TCC-capable cards** — some Quadro ids are absent yet still switch to TCC, which
means another decision path exists. **The two-patch approach in this document is recommended**
because it bypasses the whitelist contents entirely and does not depend on the array layout.

## 5.3 Multi-GPU Machines

- Only switch cards that **do not drive a display**; keep the display card on WDDM
- Switch one card at a time and verify with a reboot each time, so failures are easy to isolate
- Note that `nvidia-smi` / NVML ordering and CUDA ordering **can differ**:

```
nvidia-smi / NVML : 0=cardA, 1=display card, 2=cardB
CUDA              : 0=cardA, 1=cardB,        2=display card
```

`CUDA_VISIBLE_DEVICES` follows CUDA order; confirm which ordering a program's
`--gpu`/`-dev` option uses before relying on it.

---

# 6. Rollback

## 6.1 Switch a Single Card Back to WDDM (driver untouched)

```powershell
nvidia-smi -dm 0 -i <bus_id or index>
# then reboot
```

## 6.2 Full Restore of the Original Driver

```powershell
$target = (Get-CimInstance Win32_SystemDriver -Filter "Name='nvlddmkm'").PathName
$stage  = 'C:\Windows\Temp\nvlddmkm_restore.sys'
Copy-Item C:\tcc\nvlddmkm_orig.sys $stage -Force

$code = @"
using System;
using System.Runtime.InteropServices;
public class PR2 {
  [DllImport("kernel32.dll", SetLastError=true, CharSet=CharSet.Unicode)]
  public static extern bool MoveFileEx(string a, string b, int f);
}
"@
if (-not ("PR2" -as [type])) { Add-Type -TypeDefinition $code }
[PR2]::MoveFileEx($stage, $target, 0x5)

bcdedit /set testsigning off

# Remove the test certificate
Get-ChildItem Cert:\LocalMachine\Root, Cert:\LocalMachine\TrustedPublisher, Cert:\LocalMachine\My -EA SilentlyContinue |
  Where-Object { $_.Subject -eq 'CN=NVIDIA TCC Test Signing' } |
  Remove-Item -Force -ErrorAction SilentlyContinue

# Restore the target card to WDDM
nvidia-smi -dm 0 -i <bus_id>
# then reboot
```

The driver was never deleted and the original file is preserved at
`C:\tcc\nvlddmkm_orig.sys`, so rollback is dependable.

---

# 7. Troubleshooting

| Symptom | Cause | Action |
|---|---|---|
| `signtool: No certificates were found` | Missing `/sm`; it searched the user store | Add `/sm` |
| After reboot `nvidia-smi` errors / device shows a problem | Driver failed to load (signature not accepted) | Run Section 6 rollback; verify `testsigning` = Yes and Secure Boot = False |
| `TCCSupported` is still 0 | Patch B did not take effect | Confirm patch B was applied; confirm the patched file is the one being loaded |
| `nvidia-smi -dm 1` says `Not Supported` | Card takes a different decision path, or the patch did not apply | Re-check patch A; confirm the signer is the test certificate |
| `nvidia-smi -dm 1` says `Unknown Error` | Abnormal driver state | Reboot and retry; check Device Manager for error codes |
| Black screen after switching | The display card was switched to TCC | Over RDP run `nvidia-smi -dm 0 -i <that card>` and reboot |
| Stops working after Windows Update | Driver was replaced | Redo Steps 1–9; confirm `SearchOrderConfig=0` is set |

---

# Appendix A — Patch Locator

The locator ships as [`tools/tcc_tool.py`](../tools/tcc_tool.py) (English messages) and
[`tools/tcc_tool_zh.py`](../tools/tcc_tool_zh.py) (Chinese messages). The two files are
identical in logic; only the user-facing strings differ. Standard library only — `-v`
optionally uses `capstone` for disassembly.

```text
python tcc_tool.py <original nvlddmkm.sys> [output file] [--apply] [-v]
```

| Exit code | Meaning |
|---|---|
| 0 | Located successfully (and written, with `--apply`) |
| 2 | Patch A not found — pattern changed; use Appendix B |
| 3 | Bad arguments, or bytes at a patch site did not match |
| 4 | Unexpected bytes changed — discard the output |

The tool never edits the input in place: without `--apply` it only reports; with `--apply`
it writes a new file, re-hashes it, and verifies that *only* the intended bytes changed.

---

# Appendix B — Manual Location When the Tool Misses

If `tcc_tool.py` reports "not found", NVIDIA changed code generation. Approach:

1. **Patch B is the more stable anchor**: the `TCCSupported` string will not disappear.
   Search for UTF-16LE `TCCSupported` with any hex editor or Python, then find `lea reg, [rip+disp]`
   instructions referencing it (encoding `48/4C 8D modrm` where `modrm & 0xC7 == 0x05`).
   Within about 0x400 bytes before that reference, find `40 32 F6` (`xor sil,sil`) and change
   it to `40 B6 01`.
2. **Patch A**: before that reference, find the `call` whose target is the validation
   function. Its tail looks like
   `inc ecx / add rax,0x10 / cmp ecx,<N> / jb <loop> / xor al,al`.
   Change the trailing `32 C0` to `B0 01`.
3. Use `capstone` to disassemble and confirm the results are `mov al,1` / `mov sil,1`
   and that instruction boundaries after each site are intact (both are length-preserving
   substitutions, so nothing shifts).

**Core principle: only perform length-preserving substitutions, and always verify that
"only the intended bytes were modified".**

---

# Appendix C — Verified Reference Data

Measured on one machine with one driver version; for comparison only, not a guarantee:

| Item | Value |
|---|---|
| Patch size | 4 bytes (the bytes that actually change in `32 C0`→`B0 01` and `40 32 F6`→`40 B6 01`) |
| File growth from signing | ~0.9 MB (certificate + signature; normal) |
| CUDA-visible VRAM, WDDM card | ~80% (when also driving desktop composition) |
| CUDA-visible VRAM, TCC card | ~98–99% |
| Reboots required to fully take effect | 2 |

---

# Appendix D — Key Takeaways

1. The registry-only method **does not work**; the driver resets `TCCSupported`.
2. **Two** patches are required; the whitelist patch alone is insufficient.
3. **test-signing + self-signing + Secure Boot off** are all mandatory.
4. `signtool` **must** be given `/sm`.
5. Driver replacement **must** go through `PendingFileRenameOperations` (the loaded file is locked).
6. Disable/enable in Device Manager is **not sufficient** — a **full reboot** is required.
7. Offsets must be **re-located after every driver upgrade**.
8. **Never** switch the display card to TCC.
