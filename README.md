# HP HyperX OMEN 16-ap1xxx 三档功耗模式

## 适用范围与安全声明

- 仅针对 **HP HyperX OMEN 16-ap1xxx（板号 `8F06`）** 验证；测试环境为 BIOS F.02、Ryzen 9 9955HX、
  RTX 5060 Laptop、CachyOS、内核 7.3.8、NVIDIA 620.85.02、Power Profiles Daemon 0.30。
- **不要直接套用到其他 OMEN/笔记本。** 本项目会写 HP WMI（`0x1A/0x22/0x29`）、使用
  `force_unsupported=1` 的树外内核模块、通过 `ryzenadj` 写 SMU、修改 systemd/udev/sudoers
  和风扇手动控制，误用到其他机型可能有硬件或系统风险。
- 与 HP、NVIDIA 无关联，不提供任何担保；请在理解风险并具备回滚手段的前提下使用。
- 本项目采用 **GPL-2.0-only**（见根目录 `LICENSE`）。

## 结论

**建议保留 `omen_wmi_boost` 作为底层 WMI 驱动，替换它上面的“策略层”。**

旧版 `hyperx-16-power-fix` 方案能解锁 115W，核心方向正确：它并没有用 `nvidia-smi -pl` 直接解锁，而是借助
`omen_wmi_boost` 调用 HP WMI `0x1A/0x22/0x29`，再让 `nvidia-powerd` 通过 DPFC 协商。但当前把
“模块参数 + 多个 systemd 服务 + 定时器 + 常驻手动风扇控制器 + PPD 强制 performance” 叠在一起，
没有单一状态所有者，而且仓库里的安装模板与本机实际部署文件已经漂移。这就是“怪怪的”的主要来源。

本项目的 `power-mode` 只负责策略层：

- CPU 包功耗：`ryzenadj`（AMD SMU / `/dev/mem`，需 root）
- GPU 上限：静音/平衡档尝试 `nvidia-smi -pl`（需 root；驱动不支持时自动降级）
- Dynamic Boost 标志与 200W TPP：`omen_wmi_boost` sysfs（需 root）
- CPU EPP/档位：`power-profiles-daemon`
- 风扇：低温时使用 EC 固件 `auto`；温度升高后由 `hyperx-fan-guard.service` 接管为温控手动转速，降温后再退回 `auto`（见下文“风扇保护”）

**不要重启 `nvidia-powerd`。** 本机实测：重启它会触发 `ERROR! DPFC failed (2 8 13)`，把实际
`enforced.power.limit` 打回约 80W；在它保持运行的情况下重新写一次 WMI `performance`，可以恢复 115W。
因此 performance 档的流程是：确保 `nvidia-powerd` 运行（只启动、不重启）→ 写 WMI
`performance` → 校验 `enforced.power.limit` → 未恢复则再写一次 WMI `performance`。

本项目**不写原始 EC 寄存器，也不调用 `acpi_call` / `ec_sys`**；`thermal_profile=1` 和
`dstate` 保持已在本机验证过的值，不自动写 `0x30/0x31`。

## 三档参数

| 档位 | CPU STAPM / fast / slow | GPU 上限 | Dynamic Boost / CTGP-DTGP | PPD | 风扇 | AC 要求 |
|---|---:|---:|---|---|---|---|
| `quiet` | 25 / 35 / 25 W | 30 W | 禁止（`boost=0`） | `power-saver` | `auto` + 温控保底 | 不要求 |
| `balanced` | 45 / 55 / 45 W | 80 W | 关闭（先保持最稳） | `balanced` | `auto` + 温控保底 | 不要求 |
| `performance` | 80 / 100 / 80 W | 115 W | 允许（`boost=1` + TPP 200W） | `performance` | `auto` + 温控保底 | 必须接电 |

说明：

