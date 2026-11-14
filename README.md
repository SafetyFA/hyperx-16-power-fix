# HP HyperX 16 Pro + RTX 5060 Linux GPU 功耗解锁完整教程

> **HP HyperX OMEN 16-ap1xxx (板号 8F06) + RTX 5060 Laptop + Ryzen 9 9955HX 在 CachyOS 下的四层功耗/散热解锁记录。**
>
> 从 GPU 锁 65W、整机预算卡 160W、风扇读错传感器、到待机风扇冻在满速 ——
> 每一层都有根因分析、实测数据、验证方法和回滚方案。

## 仓库内容

| 文件 | 说明 |
|------|------|
| `README.md` | 本文 —— 完整教程（问题分析 / 四层修复 / 验证 / 回滚 / 常见问题） |
| `apply.sh` | 一键部署：modprobe 配置 + nvidia-powerd drop-in + cpu-power-limit 服务 |
| `verify.sh` | 开机后一键验证：功耗档位、模块状态、GPU 上限 |
| `check-load.sh` | 满载压测：CPU 55W 墙是否生效 + GPU 115W 在负载下的表现 |
| `fix-v2.sh` | 历史脚本：修正 systemd 顺序环 bug（`nvidia-powerd` 与 `ppd` 成环） |
| `cpu-power-limit.service` | 开机设 55W 的 systemd unit 模板 |
| `omen_wmi_boost.conf` | modprobe 参数模板（`boot_mode=performance` 等） |
| `performance-order.conf` | `nvidia-powerd` 的 drop-in（保证 DPFC 协商前档位已是 performance） |

> ⚠️ **备份不随仓库分发。** 历史原件快照（`.OLD` / `.PRE-*` / `ORIGINAL-from-snapshot309`）
> 体积较大且含本机路径，保留在本地 `backup/` 目录，未提交到 GitHub。

## 快速开始

```fish
# 1. 按教程装好 omen_wmi_boost 模块（第一部分），然后：
sudo bash apply.sh

# 2. 重启后验证
sudo bash verify.sh

# 3. 想压测功耗
bash check-load.sh
```

**⚠️ 请先通读下方教程再动手。** 这套改动涉及内核模块参数、systemd 服务和 `ryzenadj`
写入 EC，虽然每一步都可回滚，但顺序错了会触发熔断或功耗腰斩。

---

## 适用设备

- **型号**: HP HyperX OMEN Gaming Laptop 16-ap1xxx
- **板号**: 8F06
- **BIOS**: F.02
- **GPU**: NVIDIA GeForce RTX 5060 Laptop (8GB GDDR7)
- **CPU**: AMD Ryzen 9 9955HX (Fire Range, Zen5, 16C/32T)
  > ⚠️ 早期版本此文档误写为 8940HX，已更正。以 `cat /sys/class/dmi/id/product_version` 和 `lscpu` 为准。
- **内存**: DDR5 (双通道)
- **适配器**: 200W
- **系统**: CachyOS Linux (Arch-based)
- **引导器**: Limine
- **内核**: 7.2.4-1-cachyos (滚动更新，本文实测于 7.2.6-1-cachyos)
- **NVIDIA 驱动**: 615.71.09

---

## 问题描述

这台机器在 Linux 下有**四层**独立的功耗/散热问题，必须逐层解开。只修第一层是「能跑」，四层全修才是「跑满又安静」。

### 第 1 层: GPU 被锁在 65W

- `nvidia-smi` 显示 `enforced.power.limit: 65W`
- 空载时功耗限制能到 93W，但一有 GPU 负载就被固件强制拉回 65W
- Dynamic Boost 未生效
- `nvidia-powerd` 日志报 `ERROR! DPFC failed (2 8 13)`

**根本原因**: HP BIOS 固件没有向 Linux 发送 OMEN 专有的 WMI 命令 (CTGP/DTGP)，导致 nvidia-powerd 无法提升 GPU 功耗预算。

**→ 见「第一部分: GPU 功耗解锁」**

### 第 2 层: 整机总预算被卡在 160W

修完第 1 层后 GPU 空载确实能到 115W，但**只要 CPU 一吃功耗，GPU 上限立刻被砍**：

| CPU 功耗 | GPU 上限 | 合计 |
|---------|---------|------|
| 44W | 115W | 159W |
| 54W | 105W | 159W |
| 74W | 85W | 159W |

**加起来永远是 ~160W**，不管温度多低、风扇多快。而 Windows 下双烤是 `CPU 80W + GPU 115W = 195W`。

**根本原因**: HP 固件用 WMI 命令 `0x29` 设置「整机功耗预算」。Windows 的 OMEN 工具会发，**Linux 从来不发** → 固件 `NPCF.DATP` 停留在 0 → 回退到 EC 出厂默认预算 (~160W)。这是 `omen_wmi_boost` 源码注释里明写的。

> ⚠️ **第 2 层会复发。** 内核更新触发模块重建时，如果编到一份没打补丁的旧源码，
> `power_budget` 参数就会整个消失，**GPU 上限从 115W 静默掉回 105W**，
> 而且不会有任何报错弹窗。2026-09-30 就中过一次。见 3.6 节。

**→ 见「第三部分: 整机功耗预算 (WMI 0x29)」**

### 第 3 层: 风扇控制器看不见 CPU 温度

`omen-wmi-fan-control` 只读 `nvidia-smi` 的 GPU 温度，**从不读 CPU Tctl**。结果 CPU 已经 90°C，GPU 才 46°C，控制器觉得「很凉快」，风扇卡在 3200rpm 不动。

```text
CPU Tctl = 90°C  ← 控制器看不见
GPU      = 46°C  ← 控制器只看这个 → 只给 50% 风扇
```

**根本原因**: 传感器源只有一个，且是错的那个。

**→ 见「第四部分: 风扇控制器读取 CPU 温度」**

### 第 4 层: 风扇转速冻住，待机反而最吵

修完第 3 层后温度是准的了，但**风扇转速根本不跟着降**。实测：

```text
fan=60%  出现 271 次   ← 从开机起冻死在同一个值
fan=100% 出现   8 次   ← 温度摸到 72°C 冲上去，之后再也没降下来

workload=1 (挡住降速)  74 次
workload=0 (允许降速)   0 次   ← 5 分钟内一次都没被允许降速
```

结果就是**待机 48°C 却吹着满速风扇**，比满载还吵。

**根本原因**: 判断「机器是否在忙」的门槛是 `clock ≥ 1000MHz`，而 GPU 空载时钟就有
2.4GHz —— 这条**永远成立** → 永远「在忙」 → 降速逻辑直接被 `return` 掉。

**→ 见「第四部分 4.6: 风扇降不下来 / 待机 100% 全速」**

---

## 解决方案概览

| 层 | 问题 | 解决方法 | 现象验证 |
|----|------|----------|----------|
| 1 | GPU 被锁 65W | `acpi_osi` 内核参数 + `omen_wmi_boost` 模块 | `ctgp=1 dtgp=1`，空载 `enforced.power.limit=115W` |
| 2 | 整机预算卡 160W | `power_budget=1600` (WMI 0x29 → 200W) | CPU 满载时 GPU 上限仍是 `115.00W` |
| 3 | 风扇不跟 CPU | 控制器取 `max(GPU, CPU Tctl)` | CPU 68°C → 风扇 4400rpm |
| 4 | 风扇转速冻住 | `workload_clock_mhz` 1000→4000、`active_fan_floor` 50→35 | 待机 3581 → **2807rpm**，且能正常升降 |
| - | CPU 功耗墙 | `ryzenadj` 55W + timer 每 5 分钟重申 | 满载稳定 55W |
| - | 内核更新复发（第 2 层） | 重建脚本自动同步唯一源码 + `power_budget` 防呆闸门 | 开机日志 `synced source from ...` |

---

## 第一部分: GPU 功耗解锁

### 步骤 1: 添加 acpi_osi 内核参数

让 HP 固件暴露更多 ACPI 功能。

```fish
# 编辑 limine 配置
sudo nvim /etc/default/limine
```

修改 `KERNEL_CMDLINE[default]` 行，在末尾添加 `acpi_osi=\"Windows 2022\` 参数:

```
KERNEL_CMDLINE[default]+="quiet nowatchdog splash rw rootflags=subvol=/@ root=UUID=你的UUID pcie_aspm=off nvme_core.default_ps_max_latency_us=0 acpi_osi=! acpi_osi=\"Windows 2022\""
```

```fish
# 更新引导配置
sudo limine-update

