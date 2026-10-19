#!/usr/bin/env bash
# HP HyperX 16 Pro — 修复 GPU 动态功耗卡 85W (DPFC failed) + CPU 55W 墙
# 用法: sudo bash apply.sh   (在仓库根目录执行)
set -euo pipefail

# 以脚本所在目录为准，不写死绝对路径
SRC=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
TS=$(date +%Y%m%d-%H%M%S)
BK="$SRC/backup/backup-$TS"
mkdir -p "$BK"
echo "备份目录: $BK"

# ---------- 1. modprobe.d: 模块加载即设 performance ----------
if [ -f /etc/modprobe.d/omen_wmi_boost.conf ]; then
  cp -a /etc/modprobe.d/omen_wmi_boost.conf "$BK/"
fi
install -m 644 "$SRC/omen_wmi_boost.conf" /etc/modprobe.d/omen_wmi_boost.conf
echo "[1/5] modprobe.d 已更新 (boot_mode=performance)"

# ---------- 2. nvidia-powerd drop-in: DPFC 协商前先切 performance ----------
mkdir -p /etc/systemd/system/nvidia-powerd.service.d
install -m 644 "$SRC/performance-order.conf" \
  /etc/systemd/system/nvidia-powerd.service.d/performance-order.conf
echo "[2/5] nvidia-powerd drop-in 已安装"

# ---------- 3. cpu-power-limit: 时序 + 重试 ----------
if [ -f /etc/systemd/system/cpu-power-limit.service ]; then
  cp -a /etc/systemd/system/cpu-power-limit.service "$BK/"
fi
install -m 644 "$SRC/cpu-power-limit.service" \
  /etc/systemd/system/cpu-power-limit.service
echo "[3/5] cpu-power-limit.service 已更新"

systemctl daemon-reload
echo "[4/5] systemd 已 daemon-reload"

# ---------- 4. 立即验证 DPFC (无需重启) ----------
echo "[5/5] 重启 nvidia-powerd 验证 DPFC ..."
powerprofilesctl set performance
sleep 1
systemctl restart nvidia-powerd
sleep 4

echo
echo "================ 验证结果 ================"
echo "--- platform_profile ---"
echo "powerprofilesctl: $(powerprofilesctl get)"
echo "platform_profile: $(cat /sys/firmware/acpi/platform_profile)"
echo
echo "--- nvidia-powerd DPFC ---"
journalctl -b -u nvidia-powerd --no-pager | grep -E "version|DPFC" | tail -5
echo
echo "--- GPU 功耗限制 ---"
nvidia-smi --query-gpu=power.draw,enforced.power.limit,power.max_limit --format=csv,noheader
echo
echo "--- 模块状态 (boot_mode 要重启后才生效) ---"
echo "当前 boot_mode=[$(cat /sys/module/omen_wmi_boost/parameters/boot_mode 2>/dev/null)]"
cat /sys/kernel/omen_wmi_boost/gpu_state 2>/dev/null
echo
echo "=========================================="
echo "若 'DPFC failed' 消失且 enforced.power.limit 接近 115W => 修复成功"
echo "请再 sudo reboot 一次，验证 modprobe 的 boot_mode=performance 与"
echo "cpu-power-limit 服务的开机时序修复。"
