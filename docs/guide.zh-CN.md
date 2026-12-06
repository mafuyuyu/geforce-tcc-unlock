# 在消费级 GeForce 显卡上强制启用 TCC 模式（可复现指南）

> 适用对象：需要复现此操作的工程师
> 验证环境：Windows 11 x64 + NVIDIA 驱动 581.57（x64 内核驱动）
> 文档版本：2026-12 | 已在 GeForce RTX 2070 上实测成功
> （从 WDDM 切入 TCC，并用 CUDA 验证可用）
>
> 本文是 [geforce-tcc-unlock](../README.zh-CN.md) 仓库的完整指南，
> 工具位于 [`tools/`](../tools)。

---

# 零、这份指南怎么用

本文档**内容自包含** —— 复现所需的全部步骤都在本页。脚本以普通文件形式提供：

| 需要的内容 | 在哪 |
|---|---|
| 补丁定位工具 | [`tools/tcc_tool_zh.py`](../tools/tcc_tool_zh.py)（中文输出）· [`tools/tcc_tool.py`](../tools/tcc_tool.py)（英文输出） |
| CUDA 验证脚本 | [`tools/cuda_check.py`](../tools/cuda_check.py) · [`tools/cuda_mem.py`](../tools/cuda_mem.py) |
| 所有 PowerShell 命令 | 正文 Step 1–9 与第六节 |

目标机器上你只需要准备：**本指南 + 管理员权限 + Python 3 + Windows SDK 的 `signtool.exe`**。

## ⚠️ 绝对不要分发这些文件

| 不要发 | 原因 |
|---|---|
| `nvlddmkm_*.sys`（尤其打过补丁的） | 与本机驱动版本、本机 GPU 强绑定。换机器/换版本会导致签名校验失败，甚至显卡无法启动 |
| 自签名证书 `.cer` / 私钥 | 私钥泄露等同签名能力泄露；且目标机应使用自己的证书 |
| 备份的原始驱动文件 | 同上，版本不匹配无意义 |

**目标机器上的一切产物必须现场重新生成** —— 尤其是补丁偏移量，它随驱动版本变化，
照抄本指南出现的任何十六进制偏移都会失败。定位工具会自动重新定位。

---

# 一、先读这一节：风险与收益

TCC（Tesla Compute Cluster）是 NVIDIA 只为 Quadro / Tesla 等专业卡开放的 Windows 驱动模型。
消费级 GeForce 之所以不支持，**纯粹是驱动里的一张设备白名单**（`isTeslaComputeDevice(deviceId)`），
并非硬件能力缺失。本指南通过修改该白名单校验点来解除限制。

**这是对已签名内核驱动的二进制修改。请完整阅读本节后再决定是否执行。**

## 1.1 收益

| 收益 | 说明 | 确定性 |
|---|---|---|
| **显存可用率提升** | 参考实测：承担桌面合成的 WDDM 卡 CUDA 可用显存约 80%；TCC 卡约 98–99%。纯计算卡（不接显示器）收益较小 | 高（可量化） |
| **消除 WDDM 提交开销** | 内核态直接提交命令，减少 user→kernel 往返，小 kernel 密集负载受益 | 中 |
| **无 TDR 看门狗** | WDDM 下单 kernel 超过约 2 秒会被复位；TCC 不受此限制，适合长 kernel / 调试 | 高 |
| **显存行为可预测** | 不参与 WDDM 的"共享显存"超额提交，OOM 边界清晰 | 高 |
| **支持 P2P / GPUDirect** | 视型号与 PCIe 拓扑而定，多卡可直接互访显存 | 条件性 |
| **性能抖动更小** | 不与桌面合成、DPI 缩放、游戏抢占 GPU | 中 |
| **profiling 更准** | `nvidia-smi` 可报告每进程显存（WDDM 下显示 Not available）；Nsight 等工具精度更高 | 高 |

