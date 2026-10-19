#!/usr/bin/env bash
# 修复 v2 —— 修正上次的 systemd 顺序环 bug
# 用法: sudo bash fix-v2.sh
#
# 上次的错误: 给 nvidia-powerd 加了 After=power-profiles-daemon.service，
# 而 ppd 自带 After=multi-user.target，nvidia-powerd 又是
# WantedBy=multi-user.target → 成环 → systemd 直接删掉启动任务。
# 这次不再依赖 ppd，改为直接写 sysfs。
set -euo pipefail

echo "===== 1. 移除造成顺序环的 drop-in ====="
if [ -d /etc/systemd/system/nvidia-powerd.service.d ]; then
  rm -rf /etc/systemd/system/nvidia-powerd.service.d
  echo "  已删除 /etc/systemd/system/nvidia-powerd.service.d"
else
  echo "  (已不存在，跳过)"
fi

echo "===== 2. 重新安装无环版本（直接写 sysfs，不依赖 ppd）====="
mkdir -p /etc/systemd/system/nvidia-powerd.service.d
cat > /etc/systemd/system/nvidia-powerd.service.d/performance-order.conf <<'EOF'
# 直接写 ACPI platform_profile，不依赖 power-profiles-daemon，
# 避免 After=multi-user.target 造成的顺序环。
# 注意: 不要在这里加 After=power-profiles-daemon.service（会成环）。
[Service]
ExecStartPre=/bin/sh -c 'echo performance > /sys/firmware/acpi/platform_profile 2>/dev/null || true'
ExecStartPre=/bin/sleep 1
EOF
echo "  已写入 performance-order.conf (无 After=, 无顺序环)"

echo "===== 3. 持久化 performance 到 ppd state（开机自恢复）====="
powerprofilesctl set performance || echo "  (ppd 暂不可用，忽略)"
echo "  ppd state: $(grep Profile /var/lib/power-profiles-daemon/state.ini 2>/dev/null || echo '?')"

echo "===== 4. 让 cpu-power-limit / verify 也脱离顺序环 ====="
sed -i 's|^After=.*power-profiles-daemon.*$|After=multi-user.target|' \
  /etc/systemd/system/cpu-power-limit.service 2>/dev/null || true
grep -n "^After=" /etc/systemd/system/cpu-power-limit.service || true

systemctl daemon-reload
echo "  daemon-reload 完成"

echo "===== 5. 重启受影响的服务 ====="
systemctl restart nvidia-powerd || echo "  nvidia-powerd 启动失败"
sleep 3
for s in omen-wmi-boost-verify cpu-power-limit; do
  systemctl restart "$s" 2>/dev/null && echo "  $s: restarted" || echo "  $s: 跳过"
done
sleep 2

echo
echo "================ 验证 ================"
echo "--- 服务状态 (期望 active) ---"
for s in nvidia-powerd omen-wmi-boost-verify cpu-power-limit omen-wmi-fan-control; do
  printf "  %-28s %s\n" "$s" "$(systemctl is-active $s 2>&1)"
done
echo
echo "--- 顺序环检查 (期望无输出) ---"
journalctl -b --no-pager 2>/dev/null | grep -i "ordering cycle" | tail -5 || echo "  (无)"
echo
echo "--- profile ---"
echo "  powerprofilesctl: $(powerprofilesctl get)"
echo "  platform_profile: $(cat /sys/firmware/acpi/platform_profile)"
echo
echo "--- GPU (期望 enforced ≈ 115.00) ---"
nvidia-smi --query-gpu=power.draw,enforced.power.limit,power.max_limit --format=csv,noheader
echo
echo "--- omen 模块 ---"
cat /sys/kernel/omen_wmi_boost/gpu_state 2>/dev/null
echo "  boot_mode=[$(cat /sys/module/omen_wmi_boost/parameters/boot_mode 2>/dev/null)]"
echo
echo "--- nvidia-powerd 日志 ---"
journalctl -b -u nvidia-powerd --no-pager 2>/dev/null | grep -E "version|DPFC|error" | tail -5
echo "=========================================="
