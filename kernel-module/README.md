# omen_wmi_boost kernel module

本目录提供三档策略层依赖的 `omen_wmi_boost` 内核模块源码，许可证为
`GPL-2.0-only`（见源文件 SPDX 头与仓库根目录 `LICENSE`）。

## 作用

模块通过 HP WMI 提供以下 sysfs 接口：

```text
/sys/kernel/omen_wmi_boost/
  gpu_state       # CTGP / DTGP / DSTATE
  boost           # 启用/关闭 CTGP+DTGP
  performance     # 0x1A thermal profile + 0x22 CTGP/DTGP + 0x29 platform budget
  thermal_profile
  fan_mode        # auto / manual / max
  fan_speed       # manual 档的 speed（15..50）
  fan_state
```

本模块仅针对已在 HP HyperX OMEN 16-ap1xxx（板号 `8F06`）上验证的固件行为；
**不要直接加载到其他机型**。它是未签名树外模块，需要随内核更新重新编译。

## 编译与安装

需要当前运行内核对应的 headers（例如 CachyOS 的 `linux-cachyos-headers`）、`gcc`、`make`。

```bash
cd kernel-module
make
sudo make modules_install
sudo depmod -a
```

然后在项目根目录运行：

```bash
sudo ./install.sh --apply
sudo reboot
```

`install.sh` 会写 `/etc/modprobe.d/omen_wmi_boost.conf`（`auto_boost=0`、
`thermal_profile=1`、`power_budget=1600` 等），但不会提交或安装编译好的 `.ko`；
`.ko` 与目标内核绑定，不能作为通用二进制分发。

确认接口出现：

```bash
ls /sys/kernel/omen_wmi_boost/
cat /sys/kernel/omen_wmi_boost/gpu_state
```

> 注意：`force_unsupported=1` 是为 `8F06` 这类未在上游白名单中的板号准备的，
> 不是跨机型通用开关。不要在其他机器上盲目运行 WMI `0x22/0x29` 写操作。
