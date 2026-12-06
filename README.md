# 让 GeForce 用上 TCC

**在消费级 GeForce 显卡上启用 NVIDIA TCC 模式。** 一套可复现的驱动补丁方案，
包含自签名流程、定位工具、端到端验证与明确的回滚路径。

**简体中文** · [English](README.en.md) · [完整指南](docs/guide.zh-CN.md) · [安全与法律声明](DISCLAIMER.md)

> **状态：** 已在 Windows 11 x64 + NVIDIA 581.57 驱动 + GeForce RTX 2070 上完整验证：
> 从 WDDM 切入 TCC，并通过 CUDA 实测可用。其它型号与驱动版本理论上同样适用 ——
> 补丁位置由工具在目标驱动文件中现场定位，从不写死偏移量。

> [!WARNING]
> 本方案修改**已签名的内核驱动**，必须**开启 test-signing**、**关闭 Secure Boot**。
> 绝对不要对负责显示输出的那张显卡执行；也不要在无法现场恢复的机器上执行。
> 动手前请先读 [DISCLAIMER.md](DISCLAIMER.md)。

---

## 为什么

TCC（Tesla Compute Cluster）是 NVIDIA 的纯计算 Windows 驱动模型，只对
Quadro / Tesla / NVS 开放。消费级 GeForce 被拒的原因**不是硬件能力不足**，而是
`nvlddmkm.sys` 内部的一张设备白名单。

切到 TCC 后可以拿到：

| 收益 | 说明 |
|---|---|
| 更多可用显存 | 在同时承担桌面合成的 8 GB 测试卡上，WDDM 下 CUDA 可见约 80%，TCC 下约 98–99%。显存越大的卡起点越高（24 GB 卡在 WDDM 下实测约 93%） |
| 无 TDR 看门狗 | WDDM 下单 kernel 超过约 2 秒会被复位；TCC 没有这个限制 |
| OOM 边界清晰 | 不参与 WDDM 的共享显存超额提交 |
| profiling 更准 | `nvidia-smi` 可给出每进程显存；Nsight 精度更高 |
| 抖动更小 | 不与桌面合成、DPI 缩放、游戏抢占 GPU |

吞吐量的提升通常只有**个位数百分比**；真正确定的收益是显存可用率与不受 TDR 限制。
请先记录基线再评估。

## 原理

驱动内的 `isTeslaComputeDevice(deviceId)` 会遍历专业卡白名单，返回值最终写入注册表
值 `TCCSupported`；`nvidia-smi -dm 1` 依据它决定是否允许切换。本项目验证出**必须打两处**
等长补丁：

| 补丁 | 原始字节 | 改为 | 作用 |
|---|---|---|---|
| **A** | `32 C0`（`xor al,al`） | `B0 01`（`mov al,1`） | 白名单校验恒返回 TRUE |
| **B** | `40 32 F6`（`xor sil,sil`） | `40 B6 01`（`mov sil,1`） | 驱动开机即把 `TCCSupported` 写成 1 |

**只打 A 不生效**：调用链上游还有一个 `jne` 短路分支仍会写入 `0`，TCC 初始化因此被拒
（本项目已实测确认）。补丁 B 正是补上这条路径。两处合计只改 **4 个字节**。

完整链路：

```
打补丁 → 自签名 → bcdedit testsigning on
→ 通过 PendingFileRenameOperations 在下次启动时替换 nvlddmkm.sys
→ 重启 → TCCSupported = 1
→ nvidia-smi -dm 1 → 重启 → TCC 生效
```

手工改注册表 `TCCSupported=1` **无效**，驱动在设备启动时会重置它；在设备管理器里
“停用/启用”显卡也**不够**，必须整机重启。

## 前置条件

| 条件 | 说明 |
|---|---|
| Windows 10/11 **x64** | 已在 Windows 11 + 581.57 验证；签名模式仅适用于 x64 驱动 |
| **另一块显卡 / 核显负责显示** | 打过补丁的卡会失去全部图形能力；切显示卡会直接黑屏 |
| **Secure Boot 已关闭** | test-signing 与 Secure Boot 不兼容 |
| **BitLocker 已关闭** | 避免启动失败时弹出恢复密钥 |
| 管理员权限 | 全流程 |
| Python 3.8+ | 定位工具与 CUDA 脚本，仅用标准库 |
| `signtool.exe` | 随 Windows SDK 安装 |
| `capstone`（可选） | 仅 `-v` 反汇编报告需要 |

