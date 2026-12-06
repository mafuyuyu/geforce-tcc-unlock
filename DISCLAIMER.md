# Safety and legal notice

This repository documents and automates the modification of a **signed kernel-mode
driver** (`nvlddmkm.sys`) to remove a vendor feature gate. It is published for
research, interoperability and hobbyist use. Read this page in full before running
anything. If you are not sure you can recover the machine, do not start.

## 1. What you are changing

- The NVIDIA kernel driver is replaced with a locally modified copy signed by a
  **self-signed certificate**, and Windows must be booted with **test-signing
  enabled** and **Secure Boot disabled**.
- The modification is not supported by NVIDIA. The vendor signature is invalidated.
- The patched driver makes a device-class check return true for **every** device, so
  code paths that NVIDIA only exercises on professional cards may be activated on
  your consumer card.

## 2. Hard requirements

- The target GPU **must not drive a display**. TCC has no graphics capability.
- The machine must have another adapter (second GPU or iGPU) for display output.
- **Secure Boot off**, **BitLocker off**, administrator rights.
- Physical or out-of-band access to the machine. A remote machine that loses its
  display and network without a recovery path is a service call.

## 3. Risks

| Risk | Consequence |
|---|---|
| GPU switched while it drives the display | Black screen after reboot |
| Driver fails signature validation | GPU shows an error, `nvidia-smi` fails; requires rollback |
| Anti-cheat software | EAC, BattlEye, Vanguard and similar may refuse to run, or ban |
| Driver update | Patch is overwritten; offsets must be located again |
| Modified kernel code | Bug checks (BSOD), instability, data loss, in the worst case an unbootable system |
| Security posture | Test-signing weakens driver signature enforcement for **all** drivers while enabled |

There is **no warranty** of any kind. You are responsible for your hardware, your data
and your accounts.

## 4. Legal

- Modifying a driver you own for interoperability is legal in many jurisdictions, but
  **not everywhere**. Check your local law.
- Doing so may violate the NVIDIA software license / EULA and may void the warranty of
  your card or machine. This project does not encourage or condone license violations.
- This project is **not affiliated with, authorized by, or endorsed by NVIDIA
  Corporation**. NVIDIA, GeForce, Quadro, Tesla and NVS are trademarks of NVIDIA
  Corporation. All trademarks belong to their respective owners.
- No NVIDIA binaries, drivers, SDK files or certificates are distributed here. Only
  original source code and documentation are provided, under the MIT license.

## 5. What not to redistribute

Never publish or share:

- `nvlddmkm*.sys` files, patched or original — they are NVIDIA binaries, tied to a
  driver version and a machine;
- `.cer`, `.pfx`, `.pvk` files or private keys — a leaked private key is a leaked
  signing capability;
- pre-built patched driver packages.

Issues and pull requests must not attach any of the above.

---

# 安全与法律声明（中文）

本仓库记录并自动化了对**已签名内核驱动**（`nvlddmkm.sys`）的修改，以解除厂商的
功能限制，仅供研究、互操作与个人折腾使用。执行前请完整阅读本页。若不确定能否
恢复机器，请不要开始。

## 1. 你在改什么

- 用**自签名证书**签名的修改版驱动替换 NVIDIA 内核驱动，系统需开启
  **test-signing** 并**关闭 Secure Boot**。
- 该修改不受 NVIDIA 支持，原厂签名会失效。
- 补丁让设备类别校验对**所有**设备返回真，可能激活 NVIDIA 原本只在专业卡上
  才走的代码路径。

## 2. 硬性要求

- 目标显卡**不能负责显示输出**，TCC 没有图形能力。
- 机器必须有另一块显卡或核显负责显示。
- **Secure Boot 关闭**、**BitLocker 关闭**、管理员权限。
- 具备现场或带外恢复手段。若远程机器同时失去显示与网络且无恢复通道，只能送修。

## 3. 风险

| 风险 | 后果 |
|---|---|
| 切换了负责显示的显卡 | 重启后黑屏 |
| 驱动签名校验失败 | 设备报错、`nvidia-smi` 不可用，需要回滚 |
| 反作弊软件 | EAC、BattlEye、Vanguard 等可能拒绝运行甚至封号 |
| 驱动更新 | 补丁被覆盖，需重新定位偏移量 |
| 修改内核代码 | 蓝屏、不稳定、数据丢失，极端情况下系统无法启动 |
| 安全态势 | 开启 test-signing 期间，**所有**驱动的签名强制都被削弱 |

本项目**不提供任何担保**。硬件、数据与账号风险由使用者自行承担。

## 4. 法律

- 为自己拥有的硬件做互操作性修改，在许多司法辖区是合法的，但**并非所有地区**。
  请自行确认当地法律。
- 该操作可能违反 NVIDIA 软件许可 / EULA，并可能使显卡或整机保修失效。本项目
  不鼓励、也不支持违反许可的行为。
- 本项目**与 NVIDIA Corporation 无隶属关系**，未获其授权或背书。NVIDIA、GeForce、
  Quadro、Tesla、NVS 是 NVIDIA Corporation 的商标。所有商标归各自所有者。
- 本仓库不分发任何 NVIDIA 二进制、驱动、SDK 文件或证书，仅以 MIT 许可证提供
  原创代码与文档。

## 5. 不要分发这些文件

切勿公开或分享：

- `nvlddmkm*.sys`（无论是否打过补丁）—— 属于 NVIDIA 二进制，且与驱动版本、
  机器强绑定；
- `.cer`、`.pfx`、`.pvk` 或私钥 —— 私钥泄露等同签名能力泄露；
- 预先构建好的补丁驱动包。

Issue 与 PR 中不得附带上述任何文件。