- 平衡档先设 `80W` 并关闭 Dynamic Boost：80W 正好是 VBIOS 默认基础上限，行为稳定、风扇更安静。
  如果以后确认 `nvidia-smi -pl 85` 可靠且需要日常游戏性能，再把 `[modes.balanced]` 改为
  `gpu_watts=85`、`dynamic_boost=true`。
- `quiet` / `balanced` 会先尝试 `nvidia-smi -pl`。本机 2026-12-17 实测：`nvidia-smi -pl 30`
  返回成功，但没有改变 `enforced.power.limit`（先是 86W，`boost=0` 后落到 80W）；工具回读发现后不会让切换失败，
  而是保留 `CTGP/DTGP=0`（约 80W 基础功耗上限），继续应用 25/35/25W 或 45/55/45W CPU 限制与自动风扇；
  日志和 `state.json` 记录 `gpu_limit_ok=false`。
- `quiet` 的 25/35/25W 是软限制（AMD STAPM/SLOW/Fast），不关闭全局 `cpufreq` boost；图书馆场景
  主要依靠低 CPU 功耗墙 + 自动风扇降噪。若经常编译大项目，可改用 `35/50/35W`。
- `performance` 的 80/100/80W 是散热/适配器安全上限，不是“CPU 完全无限制”。本机适配器 200W，
  `80W CPU + 115W GPU = 195W`，与仓库记录的 Windows 双烤预算一致。若仍出现适配器降功率或掉电，
  先把性能档改成 `70/90/70W`。
- `quiet` / `balanced` **不会改写 WMI `0x1A` 热策略字节**。`performance` 只在首次进入或状态漂移时重新走已经验证过的
  `thermal_profile=1` 路径；这样避免在未确认机型热策略版本前盲写 `0x30/0x31`。

## 2026-12-17 关键实测

- 停止 `nvidia-powerd` 后，GPU 实际上限从 115W 降到 80W；约 20 秒的 1380MHz / 34.5W 低谷仍会出现，
  因此该低谷不是 `nvidia-powerd` 触发的。
- 重启 `nvidia-powerd` 时出现 `ERROR! DPFC failed (2 8 13)`，实际上限停在约 80W；不重启服务，
  只重新写一次 WMI `performance`，`enforced.power.limit` 恢复到 115W。
- 恢复后 30 秒 `gpu-bake`：平均 102.8W、最高 104.7W、2765MHz（2752–2790）、最高 59.9°C，
  `SW Power Cap 0/3`、`Reliability 3/3`，没有 1380MHz 低谷。
- `nvidia-smi -q` 仍显示 `Power Management Object: N/A`，每次重写 WMI performance 时仍会出现
  `PlatformRequestHandler` / `PshareStatus` 的 `NV_ERR_INVALID_DATA` 日志。旧 WMI 能绕过并恢复 115W 上限，
  但不能根本修复 NVIDIA 开源驱动与 SBIOS/NVPCF 的 PMO 问题。
- 实机切换到 `balanced` 后发现：CPU Tctl 约 93°C、负载约 1.6 时，仅靠固件 `auto` 风扇只有约
  `1470 / 1630 RPM`，连续 8 秒不升速，不能作为高负载保底；因此新增 `fan-guard`：低温仍用 `auto`
  保持图书馆安静，温度升高后自动接管手动转速，约 92°C 时升到最大。

## 风扇保护（fan-guard）

EC 固件 `auto` 在本机轻载下很安静（约 1.45–1.63k RPM），但高 CPU 温度时不会及时升速。
`hyperx-fan-guard.service` 每 1 秒读取 CPU Tctl（k10temp），GPU 温度每 2 秒刷新一次（避免每秒启动 `nvidia-smi` 的开销），执行带滞回的风扇曲线：

