#!/usr/bin/env bash
# 满载测试: CPU 55W 墙是否解除 + GPU 115W 在负载下表现
# 用法: bash check-load.sh
E=/sys/class/powercap/intel-rapl:0/energy_uj
N=$(nproc)

echo "===== CPU 满载 (12 秒) ====="
echo "profile=$(powerprofilesctl get 2>/dev/null) platform=$(cat /sys/firmware/acpi/platform_profile)"
for i in $(seq 1 $N); do timeout 18 bash -c 'while :; do :; done' & done
sleep 2
prev=$(cat $E)
max=0
for s in $(seq 1 12); do
  sleep 1
  cur=$(cat $E)
  d=$((cur - prev))
  [ $d -lt 0 ] && d=$((d + 65532610987))
  w=$((d / 1000000))
  gpu=$(nvidia-smi --query-gpu=power.draw,enforced.power.limit --format=csv,noheader,nounits 2>/dev/null | tr -d ' ')
  echo "  t=${s}s  CPU=${w}W   GPU(draw,limit)=${gpu}"
  [ $w -gt $max ] && max=$w
  prev=$cur
done
wait
echo "  CPU 峰值=${max}W  (balanced 硬墙=55W; performance 应远超 55W)"
echo
echo "===== 温度 ====="
for f in /sys/class/hwmon/hwmon6/temp1_input; do
  echo "  $(cat ${f/_input/_label} 2>/dev/null)=$(( $(cat $f) / 1000 ))C"
done