# 重启
sudo reboot
```

**验证**:

```fish
cat /proc/cmdline
# 应包含 acpi_osi=! acpi_osi="Windows 2022"
```

**效果**: GPU 功耗限制从 65W 提升到 ~95W，但还不够。

**回退方法**: 再次编辑 `/etc/default/limine`，删除 `acpi_osi` 相关参数，然后 `sudo limine-update && sudo reboot`。

> ⚠️ **注意：上面的写法在 limine 下实际不生效（2026-11-14 实测）。**
>
> `limine-entry-tool` 是 **ELF 二进制**，不是 bash 脚本，它解析 `/etc/default/limine`
> 时**不套用 bash 的引号转义规则**，`\"` 会被原样保留。所以按上面一字不差地抄，
> 最终 `/proc/cmdline` 里是：
>
> ```text
> acpi_osi=\"Windows 2022\          ← 反斜杠是字面字符，结尾引号也丢了
> ```
>
> 内核于是注册出一个错误的字符串：
>
> ```text
> ACPI: Added _OSI(\"Windows 2022\)  ← 不等于 "Windows 2022"
> ```
>
> 固件查 `_OSI("Windows 2022")` 永远匹配不上，**这个参数等于白设**。
>
> 这个坑极难自己发现：用 bash 手工 `source` 这份配置，解析结果是对的
> （`acpi_osi="Windows 2022"`），只有真正走 limine 才会出错。
>
> **如果要写对**，用反斜杠转义空格，不要用引号：
>
> ```bash
> KERNEL_CMDLINE[default]+="... acpi_osi=! acpi_osi=Windows\ 2022"
> ```
>
> 验证两条都要过：
>
> ```fish
> cat /proc/cmdline | grep -o 'acpi_osi.*'
> # 对: acpi_osi=! acpi_osi=Windows 2022
>
> sudo journalctl -k | grep "Added _OSI"
> # 对: ACPI: Added _OSI(Windows 2022)
> ```
>
> **但本机实测：这个参数坏了也不影响 GPU 解锁。** `omen_wmi_boost` 走的是 HP 自己的
> WMI 通道（CTGP/DTGP + `0x29` 整机预算），源码里没有任何 `_OSI` 依赖。
> 本机从 2026-09-21 起参数就是坏的，GPU 照样能到 115W。
> **改 ACPI 参数有进不去系统的风险，收益不明时不要动。**

---

### 步骤 2: 安装 omen_wmi_boost 模块

这是核心修复，通过 WMI 调用启用 CTGP/DTGP，让固件释放完整功耗。

```fish
# 安装编译依赖
sudo pacman -S --needed clang llvm base-devel

# 克隆仓库
cd /tmp
git clone https://github.com/IzzieBoopers/5080-Unlock_Linux.git
cd 5080-Unlock_Linux

# 编译安装 (板号 8F06 不在默认列表，需 --force-unsupported)
sudo env LLVM=1 CC=clang LD=ld.lld ./install.sh --force-unsupported
```

**加载模块**:

```fish
sudo modprobe omen_wmi_boost boot_mode=performance auto_boost=1 persist=1
```

**验证**:

```fish
cat /sys/kernel/omen_wmi_boost/gpu_state
# 应显示: ctgp=1 dtgp=1 dstate=0

cat /sys/kernel/omen_wmi_boost/last_error
# 应为空或无关键错误
```

**编译常见错误排错**:

| 错误 | 解决方法 |
|------|----------|
| `Kernel headers not found` | `sudo pacman -S linux-cachyos-headers` |
| `LLVM/Clang not found` | `sudo pacman -S clang llvm` |
| `modpost error` | 确认内核版本，更新系统 |
| 板号不支持报错 | 已使用 `--force-unsupported`，可忽略 |

---

### 步骤 3: 验证 GPU 功耗解锁

```fish
# 监控功耗 (每秒刷新)
nvidia-smi --query-gpu=power.draw,enforced.power.limit --format=csv -l 1
```

**开游戏压测**，观察:
- `enforced.power.limit` 应动态变化，最高可达 **115W** (而非锁死 65W)
- `power.draw` 峰值应超过 **100W**

**预期结果对比**:

| 指标 | 修复前 | 修复后 |
|------|--------|--------|
| enforced.power.limit (负载) | 锁死 65W | 85W-115W 动态 |
| power.draw 峰值 | ~65W | 111W+ |
| nvidia-powerd 日志 | DPFC failed | 无错误 |

**注意**: 功耗限制在 85W-115W 之间波动是 **正常行为**，这是 Dynamic Boost 在 CPU 和 GPU 之间动态分配功耗。当 CPU 占用高时，GPU 上限被压低以保持整机总功耗不超标。

---

### 步骤 4: 设置开机自启

`install.sh` 应该已自动配置了 systemd 服务，验证一下:

```fish
# 检查服务状态
systemctl status omen-wmi-boost-verify.service
systemctl is-enabled omen-wmi-boost-verify.service

# 如果未启用，手动启用
sudo systemctl enable omen-wmi-boost-verify.service
```

**重启后验证**:

```fish
sudo reboot

# 重启后:
cat /sys/kernel/omen_wmi_boost/gpu_state
# 应显示 ctgp=1 dtgp=1
```

**卸载/回退方法**:

```fish
cd /tmp/5080-Unlock_Linux
sudo ./install.sh --uninstall
# 或
sudo modprobe -r omen_wmi_boost
```

---

### 步骤 5: 修复内核更新后的自动重建 (重要)

**这是一个已知会遇到的坑**。CachyOS 滚动更新内核后，`omen-wmi-boost-verify.service` 开机时会自动重建模块，但原版重建脚本 `/usr/local/sbin/omen-wmi-boost-rebuild` 用 **gcc** 编译，而 CachyOS 内核是 **Clang** 构建的，导致编译失败、模块加载失败、GPU 功耗回落到 95W（无 CTGP/DTGP 解锁）。

**故障现象** (2026-09-23 实测, 内核 7.2.4 → 7.2.6 更新后):

```fish
cat /sys/kernel/omen_wmi_boost/gpu_state
# cat: /sys/kernel/omen_wmi_boost/gpu_state: 没有那个文件或目录

systemctl status omen-wmi-boost-verify.service
# Active: failed (Result: exit-code)
# gcc: error: unrecognized command-line option '-improved-fs-discriminator=true'
# make[3]: *** [scripts/Makefile.build:289: omen_wmi_boost.o] 错误 1
```

**根因**: `-improved-fs-discriminator=true` 是 Clang 专属编译参数，GCC 不认识。原重建脚本第 52 行 `make -C "$KDIR" M="$SRCDIR" modules` 没有携带 `LLVM=1 CC=clang` 环境变量。

#### 修复方法 A: 手动临时恢复 (立即生效)

```fish
# /tmp 在重启后会被清空，需重新克隆
cd /tmp
git clone https://github.com/IzzieBoopers/5080-Unlock_Linux.git
cd 5080-Unlock_Linux
sudo env LLVM=1 CC=clang LD=ld.lld ./install.sh --force-unsupported
sudo modprobe omen_wmi_boost boot_mode=performance auto_boost=1 persist=1
cat /sys/kernel/omen_wmi_boost/gpu_state
```

#### 修复方法 B: 永久修复重建脚本 (推荐，一次修复永久有效)

修改 `/usr/local/sbin/omen-wmi-boost-rebuild`，让它自动检测内核是否为 Clang 构建并切换工具链。

将原脚本中这段:

```bash
logger -t "$TAG" -p user.info "Rebuilding omen_wmi_boost for kernel ${KVER}"

make -C "$KDIR" M="$SRCDIR" clean 2>/dev/null || true
make -C "$KDIR" M="$SRCDIR" modules
make -C "$KDIR" M="$SRCDIR" modules_install
```

替换为:

```bash
logger -t "$TAG" -p user.info "Rebuilding omen_wmi_boost for kernel ${KVER}"

# CachyOS/Arch kernels are built with Clang. External modules must be built
# with the same toolchain, otherwise clang-only flags (e.g.
# -improved-fs-discriminator=true) break the gcc build.
if [[ -f "${KDIR}/.config" ]] && grep -q "^CONFIG_CC_IS_CLANG=y" "${KDIR}/.config"; then
	if command -v clang >/dev/null 2>&1 && command -v ld.lld >/dev/null 2>&1; then
		export LLVM=1 CC=clang LD=ld.lld
		logger -t "$TAG" -p user.info \
			"kernel ${KVER} is Clang-built; rebuilding with LLVM=1 CC=clang"
	else
		logger -t "$TAG" -p user.err \
			"omen_wmi_boost: kernel ${KVER} is Clang-built but clang/lld missing (pacman -S clang llvm)"
		mark_rebuild_needed
		exit 1
	fi
fi

make -C "$KDIR" M="$SRCDIR" clean 2>/dev/null || true
make -C "$KDIR" M="$SRCDIR" modules
make -C "$KDIR" M="$SRCDIR" modules_install
```

一次性命令 (fish shell):

```fish
# 1. 编辑脚本 (推荐 nvim/nano 手动改)
sudo nvim /usr/local/sbin/omen-wmi-boost-rebuild

# 2. 测试重建
sudo /usr/local/sbin/omen-wmi-boost-rebuild (uname -r)

# 3. 查看日志确认走 Clang 路径
journalctl -t omen-wmi-boost --since "5 min ago" --no-pager
```

**修复成功的标志**:

```
omen-wmi-boost: kernel 7.2.6-1-cachyos is Clang-built; rebuilding with LLVM=1 CC=clang
omen-wmi-boost: omen_wmi_boost installed for kernel 7.2.6-1-cachyos: /lib/modules/.../omen_wmi_boost.ko.zst
```