| 条件（raw speed 15..50，50 ≈ 5900 RPM） | 风扇行为 |
|---|---|
| 未接管且 CPU < 70°C、GPU < 65°C | 保持固件 `auto`（图书馆安静） |
| CPU ≥ 70°C 或 GPU ≥ 65°C | 接管为 `manual`，CPU 70–75°C → speed 26；75–81°C → 32；81–87°C → 38；87–92°C → 45；≥92°C → 50 |
| GPU 65–67°C / 67–73°C / 73–79°C / 79–85°C / ≥85°C | 逐步升到 26 / 32 / 38 / 45 / 50，取 CPU/GPU 两者较大值 |
| 已接管后降到 CPU ≤ 62°C 且 GPU ≤ 55°C | 恢复固件 `auto`，避免声音和转速频繁抖动 |
| 服务停止/重启或关机 | 自动恢复 `fan_mode=auto` |

因此：

- 图书馆轻载（VS Code、视频、C++ 学习）仍走 `auto`，保持低转速；
- 平衡/性能档高负载时，风扇不再停在 1.5k RPM，而会按温度升到安全转速；
- `fan-guard` 不会关掉 `nvidia-powerd`、不会改 CPU/GPU 功耗，也不写原始 EC 寄存器。

## Noctalia 面板 / PPD 同步

截图里的 Noctalia“电源配置”面板（省电 / 平衡 / 性能）使用的是 `power-profiles-daemon` 的
`org.freedesktop.UPower.PowerProfiles` 接口（本机 PPD 0.30；`powerprofilesctl` 也使用同一接口）。
不需要修改 Noctalia 配置，只要保持它原来的面板即可。

`hyperx-ppd-sync.service` 运行 `power-mode ppd-watch`，监听该接口的 `ActiveProfile` 变化并同步：

| Noctalia / PPD Profile | 三档模式 |
|---|---|
| `power-saver` | `quiet` |
| `balanced` | `balanced` |
| `performance` | `performance` |

双向行为：

- 在 Noctalia 面板点击“省电 / 平衡 / 性能” → D-Bus profile 变化 → `ppd-watch` 自动调用对应
  `power-mode set ...`，CPU、GPU、PPD、风扇一起切换；
- 用 niri 快捷键或命令行执行 `power-mode set ...` → 工具会调用 `powerprofilesctl set ...`，
  Noctalia 面板会同步显示对应档位；
- 未接交流电时从 Noctalia 选择“性能”，`performance` 会被安全拒绝，并把 PPD 退回当前已保存档位
  对应的 profile，避免面板显示和实际状态不一致。

## 为什么没有自动写 `0x30/0x31`

OmenSuperHub 的 `OmenHardware.cs`（2026-12-17 查阅）把模式值定义在 `PerformanceMode` 枚举中：

- `L2 = 48 (0x30)`：V1 下的默认/平衡/节能映射
- `L7 = 49 (0x31)`：V1 下的性能/极限映射
- 这些值通过 WMI `0x1A` 的第二字节发送：`SendOmenBiosWmi(0x1A, {0xFF, ecCommand}, 0)`

但 OmenSuperHub 同时通过 WMI `0x28` 返回的 `data[3]` 判断 `ThermalPolicyVersion`：

- V1：性能 = `0x31`，平衡 = `0x30`，静音在 UI 映射里回退到 `0x30`
- V0：性能 = `0x01`，默认/平衡 = `0x00`

本机当前模块用的是 `thermal_profile=1`，并且已实证 `CTGP=1/DTGP=1`、WMI `0x29` 回读字节 `0xC8`（200W TPP）、
GPU enforced 115W。但模块没有暴露只读的 WMI `0x28` 设计数据，因此**目前无法仅凭现有 sysfs 确认 8F06 是 V0 还是 V1**。
在没有只读探测结果前写 `0x30/0x31` 会违反“不要盲目写未知 EC 寄存器”的要求。

如果要启用 V1 路径，先确认 WMI `0x28` 的 `data[3] == 1`，再修改 `config.toml`：

```toml
[omen]
thermal_profile = 49   # 0x31
```

在此之前保持 `thermal_profile = 1`，且不要让 `quiet`/`balanced` 重写 `0x1A`。