**注意：性能提升幅度不可保证。** 多数 LLM / CUDA 推理场景的实际吞吐提升通常在个位数百分比，
显存可用率的提升反而是更确定的收益。**务必先记录基线再评估收益。**

## 1.2 代价与风险

| # | 风险 | 说明 | 缓解 |
|---|---|---|---|
| 1 | **必须永久开启 test-signing** | `bcdedit /set testsigning on`。桌面右下角出现"测试模式"水印 | 无法规避；结束后可关闭 |
| 2 | **Secure Boot 必须关闭** | test-signing 与 Secure Boot 不兼容 | 需进 BIOS |
| 3 | **反作弊拒绝运行** | EAC / BattlEye / Vanguard / 部分带反作弊的游戏与软件无法启动 | 双系统或游戏时回滚 |
| 4 | **GPU 彻底失去图形能力** | 不能接显示器、无 DirectX、不能跑游戏/桌面合成，部分视频解码路径不可用 | TCC 设计使然 |
| 5 | **绝不能作为唯一显示 GPU** | 若系统只有这一块卡并负责显示，切换后重启将黑屏 | 必须有另一块卡负责显示 |
| 6 | **驱动更新即失效** | 每次升级 NVIDIA 驱动都会覆盖补丁，且偏移量随版本变化需重新定位 | 关闭驱动自动更新 |
| 7 | **签名被破坏** | 修改后原厂签名失效，需自签名；影响驱动包完整性校验 | 本指南流程已覆盖 |
| 8 | **可能启用未测试的代码路径** | 补丁使该函数对**所有**设备恒为 true，理论上海可能激活其它"专业卡专属"分支 | 风险限于被切 TCC 的那块卡 |
| 9 | **数据/工作丢失风险** | 过程中需多次重启 | 提前保存工作 |
| 10 | **远程机器可能失联** | 若显示或网络异常，需要现场介入 | 见 Step 0 安全准备 |
| 11 | **保修 / EULA** | 修改内核驱动、绕过厂商功能限制，可能违反 NVIDIA EULA 并使保修失效 | 自行评估 |
| 12 | **无官方支持** | 任何问题 NVIDIA 不会响应 | — |

## 1.3 决策检查清单

执行前请确认**全部**为「是」：

- [ ] 目标显卡**不负责显示输出**（系统有另一块卡驱动显示器）
- [ ] 接受永久 test-signing（或愿意在需要时回滚）
- [ ] 已是管理员权限，且 Secure Boot 已关闭、BitLocker 已关闭
- [ ] 远程操作者已具备带外恢复手段（见 Step 0）
- [ ] 已记录性能基线（否则无法判断收益）
- [ ] 确认目标卡是否本来就不需要打补丁（见下节）

## 1.4 先判断：你的卡真的需要打补丁吗？

```powershell
nvidia-smi --query-gpu=index,name,compute_mode --format=csv
```

先直接尝试切换：

```powershell
nvidia-smi -dm 1 -i <目标GPU索引>
```

- 返回 `Set driver model to TCC ... Reboot required.` → **原生支持，无需本指南任何补丁**，直接重启即可。
  绝大多数 Quadro / Tesla / NVS 属于此类。
- 返回 `Not Supported` / `Unknown Error` → 才是本指南的目标对象（典型为 GeForce / TITAN 消费卡）。

> 不建议在原生支持的卡上打补丁，纯属增加风险。

---

# 二、原理

## 2.1 两个关键事实

1. 驱动的 `isTeslaComputeDevice(USHORT deviceId)` 会遍历一张专业卡白名单，命中返回 `true`。
2. 该函数的返回值被写入注册表值 `TCCSupported`（`REG_DWORD`，位于
   `HKLM\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}\<NNNN>`）。
   `nvidia-smi -dm 1` 依据它判断是否允许切换。

**已实测排除了注册表法**：手工把 `TCCSupported` 设为 `1` 后重启设备，驱动会立即把它重置为 `0`。
所以必须改二进制。

## 2.2 实际调用链（反汇编还原）