#### 修复后验证

```fish
sudo systemctl restart omen-wmi-boost-verify.service
systemctl status omen-wmi-boost-verify.service --no-pager | head -8
# 期望: Active: active (exited), status=0/SUCCESS

cat /sys/kernel/omen_wmi_boost/gpu_state
nvidia-smi --query-gpu=power.draw,enforced.power.limit --format=csv
# 期望: enforced.power.limit = 115.00 W
```

**前置依赖**: 确保 Clang 已安装且不会被卸载:

```fish
sudo pacman -S clang llvm
```

---

### 步骤 6: 最终重启验证 (端到端)

修复完成后建议重启一次，验证完整开机链路:

```
内核更新 → modules-load.d 自动加载 → (若模块缺失) 重建脚本用 clang 编译 → verify 服务确认 ctgp=1 dtgp=1
```

**重启后 3 条检查命令**:

```fish
# 1. 模块是否自动加载
cat /sys/kernel/omen_wmi_boost/gpu_state

# 2. 服务是否成功
systemctl status omen-wmi-boost-verify.service --no-pager | head -8

# 3. GPU 功耗限制
nvidia-smi --query-gpu=power.draw,enforced.power.limit --format=csv
```

**通过标准**:
- 服务 `status=0/SUCCESS`
- 功耗限制显示 **115W** (不是 95W 或 65W)
- `gpu_state` 文件存在

**关于 `ctgp=0 dtgp=0` 的说明**: 加载参数 `auto_boost=1` 时，模块在 **GPU 空闲时会清除 boost 标志** (省电, `dstate=0` 表示 GPU 空闲)，**一旦有负载自动重新设置为 1**。所以空闲时看到 `ctgp=0` 属正常，开游戏负载下应变回 `ctgp=1 dtgp=1`。

**负载下最终验证**:

```fish
# 终端1: 监控
watch -n 1 'cat /sys/kernel/omen_wmi_boost/gpu_state; nvidia-smi --query-gpu=power.draw,enforced.power.limit --format=csv'

# 终端2: 开游戏
```

| 指标 | 期望值 |
|------|--------|
| `ctgp` / `dtgp` (负载下) | 1 / 1 |
| `enforced.power.limit` | 保持 115W (而非掉回 65W) |
| `power.draw` 峰值 | 超过 100W，最高接近 111W |

---

## 第二部分: CPU 功耗限制 (建议)

不限制 CPU 也可以跑，但加上「整机预算 200W」后（第三部分），CPU 无限制时满载能到 104W，
`CPU + GPU` 合计 219W **超过 200W 适配器**，可能触发适配器保护掉电。

所以限到 55W 是和第三部分**配套**的：`55W CPU + 115W GPU = 170W`，留 30W 余量给外设。

> **2026-09-29 改动**：原为 65W。实测 CPU 65W 时 GPU 水位被压到 ~94W（游戏 368 个采样：中位 94W、
> 平均 97W、峰值 110W），CPU+GPU 争同一个整机预算池。降到 55W 后 CPU 满载 3.5 分钟
> Tctl 只到 57.4°C（65W 时是 61°C），给 GPU 腾出更多预算空间。

### 步骤 1: 安装 ryzenadj

```fish
paru -S ryzenadj
```

### 步骤 2: 查看当前 CPU 功耗状态

```fish
sudo ryzenadj -i
```

**注意**: 在 AMD Fire Range (Ryzen 9 9000HX 系列，如本机 9955HX) 上，`ryzenadj -i` 监控功能不工作，但**设置功耗限制仍然有效**。

判断限制是否生效，不要用 `-i`，直接量满载功耗 (见步骤 4)。

### 步骤 3: 设置功耗限制

```fish
# 55W 限制 (三个参数都设为相同值)
# STAPM = 长期稳定功耗墙
# Fast Limit = 短时睿频功耗墙
# Slow Limit = 持续功耗墙
sudo ryzenadj --stapm-limit=55000 --fast-limit=55000 --slow-limit=55000
```

**为什么是 55W**: 55W CPU + 115W GPU = 170W，加上内存/SSD/屏幕约 180~190W，**在 200W 适配器内有余量**，
而且 CPU 和 GPU 共享整机预算池，CPU 让出的每一瓦都会流向 GPU。
设 75W 时实测 CPU 可跑到 104W (见下文「限制为什么会丢」)，合计 219W 已经超过适配器。
想更激进可以回 65000 (合计 ~190W)，但实测 GPU 水位会掉到 ~94W。

> ⚠️ **限制会丢！** 实测记录：16:47 手动设 55W → 满载读数 54W 正常 → 几小时后再测变成 **104W**。
> 原因是写 HP `performance` 热档位 (WMI 0x1a) 会让 EC/SMU 重载自己的功耗表，把 ryzenadj 写的值冲掉。
> **光设一次不管用**，必须有重申机制，见步骤 5。

### 步骤 4: 验证

```fish
# 安装 turbostat
sudo pacman -S turbostat

# 监控 CPU 功耗 (每2秒刷新)
sudo turbostat --show PkgWatt -a 2

# 跑 CPU 压测 (另一个终端)
stress-ng --cpu $(nproc) --timeout 30s
# 或者直接开游戏
```

### 步骤 5: 持久化 (三层，缺一不可)

只建一个开机 service 是**不够的** —— 它只在开机跑一次，之后限制被冲掉就再也回不来。需要三处：

#### 5.1 开机设置

```fish
sudo tee /etc/systemd/system/cpu-power-limit.service << 'EOF'
[Unit]
Description=Limit CPU power to 55W
# 等 performance 档位生效、PCI config 空间释放，否则 ryzenadj 的 /dev/mem
# 内核写会被拒绝: "Unexpected write to kernel-exclusive config offset b8"
After=multi-user.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStartPre=/usr/bin/powerprofilesctl set performance
ExecStartPre=/bin/sleep 2
# 重试: 开机后第一次 PCI config 写可能被内核拒绝
# 55000 mW = 55W STAPM/fast/slow，CPU+GPU = 170W，在 200W 适配器内
ExecStart=/bin/sh -c 'for i in 1 2 3 4 5; do /usr/sbin/ryzenadj --stapm-limit=55000 --fast-limit=55000 --slow-limit=55000 && exit 0; echo "retry $i"; sleep 2; done; exit 1'

[Install]
WantedBy=multi-user.target
EOF
```

#### 5.2 写完 performance 之后重申 (关键)

`/etc/systemd/system/omen-wmi-fan-control.service` 的 `[Service]` 段里，**在 `ExecStart` 之后**加：

```ini
# 必须是 ExecStartPost 不是 Pre —— 顺序是重点:
# 先写 performance (会冲掉限制)，再补 ryzenadj
ExecStartPost=/bin/sh -c '/usr/sbin/ryzenadj --stapm-limit=55000 --fast-limit=55000 --slow-limit=55000 || true'
```

#### 5.3 每 5 分钟兜底重申

```fish
sudo tee /etc/systemd/system/cpu-power-limit-refresh.service << 'EOF'
[Unit]
Description=Re-assert the 55W CPU power cap

[Service]
Type=oneshot
ExecStart=/bin/sh -c 'for i in 1 2 3; do /usr/sbin/ryzenadj --stapm-limit=55000 --fast-limit=55000 --slow-limit=55000 && exit 0; echo "retry $i"; sleep 1; done; exit 1'
EOF

sudo tee /etc/systemd/system/cpu-power-limit.timer << 'EOF'
[Unit]
Description=Re-assert the 55W CPU power cap periodically

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min
# Unit= 必须写: cpu-power-limit.service 有 RemainAfterExit=yes，
# 直接 start 已激活的 unit 是 no-op，永远不会重跑
Unit=cpu-power-limit-refresh.service

[Install]
WantedBy=timers.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable cpu-power-limit.service cpu-power-limit.timer
```

> `cpu-power-limit-refresh.service` 故意**不带** `RemainAfterExit`，也**不带** `powerprofilesctl` 和 `sleep 2` ——
> 运行中档位已经是 performance，刷新必须足够便宜才能每 5 分钟跑一次。

### 验证持久化

```fish
# timer 是否在排程
systemctl list-timers cpu-power-limit.timer

# 触发后立刻压测，看 CPU 是不是稳定在 55W
sudo systemctl start cpu-power-limit-refresh.service
for i in (seq 1 8); openssl speed -seconds 30 sha256 >/dev/null 2>&1 &; end
watch -n2 'cat /sys/class/powercap/intel-rapl:0/energy_uj'
```

**期望**: 满载读数稳定在 **55W 左右** (51~57W)，不会飘到 100W+。

### 取消 CPU 功耗限制

```fish
# 临时取消
sudo ryzenadj --stapm-limit=0 --fast-limit=0 --slow-limit=0

# 如果创建了 systemd 服务，也要禁用
sudo systemctl disable cpu-power-limit.service
sudo systemctl stop cpu-power-limit.service
```

---

## 第三部分: 整机功耗预算 (WMI 0x29)