## 旧版插件审计摘要（背景）

基于本机实际读取到的文件：

- 旧版 `hyperx-16-power-fix` 仓库不是完整驱动仓库，而是 shell 模板、systemd unit 和说明文档。
  本仓库已将 WMI 驱动源码收录在 `kernel-module/omen_wmi_boost.c`（GPL-2.0-only）；
  编译后的 `.ko` 不纳入仓库，需要按 `kernel-module/README.md` 针对当前内核构建并安装。
- **115W 机制**：不是 `nvidia-smi -pl 115` 解锁，而是模块通过 HP WMI：
  - `0x1A` 设置热策略（当前 `thermal_profile=0x01`）
  - `0x22` 写 `CTGP=1/DTGP=1`（当前 `gpu_state` 为 `ctgp=1 dtgp=1`）
  - `0x29` 写 TPP（模块参数 `power_budget=1600` 经 `/8` 后写字节 `200`；内核日志二次回读为 `... c8`）
  - `nvidia-powerd` 再通过 DPFC 协商到 vBIOS 允许的 115W
  - 注意：`platform_budget_log()` 又把回读字节乘以 8 打印成“1600 W”，这是日志单位标注混乱；实际固件按字节 200（200W）处理。排障时应看 WMI 字节 `0xc8`，不要被日志里的“1600 W”误导。
- **与仓库模板的漂移（严重）**：
  - 仓库 `omen_wmi_boost.conf:6` 没有 `power_budget=1600`；本机 `/etc/modprobe.d/omen_wmi_boost.conf:15`
    手工加了它。重新运行 `apply.sh` 会把 200W TPP 配置覆盖掉，GPU 上限可能掉回 ~105W。
  - 仓库 `cpu-power-limit.service:2,6,14` 是 75W 且 `After=power-profiles-daemon.service ...`；
    本机实际 `/etc/systemd/system/cpu-power-limit.service:3,7,17` 是 55W、`After=multi-user.target`。
  - 仓库 `performance-order.conf:8,13` 使用 `After=power-profiles-daemon.service` 和
    `powerprofilesctl set performance`；`fix-v2.sh:5-7` 自己记录了这会造成 systemd 顺序环，并在本机换成了直接写
    `/sys/firmware/acpi/platform_profile`。但本机根本没有这个文件，所以当前 drop-in 实际是 `|| true` 空操作。
- **旧服务的相互覆盖**：
  - `omen-wmi-fan-control.service:21-29` 依次写 `power_budget`、触发 `performance`、启动 Python 控制器、`ExecStartPost` 再写
    `ryzenadj` 55W；CPU 定时器 `cpu-power-limit.timer` 每 5 分钟再写一次。多个写入者同时改 SMU/WMI，存在竞态。
  - `omen-wmi-boost-verify.service` 在开机后重试 `performance`，而 PPD 状态文件和 drop-in 又强制执行 performance；
    没有 AC/电池判断，也没有统一的“当前档位”状态。
- **风扇“怪”是明确的实现缺陷**：
  - `/usr/local/sbin/omen-wmi-fan-control:726-757` 的 `should_be_active()` 只要 `clock >= 500MHz` 或
    `temp >= 45°C` 就进入手动控制；空闲判定却要求 `temp <= 35°C` 且 `clock < 500MHz`。
  - 本机 GPU 空闲时钟实测约 2.3GHz、CPU Tctl 约 50–60°C，所以服务经常一直 `active=1`，把 `fan_mode` 固定在
    `manual`（当前 `fan_state: mode=manual`，约 2.8k RPM）。README 声称把 `workload_clock_mhz` 改成 4000 修好了降速，
    但 `should_be_active()` 用的是 `active_clock_mhz=500`，并没有用 `workload_clock_mhz`。
  - 更严重的是：GPU 85°C 或 CPU Tctl 95°C 连续两次后，Python 控制器会锁存 `fan_mode=max` 且 `boost=disabled`，
    直到服务重启都不恢复。9955HX 的 Tctl 很容易接近 95°C，这会在重载后悄悄把 GPU 115W 关掉。