驱动内 UTF-16 字符串 `TCCSupported` 只出现一次，通过 RIP-relative 交叉引用可定位到写入代码：

```
call  <查询设备信息>
cmp   [rsp+44], 1
jne   → 直接写 0            ; ← 消费卡在这一步就被短路，根本不会调用下面的函数
call  <isTeslaComputeDevice>
lea   rdx, "TCCSupported"
call  <写注册表 DWORD>
```

## 2.3 需要两处补丁（关键，缺一不可）

| 补丁 | 原始字节 | 改为 | 作用 |
|---|---|---|---|
| **A** | `32 C0`（`xor al,al`） | `B0 01`（`mov al,1`） | 白名单函数恒返回 TRUE |
| **B** | `40 32 F6`（`xor sil,sil`） | `40 B6 01`（`mov sil,1`） | 让驱动开机就把 `TCCSupported` 写成 1 |

**只打 A 会失败**：因为上面的 `jne` 短路路径仍会写 0，导致 TCC 初始化被拒（本项目已实测确认）。

两处合计仅修改 **4 个字节**，其余部分完全不动。

## 2.4 生效机制

```
打补丁 → 自签名 → bcdedit testsigning on
→ 通过 PendingFileRenameOperations 在下次启动时替换 nvlddmkm.sys
→ 重启（补丁驱动加载，TCCSupported=1）
→ nvidia-smi -dm 1 → 重启 → TCC 生效
```

> **重要**：在设备管理器中"停用/启用"显卡**不足以**让 TCC 生效（已实测），必须整机重启。
> 网上部分教程称停用再启用即可，实际不成立。

---

# 三、准备工作

## 3.1 软件依赖

| 依赖 | 用途 | 获取方式 |
|---|---|---|
| 管理员权限 | 全部操作 | — |
| Python 3.8+ | 运行定位工具 | python.org |
| `signtool.exe` | 给驱动签名 | Windows SDK（`Windows Kits\10\bin\<ver>\x64\signtool.exe`） |
| `capstone`（可选） | `-v` 反汇编报告 | `pip install capstone` |

`tcc_tool_zh.py` 本身**仅用标准库**，不依赖 capstone。

## 3.2 Step 0 — 安全准备（远程机器必做）

如果这台机器是远程操作、你不在现场，先做两件事：

**(1) 排除"必须按键才能进系统"的界面**

```powershell
Confirm-SecureBootUEFI          # 必须为 False
Get-BitLockerVolume             # 所有卷 ProtectionStatus 必须为 Off
```

BitLocker 恢复密钥界面是远程重启失联的头号原因。只要它是 Off，就不可能弹。

**(2) 禁止 Windows 因启动失败跳进恢复菜单**

```powershell
bcdedit /set "{current}" bootstatuspolicy IgnoreAllFailures
```

**(3) 确认恢复通道**

优先使用 RDP（`RdpIdd_IndirectDisplay` 间接显示适配器**不依赖 NVIDIA 驱动**）。
即使显卡驱动完全加载失败，Windows 仍能进桌面、RDP 仍可连入 —— 这是最重要的安全网。
若机器只有现场显示、无 RDP/带外 KVM，**不要在没有现场人员的情况下执行本流程**。

---

# 四、操作步骤

下面所有命令均以**管理员**运行。
示例工作目录设为 `C:\tcc`，请按实际情况替换。

## Step 1 — 备份原始驱动并取出版本信息

```powershell
New-Item -ItemType Directory -Force C:\tcc | Out-Null

# 在仓库根目录执行：把自带工具复制到工作目录
# （若克隆在别处，请调整源路径）
Copy-Item .\tools\tcc_tool_zh.py, .\tools\cuda_check.py, .\tools\cuda_mem.py C:\tcc\ -Force

# 动态获取当前加载的驱动路径（不要写死版本号）
$drv = (Get-CimInstance Win32_SystemDriver -Filter "Name='nvlddmkm'").PathName
Write-Host "当前驱动: $drv"

# 备份到工作目录，文件名保留原始名
Copy-Item $drv C:\tcc\nvlddmkm_orig.sys -Force
Get-FileHash C:\tcc\nvlddmkm_orig.sys -Algorithm SHA256 | Format-List
Get-AuthenticodeSignature C:\tcc\nvlddmkm_orig.sys | Select-Object Status, SignerCertificate
```