**这是最容易被漏掉的一层。** 第一部分做完后 GPU 空载能到 115W，看起来「修好了」，
但只要 CPU 一吃功耗 GPU 就被砍 —— 很容易误判成「Dynamic Boost 还是没生效」或「温度保护」。

### 3.1 现象：一道 160W 的铁墙

满载时同步采样 CPU 功耗 (`intel-rapl`) 和 GPU 上限：

```text
CPU 44W + GPU 115W = 159W
CPU 54W + GPU 105W = 159W
CPU 74W + GPU  85W = 159W      ← 加起来永远 159~160W
```

**换过风扇、把温度从 93°C 压到 66°C，合计仍是 159W** —— 所以
**不是温度问题，是功耗预算问题**。（本机曾一度误判为「风扇→温度→EC 砍功耗」，已推翻。）

对照 Windows 双烤 (AIDA64 FPU + FurMark)：`CPU 80W + GPU 115W ≈ 195W`。
**硬件能力就是 200W，Linux 只拿到 160W，差的 40W 就是这个没被设置的预算。**

### 3.2 根因：源码注释白纸黑字

`omen_wmi_boost.c` 对 WMI `0x29` 的说明 (原文)：

```c
 * 0x29 sets the total platform power budget.
 *
 * DSDT GM29 (WMI command type 0x29) does:
 *     Local1 = WBUF[3]
 *     if (Local1 < 0xFF) {
 *             NPCF.DATP = Local1 * 8;      // units of 125 mW
 *             CMSW(0x2A, Local2);
 *             Notify(NPCF, 0xC0);          // tells the NVIDIA driver to re-read
 *     }
 * ...
 * NPCF.DATP defaults to Zero, so without this command the firmware falls back
 * to the EC default budget, the platform never allocates anything extra to the
 * GPU, and nvidia-smi reports "Requested Power Limit: N/A" (Dynamic Boost
 * inactive). Windows' OMEN tooling sends this command; Linux never did.
```

三个自检点全对得上：

| 自检项 | 你的机器 |
|--------|----------|
| `power_budget` 模块参数 | `0` (= 不发送) |
| `nvidia-smi -q -d POWER` 的 `Requested Power Limit` | `N/A` (注释里说的症状) |
| CPU+GPU 合计 | ~160W (EC 出厂默认) |

### 3.3 关键：单位是 8 倍关系 (踩过的坑)

```text
DSDT:      DATP = 字节 × 8   (单位 125mW)
           实际瓦数 = 字节 × 8 × 0.125 = 字节        → 字节本身就是瓦数
模块计算:  字节 = power_budget ÷ 8                    → 差了 8 倍！
```

所以 **`power_budget=200` 实际只设了 25W**（实测 GPU 上限从 115W 掉到 86W）。
要 200W 必须传 **`power_budget=1600`** (1600 ÷ 8 = 200 字节 = 200W)。

模块自带的守卫也验证过：`units = 1600/8 = 200 ≤ 0xFE(254)`，DSDT 侧 `200 < 0xFF(255)`，都合法。

### 3.4 修改

`/etc/modprobe.d/omen_wmi_boost.conf` 的 `options` 行末尾加 `power_budget=1600`：

```fish
sudo nano /etc/modprobe.d/omen_wmi_boost.conf
# options 行加上 power_budget=1600
```

再给风扇服务加启动前两步，保证每次服务启动都重设预算：
`/etc/systemd/system/omen-wmi-fan-control.service` 的 `[Service]` 段：

```ini
# 顺序很重要: 先写模块参数，再触发 performance_apply()
# (platform_budget_set 必须在 WMI 0x1a 热档位写入之后，固件才认)
ExecStartPre=/bin/sh -c 'echo 1600 > /sys/module/omen_wmi_boost/parameters/power_budget || true'
ExecStartPre=/bin/sh -c 'echo 1 > /sys/kernel/omen_wmi_boost/performance || true'
```

> `|| true` 是故意的：预算写失败**绝不能**让风扇控制器起不来，散热优先级高于功耗预算。

### 3.5 验证

```fish
sudo systemctl restart omen-wmi-fan-control.service
sudo journalctl -k -n 30 --no-pager | grep -i budget
```

```text
platform power budget: requested 1600 W (byte 200)
platform budget readback: 36 00 00 00 00 00 00 c8  (ATPP/8 = 200 -> 1600 W)
                                                               ↑ 0xc8 = 200 = 真正的瓦数
```

**功能验证**（这才是真凭实据）：压 CPU 60 秒，看 GPU 上限会不会掉：

```fish
for i in (seq 1 15); openssl speed -seconds 62 sha256 >/dev/null 2>&1 &; end
watch -n4 'nvidia-smi --query-gpu=enforced.power.limit --format=csv,noheader'
```

**期望**: 全程 `115.00W`，**一次都不掉**（修复前会掉到 85~105W）。

> ℹ️ **日志显示 bug (无害)**: 内核打印 `requested 1600 W` 是模块的日志标签算错了 8 倍，
> 实际生效的是 `readback` 里的 `c8 = 200W`。功能正确，别被它吓到。

### 3.6 内核更新后 115W 掉回 105W (2026-09-30 翻车记录)

**这一层是会复发的。** 9/30 系统更新把内核从 `7.2.6` 升到 `7.2.8`，更新完 `power_budget`
参数整个消失了，GPU 上限从 115W 掉回 105W，3.1 里那道 160W 铁墙原样回来了。

**五条铁证**：

```text
1. 开机日志
     omen_wmi_boost: unknown parameter 'power_budget' ignored
     sh: /sys/module/omen_wmi_boost/parameters/power_budget: 权限不够
                                     ↑ sysfs 对"文件不存在"返回 EACCES，不是"找不到"

2. 模块字符串对比
     7.2.6 的 omen_wmi_boost.ko   含 "power_budget"   ✓
     7.2.8 的 omen_wmi_boost.ko   不含                ✗

3. 两份源码漂移
     /usr/src/omen_wmi_boost/omen_wmi_boost.c              1253 行  9-23  ← 重建脚本用这份
     ~/Documents/ds/omen_wmi_boost-src/omen_wmi_boost.c    1356 行  9-27  ← 打过补丁的
     差的 103 行全是 power_budget / 0x29 / 0x2a / DATP / ATPP / TPPA

4. 本次开机 "platform power budget" 日志  0 条

5. 实测 CPU + GPU上限 = 159 / 160 / 159 / 159   ← 恒等 160W
```

**根因（大白话）**：打过补丁的源码有**两份**，一份在 `~/Documents`（新的），一份在
`/usr/src`（旧的），重建脚本只认 `/usr/src` 那份。内核一更新，自动重建跑去编译了那份
**没打补丁的旧代码** → 编出来的模块没有 `power_budget` 这个开关 → `modprobe` 配置里的
`1600` 被当成"不认识的参数"直接丢掉 → WMI `0x29` 从没发出去 → 固件退回出厂 160W 预算。

> `dkms status` 里只有 `openrazer`，`omen_wmi_boost` **不在 DKMS 里**，
> 全靠 `/usr/local/sbin/omen-wmi-boost-verify.service` 在开机时判断要不要重建。

**修复**：

第 1 步 —— 把打过补丁的源码覆盖到 `/usr/src/omen_wmi_boost/`。

第 2 步 —— 改造 `/usr/local/sbin/omen-wmi-boost-rebuild`，加两段（新增行）：

```bash
# 唯一真相源 —— 打过 200W 整机预算 (WMI 0x29) 补丁的源码在这里
# 改成你自己的存放路径（须是 root 可读、且你本人可写的目录）
CANON_SRC=/usr/src/omen_wmi_boost-canon

# ---- 从唯一真相源同步，挡住"改了补丁没同步"这类事故 ----
if [[ -f "${CANON_SRC}/omen_wmi_boost.c" ]]; then
    install -m 644 "${CANON_SRC}/omen_wmi_boost.c" "${SRCDIR}/omen_wmi_boost.c"
    if [[ -f "${CANON_SRC}/Makefile" ]]; then
        install -m 644 "${CANON_SRC}/Makefile" "${SRCDIR}/Makefile"
    fi
    logger -t "$TAG" -p user.info "omen_wmi_boost: synced source from ${CANON_SRC}"
else
    logger -t "$TAG" -p user.warning "omen_wmi_boost: canonical source missing; building whatever is in ${SRCDIR}"
fi

# ---- 防呆闸门: 源码必须带 power_budget 补丁，否则拒绝构建 ----
# 宁可开机报错提醒，也不要静默编译出一个"能用但功耗腰斩"的模块
if ! grep -q "module_param(power_budget" "${SRCDIR}/omen_wmi_boost.c"; then
    logger -t "$TAG" -p user.err \
        "omen_wmi_boost: source is MISSING the power_budget (WMI 0x29) patch — refusing to build"
    mark_rebuild_needed
    exit 1
fi
```

两段各管一件事：