- **回退与安装**：
  - `apply.sh` 只备份 3 个文件，没有卸载脚本；`fix-v2.sh:12-17` 直接 `rm -rf /etc/systemd/system/nvidia-powerd.service.d`，
    会误删同目录下其他无关 drop-in。
  - 仓库没有把真正的内核模块、风扇控制器、verifier、timer 纳入安装；`apply.sh` 只是其中一层。
  - `acpi_osi` 内核参数在 `/proc/cmdline` 中仍是错误的字面反斜杠形式；但自定义模块不依赖 `_OSI`，所以不是 115W 失效原因。
- **结论**：问题主要是**策略层架构缺陷 + 风扇控制 bug + 仓库/部署漂移**；CachyOS 滚动内核更新会放大它
  （模块需重建、Clang/LLVM 版本、`ryzenadj` 的 `/dev/mem` 限制、未签名模块 taint）。模块本身的 WMI 方向值得保留，
  但不建议继续把当前仓库和旧服务作为日常切换入口。

## 本机接口调研（2026-12-17，只读实测）

| 项 | 实测结果 | 结论 |
|---|---|---|
| 机型 | HP HyperX OMEN Gaming Laptop 16-ap1xxx，板号 8F06，BIOS F.02 | 与仓库目标一致 |
| CPU | Ryzen 9 **9955HX** 16C/32T（不是 8940HX） | CPU 限制走 `ryzenadj` |
| 内核/系统 | CachyOS，7.3.8-1-cachyos | 自定义模块需要随内核重建 |
| 标准 `platform_profile` | `/sys/firmware/acpi/platform_profile` 和 `_choices` 都不存在；`hp_wmi` 已加载 | 标准接口不可用于切换 EC 档位 |
| PPD | `performance` 为 `CpuDriver: amd_pstate`；balanced/power-saver 为 `PlatformDriver: placeholder` | PPD 只能可靠切 CPU EPP，不能代替 WMI |
| GPU | RTX 5060 Laptop，驱动 620.85.02；default 80W，min 5W，max 115W | vBIOS 上限 115W，不能通过 `-pl` 解锁更高；`-pl` 是否可写需实机确认 |
| Dynamic Boost | 需 `CTGP=1/DTGP=1` + `nvidia-powerd` DPFC + TPP；本机 `Power Management Object: N/A` | WMI 可把上限抬到 115W，但平台动态协商仍脆弱 |
| NVPCF / PMO | `PlatformRequestHandler` / `PshareStatus` 报 `NV_ERR_INVALID_DATA`；`Power Management Object: N/A` | 已知的 SBIOS/NVPCF 兼容问题；旧 WMI 只能绕过，不能修复 PMO |
| RAPL | `/sys/class/powercap/intel-rapl:0` 只有 `energy_uj`，没有 `constraint_*_power_limit_uw` | 本机不能用 RAPL 写 PL1/PL2；只能用 `ryzenadj` |
| `ryzenadj` | v0.19.0，Fire Range，无 `ryzen_smu` 模块，走 `/dev/mem`；服务日志显示 55W 设置成功；`sudo ryzenadj -i` 报 `request_table_ver_and_size is not supported` / `Unable to init power metric table`，不打印 STTAPM/PPT 表 | 监控表不可用，但错误明确说明不影响 adjustments；CPU 上限只能按命令退出码、配置值和日志确认 |
| 风扇标准接口 | `/sys/class/hwmon/hwmon1`（acpi_fan）和 `hwmon8`（hp）只有 `fan*_input` 可读；`pwm1_enable=2`，无写入 PWM | 不能靠标准 hwmon 强控风扇 |
| 自定义风扇接口 | `/sys/kernel/omen_wmi_boost/fan_state`：`manual_supported=1`、`speed_min=15`、`speed_max=50`、`fan_mode=manual` | 可读/可控，但必须由单一策略管理，不应常驻手动 |
| `ec_sys` / `acpi_call` | `ec_sys` 模块存在但未加载；`acpi_call` 不存在 | 不需要也不建议为三档功能引入 |

