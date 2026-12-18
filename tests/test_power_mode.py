#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
from __future__ import annotations

import dataclasses
import json
import runpy
import tempfile
import unittest
from pathlib import Path
from typing import Any, Callable, Sequence

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "bin" / "power-mode"
CONFIG = ROOT / "config" / "config.toml"
MODULE = runpy.run_path(str(SCRIPT))

Config = MODULE["Config"]
Manager = MODULE["Manager"]
ModeSpec = MODULE["ModeSpec"]
CommandResult = MODULE["CommandResult"]
CommandRunner = MODULE["CommandRunner"]
FileSystem = MODULE["FileSystem"]
SafetyError = MODULE["SafetyError"]
HardwareError = MODULE["HardwareError"]
MODES = MODULE["MODES"]
load_config = MODULE["load_config"]
_parse_cpu_limits_output = MODULE["_parse_cpu_limits_output"]
_print_status_human = MODULE["_print_status_human"]
fan_guard_target = MODULE["fan_guard_target"]
parse_ppd_profile_signal = MODULE["parse_ppd_profile_signal"]
build_parser = MODULE["build_parser"]


class FakeFileSystem(FileSystem):
    def __init__(self) -> None:
        self.files: dict[Path, str] = {}
        self.dirs: set[Path] = set()
        self.write_log: list[tuple[Path, str]] = []
        self.on_write: Callable[[Path, str], None] | None = None

    def mkdir(self, path: Path) -> None:
        self.dirs.add(path)
        for parent in path.parents:
            if parent == Path("/"):
                break
            self.dirs.add(parent)

    def add_file(self, path: Path, text: str = "") -> None:
        self.mkdir(path.parent)
        self.files[path] = text

    def exists(self, path: Path) -> bool:
        return path in self.files or path in self.dirs

    def read(self, path: Path) -> str:
        return self.files[path]

    def write(self, path: Path, text: str) -> None:
        self.write_log.append((path, text))
        self.mkdir(path.parent)
        self.files[path] = text
        if self.on_write:
            self.on_write(path, text)

    def iterdir(self, path: Path) -> list[Path]:
        if path not in self.dirs:
            return []
        children = {
            entry
            for entry in list(self.files) + list(self.dirs)
            if entry != path and entry.parent == path
        }
        return sorted(children, key=str)