同时记录基线：

```powershell
nvidia-smi --query-gpu=index,name,driver_model.current,memory.total,memory.free --format=csv
```

## Step 2 — 定位补丁点

```cmd
python C:\tcc\tcc_tool_zh.py C:\tcc\nvlddmkm_orig.sys
```

输出示例（**偏移量随版本变化，务必以实际输出为准**）：

```
[1] isTeslaComputeDevice 返回 false 处 : 命中 1 处 (tier1 完整签名)
    文件偏移 0x17CB153  (rva 0x19C1953, 节 PAGE_K)  tier1 完整签名, 后接 add rsp

[2] UTF-16 'TCCSupported' 字符串 : 1 处
    字符串 rva 0x1A7BD40 (节 PAGE_K)
      被 RIP-relative 引用 2 次
        引用 0x1767E1A (rva 0x195E61A)  -> 之前有 xor sil, sil (带 REX) @ 0x1767D9E
        ...
    patch 2 目标: 文件偏移 0x1767D9E
```

**判读要点：**

- `[1]` 应命中 **1 处**。命中 0 处 → 该版本模式已变，需人工定位（见附录 B）。
- `[1]` 命中多处 → 需人工确认，优先选"后接 add rsp / ret"的那一处。
- `[2]` 可能出现 2 个引用；工具会自动选**第一个带 `xor sil,sil` 的引用**。这是正确的那个。
- 若显示"未找到 sil 初始化点"，说明只能打补丁 A，**大概率不生效**，需人工定位。

建议加 `-v` 复核一次反汇编：

```cmd
python C:\tcc\tcc_tool_zh.py C:\tcc\nvlddmkm_orig.sys -v
```

修改后应能看到 `mov al, 1` 与 `mov sil, 1`。

## Step 3 — 生成补丁文件

```cmd
python C:\tcc\tcc_tool_zh.py C:\tcc\nvlddmkm_orig.sys C:\tcc\nvlddmkm_patched.sys --apply
```

工具自带校验，会确认**只有预期字节被修改**，并在尾部输出 `校验通过`。
若输出警告，**不要继续**。

## Step 4 — 创建测试证书并签名

```powershell
$signtool = Get-ChildItem 'C:\Program Files (x86)\Windows Kits\10\bin\*\x64\signtool.exe' -ErrorAction SilentlyContinue |
            Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
if (-not $signtool) { throw '未找到 signtool.exe，请安装 Windows SDK' }
Write-Host "signtool: $signtool"
$subject  = 'CN=NVIDIA TCC Test Signing'
$patched  = 'C:\tcc\nvlddmkm_patched.sys'

# 1) 创建代码签名证书（写入机器级存储）
$cert = New-SelfSignedCertificate -Type CodeSigningCert -Subject $subject `
          -KeyUsage DigitalSignature -CertStoreLocation Cert:\LocalMachine\My `
          -NotAfter (Get-Date).AddYears(5) `
          -TextExtension @("2.5.29.37={text}1.3.6.1.5.5.7.3.3")

# 2) 导出并信任（必须导入 Root，内核驱动需要信任链根）
Export-Certificate -Cert $cert -FilePath C:\tcc\tcc-test.cer -Force | Out-Null
Import-Certificate -FilePath C:\tcc\tcc-test.cer -CertStoreLocation Cert:\LocalMachine\Root | Out-Null
Import-Certificate -FilePath C:\tcc\tcc-test.cer -CertStoreLocation Cert:\LocalMachine\TrustedPublisher | Out-Null