### 本机尚需用户确认的项目

1. **热策略版本**：现有模块不暴露 WMI `0x28` 的 `data[3]`。若要与 OmenSuperHub 的 V1 行为完全对齐，需在维护窗口执行只读
   WMI `0x28` 探测，确认 `data[3]`：`0` = V0，`1` = V1。确认前保持 `0x01`，不要写 `0x30/0x31`。
2. **CPU 实际回读**：本机 Fire Range 的 `ryzenadj -i` 不支持功率指标表，即使 root 也只会报
   `request_table_ver_and_size is not supported on this family` 和
   `Unable to init power metric table: -1, this does not affect adjustments because it is only needed for monitoring.`，
   不会打印 STTAPM/PPT 表。设置命令仍按退出码判断，真实功耗请用 RAPL 能量计数或负载测试交叉验证：

   ```bash
   E=/sys/class/powercap/intel-rapl:0/energy_uj
   a=$(cat "$E"); sleep 1; b=$(cat "$E")
   awk -v a="$a" -v b="$b" 'BEGIN { if (b<a) b+=65532610987; printf "CPU package ≈ %.1f W\n", (b-a)/1e6 }'
   ```

   该命令只测量，不写功耗墙。
3. **GPU 低功耗上限与 20 秒低谷**：已确认 `nvidia-smi -pl 30` 在本机返回成功但被静默忽略，quiet 实际
   回退到 80W 基础 GPU 上限；自动风扇约 1.45–1.62k RPM。之前出现过约 20 秒 1380MHz / 34.5W 状态，
   重写 WMI performance 后 30 秒未复现，但仍需在睡眠恢复和长时间负载中观察。balanced/performance 的
   真实切换仍待验证。

## 安装（先 dry-run，确认后再 apply）

仓库提供 `install.sh`，默认只打印计划、不修改系统：

```bash
./install.sh
```

检查无误后再执行（会先把现有旧配置和 unit 备份到 `/var/backups/hyperx-power-mode/<时间戳>/`）：

```bash
sudo ./install.sh --apply
```

前置条件：系统里必须存在 `/sys/kernel/omen_wmi_boost`。若还没有，请先按
`kernel-module/README.md` 构建并安装与当前内核匹配的 `omen_wmi_boost.ko`；仓库不提交预编译 `.ko`。

安装脚本会：

1. 备份并停用/禁用旧策略服务：`omen-wmi-fan-control.service`、`omen-wmi-boost-verify.service`、
   `cpu-power-limit.service`、`cpu-power-limit.timer`、`cpu-power-limit-refresh.service`、
   `aggressive-fan.service`。
2. 写入推荐的 `/etc/modprobe.d/omen_wmi_boost.conf`（`auto_boost=0`，保留
   `thermal_profile=1`、`power_budget=1600`）；该项在下次重启后生效。
3. 安装 `/usr/local/bin/power-mode`、`/etc/hyperx-power-mode/config.toml`、systemd units
   （含 `hyperx-fan-guard.service` 和 `hyperx-ppd-sync.service`）、udev 规则和
   `/etc/sudoers.d/hyperx-power-mode`（安装时用 `visudo -cf` 校验）。
4. 启用 `hyperx-power-mode.service`、`hyperx-power-mode-resume.service`、
   `hyperx-fan-guard.service` 和 `hyperx-ppd-sync.service`；`fan-guard` 与 PPD 同步服务会立即启动，
   不会自动切换档位，也不会修改 Noctalia 配置。

不会动的部分：