class FakeRunner(CommandRunner):
    def __init__(self) -> None:
        super().__init__(dry_run=False)
        self.gpu = {
            "name": "NVIDIA GeForce RTX 5060 Laptop GPU",
            "power_draw_w": 38.5,
            "enforced_limit_w": 115.0,
            "default_limit_w": 80.0,
            "min_limit_w": 5.0,
            "max_limit_w": 115.0,
            "temperature_c": 41.0,
            "utilization_pct": 3.0,
        }
        self.ppd = "performance"
        self.cpu: dict[str, int] | None = {
            "stapm_mw": 55000,
            "fast_mw": 55000,
            "slow_mw": 55000,
        }
        self.services: dict[str, bool] = {}
        self.calls: list[tuple[str, ...]] = []
        self.mutations: list[tuple[str, ...]] = []
        self.order: list[str] = []
        self.nvidia_fail = False
        self.fail_predicate: Callable[[Sequence[str]], bool] | None = None
        self.cpu_readback_unavailable = False
        self.nvidia_pl_supported = True

    def run(
        self,
        argv: Sequence[str],
        *,
        timeout: float = 15,
        mutating: bool = False,
    ) -> CommandResult:
        argv = tuple(argv)
        self.calls.append(argv)
        if mutating:
            self.mutations.append(argv)
        if self.fail_predicate and self.fail_predicate(argv):
            return CommandResult(1, "", "injected failure")

        if argv[0] == "nvidia-smi" and "--query-gpu=" in argv[1]:
            if self.nvidia_fail:
                return CommandResult(9, "", "driver unavailable")
            g = self.gpu
            fields = [
                g["name"],
                f'{g["power_draw_w"]:.2f}',
                f'{g["enforced_limit_w"]:.2f}',
                f'{g["default_limit_w"]:.2f}',
                f'{g["min_limit_w"]:.2f}',
                f'{g["max_limit_w"]:.2f}',
                f'{g["temperature_c"]:.2f}',
                f'{g["utilization_pct"]:.2f}',
            ]
            return CommandResult(0, ", ".join(fields) + "\n")

        if argv[:2] == ("nvidia-smi", "-pl"):
            if not self.nvidia_pl_supported:
                return CommandResult(1, "", "Changing power management limit is not supported")
            self.order.append("gpu")
            self.gpu["enforced_limit_w"] = float(argv[2])
            return CommandResult(0, "")

        if argv[:2] == ("powerprofilesctl", "get"):
            return CommandResult(0, self.ppd + "\n")
        if argv[:2] == ("powerprofilesctl", "set"):
            self.order.append("ppd")
            self.ppd = argv[2]
            return CommandResult(0, "")

        if argv[:2] == ("ryzenadj", "-i"):
            if self.cpu_readback_unavailable:
                return CommandResult(
                    0,
                    "",
                    "no compatible ryzen_smu kernel module found, fallback to /dev/mem\n"
                    "CPU Family: Fire Range\n"
                    "SMU BIOS Interface Version: 0\n"
                    "Version: v0.19.0\n"
                    "request_table_ver_and_size is not supported on this family\n"
                    "Unable to init power metric table: -1, this does not affect adjustments because it is only needed for monitoring.\n",
                )
            if self.cpu is None:
                return CommandResult(1, "", "permission denied")
            lines = [
                f"STAPM LIMIT         | {self.cpu['stapm_mw']:.3f} | 0.000",
                f"PPT LIMIT FAST      | {self.cpu['fast_mw']:.3f} | 0.000",
                f"PPT LIMIT SLOW      | {self.cpu['slow_mw']:.3f} | 0.000",
            ]
            return CommandResult(0, "\n".join(lines) + "\n")
        if argv[0] == "ryzenadj":
            self.order.append("cpu")
            self.cpu = {}
            for arg in argv[1:]:
                if arg.startswith("--stapm-limit="):
                    self.cpu["stapm_mw"] = int(arg.split("=", 1)[1])
                elif arg.startswith("--fast-limit="):
                    self.cpu["fast_mw"] = int(arg.split("=", 1)[1])
                elif arg.startswith("--slow-limit="):
                    self.cpu["slow_mw"] = int(arg.split("=", 1)[1])
            return CommandResult(0, "")

        if argv[:2] == ("systemctl", "start"):
            self.order.append("nvidia-powerd-start")
            self.services[argv[2]] = True
            return CommandResult(0, "")
        if argv[:2] == ("systemctl", "restart"):
            self.order.append("nvidia-powerd-restart")
            self.services[argv[2]] = True
            return CommandResult(0, "")
        if argv[:2] == ("systemctl", "is-active"):
            active = self.services.get(argv[2], False)
            return CommandResult(0 if active else 3, "active\n" if active else "inactive\n")

        if argv[0] == "modinfo":
            return CommandResult(0, f"filename: {argv[1]}.ko\n")
        return CommandResult(127, "", f"unexpected command: {argv!r}")


class PowerModeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        base = load_config(CONFIG)
        self.config = dataclasses.replace(
            base,
            sysfs=self.root / "sysfs",
            module_sysfs=self.root / "module_sysfs",
            state_dir=self.root / "state",
            log_file=self.root / "power.log",
            hwmon_root=self.root / "hwmon",
            power_supply_root=self.root / "power_supply",
        )
        self.fs = FakeFileSystem()
        self.runner = FakeRunner()
        self.runner.services["nvidia-powerd.service"] = True
        self.performance_write_count = 0
        self.performance_limits: list[float] = []
        self.setup_sysfs()
        self.manager = Manager(
            self.config,
            runner=self.runner,
            fs=self.fs,
            dry_run=False,
            allow_conflicts=False,
            check_root=False,
            check_tools=False,
        )
        self.manager._sleep = lambda seconds: None

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def setup_sysfs(self) -> None:
        s = self.config.sysfs
        m = self.config.module_sysfs
        self.fs.add_file(s / "gpu_state", "ctgp=1 dtgp=1 dstate=0\n")
        self.fs.add_file(s / "fan_mode", "manual\n")
        self.fs.add_file(s / "fan_speed", "30\n")
        self.fs.add_file(
            s / "fan_state",
            "mode=manual\nmanual_speed=30\nspeed_min=15\nspeed_max=50\n"
            "fan1_rpm=2800\nfan2_rpm=2900\n",
        )
        self.fs.add_file(s / "thermal_profile", "0x01\n")
        self.fs.add_file(s / "last_error", "\n")
        self.fs.add_file(s / "boost", "")
        self.fs.add_file(s / "performance", "")
        self.fs.add_file(m / "power_budget", "1600\n")
        self.fs.add_file(m / "auto_boost", "Y\n")

        ac = self.config.power_supply_root / "ACAD"
        bat = self.config.power_supply_root / "BAT0"
        self.fs.add_file(ac / "type", "Mains\n")
        self.fs.add_file(ac / "online", "1\n")
        self.fs.add_file(bat / "type", "Battery\n")
        self.fs.add_file(bat / "status", "Full\n")

        hwmon = self.config.hwmon_root / "hwmon6"
        self.fs.add_file(hwmon / "name", "k10temp\n")
        self.fs.add_file(hwmon / "temp1_label", "Tctl\n")
        self.fs.add_file(hwmon / "temp1_input", "51000\n")

    def simulate_wmi_writes(self, path: Path, text: str) -> None:
        value = text.strip()
        if path == self.config.sysfs / "boost":
            self.fs.files[self.config.sysfs / "gpu_state"] = (
                f"ctgp={value} dtgp={value} dstate=0\n"
            )
            self.runner.order.append("wmi_boost")
        elif path == self.config.sysfs / "performance":
            self.fs.files[self.config.sysfs / "thermal_profile"] = (
                f"0x{int(self.fs.files[self.config.sysfs / 'thermal_profile'].strip(), 0):02x}\n"
            )
            self.fs.files[self.config.sysfs / "gpu_state"] = "ctgp=1 dtgp=1 dstate=0\n"
            self.runner.order.append("wmi_performance")
            self.performance_write_count += 1
            if self.performance_limits:
                self.runner.gpu["enforced_limit_w"] = self.performance_limits.pop(0)
            else:
                self.runner.gpu["enforced_limit_w"] = 115.0

    def test_config_has_expected_three_modes(self) -> None:
        self.assertEqual(self.config.modes["quiet"].gpu_watts, 30)
        self.assertFalse(self.config.modes["quiet"].dynamic_boost)
        self.assertEqual(self.config.modes["balanced"].gpu_watts, 80)
        self.assertFalse(self.config.modes["balanced"].dynamic_boost)
        self.assertEqual(self.config.modes["performance"].gpu_watts, 115)
        self.assertTrue(self.config.modes["performance"].reapply_wmi_performance)

    def test_quiet_applies_all_layers_and_logs_before_after(self) -> None:
        self.fs.on_write = self.simulate_wmi_writes
        self.manager.set_mode("quiet")

        self.assertEqual(self.runner.ppd, "power-saver")
        self.assertEqual(self.runner.gpu["enforced_limit_w"], 30.0)
        self.assertEqual(
            self.fs.files[self.config.sysfs / "gpu_state"],
            "ctgp=0 dtgp=0 dstate=0\n",
        )
        self.assertEqual(self.fs.files[self.config.sysfs / "fan_mode"], "auto\n")
        self.assertEqual(self.runner.cpu, {"stapm_mw": 25000, "fast_mw": 35000, "slow_mw": 25000})

        state = json.loads(self.fs.files[self.config.state_dir / "state.json"])
        self.assertEqual(state["mode"], "quiet")
        messages = [message for _, message in self.manager.events]
        self.assertTrue(any("115.00 W -> 30 W" in m for m in messages))
        self.assertTrue(any("ctgp=1,dtgp=1 -> ctgp=0,dtgp=0" in m for m in messages))
        self.assertTrue(any("ppd: performance -> power-saver" in m for m in messages))
        self.assertTrue(any("cpu_limits: stapm=55.0W" in m for m in messages))

    def test_performance_reapplies_wmi_before_cpu_limits(self) -> None:
        self.fs.on_write = self.simulate_wmi_writes
        self.manager.set_mode("quiet")
        self.runner.order.clear()
        self.runner.mutations.clear()
        self.fs.write_log.clear()
        self.manager.events.clear()
        self.performance_write_count = 0
        self.runner.services["nvidia-powerd.service"] = True

        self.manager.set_mode("performance")
        self.assertIn("wmi_performance", self.runner.order)
        self.assertNotIn("nvidia-powerd-restart", self.runner.order)
        self.assertLess(self.runner.order.index("wmi_performance"), self.runner.order.index("cpu"))
        self.assertEqual(self.runner.ppd, "performance")
        self.assertEqual(self.runner.gpu["enforced_limit_w"], 115.0)
        self.assertEqual(
            self.runner.cpu,
            {"stapm_mw": 80000, "fast_mw": 100000, "slow_mw": 80000},
        )

        mutations_before = len(self.runner.mutations)
        hardware_writes_before = [
            entry for entry in self.fs.write_log
            if entry[0].is_relative_to(self.config.sysfs)
            or entry[0].is_relative_to(self.config.module_sysfs)
        ]
        self.manager.set_mode("performance")
        self.assertEqual(len(self.runner.mutations), mutations_before, "same mode should be idempotent")
        hardware_writes_after = [
            entry for entry in self.fs.write_log
            if entry[0].is_relative_to(self.config.sysfs)
            or entry[0].is_relative_to(self.config.module_sysfs)
        ]
        self.assertEqual(hardware_writes_after, hardware_writes_before, "same mode should not rewrite sysfs")

    def test_performance_requires_ac_power(self) -> None:
        self.fs.files[self.config.power_supply_root / "ACAD" / "online"] = "0\n"
        with self.assertRaises(SafetyError):
            self.manager.set_mode("performance")
        self.assertEqual(self.runner.mutations, [])
        self.assertEqual(self.fs.write_log, [])

    def test_conflicting_legacy_service_blocks_switch(self) -> None:
        self.runner.services["cpu-power-limit.timer"] = True
        with self.assertRaises(SafetyError):
            self.manager.set_mode("quiet")
        self.assertEqual(self.runner.mutations, [])
        self.assertEqual(self.fs.write_log, [])

    def test_failed_apply_rolls_back_to_previous_mode(self) -> None:
        self.fs.on_write = self.simulate_wmi_writes
        self.manager.set_mode("quiet")
        self.runner.order.clear()
        self.runner.mutations.clear()

        self.runner.fail_predicate = lambda argv: argv == ("powerprofilesctl", "set", "performance")
        with self.assertRaises(HardwareError):
            self.manager.set_mode("performance")

        self.assertEqual(self.runner.ppd, "power-saver")
        self.assertEqual(self.runner.gpu["enforced_limit_w"], 30.0)
        self.assertEqual(
            self.fs.files[self.config.sysfs / "gpu_state"],
            "ctgp=0 dtgp=0 dstate=0\n",
        )
        self.assertEqual(
            self.runner.cpu,
            {"stapm_mw": 25000, "fast_mw": 35000, "slow_mw": 25000},
        )
        state = json.loads(self.fs.files[self.config.state_dir / "state.json"])
        self.assertEqual(state["mode"], "quiet")

    def test_dry_run_does_not_write_anything(self) -> None:
        dry = Manager(
            self.config,
            runner=FakeRunner(),
            fs=self.fs,
            dry_run=True,
            allow_conflicts=False,
            check_root=False,
            check_tools=False,
        )
        dry.set_mode("quiet")
        self.assertEqual(self.fs.write_log, [])
        self.assertEqual(dry.runner.mutations, [])
        self.assertNotIn(self.config.state_dir / "state.json", self.fs.files)
        self.assertTrue(any("115.00 W -> 30 W" in m for _, m in dry.events))

    def test_status_survives_unavailable_gpu(self) -> None:
        self.runner.nvidia_fail = True
        data = self.manager.collect_status()
        self.assertIsNone(data["gpu"])
        self.assertIn("driver unavailable", data["gpu_error"])
        self.assertEqual(data["cpu_tctl_c"], 51.0)
        self.assertIn("nvidia_powerd_active", data)
        self.assertIn("conflict_services", data)

    def test_restore_returns_baseline_and_clears_saved_mode(self) -> None:
        self.fs.on_write = self.simulate_wmi_writes
        self.manager.set_mode("quiet")
        self.manager.restore()
        state = json.loads(self.fs.files[self.config.state_dir / "state.json"])
        self.assertIsNone(state["mode"])
        # Fixture baseline was PPD=performance, GPU=115W, boost on, CPU=55W.
        self.assertEqual(self.runner.ppd, "performance")
        self.assertEqual(self.runner.gpu["enforced_limit_w"], 115.0)
        self.assertEqual(
            self.runner.cpu,
            {"stapm_mw": 55000, "fast_mw": 55000, "slow_mw": 55000},
        )

    def test_ac_unplug_downgrades_performance_to_balanced(self) -> None:
        self.fs.on_write = self.simulate_wmi_writes
        self.manager.set_mode("performance")
        self.runner.services["nvidia-powerd.service"] = True
        self.fs.files[self.config.power_supply_root / "ACAD" / "online"] = "0\n"

        rc = self.manager.power_event()
        self.assertEqual(rc, 0)
        state = json.loads(self.fs.files[self.config.state_dir / "state.json"])
        self.assertEqual(state["mode"], "balanced")
        self.assertEqual(self.runner.gpu["enforced_limit_w"], 80.0)
        self.assertEqual(self.runner.ppd, "balanced")
        self.assertEqual(
            self.runner.cpu,
            {"stapm_mw": 45000, "fast_mw": 55000, "slow_mw": 45000},
        )

    def test_fire_range_cpu_readback_is_graceful_and_idempotent(self) -> None:
        self.fs.on_write = self.simulate_wmi_writes
        self.runner.cpu_readback_unavailable = True
        self.manager.set_mode("quiet")
        first_mutations = len(self.runner.mutations)
        self.assertTrue(
            any("回读不可用" in message for _, message in self.manager.events)
        )

        # Same-mode set() trusts the saved limits when readback is unavailable.
        self.manager.set_mode("quiet")
        self.assertEqual(len(self.runner.mutations), first_mutations)

        # Boot/resume reconcile must still reassert CPU limits.
        self.manager.reconcile()
        self.assertGreater(len(self.runner.mutations), first_mutations)
        self.assertEqual(
            self.runner.cpu,
            {"stapm_mw": 25000, "fast_mw": 35000, "slow_mw": 25000},
        )

    def test_fire_range_ryzenadj_info_is_not_parsed_as_limits(self) -> None:
        output = (
            "no compatible ryzen_smu kernel module found, fallback to /dev/mem\n"
            "CPU Family: Fire Range\n"
            "request_table_ver_and_size is not supported on this family\n"
            "Unable to init power metric table: -1, this does not affect adjustments because it is only needed for monitoring.\n"
        )
        self.assertIsNone(_parse_cpu_limits_output(output))

    def test_ac_event_keeps_quiet_unchanged(self) -> None:
        self.fs.on_write = self.simulate_wmi_writes
        self.manager.set_mode("quiet")
        self.runner.services["nvidia-powerd.service"] = True
        mutations = len(self.runner.mutations)
        self.fs.files[self.config.power_supply_root / "ACAD" / "online"] = "0\n"
        self.assertEqual(self.manager.power_event(), 0)
        self.assertEqual(len(self.runner.mutations), mutations)

    def test_performance_starts_inactive_powerd_without_restart(self) -> None:
        self.fs.on_write = self.simulate_wmi_writes
        self.runner.services["nvidia-powerd.service"] = False

        self.manager.set_mode("performance")
        self.assertIn("nvidia-powerd-start", self.runner.order)
        self.assertNotIn("nvidia-powerd-restart", self.runner.order)
        self.assertTrue(self.runner.services["nvidia-powerd.service"])
        self.assertEqual(self.runner.gpu["enforced_limit_w"], 115.0)

    def test_performance_retries_wmi_without_restart_when_limit_stays_low(self) -> None:
        self.fs.on_write = self.simulate_wmi_writes
        self.runner.services["nvidia-powerd.service"] = True
        self.runner.nvidia_pl_supported = False
        self.runner.gpu["enforced_limit_w"] = 80.0
        self.performance_limits = [80.0, 115.0]

        self.manager.set_mode("performance")
        self.assertEqual(self.performance_write_count, 2)
        self.assertNotIn("nvidia-powerd-restart", self.runner.order)
        self.assertEqual(self.runner.gpu["enforced_limit_w"], 115.0)
        self.assertFalse(
            any("降级状态" in message for _, message in self.manager.events)
        )

    def test_same_performance_reapply_recovers_lost_limit_without_restart(self) -> None:
        self.fs.on_write = self.simulate_wmi_writes
        self.manager.set_mode("performance")
        self.runner.gpu["enforced_limit_w"] = 80.0
        self.runner.nvidia_pl_supported = False
        self.performance_limits = [115.0]
        self.performance_write_count = 0
        self.runner.order.clear()

        self.manager.set_mode("performance")
        self.assertEqual(self.performance_write_count, 1)
        self.assertNotIn("nvidia-powerd-restart", self.runner.order)
        self.assertEqual(self.runner.gpu["enforced_limit_w"], 115.0)
        state = json.loads(self.fs.files[self.config.state_dir / "state.json"])
        self.assertTrue(state["effective"]["gpu_limit_ok"])

    def test_quiet_gpu_limit_unsupported_falls_back(self) -> None:
        self.fs.on_write = self.simulate_wmi_writes
        self.runner.nvidia_pl_supported = False

        self.manager.set_mode("quiet")
        self.assertEqual(self.runner.ppd, "power-saver")
        self.assertEqual(
            self.fs.files[self.config.sysfs / "gpu_state"],
            "ctgp=0 dtgp=0 dstate=0\n",
        )
        self.assertEqual(self.fs.files[self.config.sysfs / "fan_mode"], "auto\n")
        self.assertTrue(
            any(
                "不可写" in message or "继续使用现有" in message
                for _, message in self.manager.events
            )
        )
        state = json.loads(self.fs.files[self.config.state_dir / "state.json"])
        self.assertEqual(state["mode"], "quiet")
        self.assertFalse(state["effective"]["gpu_limit_ok"])

    def test_fan_guard_curve_keeps_idle_quiet_and_ramps_when_hot(self) -> None:
        self.assertEqual(fan_guard_target(50.0, 45.0, active=False), (False, None))
        self.assertEqual(fan_guard_target(68.0, 53.0, active=False), (False, None))
        self.assertEqual(fan_guard_target(70.0, 50.0, active=False), (True, 28))
        self.assertEqual(fan_guard_target(75.0, 50.0, active=False), (True, 35))
        self.assertEqual(fan_guard_target(82.0, 52.0, active=True), (True, 41))
        self.assertEqual(fan_guard_target(85.5, 52.0, active=True), (True, 46))
        self.assertEqual(fan_guard_target(87.0, 53.0, active=True), (True, 50))
        self.assertEqual(fan_guard_target(93.0, 53.0, active=True), (True, 50))
        self.assertEqual(fan_guard_target(40.0, 85.0, active=False), (True, 50))

    def test_fan_guard_hysteresis_returns_to_auto_only_after_cooling(self) -> None:
        self.assertEqual(fan_guard_target(62.0, 55.0, active=True), (False, None))
        self.assertEqual(fan_guard_target(63.0, 55.0, active=True), (True, 20))
        self.assertEqual(fan_guard_target(64.0, 55.0, active=True), (True, 22))
        self.assertEqual(fan_guard_target(70.0, 55.0, active=True), (True, 28))
        self.assertEqual(fan_guard_target(None, 60.0, active=True), (True, 22))
        self.assertEqual(fan_guard_target(None, 55.0, active=True), (False, None))

    def test_fan_guard_once_writes_manual_then_returns_auto_when_cool(self) -> None:
        self.fs.files[
            self.config.hwmon_root / "hwmon6" / "temp1_input"
        ] = "93000\n"
        self.runner.gpu["temperature_c"] = 53.0

        self.manager.run_fan_guard(once=True)
        self.assertEqual(self.fs.files[self.config.sysfs / "fan_mode"], "manual\n")
        self.assertEqual(self.fs.files[self.config.sysfs / "fan_speed"], "50\n")

        self.fs.files[
            self.config.hwmon_root / "hwmon6" / "temp1_input"
        ] = "50000\n"
        self.runner.gpu["temperature_c"] = 45.0
        self.manager.run_fan_guard(once=True)
        self.assertEqual(self.fs.files[self.config.sysfs / "fan_mode"], "auto\n")

    def test_fan_guard_default_interval_is_one_second(self) -> None:
        args = build_parser().parse_args(["fan-guard"])
        self.assertEqual(args.interval, 1.0)

    def test_parse_ppd_profile_signal(self) -> None:
        line = (
            "/org/freedesktop/UPower/PowerProfiles: "
            "org.freedesktop.DBus.Properties.PropertiesChanged "
            "('org.freedesktop.UPower.PowerProfiles', "
            "{'ActiveProfile': <'performance'>}, @a{sv} {})"
        )
        self.assertEqual(parse_ppd_profile_signal(line), "performance")
        self.assertIsNone(parse_ppd_profile_signal("Monitoring signals on object"))

    def test_ppd_sync_maps_three_profiles_and_is_idempotent(self) -> None:
        self.fs.on_write = self.simulate_wmi_writes

        self.runner.ppd = "power-saver"
        self.assertTrue(self.manager.sync_from_ppd_profile("power-saver"))
        state = json.loads(self.fs.files[self.config.state_dir / "state.json"])
        self.assertEqual(state["mode"], "quiet")
        self.assertEqual(self.runner.ppd, "power-saver")
        mutations = len(self.runner.mutations)
        self.assertFalse(self.manager.sync_from_ppd_profile("power-saver"))
        self.assertEqual(len(self.runner.mutations), mutations)

        self.runner.ppd = "balanced"
        self.assertTrue(self.manager.sync_from_ppd_profile("balanced"))
        state = json.loads(self.fs.files[self.config.state_dir / "state.json"])
        self.assertEqual(state["mode"], "balanced")
        self.assertEqual(self.runner.gpu["enforced_limit_w"], 80.0)

        self.runner.ppd = "performance"
        self.assertTrue(self.manager.sync_from_ppd_profile("performance"))
        state = json.loads(self.fs.files[self.config.state_dir / "state.json"])
        self.assertEqual(state["mode"], "performance")
        self.assertEqual(self.runner.gpu["enforced_limit_w"], 115.0)

    def test_ppd_sync_performance_on_battery_reverts_to_saved_ppd(self) -> None:
        self.fs.on_write = self.simulate_wmi_writes
        self.manager.set_mode("quiet")
        self.runner.ppd = "performance"
        self.fs.files[self.config.power_supply_root / "ACAD" / "online"] = "0\n"

        self.assertFalse(self.manager.sync_from_ppd_profile("performance"))
        state = json.loads(self.fs.files[self.config.state_dir / "state.json"])
        self.assertEqual(state["mode"], "quiet")
        self.assertEqual(self.runner.ppd, "power-saver")

    def test_cpu_output_parser(self) -> None:
        parsed = _parse_cpu_limits_output(
            "STAPM LIMIT         | 45000.000 | 0.000\n"
            "PPT LIMIT FAST      | 55000.000 | 0.000\n"
            "PPT LIMIT SLOW      | 45000.000 | 0.000\n"
        )
        self.assertEqual(
            parsed, {"stapm_mw": 45000, "fast_mw": 55000, "slow_mw": 45000}
        )


if __name__ == "__main__":
    unittest.main()