| 段 | 作用 | 失败时的表现 |
|----|------|------------|
| 同步 | 每次编译前把唯一真相源抄进构建目录 | 日志 `synced source from ...` |
| 闸门 | 源码没补丁就**拒绝编译** | 日志 `refusing to build`，开机立刻看得见，不会静默装上残缺模块 |

**验证**（三条都过才算修好）：

```fish
# 1. 参数回来了
ls /sys/module/omen_wmi_boost/parameters/
# 必须含 power_budget

# 2. 预算真的发出去了
sudo journalctl -k | grep -i budget
# platform power budget: requested 1600 W (byte 200)
# platform budget readback: ... 00 c8        ← 0xc8 = 200W

# 3. 压 CPU，GPU 上限不掉
watch -n4 'nvidia-smi --query-gpu=enforced.power.limit --format=csv,noheader'
```

**判定标准（大白话）**：`CPU 实际功耗 + GPU 上限` 加起来必须**超过 160W**。

```text
坏:  54 + 105.11 = 159W   ← 恒等于 160，就是 3.1 那道铁墙
好:  55 + 115.00 = 170W   ← 突破 160W 天花板
```

> ⚠️ **重载模块会短暂冲掉 CPU 限制。** `boot_mode=performance` 让 EC/SMU 重载自己的功耗表，
> 把 `ryzenadj` 写的 55W 一起冲掉，要等风扇服务的 `ExecStartPost` 补写（实测约 16 秒）。
> 本次重载就在这 16 秒里冲到 100°C 触发熔断，随后自动解除。**正常开机不会有这个空档**
> （开机时 CPU 是冷的）。这就是三重持久化必须存在的原因。

**教训**：任何"两份源码"的设计都一定会漂移。要么只留一份，要么让脚本每次自动同步 ——
现在是后者。

---

## 第四部分: 风扇控制器读取 CPU 温度

### 4.1 症状

手动 `echo 100 | sudo tee /sys/kernel/omen_wmi_boost/fan_speed` 设到 100%，
**4 秒后就被控制器拽回 78%**：

```text
你:     fan_speed = 100
控制器: active: fan=78% speed=42      ← 每 4 秒覆盖一次
结果:   4219 RPM，而不是上限 5900 RPM
```

换算关系 (`percent_to_speed`):
```text
speed = 15 + (50-15) × 百分比 ÷ 100
  78% -> 42 -> 4219 RPM
 100% -> 50 -> 5900 RPM  ← 这台机器的风扇上限
```

### 4.2 根因：传感器源只有一个，且是错的

控制器只调 `nvidia-smi --query-gpu=temperature.gpu`，**从不读 CPU Tctl**：

```text
CPU Tctl = 83~93°C   ← 控制器看不见
GPU      = 46°C      ← 控制器只看这个，觉得「很凉快」
输出:     fan=78%     ← 卡在 4200rpm
```

再看用户的风扇曲线 `32:5,45:50,70:50,76:70,82:100`：拿 GPU 的 46°C 查表落在
`45~70` 这段**平的 (50%)** 区间，加当时的 `active_fan_floor=50` 和 `soak_bias=25%` ≈ 75~78%。
**要到 5900 RPM 得 GPU 到 82°C，可 GPU 永远到不了 —— CPU 先热死了。**
（`active_fan_floor` 现已降到 35，见 4.4/4.6；曲线也已换成新的。）

### 4.3 修改：取 `max(GPU, CPU Tctl)`

`/usr/local/sbin/omen-wmi-fan-control`：

1. **常量**
   ```python
   CPU_WARNING_TEMP_C = 90
   CPU_CRITICAL_TEMP_C = 95
   CPU_HWMON_NAME = "k10temp"
   CPU_TEMP_LABEL = "Tctl"
   ```

2. **`FanSettings` 加字段** (加了字段配置文件就能直接配)
   ```python
   cpu_temp_enabled: int = 1        # 0 = 回退到纯 GPU，原行为
   cpu_warning_temp_c: int = CPU_WARNING_TEMP_C
   cpu_critical_temp_c: int = CPU_CRITICAL_TEMP_C
   ```

3. **`read_cpu_temp()`** —— 按 `name=k10temp` 查找 hwmon，**不能写死 hwmonN**
   ```python
   for entry in sorted(Path("/sys/class/hwmon").glob("hwmon*")):
       if (entry / "name").read_text(encoding="utf-8").strip() != CPU_HWMON_NAME:
           continue
       # 找 temp*_label == "Tctl"，读同名 temp*_input
   ```
   > hwmon 编号**重启会变**（本机重启后 `hwmon7`→`hwmon8`），写死必然出错。
   > 只认 `Tctl` 标签，找不到就返回 `None`，**不要拿别的传感器凑数**。

4. **`tick()` 里取最大值**
   ```python
   gpu_temp, util, power, clock = self.read_gpu()
   cpu_temp = self.read_cpu_temp() if self.settings.cpu_temp_enabled else None
   raw_temp = gpu_temp if cpu_temp is None else max(gpu_temp, cpu_temp)
   ```

5. **警告/熔断改成按传感器各自的阈值** —— 这步不能省：
   ```python
   cpu_hot = cpu_temp is not None and cpu_temp >= self.settings.cpu_critical_temp_c
   warning = gpu_temp >= self.settings.warning_temp_c or cpu_hot
   ```
   否则 CPU 常年 85°C 会直接触发 GPU 的 85°C 熔断 → `fan_mode=max boost=disabled`
   → **GPU 解锁被自己关掉**，第一部分白做。

### 4.4 新风扇曲线

`/etc/omen-wmi-fan-control.conf`：

```text
fan_curve=32:5,55:45,65:60,72:75,80:90,85:100
active_fan_floor=35          # 原 50，待机噪音偏大
workload_clock_mhz=4000      # 原 1000，这是降速锁死的元凶 (见 4.6)
cpu_temp_enabled=1
cpu_warning_temp_c=90
cpu_critical_temp_c=95
```

对照表（`max(GPU, CPU)` 查表）：

| 温度 | fan% | speed | 实测 RPM |
|------|------|-------|----------|
| 45°C (待机) | **35% (floor)** | 27 | **~2750** |
| 50°C (待机) | 36% | 27 | ~2807 |
| 61°C (满载) | 54% | 33 | ~3297 |
| 65°C | 60% | 36 | ~3581 |
| 72°C | 75% | 41 | ~3900 |
| 80°C | 90% | 46 | ~4400 |
| **85°C** | **100%** | **50** | **满速** |

> **RPM 换算**（实测线性拟合）：`RPM ≈ 91.6 × speed + 282`
> 其中 `speed = 15 + (50-15) × 百分比 ÷ 100`，`speed_max=50` 是 EC 的量纲上限。
> 历史文档里的「speed 47 ≈ 4587rpm」「满速 5900rpm」是外推值，**实测 speed 50 约 4860rpm**。

**阈值设计**:
- GPU: 80°C 警告 / 85°C 熔断 (原值不变)
- CPU: **90°C 警告 / 95°C 熔断** —— Tctl 正常就在 70~90°C 区间，
  熔断会关掉 GPU 解锁，所以必须设得比 GPU 高，卡在 CPU 节流点上
- **地板 35%** 只是"定点读错时的保险"，CPU/GPU 双温度都读了之后没那么关键；
  突发负载靠 `ramp_up_step=20%/4秒` 兜底，**16 秒从 35% 冲到 90%**

### 4.5 效果

```text
                    修复前              修复后
温度源              只看 GPU            max(GPU, CPU)
待机风扇            3581rpm 冻死        2807rpm (最低见过 2750)
待机最坏情况        100% 全速           不会再发生
压满 60s CPU 风扇   3581rpm (不动)      2909 -> 3297rpm (跟着温度涨)
CPU 峰值            90~93°C             57°C (55W 限制下 3.5 分钟) / 61°C (65W 下 60s)
功耗                —                   CPU 55W + GPU 上限 115W
降速                冻死不动            90% → 35% 约 2 分钟 (ramp_down_step=3)
```

### 4.6 风扇降不下来 / 待机 100% 全速 (重要 bug)

**症状**：待机 45~50°C，风扇却一直 60% 甚至 100% 不降；从开机起转速就没变过。

**诊断**（三条一行就能确认）：

```fish
# 1. 风扇是不是冻住了 (正常应有多种值)
journalctl -b -u omen-wmi-fan-control | grep -o "fan=[0-9]*%" | sort | uniq -c | sort -rn
#  修复前:  271 fan=60%  /  8 fan=98%  / 1 fan=90% ...   ← 271 次冻在同一个值

# 2. 降速有没有被允许过
journalctl -b --since "-5min" -u omen-wmi-fan-control | grep -c "workload=0"
#  修复前:  0      ← 5 分钟内一次都没被允许降速

# 3. 为什么永远"在忙"
journalctl -b -u omen-wmi-fan-control | grep "telemetry:" | tail -3
#  修复前: util=15% clock=2430MHz power=41W workload=1
#                                    ↑ 只有 clock 命中了 1000MHz 门槛
```