# 3) 签名 —— 注意 /sm 表示"机器存储"，漏掉会报 No certificates were found
& $signtool sign /v /fd sha256 /ph /sm /s My /n "NVIDIA TCC Test Signing" $patched

# 4) 校验
Get-AuthenticodeSignature $patched | Select-Object Status, SignerCertificate
```

`Status` 必须为 `Valid`。签名会在文件尾部追加证书与签名（约 0.9 MB），**文件哈希与补丁前不同是正常的**。

> **常见坑**：`signtool` 默认查**用户**证书存储。因为证书装在 `LocalMachine\My`，
> 必须加 `/sm`，否则报 `No certificates were found that met all the given criteria`。

## Step 5 — 开启 test-signing

```powershell
bcdedit /set testsigning on
bcdedit /enum "{current}" | Select-String testsigning   # 应显示 Yes
```

前提：Secure Boot 已为 `False`，否则该设置不生效。

## Step 6 — 排队在下次启动时替换驱动

正在运行的 `nvlddmkm.sys` 被内核锁定，无法直接覆盖，需借助系统自己的延迟替换机制：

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

# 确认已排队
(Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager' `
  -Name PendingFileRenameOperations).PendingFileRenameOperations |
  Select-String nvlddmkm
```

**同时阻止 Windows Update 覆盖显卡驱动**（否则前功尽弃）：

```powershell
New-Item -Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\DriverSearching' -Force | Out-Null
Set-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\DriverSearching' `
  -Name 'SearchOrderConfig' -Value 0 -Type DWord -Force

New-Item -Path 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate' -Force | Out-Null
Set-ItemProperty -Path 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate' `
  -Name 'ExcludeWUDriversInQualityUpdate' -Value 1 -Type DWord -Force
```

> 另外提醒：**不要用 NVIDIA App / GeForce Experience 更新驱动**，会覆盖补丁。

## Step 7 — 重启 #1：加载补丁驱动

重启后**不要**急着切 TCC，先验证补丁驱动已加载：

```powershell
$drv = (Get-CimInstance Win32_SystemDriver -Filter "Name='nvlddmkm'").PathName
Get-AuthenticodeSignature $drv | Select-Object Status, @{n='Signer';e={$_.SignerCertificate.Subject}}
nvidia-smi --query-gpu=index,name,driver_model.current --format=csv
```

预期：

- 签名者为你的测试证书 `CN=NVIDIA TCC Test Signing`，`Status = Valid`
- `nvidia-smi` 能正常列出所有 GPU（说明驱动加载成功）

再确认 `TCCSupported` 已被写成 1：

```powershell
$base = 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}'
Get-ChildItem $base -ErrorAction SilentlyContinue | ForEach-Object {
  $k = Get-ItemProperty $_.PSPath -ErrorAction SilentlyContinue
  if ($k.MatchingDeviceId -match 'ven_10de') {
    "{0} | {1,-28} | TCCSupported={2}" -f $_.PSChildName, $k.DriverDesc, $k.TCCSupported
  }
}
```

目标卡应为 `TCCSupported=1`。若仍为 `0`，说明补丁 B 未生效，**不要继续**，直接回滚。

## Step 8 — 切换到 TCC

```powershell
# 确认目标卡的 bus id
nvidia-smi --query-gpu=index,name,pci.bus_id --format=csv

# 切到 TCC
nvidia-smi -dm 1 -i <目标bus_id 或 索引>

