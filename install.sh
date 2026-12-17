#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Install/migrate the HyperX three-mode power policy layer.
# Default is a dry-run; use `sudo ./install.sh --apply` to make system changes.
set -euo pipefail

REPO_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
APPLY=0

usage() {
  cat <<'USAGE'
用法:
  ./install.sh                 只打印安装计划，不修改系统
  sudo ./install.sh --apply    备份旧策略服务并安装三档工具（不会自动切换档位）
USAGE
}

for arg in "$@"; do
  case "$arg" in
    --apply) APPLY=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "未知参数: $arg" >&2; usage >&2; exit 2 ;;
  esac
done

SRC_FILES=(
  "$REPO_DIR/bin/power-mode"
  "$REPO_DIR/config/config.toml"
  "$REPO_DIR/config/omen_wmi_boost.recommended.conf"
  "$REPO_DIR/README.md"
  "$REPO_DIR/systemd/hyperx-power-mode.service"
  "$REPO_DIR/systemd/hyperx-power-mode-resume.service"
  "$REPO_DIR/systemd/hyperx-power-mode-ac.service"
  "$REPO_DIR/systemd/hyperx-fan-guard.service"
  "$REPO_DIR/systemd/hyperx-ppd-sync.service"
  "$REPO_DIR/udev/90-hyperx-power-mode-ac.rules"
  "$REPO_DIR/sudoers/hyperx-power-mode.sudoers"
  "$REPO_DIR/niri/binds.example.kdl"
)

for f in "${SRC_FILES[@]}"; do
  if [[ ! -f "$f" ]]; then
    echo "缺少源文件: $f" >&2
    exit 1
  fi
done

OLD_SERVICES=(
  omen-wmi-fan-control.service
  omen-wmi-boost-verify.service
  cpu-power-limit.service
  cpu-power-limit.timer
  cpu-power-limit-refresh.service
  aggressive-fan.service
)

BACKUP_TARGETS=(
  /etc/systemd/system/omen-wmi-fan-control.service
  /etc/systemd/system/omen-wmi-boost-verify.service
  /etc/systemd/system/cpu-power-limit.service
  /etc/systemd/system/cpu-power-limit.timer
  /etc/systemd/system/cpu-power-limit-refresh.service
  /etc/systemd/system/aggressive-fan.service
  /etc/omen-wmi-fan-control.conf
  /etc/modprobe.d/omen_wmi_boost.conf
  /etc/hyperx-power-mode/config.toml
)

TARGET_USER="${TARGET_USER:-${SUDO_USER:-}}"
DISPLAY_USER="${TARGET_USER:-<通过 sudo 运行时获取>}"
BACKUP_ROOT="/var/backups/hyperx-power-mode"
BACKUP_DIR="$BACKUP_ROOT/$(date +%Y%m%d-%H%M%S)"

if [[ "$APPLY" -eq 0 ]]; then
  cat <<EOF
=== HyperX 三档功耗模式安装计划（dry-run，不修改系统）===

将要停用/禁用的旧策略服务:
  ${OLD_SERVICES[*]}

将备份到 $BACKUP_DIR 的现有文件（存在才备份）:
  ${BACKUP_TARGETS[*]}

将安装:
  $REPO_DIR/bin/power-mode -> /usr/local/bin/power-mode
  $REPO_DIR/config/config.toml -> /etc/hyperx-power-mode/config.toml
  $REPO_DIR/config/omen_wmi_boost.recommended.conf -> /etc/modprobe.d/omen_wmi_boost.conf
  systemd/hyperx-power-mode{,-resume,-ac}.service + hyperx-fan-guard.service + hyperx-ppd-sync.service -> /etc/systemd/system/
  $REPO_DIR/udev/90-hyperx-power-mode-ac.rules -> /etc/udev/rules.d/
  sudoers 规则（仅允许 $DISPLAY_USER 免密执行三个 set 命令）-> /etc/sudoers.d/hyperx-power-mode

不会自动做的事:
  - 不会自动切换 quiet/balanced/performance 档位
  - 不会删除旧 unit 文件（只停用/禁用并备份）
  - 不会改动 niri / Noctalia 配置（Noctalia 电源面板通过 PPD 自动双向同步）
  - 不会触碰 omen-wmi-usb-s5-* 安全单元

确认后执行: sudo ./install.sh --apply
安装后需要重启一次，让 auto_boost=0 的模块参数生效。
EOF
  exit 0
fi

if [[ "$EUID" -ne 0 ]]; then
  echo "install.sh --apply 需要 root：请用 sudo ./install.sh --apply" >&2
  exit 1
fi

if [[ -z "$TARGET_USER" ]]; then
  echo "无法确定目标用户：请通过 sudo ./install.sh --apply 运行，或设置 TARGET_USER=你的用户名" >&2
  exit 1
fi