**根因**：`workload_busy`（判断"机器是否在忙"）= `util≥30%` **或** `power≥45W` **或** `clock≥1000MHz`。
GPU 空载时钟就有 2.4GHz，**第三条永远成立** → 永远"在忙" → `command_percent()` 里

```python
if desired < self.current_percent:
    if workload_busy:
        return self.current_percent   # ← 降速直接被 return 掉
```

于是风扇从开机那一刻起就**冻在达到过的最高值**。我实测到过一条完整链路：
温度摸到 72°C → `soak` 累积给到 +25% → 冲到 `fan=100%` → 之后温度掉回 48°C，
但 `workload=1` 锁死降速 → **48°C 待机吹满速**。

**修复**：把 `workload_clock_mhz` 提到 `4000`（RTX 5060 不可能到 4GHz，等效关掉这条，
只留 `util≥30%` / `power≥45W` 两个真判据）。同时把 `active_fan_floor` 从 `50` 降到 `35`。

**验证**：改完 `sudo systemctl restart omen-wmi-fan-control.service`，然后

```fish
# workload=0 出现，fan% 每 4 秒 -3% 逐步降下来
journalctl -f -u omen-wmi-fan-control | grep -E "workload=|active: fan"
```

> **降速带防抖**：`ramp_down_step=3` + `ramp_down_dwell_s=12`
> （温度 EMA 在 12 秒内一有微小上扬就暂停降速，防止忽高忽低地嗡嗡响）。
> **2026-09-29 把 `ramp_down_step` 从 1 改成 3**：原来 90% → 35% 要 6 分钟（10 分钟里 147 个 tick
> 有 79 个被冻结），游戏结束后风扇迟迟不安静；改 3 之后单步可见 `-3%`，**约 2 分钟到位**。
> 仍需 1~2 分钟，**别看 1 分钟没变就以为没生效**。

**回滚**：两个值改回 `50` / `1000` 再重启服务。备份在
`$FIXES/backup/backup-20260929-power-fan/omen-wmi-fan-control.conf.PRE-noise-fix`。

**游戏不受影响**：真游戏里 GPU `util≥30%`、`power≥45W` → `workload=1` →
`soak` 累积 → 温度过 70°C 后**额外 +25% 风扇**。这条奖励只在真负载时才有。

### 4.7 顺手关掉一个在空转的服务

```fish
systemctl status aggressive-fan.service
# 若见 NRestarts 几千次 (本机 4881) = 它在无限崩溃重启，白烧 CPU
sudo systemctl disable --now aggressive-fan.service
```

它读的是 `thermal_zone0` (acpitz，**错误传感器**)，且和 `omen-wmi-fan-control` 抢风扇控制权。

---

## 整机功耗预算参考

三层全部修完后的实测值 (2026-09-29，CPU 限制 55W 版):

| 组件 | 设定值 | 满载实测 | 说明 |
|------|--------|----------|------|
| GPU 上限 | 115W | **115W 全程不掉** | VBIOS `Max Power Limit` |
| CPU | 55W (ryzenadj) | **55W** (51~57W) | STAPM/fast/slow 三重锁 + 每 5 分钟重申 |
| 内存/SSD/屏幕/风扇 | - | ~10-15W | |
| **合计** | **~180W** | **< 200W 适配器 ✓** | |

温度与噪音:

| 状态 | CPU Tctl | GPU | 风扇 |
|------|----------|-----|------|
| 空载 | 44~50°C | 35~40°C | 2803~3100rpm |
| CPU 满载 3.5 分钟 (55W) | 57.4°C | - | 48% |
| 游戏实测 (CPU+GPU) | 80°C (峰值) | 61°C | 90% → 游戏结束后 6 分钟降到 35% |
| CPU+GPU 双满载 | (待测) | - | (待测) |

**对比基准 (Windows)**: AIDA64 FPU + FurMark 双烤 = `CPU 80W + GPU 115W ≈ 195W`。
Linux 现在 `CPU 55W + GPU 115W = 170W`，比 Windows 保守 25W —— 这是 55W 限制的主动取舍，
目的是给 GPU 让出预算池里的更多份额。
想要更激进，把三处 `55000` 改成 `65000` (合计 ~190W，仍在适配器内)，
但实测 CPU 65W 时 **GPU 水位只有 ~94W**（见下）。

### CPU 功耗和 GPU 水位是联动的 (重要)

两者共享同一个整机预算池，**CPU 每多占 1W，GPU 就少 1W**。
2026-09-29 游戏实测 (CPU 65W, 368 个采样)：

```text
GPU 高负载 (util≥90%) 采样 21 个:
  最小 77.6W   中位 94.0W   平均 96.9W   最大 110.1W
  ≥100W 6 个 / 95-99W 3 个 / 85-94W 11 个
CPU 65W + GPU 94W ≈ 159W  ← CPU 占满后 GPU 只剩这么多
```

所以「GPU 永远上不去 115W」很多时候**不是解锁失败**，而是 CPU 把预算吃掉了。
把 CPU 降到 55W 就是为了把这 10W 还给 GPU。
**注意**：`nvidia-smi` 显示的 `enforced.power.limit = 115W` 是**上限**，不是实际值，
看实际值要用 `power.draw`（`nvidia-smi --query-gpu=power.draw --format=csv`）。

---

## 常见问题

### Q: omen_wmi_boost 重启后没有自动加载?

```fish
# 检查模块是否在 modprobe 配置中
cat /etc/modules-load.d/omen-wmi-boost.conf

# 如果不存在，手动添加
echo "omen_wmi_boost" | sudo tee /etc/modules-load.d/omen-wmi-boost.conf
```

### Q: 内核更新后 GPU 功耗又掉回 65W/95W 了?

这是最常遇到的问题，根因是重建脚本用 gcc 编译 Clang 构建的内核模块失败。**详见本文「步骤 5: 修复内核更新后的自动重建」**。

快速诊断:

```fish
# 1. 模块是否加载
cat /sys/kernel/omen_wmi_boost/gpu_state
# 文件不存在 = 模块没加载

# 2. 服务失败原因
systemctl status omen-wmi-boost-verify.service --no-pager | tail -8
# 若见 "gcc: error: unrecognized command-line option" = 就是这个问题

# 3. 立即手动恢复 (临时)
cd /tmp && git clone https://github.com/IzzieBoopers/5080-Unlock_Linux.git && cd 5080-Unlock_Linux
sudo env LLVM=1 CC=clang LD=ld.lld ./install.sh --force-unsupported
sudo modprobe omen_wmi_boost boot_mode=performance auto_boost=1 persist=1
```

永久修复: 修改 `/usr/local/sbin/omen-wmi-boost-rebuild` 加入 Clang 检测 (见步骤 5)。

### Q: gpu_state 显示 ctgp=0 dtgp=0 是坏了吗?

不一定是。加载参数含 `auto_boost=1` 时，GPU 空闲时模块会主动清除 boost 标志 (省电)，有负载时自动恢复。

**判断方法**: 开游戏后如果变回 `ctgp=1 dtgp=1` 就是正常的。如果负载下仍是 0 且功耗被限制，才是故障。

### Q: 编译 omen_wmi_boost 时遇到 BTF/BCFLT 错误?

```fish
# 尝试关闭 BTF
sudo pacman -S cachyos-bore-llvm
# 或在编译时设置
sudo env LLVM=1 CC=clang LD=ld.lld KBUILD_MODFLAGS_MODPOST=0 ./install.sh --force-unsupported
```

### Q: acpi_osi 参数导致睡眠/唤醒异常?

删除该参数回退:

```fish
sudo nano /etc/default/limine
# 删除 acpi_osi=! acpi_osi="Windows 2022"
sudo limine-update
sudo reboot
```

### Q: nvidia-powerd 仍然报 DPFC 错误?

```fish
journalctl -b -u nvidia-powerd | grep -i dpfc
# 本机每次开机都有: ERROR! DPFC failed (2 8 13)
```

**本机上这是长期存在且无害的** —— 115W 是靠 `acpi_osi` + `omen_wmi_boost`
+ `power_budget=1600` 拿到的，**不依赖 DPFC 协商成功**。
判断标准只有一条: 满载时 `enforced.power.limit` 是不是守在 `115.00W`。是就别管这行报错。

排查顺序（仅当 GPU 上限真的上不去时才需要）:

1. 确认模块已加载: `cat /sys/kernel/omen_wmi_boost/gpu_state`（应 `ctgp=1 dtgp=1`）
2. 确认预算已设: `sudo journalctl -k | grep budget | tail -2`（应见 `byte 200`）
3. 尝试切换到 LTS 内核测试
4. 检查 BIOS 设置中是否有 Performance Boost 开关

> ℹ️ `nvidia-powerd` 里有 `MSR-based TPP reading only supported on Intel x86 platforms`
> 和 `NvRm: Intel NVPCF failed ... using default TPP` —— **AMD 平台读不到 Intel 专用的
> TPP/NVPCF**，这正解释了为什么整机预算必须走 HP 自己的 WMI 0x29（第三部分）。

### Q: GPU 在 CPU 吃功耗时从 115W 掉到 85W/105W?

**不是温度问题，是整机功耗预算问题。** 快速判断：