- 不删除旧 unit 文件，只停用/禁用并备份。
- 不触碰 `omen-wmi-usb-s5-*` 安全单元和 `nvidia-powerd.service`。
- 不自动修改 niri 配置；快捷键示例安装到
  `/usr/local/share/doc/hyperx-power-mode/niri-binds.example.kdl`。
- `/etc/systemd/system/nvidia-powerd.service.d/performance-order.conf` 仍然是无害空操作，可稍后手动清理。

安装后需要重启一次，让 `auto_boost=0` 生效。重启后先检查，再首次切换：

```bash
power-mode probe
power-mode status
sudo power-mode set quiet
```

## 命令

```text
power-mode status [--json]
power-mode probe [--json]
power-mode set quiet|balanced|performance [--force]
power-mode reconcile
power-mode restore --yes
power-mode shutdown
power-mode power-event
power-mode fan-guard [--interval 1] [--once]
power-mode ppd-watch
```

- `--dry-run` 是顶层选项：`power-mode --dry-run set quiet` 只打印计划，不写 sysfs、硬件或状态文件。
- `status` / `probe` 不需要 root；本机 Fire Range 不从 `ryzenadj -i` 读取功率指标表，`status` 显示已保存的 CPU 配置上限，并注明回读不可用。
- `set` / `reconcile` / `restore` / `shutdown` / `power-event` 需要 root；`performance` 在检测到未接 AC 时直接拒绝。
- 同档位重复 `set` 默认幂等；若发现 `performance` 的 `enforced.power.limit` 掉回约 80W，运行 `sudo power-mode set performance`（或 `--force`）会重新应用 WMI performance 并校验 115W，且不会重启 `nvidia-powerd`。
- `fan-guard` 是 `hyperx-fan-guard.service` 调用的常驻子命令；默认每 1 秒读 CPU 温度、每 2 秒刷新
  GPU 温度，`--once` 只执行一次温度判断，用于调试。
- `ppd-watch` 是 `hyperx-ppd-sync.service` 调用的常驻子命令，监听 Noctalia/PPD 的 `ActiveProfile` 变化。
- 日志写到 `/var/log/hyperx-power-mode.log`（systemd 运行时同时进入 journal），每次写入都记录 `旧值 -> 新值`。

## niri 集成

将 `niri/binds.example.kdl` 合并到现有 `~/.config/niri/binds.kdl` 的 `binds { ... }` 块中：

```kdl
binds {
    Mod+Alt+1 hotkey-overlay-title="功耗模式：静音" { spawn "sudo" "-n" "/usr/local/bin/power-mode" "set" "quiet"; }
    Mod+Alt+2 hotkey-overlay-title="功耗模式：平衡" { spawn "sudo" "-n" "/usr/local/bin/power-mode" "set" "balanced"; }
    Mod+Alt+3 hotkey-overlay-title="功耗模式：性能 115W" { spawn "sudo" "-n" "/usr/local/bin/power-mode" "set" "performance"; }
}
```

Waybar 可直接调用非 root 的 `power-mode status --json`，不需要 sudo。

如果继续使用截图里的 Noctalia“电源配置”面板，不需要再改它：`hyperx-ppd-sync.service` 会通过 PPD
自动同步三档；niri 快捷键和 Noctalia 面板可以同时使用。

## 回滚

最快回退：

```bash
sudo power-mode restore --yes
sudo systemctl disable --now hyperx-power-mode.service hyperx-power-mode-resume.service
```

`restore` 会优先回写首次切换时保存的 `baseline.json`；它不会猜 CPU 默认值。若首次切换前仍运行旧 55W 服务，
baseline 里会是 55W，因此建议先按 `install.sh` 停用旧服务并重启，再建立 baseline。严格恢复固件默认 CPU
功耗墙以重启为准（`ryzenadj` 的 SMU 值不会被本工具用未知数字覆盖）。

系统文件回滚：`install.sh` 的备份目录里保留了旧 unit、`omen_wmi_boost.conf` 和风扇配置；目录内
`README.txt` 记录了停止新服务、按原路径恢复文件、`daemon-reload` 和重启的步骤。