# 确认 pending 已变
nvidia-smi --query-gpu=index,name,driver_model.current,driver_model.pending --format=csv
```

预期输出 `Set driver model to TCC ... Reboot required.`，且 `driver_model.pending` 变为 `TCC`。

> 切 TCC 之前，请确认目标卡**不负责显示**。若不慎把显示卡切了，重启后会黑屏
> （但 RDP 通常仍可用，可通过它回滚）。

## Step 9 — 重启 #2：验证

```powershell
nvidia-smi --query-gpu=index,name,driver_model.current,driver_model.pending --format=csv
```

`driver_model.current` 显示 **TCC** 即成功。

**功能性验证（必做）** —— 确认 CUDA 真的能用，而不只是 `nvidia-smi` 显示对：

```cmd
python C:\tcc\cuda_check.py
```

预期所有设备都能创建 context 并分配显存。同时可量一下可用显存：

```cmd
python C:\tcc\cuda_mem.py
```

TCC 卡的 CUDA 可用显存应接近标称值（参考实测 98–99%）。

---

# 五、其它显卡型号 / 其它机器

## 5.1 方法通用性

本方法针对的是**驱动逻辑**而非特定型号，因此对 GeForce 全系通用（Turing / Ampere / Ada 等）。
但需注意：

| 事项 | 说明 |
|---|---|
| **偏移量必变** | 每换一个驱动版本，两处偏移都会变。**必须重新跑 `tcc_tool_zh.py`**，切勿照抄本文数字 |
| **模式可能变** | NVIDIA 若改变编译输出，`tier1` 可能匹配不到，工具会自动降级到 `tier2/tier3` 并提示 |
| **架构无关** | 大方向一致；但驱动若改为 arm64 或改变调用约定，需重新分析 |
| **原生支持的卡** | Quadro / Tesla / NVS / 专业矿卡通常无需补丁，直接 `nvidia-smi -dm 1` |

## 5.2 变体：只把目标卡加入白名单

理论上也可不上补丁 B，而是把目标卡的 device id 直接塞进白名单数组里（更"窄"的修改）。
但本项目的实测发现：该白名单中**并不包含所有原生支持 TCC 的卡**
（例如某些 Quadro 的 id 就不在其中，却仍能切 TCC），说明还存在别的判定路径。
因此**推荐使用本文的两处补丁方案**，它绕开了白名单内容，不依赖具体数组。

## 5.3 多卡机器建议

- 只切**不负责显示**的卡；显示卡保持 WDDM
- 一块一块切，每次切完重启验证，避免同时出问题难以定位
- 注意 `nvidia-smi`/NVML 的索引顺序与 CUDA 的索引顺序**可能不同**：

```
nvidia-smi / NVML : 0=卡A, 1=显示卡, 2=卡B
CUDA              : 0=卡A, 1=卡B,   2=显示卡
```

用 `CUDA_VISIBLE_DEVICES` 时按 CUDA 顺序，用 `--gpu`/`-dev` 前请确认目标程序用的是哪一套。

---

# 六、回滚

## 6.1 只把某块卡切回 WDDM（不动驱动）

```powershell
nvidia-smi -dm 0 -i <bus_id 或 索引>
# 然后重启
```

## 6.2 彻底恢复原始驱动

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

# 移除测试证书
Get-ChildItem Cert:\LocalMachine\Root, Cert:\LocalMachine\TrustedPublisher, Cert:\LocalMachine\My -EA SilentlyContinue |
  Where-Object { $_.Subject -eq 'CN=NVIDIA TCC Test Signing' } |
  Remove-Item -Force -ErrorAction SilentlyContinue

# 目标卡恢复 WDDM
nvidia-smi -dm 0 -i <bus_id>
# 然后重启
```

驱动本身从未被删除，原始文件始终在 `C:\tcc\nvlddmkm_orig.sys` 有备份，回滚是可靠的。

---

# 七、排错

| 现象 | 原因 | 处理 |
|---|---|---|
| `signtool: No certificates were found` | 漏了 `/sm`，查的是用户存储 | 加 `/sm` |
| 重启后 `nvidia-smi` 报错 / 设备"有问题" | 驱动加载失败（签名未被接受） | 跑第六节回滚；确认 `testsigning` 为 Yes、Secure Boot 为 False |
| `TCCSupported` 仍是 0 | 补丁 B 未生效 | 确认打的补丁含 B；确认是打补丁的那个驱动文件被加载 |
| `nvidia-smi -dm 1` 报 `Not Supported` | 该卡走的是另一条判定路径 / 补丁未生效 | 复核补丁 A；确认签名者为测试证书 |
| `nvidia-smi -dm 1` 报 `Unknown Error` | 驱动状态异常 | 重启后重试；确认设备管理器无错误码 |
| 切换后黑屏 | 把显示卡切成了 TCC | 通过 RDP 执行 `nvidia-smi -dm 0 -i <该卡>` 并重启 |
| Windows Update 后失效 | 驱动被替换 | 重新走 Step 1–9；确认已设置 `SearchOrderConfig=0` |