```fish
# 看合计是不是恒等于 ~160W
for i in (seq 1 15); openssl speed -seconds 62 sha256 >/dev/null 2>&1 &; end
# 另一个终端
watch -n4 'paste <(cat /sys/class/powercap/intel-rapl:0/energy_uj) <(nvidia-smi --query-gpu=enforced.power.limit --format=csv,noheader,nounits)'
```

| 合计 | 结论 |
|------|------|
| 恒等于 ~159-162W | **预算没设** → 见「第三部分: 整机功耗预算」 |
| 掉的时候温度 >90°C | 才是散热问题 → 见「第四部分: 风扇控制器」 |
| 合计 >160W 但 GPU 仍被砍 | VBIOS / nvidia-powerd 问题，查 DPFC |

设置 `power_budget=1600` 后，压 CPU 60 秒 GPU 上限应**全程 `115.00W`**。

### Q: 手动设风扇 100% 几秒后就被拉回 4200rpm?

`omen-wmi-fan-control` 每 4 秒写一次 `fan_speed`，手写的值必然被覆盖。
要看它为什么不给满速:

```fish
journalctl -b --no-pager -u omen-wmi-fan-control | grep "active: fan"
# fan=78% speed=42  -> 78% 换算就是 speed 42 -> 4219 RPM
```

再看它用什么温度查表 —— 如果 `telemetry:` 里只有 `temp=46C` 而没有 `cpu=`，
说明是**没读 CPU 温度的旧版脚本**，见「第四部分」。新日志长这样：

```text
telemetry: temp=67C gpu=50C cpu=67C ... active: fan=68% speed=38
                 ↑ 取两者较大值
```

### Q: 待机 45~50°C 风扇却很吵，转速从来不降?

**这是第 4 层问题**，跟"温度读不准"(第 3 层) 是两回事。三条一行就能确诊：

```fish
# 1. 风扇是不是冻在同一个值 (正常应该有多种值)
journalctl -b -u omen-wmi-fan-control | grep -o "fan=[0-9]*%" | sort | uniq -c | sort -rn
#  有病:   271 fan=60%  /  8 fan=98%     ← 271 次同一个值 = 冻死了

# 2. 降速有没有被允许过
journalctl -b --since "-5min" -u omen-wmi-fan-control | grep -c "workload=0"
#  有病:   0                               ← 5 分钟一次都没允许过

# 3. 永远"在忙"的原因
journalctl -b -u omen-wmi-fan-control | grep "telemetry:" | tail -3
#  有病:  util=15% clock=2430MHz power=41W workload=1
#                             ↑ 只有 clock 命中了 1000MHz 门槛
```

**根因**: `workload_busy = util≥30% 或 power≥45W 或 clock≥1000MHz`。
GPU 空载时钟就有 2.4GHz，第三条**永远成立** → 永远"在忙" → `command_percent()` 里
`if workload_busy: return 当前值` **把降速直接 return 掉**。

**修复**: `/etc/omen-wmi-fan-control.conf`

```diff
-workload_clock_mhz=1000    → 4000    # RTX 5060 不可能到 4GHz，等效关掉这条
-active_fan_floor=50        → 35      # 顺手把待机地板降下来
-ramp_down_step=1           → 3       # 降速从 6 分钟缩到约 2 分钟
```

```fish
sudo systemctl restart omen-wmi-fan-control.service
journalctl -f -u omen-wmi-fan-control | grep -E "workload=|active: fan"
```

**期望**: `workload=0` 出现，`fan%` 每 4 秒 -3% 逐步降下来。

> ⚠️ **降速带防抖** (`ramp_down_step=3` + `ramp_down_dwell_s=12`)。
> 2026-09-29 把 `ramp_down_step` 从 `1` 改成 `3`（原来 90%→35% 要 6 分钟，现在约 2 分钟），
> **别看 1 分钟没动就以为没生效**。
>
> **游戏不受影响**: 真游戏里 GPU `util≥30%`、`power≥45W` → `workload=1` →
> `soak` 累积 → 温度过 70°C 后**额外 +25% 风扇**。

### Q: 内核日志说 "requested 1600 W"，是不是设错了 8 倍?

**是显示 bug，功能正确。** 模块的日志标签按「字节=瓦数/8」的旧假设打印，
实际固件按「字节本身就是瓦数」解释。看 `readback` 才准：

```text
platform power budget: requested 1600 W (byte 200)      ← 标签算错了
platform budget readback: ... c8  (ATPP/8 = 200 ...)     ← 0xc8 = 200 = 真实瓦数 ✓
```

反证：如果真想要 200W 却传 `power_budget=200`，实际只设 25W，
**GPU 上限会从 115W 掉到 86W** —— 这就是踩过的坑。

### Q: CPU 功耗限制设了但过几小时变成 100W+?

写 HP `performance` 热档位 (WMI 0x1a) 会让 EC/SMU 重载功耗表，冲掉 ryzenadj 的值。
单靠开机 service 只设一次必然丢。**必须有三处**（见「第二部分 步骤 5」）:

1. 开机 service 设 55000
2. 风扇服务 `ExecStartPost` 在写完 `performance` **之后**补一次
3. timer 每 5 分钟兜底重申

```fish
systemctl list-timers cpu-power-limit.timer
journalctl -b --no-pager | grep "stapm_limit to 55000"
```

### Q: 风扇被钉满速、GPU 解锁被关 (`fan_mode=max boost=disabled`)？

这是**熔断已触发并 latched**，重启风扇服务才解除：

```fish
journalctl -b --no-pager -u omen-wmi-fan-control | grep -c "thermal protection latched"
sudo systemctl restart omen-wmi-fan-control.service
```

熔断条件: `critical_samples >= 2`，即 **GPU ≥85°C 或 CPU ≥95°C** 连续 2 个采样。

> CPU 阈值单独设成 90/95 是**故意的** —— CPU 正常就在 70~90°C 区间，
> 若沿用 GPU 的 85°C 门限，CPU 一热就熔断，把第一部分做的 GPU 解锁自己关掉。
> 想放宽就改 `/etc/omen-wmi-fan-control.conf` 的 `cpu_critical_temp_c`，**不建议低于 93**。

### Q: 如何判断功耗限制是固件问题还是驱动问题?

| 现象 | 可能原因 |
|------|----------|
| `nvidia-smi -pl` 报 "not supported" | 笔记本 GPU 设计如此，正常 |
| `nvidia-powerd` 报 SBIOS disable | 固件/WMI 问题 |
| `nvidia-powerd` 报 DPFC failed | 固件未完成 DPFC 协商 (常见且多为无害) |
| `enforced.power.limit` 空载就是 65W | CTGP/DTGP 没生效 → 第一部分 |
| `enforced.power.limit` 空载 115W、**CPU 满载才掉** | **整机预算 160W → 第三部分** |
| 风扇不跟 CPU 温度 | 控制器只读 GPU → 第四部分 |
| `Max Power Limit` 显示值低于预期 | VBIOS 硬限制 |

---

## 风险声明

| 操作 | 风险等级 | 说明 |
|------|----------|------|
| acpi_osi 内核参数 | 低 | 常见兼容性参数，回退简单 |
| omen_wmi_boost 模块 | 中 | 通过官方 WMI 调用，有 thermal protection |
| force_unsupported | 中高 | 板号未验证，风扇控制可能不完全匹配 |
| ryzenadj 55W 限制 | 低 | 限制功耗不会损坏硬件；走 `/dev/mem` fallback，重启可恢复，**不写 BIOS** |
| **`power_budget=1600` (WMI 0x29)** | **中** | **整机预算 200W，正好等于适配器标称**。CPU 55W + GPU 115W = 170W + 外设 ~15W = 185W，有余量；但**若把 CPU 限制调到 75W+ 或 CPU 限制意外失效，合计可能超过 200W** |
| 风扇控制器读 CPU 温度 | 低 | 纯软件读取 + 查表，找不到传感器时回退纯 GPU 模式 |
| **降噪: `active_fan_floor` 50→35、`workload_clock_mhz` 1000→4000** | **低** | **只动待机转速，不影响任何功耗/解锁**。满载时风扇仍按曲线冲到 100%；突发负载靠 `ramp_up_step=20%/4秒`（16 秒到 90%）+ 80°C/95°C 两级熔断兜底。**已实测 65W 满载 60s：Tctl 61°C、GPU 上限全程 115W** |
| **降速加快: `ramp_down_step` 1→3** | **低** | **只改每次降速的步长**（4 秒降 3% 而非 1%），升温侧完全不变（`ramp_up_step=20`）。熔断阈值不变，**温度高时风扇该冲到 100% 还是 100%**。副作用只是降速更"跳"一点（3% 一格，约 12% 的离散度，听感上仍平滑）。**实测 3.5 分钟 55W 满载后降速出现 `-3%` 单步** |
| 禁用 aggressive-fan.service | 低 | 它读错传感器且无限崩溃重启；`systemctl enable` 可恢复 |
| **重建脚本自动同步 `~/Documents` 源码** | **低~中** | 编译时 root 会读用户可写的目录 —— 理论上同机任意 `safety` 进程可以改源码、由 root 编成内核模块。**本机单人使用**，换来的是"补丁永远不丢"。介意的话按回滚节撤销改造，改成手动同步（每次改完补丁自己 `sudo cp` 到 `/usr/src`）。 |