手动紧急回退（不依赖脚本）：

```bash
echo 0 | sudo tee /sys/kernel/omen_wmi_boost/boost
echo auto | sudo tee /sys/kernel/omen_wmi_boost/fan_mode
sudo nvidia-smi -pl 80 || true
sudo powerprofilesctl set balanced
sudo reboot
```

## 验证与剩余风险

已运行：

- `python3 -m unittest discover -s tests -v`：25 个测试通过，覆盖三档参数、日志、幂等、旧服务冲突、
  失败回滚、dry-run 零写入、Fire Range 无 CPU 回读、AC 拔电降档、`nvidia-powerd` 只启动不重启、
  115W 丢失后重写 WMI performance 恢复、`nvidia-smi -pl` 不支持时的静音/平衡降级、风扇曲线与滞回、
  1 秒 fan-guard 默认周期、Noctalia/PPD profile 信号解析与三档同步、未接电拒绝 performance 并回退 PPD、
  状态与 JSON。
- `python3 -m py_compile bin/power-mode tests/test_power_mode.py`、`bash -n install.sh` 通过；
  `./install.sh` dry-run 输出正常。
- 本机手工实验已确认：重启 `nvidia-powerd` 触发 `DPFC failed` 并掉到约 80W；保持服务运行重写 WMI
  `performance` 可恢复 115W；恢复后 30 秒图形烤机稳定在 102.8W / 2765MHz，无 1380MHz 低谷。
- 2026-12-17 首次实机切换 `quiet`：旧服务无冲突，`fan_mode=auto`，风扇约 1465/1624 RPM；PPD 切到
  `power-saver`，CPU 25/35/25W 写入；`nvidia-smi -pl 30` 被接受但未生效，实际回退到 80W 基础 GPU 上限。
- 实机切换到 `balanced` 后发现 CPU Tctl 93°C 时 `fan_mode=auto` 仅约 1470/1630 RPM 且不升速，
  因此新增 `hyperx-fan-guard.service`；其真实温控效果尚待安装后验证。

尚未运行：

- 1 秒 fan-guard 周期已安装并显示 active；长时间高低温噪音表现仍需实机观察。
- `hyperx-ppd-sync.service` 已安装并 active（gdbus 已连接 PPD）；Noctalia 面板实际点击联动仍建议再确认一次。
- `quiet` / `balanced` 已实机切换；`performance` 的 115W 与长时稳定性仍在观察。
- 静音/平衡档在长时间使用、视频播放和编译负载下的实际温度/噪音/流畅度。
- 新服务的睡眠/唤醒、AC 插拔、长时间负载和内核更新后的完整链路验证。
- WMI `0x28` 热策略版本探测；在确认前继续保留 `thermal_profile=1`，不写 `0x30/0x31`。

主要风险：

- `Power Management Object: N/A` 与 `PlatformRequestHandler` / `PshareStatus` 错误仍未修复；115W 依赖旧 WMI
  绕过，重启/睡眠/状态切换后可能需要重新应用 `performance`。
- 自定义 `omen_wmi_boost` 为未签名外部模块并带有 `UNSAFE override`（8F06 非上游验证板）；CachyOS 内核更新
  可能要求重建模块。
- `ryzenadj` 的 `/dev/mem` 写入可能受内核/lockdown 影响；Fire Range 无监控表，CPU 限制只能按退出码、
  配置值和 RAPL 负载交叉验证。
- WMI `0x29` 的 TPP 语义在不同 BIOS 上需以实际回读和负载测试为准；不要在未确认热策略版本前写 `0x30/0x31`。

## 许可证

本项目采用 **GPL-2.0-only**，完整文本见根目录 `LICENSE`。
`kernel-module/omen_wmi_boost.c` 同样采用 GPL-2.0-only（文件头带有 SPDX 标识）。