---

# 附录 A — 补丁定位工具

定位工具以 [`tools/tcc_tool_zh.py`](../tools/tcc_tool_zh.py)（中文输出）和
[`tools/tcc_tool.py`](../tools/tcc_tool.py)（英文输出）发布。两者逻辑完全一致，
仅面向用户的提示文字不同。仅依赖标准库；`-v` 可选依赖 `capstone` 做反汇编。

```text
python tcc_tool_zh.py <原始 nvlddmkm.sys> [输出文件] [--apply] [-v]
```

| 退出码 | 含义 |
|---|---|
| 0 | 定位成功（带 `--apply` 时已写出文件） |
| 2 | 未找到补丁 A —— 匹配模式已变，请按附录 B 人工定位 |
| 3 | 参数错误，或补丁位置字节不符 |
| 4 | 出现了预期之外的修改 —— 丢弃输出文件 |

工具**不会原地修改**输入：不带 `--apply` 只做报告；带 `--apply` 写出新文件、重新计算
哈希，并校验**只有预期字节**被修改。

---

# 附录 B — 工具匹配不到时的人工定位

若 `tcc_tool_zh.py` 报"未找到"，说明 NVIDIA 改了编译输出。思路：

1. **找 patch B 更稳**：`TCCSupported` 字符串几乎不会消失。用任意十六进制编辑器或 Python
   搜索 UTF-16LE 的 `TCCSupported`，然后查找引用它的 `lea reg, [rip+disp]`
   （编码为 `48/4C 8D modrm`，其中 `modrm & 0xC7 == 0x05`）。
   在引用点之前约 0x400 字节内找 `40 32 F6`（`xor sil,sil`），改成 `40 B6 01`。
2. **找 patch A**：在该引用点之前找到 `call`，其目标是校验函数；函数尾部形如
   `inc ecx / add rax,0x10 / cmp ecx,<N> / jb <loop> / xor al,al`。
   把最后的 `32 C0` 改成 `B0 01`。
3. 用 `capstone` 反汇编确认修改后确实变成 `mov al,1` / `mov sil,1`，
   且后续指令边界未被破坏（两处都是定长替换，不会错位）。

**核心原则：只做等长替换，且必须验证"只有预期字节被修改"。**

---

# 附录 C — 已验证的参考数据

同一台机器、同一驱动版本下的实测值，仅供对照，不代表你的环境：

| 项目 | 数值 |
|---|---|
| 补丁字节数 | 4（`32 C0`→`B0 01` 及 `40 32 F6`→`40 B6 01` 中实际变动的字节） |
| 签名带来的体积增量 | 约 0.9 MB（证书 + 签名，属正常） |
| WDDM 卡 CUDA 可用显存 | 约 80%（承担桌面合成时） |
| TCC 卡 CUDA 可用显存 | 约 98–99% |
| 从部署到生效所需重启次数 | 2 次 |

---

# 附录 D — 关键结论速查

1. 注册表法**无效**，驱动会重置 `TCCSupported`。
2. 需要**两处**补丁，只打白名单那处不生效。
3. 必须 **test-signing + 自签名 + 关 Secure Boot**。
4. `signtool` 必须加 **`/sm`**。
5. 驱动替换必须走 **PendingFileRenameOperations**（运行中的驱动文件被锁定）。
6. 设备管理器"停用/启用"**不足以**生效，必须**整机重启**。
7. 每次升级驱动都要**重新定位偏移量**。
8. 显示卡**绝不能**切 TCC。