远程机器请先准备好 RDP，并阅读完整指南的
[Step 0 安全准备](docs/guide.zh-CN.md#32-step-0--安全准备远程机器必做)。

## 快速开始

以下命令全部以**管理员**身份、在本仓库克隆目录中执行。

```powershell
git clone https://github.com/mafuyuyu/geforce-tcc-unlock.git
cd geforce-tcc-unlock

# 工作目录（指南统一使用 C:\tcc）
New-Item -ItemType Directory -Force C:\tcc | Out-Null
Copy-Item .\tools\tcc_tool_zh.py, .\tools\cuda_check.py, .\tools\cuda_mem.py C:\tcc\ -Force

# 1. 备份当前实际加载的驱动
$drv = (Get-CimInstance Win32_SystemDriver -Filter "Name='nvlddmkm'").PathName
Copy-Item $drv C:\tcc\nvlddmkm_orig.sys -Force
Get-FileHash C:\tcc\nvlddmkm_orig.sys -Algorithm SHA256

# 2. 定位两处补丁点（不写任何文件）
python C:\tcc\tcc_tool_zh.py C:\tcc\nvlddmkm_orig.sys
```

工具应当报告补丁 A **恰好命中 1 处**，并找到补丁 B 的 `sil` 初始化点。
若报“未找到”，请停止操作，改用指南附录 B 的人工定位。

```powershell
# 3. 生成补丁文件；工具会校验只有 4 个字节被修改
python C:\tcc\tcc_tool_zh.py C:\tcc\nvlddmkm_orig.sys C:\tcc\nvlddmkm_patched.sys --apply
```

随后按指南执行：

| 步骤 | 内容 | 指南 |
|---|---|---|
| 4 | 创建测试证书并签名 | [Step 4](docs/guide.zh-CN.md#step-4--创建测试证书并签名) |
| 5 | `bcdedit /set testsigning on` | [Step 5](docs/guide.zh-CN.md#step-5--开启-test-signing) |
| 6 | 排队在下次启动时替换驱动 | [Step 6](docs/guide.zh-CN.md#step-6--排队在下次启动时替换驱动) |
| 7 | **重启 #1**，确认补丁驱动已加载且 `TCCSupported=1` | [Step 7](docs/guide.zh-CN.md#step-7--重启-1加载补丁驱动) |
| 8 | `nvidia-smi -dm 1 -i <目标卡>` | [Step 8](docs/guide.zh-CN.md#step-8--切换到-tcc) |
| 9 | **重启 #2**，确认 TCC 并跑 CUDA 验证 | [Step 9](docs/guide.zh-CN.md#step-9--重启-2验证) |

> [!IMPORTANT]
> 如果 Step 7 里 `TCCSupported` 仍为 `0`，或驱动签名不是 `Valid`，**不要继续**，直接回滚。

## 验证

`nvidia-smi` 显示 `TCC` 只是必要条件，还要证明 CUDA 真的能用：

```powershell
python C:\tcc\cuda_check.py
python C:\tcc\cuda_mem.py
```

`cuda_check.py` 会为每块 GPU 创建 context 并分配 64 MiB；`cuda_mem.py` 报告
CUDA 侧真实可见的显存，TCC 卡应接近标称值。两个脚本都无需安装 CUDA Toolkit，
通过 `ctypes` 调用 `nvcuda.dll`。

## 回滚

单卡切回 WDDM（保留驱动补丁）：

```powershell
nvidia-smi -dm 0 -i <bus_id 或索引>
# 然后重启
```

完整恢复原始驱动、关闭 test-signing、移除测试证书：见
[6.2 彻底恢复](docs/guide.zh-CN.md#62-彻底恢复原始驱动)。
原始文件始终保留在 `C:\tcc\nvlddmkm_orig.sys`，回滚不依赖本工具。

## 常见问题

**能提升性能吗？**
有可能，但幅度有限。确定收益是显存可用率（同时承担桌面合成的 8 GB 测试卡约
80% → 98–99%；24 GB 卡在 WDDM 下本就有约 93%）、不受 TDR 限制、OOM 边界清晰。
LLM / CUDA 推理吞吐通常只提升个位数百分比。

**为什么改注册表不行？**
驱动在每次设备启动时都会把 `TCCSupported` 重置，已实测排除。

**为什么必须两处补丁？**
补丁 A 只让白名单函数返回真；调用链上游的 `jne` 仍会写 `0`，TCC 根本不会初始化。
补丁 B 把这次写入强制为 `1`。

**能切负责显示的那张卡吗？**
不能。TCC 没有显示输出，请用第二块卡或核显负责显示。

**驱动更新后还生效吗？**
不生效。每次升级都会替换文件且偏移变化，必须重新跑定位工具。指南给出了阻止
Windows Update 覆盖驱动的方法。

**会被反作弊拦截吗？**
会。test-signing + 修改过的内核驱动通常无法通过 EAC / BattlEye / Vanguard。
游戏时请双系统或回滚。

**我的型号 / 驱动版本能用吗？**
方法针对驱动逻辑而非型号，工具按字节特征定位，原则上与版本无关；目前仅在
RTX 2070 + 581.57 上实测。若特征匹配不到，见附录 B 的人工定位。

**笔记本独显可以吗？**
不建议：内屏通常直连独显，且机器可能没有其它显示适配器。

## 仓库结构

```
.
├── README.md               # 中文主页（本页）
├── README.en.md            # English README
├── docs/
│   ├── guide.md            # 完整英文指南
│   └── guide.zh-CN.md      # 完整中文指南
├── tools/
│   ├── tcc_tool.py         # 定位 + 打补丁（英文输出）
│   ├── tcc_tool_zh.py      # 逻辑相同，中文输出
│   ├── cuda_check.py       # CUDA 功能验证
│   └── cuda_mem.py         # 可用显存测量
├── tests/                  # 合成 PE 测试，无需 GPU 或驱动
├── DISCLAIMER.md
└── LICENSE
```

## 相关工作

本项目的思路来自公开的逆向工程成果，且并非第一个在消费卡上尝试 TCC 的项目。
在此致谢并说明区别：

- **[GreenDamTan — 启用 NVIDIA 非专业卡的 TCC 模式](https://greendamtan.github.io/2024/01/280637_force_tcc_in_geforce_card/)**
  （2024，中文）：公开描述了白名单表补丁（方法 1）与 `xor al,al → mov al,1`
  （方法 2）。本仓库的补丁 A 就是同一处；本指南补充了必需的补丁 B、签名/替换流程、
  验证与回滚。
- **[LesterLyu/windows-tcc-patcher](https://github.com/LesterLyu/windows-tcc-patcher)**：
  C# WinForms 图形工具，走白名单表（方法 1），带一键 test-signing 与 CUDA VMM 实验。
- **[雨糖科技（RainCandy）魔改驱动](https://raincandy.tech/nvcmpgpu_troubleshoot/)**：
  直接分发解除 TCC 限制的修改版驱动。
- **[Superuser：消费卡切换 TCC/MCDM 的讨论](https://superuser.com/questions/1929620/)**：
  关于驱动层限制的讨论。

本仓库的不同点：采用 A + B 双补丁而非白名单注入；定位工具可按字节特征适配任意
x64 驱动构建；给出完整的签名/替换流程、CUDA 级验证与明确回滚路径；从不分发二进制文件。

## 参与贡献

欢迎 Issue 与 PR，尤其是：

- 定位工具匹配不到的新驱动版本 —— 请附驱动版本、原始文件 SHA-256 与完整工具输出
  （**不要**上传 `.sys` 本身）；
- 其它 GeForce 世代（Turing / Ampere / Ada / Blackwell）的验证结果；
- 指南中的错误修正。

请勿在 Issue / PR 中附带 NVIDIA 驱动二进制、已签名驱动、证书或私钥。

本地测试会构造一个合成 PE 文件，不需要 GPU 或 NVIDIA 驱动：

```bash
python -m unittest discover -s tests -v
```

## 许可证

本仓库的代码与文档使用 [MIT 许可证](LICENSE)。该许可证不授予任何 NVIDIA 软件、
驱动或商标的权利。NVIDIA、GeForce、Quadro、Tesla、NVS 是 NVIDIA Corporation 的商标。
本项目为非官方项目，与 NVIDIA 无隶属关系，也未获其背书。详见 [DISCLAIMER.md](DISCLAIMER.md)。