**安全措施**:
- omen_wmi_boost: GPU 85°C 自动禁用 boost，关机时清除 CTGP/DTGP 状态
- 风扇控制器: GPU 85°C / **CPU 95°C** 连续 2 个采样 → `fan_mode=max` + 关 boost (latched，需重启服务解除)
- `ExecStartPre` 写预算带 `|| true`：预算失败**不会**导致风扇控制器起不来
- 每 5 分钟 timer 重申 CPU 限制，防止漂移
- 所有修改重启后可回退；回滚包见文末

**⚠️ 最需要注意的一条**: CPU 限制**会丢**（写 `performance` 档位冲掉它）。
丢了之后 CPU 可跑到 100W+，`CPU + GPU` 合计超过 200W 适配器。
判断方法见「常见问题: CPU 功耗限制设了但过几小时变成 100W+」。

---

## 回滚

> ℹ️ **备份不随本仓库分发。** 出于体积与隐私考虑，历史原件快照保留在本地
> （`~/fixes/backup-*/`），未提交到 GitHub。下面的命令假设你已把本仓库克隆到
> `$FIXES`，并把本地备份目录放在 `$FIXES/backup/` 下。若你没有这些备份，
> 可直接按「只想关掉某一层」一节逐项撤销。

原件快照 (`$FIXES/backup/backup-20260929-power-fan/`):

```text
ORIGINAL-from-snapshot309/     btrfs 快照 309 提取的全部原件
cpu-power-limit.service.OLD    75000 版
omen-wmi-fan-control.OLD-GPUonly   只读 GPU 的原版脚本
omen-wmi-fan-control.conf.PRE-noise-fix   降噪修复前 (floor=50 / clock=1000)
omen-wmi-fan-control.conf.PRE-fastramp-55W 改 55W + 降速加快之前 (65W / ramp_down_step=1)
cpu-power-limit.service.PRE-55W           65W 版
cpu-power-limit-refresh.service.PRE-55W   65W 版
omen-wmi-fan-control.service.PRE-55W      65W 版 (ExecStartPost)
...
```

3.6 节（内核更新复发）另有一套备份 `$FIXES/backup/backup-20261001-power-budget/`：

```text
omen_wmi_boost.c.STALE-20260923    /usr/src 里那份没打补丁的旧源码 (1253 行)
omen-wmi-boost-rebuild.PRE-sync    加"自动同步 + 防呆闸门"之前的重建脚本
```

**只想撤销 3.6 的重建脚本改造**（回到"只认 `/usr/src` 那份"的老行为）:

```fish
FIXES=~/Documents/Linux/hyperx-16-power-fix   # 本仓库所在目录
B=$FIXES/backup/backup-20261001-power-budget
sudo cp "$B/omen-wmi-boost-rebuild.PRE-sync" /usr/local/sbin/omen-wmi-boost-rebuild
sudo chmod 755 /usr/local/sbin/omen-wmi-boost-rebuild
```

> 注意：撤销脚本改造**不会**让 `power_budget` 消失，已经编好装上的 `.ko` 还在。
> 真要回到"105W 的坏状态"，得把 `omen_wmi_boost.c.STALE-20260923` 覆盖回
> `/usr/src/omen_wmi_boost/` 再重编 —— 正常情况不该这么做，仅供排查对照。

**只想撤销 CPU 55W / 降速加快**（三个文件回到 65W + `ramp_down_step=1`，其他都不动）:

```fish
B=$FIXES/backup/backup-20260929-power-fan
sudo cp "$B/omen-wmi-fan-control.conf.PRE-fastramp-55W"        /etc/omen-wmi-fan-control.conf
sudo cp "$B/cpu-power-limit.service.PRE-55W"                   /etc/systemd/system/
sudo cp "$B/cpu-power-limit-refresh.service.PRE-55W"           /etc/systemd/system/
sudo cp "$B/omen-wmi-fan-control.service.PRE-55W"              /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl restart omen-wmi-fan-control.service cpu-power-limit.service
```

**只想撤销降噪修复**（风扇回到原来那样吵，但其他都不动）:

```fish
B=$FIXES/backup/backup-20260929-power-fan
sudo cp "$B/omen-wmi-fan-control.conf.PRE-noise-fix" /etc/omen-wmi-fan-control.conf
sudo systemctl restart omen-wmi-fan-control.service
```

一键回退到「只修第 1 层」的状态:

```fish
B=$FIXES/backup/backup-20260929-power-fan/ORIGINAL-from-snapshot309
sudo cp "$B/omen-wmi-fan-control"                  /usr/local/sbin/
sudo cp "$B/omen-wmi-fan-control.conf"             /etc/omen-wmi-fan-control.conf
sudo cp "$B/omen_wmi_boost.conf"                   /etc/modprobe.d/
sudo cp "$B/cpu-power-limit.service"               /etc/systemd/system/
sudo cp "$B/omen-wmi-fan-control.service"          /etc/systemd/system/
sudo systemctl disable --now cpu-power-limit.timer
sudo rm -f /etc/systemd/system/cpu-power-limit-refresh.service
sudo systemctl daemon-reload
sudo reboot
```

**只想关掉某一层**（不用全退）:

| 想关掉 | 操作 |
|--------|------|
| 整机 200W 预算 | `modprobe.d` 里删掉 `power_budget=1600`，服务里删掉两条 `ExecStartPre` |
| CPU 读温度 (回纯 GPU) | 配置里设 `cpu_temp_enabled=0`，**不用改脚本** |
| CPU 55W 限制 | `sudo systemctl disable --now cpu-power-limit.service cpu-power-limit.timer` |

---

## 修订记录

| 日期 | 修订 |
|------|------|
| 2026-09-21 | 初版：GPU 65W 解锁 |
| 2026-09-23 | 补充内核更新后的自动重建修复 |
| 2026-09-29 | **新增第三部分 (整机功耗预算 WMI 0x29)**、**第四部分 (风扇读 CPU 温度)**；CPU 型号更正 8940HX → **Ryzen 9 9955HX**；CPU 限制 75W → 65W 并补三重持久化；补充回滚章节 |
| 2026-09-29 | **新增第 4 层 + 4.6 节：风扇降速被锁死** (`workload_clock_mhz` 1000→4000、`active_fan_floor` 50→35)；待机 3581 → 2807rpm；问题描述改为四层；重启后端到端验证通过 |
| 2026-09-29 | **CPU 限制 65W → 55W**（三处 unit + `ExecStartPost` 全改 `55000`，实测满载 55W / Tctl 57.4°C）；**`ramp_down_step` 1→3**（游戏后 6 分钟 → 约 2 分钟安静）；新增「CPU 功耗和 GPU 水位联动」小节，记入游戏实测 GPU 中位 94W / 峰值 110W、`enforced.power.limit=115W` 只是上限不是实际值；补 PRE-55W 回滚备份 |
| 2026-10-01 | **新增 3.6 节：内核更新 (7.2.6→7.2.8) 后 115W 掉回 105W** —— 重建脚本编到 `/usr/src` 里 9-23 的过期源码，`power_budget` 参数整个丢失、WMI `0x29` 未发、固件退回 160W。修复：补丁源码覆盖到 `/usr/src` + 重建脚本加「唯一真相源自动同步」「`power_budget` 防呆闸门」；问题描述与概览表标注第 2 层会复发；风险表加重建脚本行；新增 `backup-20261001-power-budget` 备份。实测 CPU 55W + GPU 上限 115W = **170W**，突破 160W 天花板 |

---

## 参考链接

- [ome_wmi_boost 仓库](https://github.com/IzzieBoopers/5080-Unlock_Linux)
- [NVIDIA Dynamic Boost 文档](https://download.nvidia.com/XFree86/Linux-x86_64/610.57.04/README/dynamicboost.html)
- [NVIDIA 论坛: HP OMEN Max 16 GPU stuck at 80W](https://forums.developer.nvidia.com/t/solved-hp-omen-max-16-rtx-5080-gpu-stuck-at-80w/370542)
- [HP Omen Transcend CachyOS Patch](https://github.com/MCMike0399/hp-omen-trascend-cachyos-patch)
- [ryzenadj](https://github.com/FalkTJ/ryzenadj)

---

*教程基于 2026-09-21 实测，2026-09-23 补充内核更新重建修复，2026-09-29 补充整机功耗预算 (WMI 0x29)、风扇读 CPU 温度、CPU 限制三重持久化、风扇降速锁死修复、CPU 限制下调至 55W 与降速加快 (`ramp_down_step` 1→3)，2026-10-01 补充内核更新导致 `power_budget` 丢失的复发记录与防复发机制，并完成重启后端到端验证。适用于 HP HyperX OMEN 16-ap1xxx 板号 8F06 + Ryzen 9 9955HX + CachyOS。*
