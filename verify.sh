#!/usr/bin/env bash
# 开机后一键验证: sudo bash verify.sh
echo "############ 1. power profile ############"
echo "powerprofilesctl: $(powerprofilesctl get)"
echo "platform_profile: $(cat /sys/firmware/acpi/platform_profile)"
echo

echo "############ 2. omen 模块 boot_mode (重启后应为 performance) ############"
echo "boot_mode=[$(cat /sys/module/omen_wmi_boost/parameters/boot_mode 2>/dev/null)]"
cat /sys/kernel/omen_wmi_boost/gpu_state 2>/dev/null
echo

echo "############ 3. nvidia-powerd ############"
journalctl -b -u nvidia-powerd --no-pager | grep -E "version|DPFC" | tail -5
echo

echo "############ 4. GPU 功耗限制 (期望 115.00 W) ############"
nvidia-smi --query-gpu=power.draw,enforced.power.limit,power.max_limit --format=csv,noheader
echo

echo "############ 5. cpu-power-limit 服务 (期望无 offset b8 告警) ############"
systemctl status cpu-power-limit.service --no-pager 2>&1 | grep -E "Active|Exec|status=" | head -4
journalctl -b -u cpu-power-limit --no-pager 2>/dev/null | grep -E "ryzenadj|b8|retry" | head -8
echo

echo "############ 6. CPU 开机墙检查 (10 秒满载) ############"
E=/sys/class/powercap/intel-rapl:0/energy_uj
N=$(nproc)
for i in $(seq 1 $N); do timeout 14 bash -c 'while :; do :; done' & done
sleep 2
prev=$(cat $E)
max=0
for s in 1 2 3 4 5 6 7 8; do
  sleep 1
  cur=$(cat $E)
  d=$((cur - prev))
  [ $d -lt 0 ] && d=$((d + 65532610987))
  w=$((d / 1000000))
  echo "  t=${s}s CPU=${w}W"
  [ $w -gt $max ] && max=$w
  prev=$cur
done
wait
echo "  峰值=${max}W  (balanced 时是 55W 硬墙, performance 时应远超)"
echo

echo "############ 7. CPU 温度 ############"
for f in /sys/class/hwmon/hwmon6/temp1_input; do
  echo "$(cat ${f/_input/_label} 2>/dev/null)=$(( $(cat $f) / 1000 ))C"
done
echo

echo "############ 结论判定 ############"
ok=1
grep -q performance <(powerprofilesctl get) || { echo "  [X] profile 不是 performance"; ok=0; }
lim=$(nvidia-smi --query-gpu=enforced.power.limit --format=csv,noheader,nounits | tr -d ' ')
awk -v l="$lim" 'BEGIN{exit !(l>110)}' || { echo "  [X] GPU 限制未达 115W (当前 ${lim}W)"; ok=0; }
grep -q "kernel-exclusive config offset" <(journalctl -b 2>/dev/null) && \
  { echo "  [X] ryzenadj 开机写入仍被内核拦截"; ok=0; }
[ $ok -eq 1 ] && echo "  [OK] 全部通过 — GPU 115W + CPU 解除 55W 墙" || echo "  [!] 有未通过项，贴给我"