if [[ ! -d /sys/kernel/omen_wmi_boost ]]; then
  echo "提示: 当前未检测到 /sys/kernel/omen_wmi_boost；请先按 kernel-module/README.md 构建并加载 omen_wmi_boost 模块，安装后重启检查。" >&2
fi

if ! id "$TARGET_USER" >/dev/null 2>&1; then
  echo "目标用户不存在: $TARGET_USER" >&2
  exit 1
fi
if [[ ! "$TARGET_USER" =~ ^[a-z_][a-z0-9_-]*$ ]]; then
  echo "目标用户名包含不支持字符: $TARGET_USER" >&2
  exit 1
fi

install -d -m 0755 "$BACKUP_DIR"
backup_file() {
  local src="$1"
  if [[ -e "$src" ]]; then
    cp -a --parents -- "$src" "$BACKUP_DIR/"
  fi
}
for src in "${BACKUP_TARGETS[@]}"; do
  backup_file "$src"
done

cat > "$BACKUP_DIR/README.txt" <<EOF
安装时间: $(date -Iseconds)
旧策略服务: ${OLD_SERVICES[*]}
备份目录: $BACKUP_DIR

硬件状态可先用:
  sudo /usr/local/bin/power-mode restore --yes

如需恢复系统文件，请先停止并禁用新服务，再按原路径从本目录恢复备份文件，最后:
  sudo systemctl daemon-reload
  sudo udevadm control --reload-rules
  sudo reboot
EOF

for svc in "${OLD_SERVICES[@]}"; do
  if systemctl cat "$svc" >/dev/null 2>&1; then
    systemctl disable --now "$svc" >/dev/null 2>&1 || true
  fi
done

install -d -m 0755 /etc/hyperx-power-mode /usr/local/share/doc/hyperx-power-mode
install -m 0755 "$REPO_DIR/bin/power-mode" /usr/local/bin/power-mode
install -m 0644 "$REPO_DIR/config/config.toml" /etc/hyperx-power-mode/config.toml
install -m 0644 "$REPO_DIR/README.md" /usr/local/share/doc/hyperx-power-mode/README.md
install -m 0644 "$REPO_DIR/niri/binds.example.kdl" /usr/local/share/doc/hyperx-power-mode/niri-binds.example.kdl
install -m 0644 "$REPO_DIR/systemd/hyperx-power-mode.service" /etc/systemd/system/hyperx-power-mode.service
install -m 0644 "$REPO_DIR/systemd/hyperx-power-mode-resume.service" /etc/systemd/system/hyperx-power-mode-resume.service
install -m 0644 "$REPO_DIR/systemd/hyperx-power-mode-ac.service" /etc/systemd/system/hyperx-power-mode-ac.service
install -m 0644 "$REPO_DIR/systemd/hyperx-fan-guard.service" /etc/systemd/system/hyperx-fan-guard.service
install -m 0644 "$REPO_DIR/systemd/hyperx-ppd-sync.service" /etc/systemd/system/hyperx-ppd-sync.service
install -m 0644 "$REPO_DIR/udev/90-hyperx-power-mode-ac.rules" /etc/udev/rules.d/90-hyperx-power-mode-ac.rules
install -m 0644 "$REPO_DIR/config/omen_wmi_boost.recommended.conf" /etc/modprobe.d/omen_wmi_boost.conf

tmp_sudo="$(mktemp)"
trap 'rm -f "$tmp_sudo"' EXIT
sed "s/@TARGET_USER@/${TARGET_USER}/" "$REPO_DIR/sudoers/hyperx-power-mode.sudoers" > "$tmp_sudo"
visudo -cf "$tmp_sudo" >/dev/null
install -m 0440 "$tmp_sudo" /etc/sudoers.d/hyperx-power-mode

systemctl daemon-reload
udevadm control --reload-rules
systemctl enable hyperx-power-mode.service hyperx-power-mode-resume.service hyperx-fan-guard.service hyperx-ppd-sync.service
systemctl restart hyperx-fan-guard.service hyperx-ppd-sync.service
systemctl disable hyperx-power-mode-ac.service >/dev/null 2>&1 || true

cat <<EOF

安装完成。备份目录: $BACKUP_DIR

下一步:
  1. 重启一次，让 /etc/modprobe.d/omen_wmi_boost.conf 的 auto_boost=0 生效（fan-guard 会立即启动）。
  2. 重启后先检查: power-mode probe && power-mode status
  3. 切换到图书馆静音档: sudo power-mode set quiet
  4. 快捷键示例: /usr/local/share/doc/hyperx-power-mode/niri-binds.example.kdl
  5. 性能档恢复/重试: sudo power-mode set performance --force

注意：
  - 安装不会自动切换档位；重启后由 hyperx-power-mode.service 按已保存档位恢复。
  - quiet/balanced 会尝试 nvidia-smi -pl；如果该驱动拒绝，会自动降级为
    关闭 Dynamic Boost + 固件自动风扇，并记录警告。
EOF
