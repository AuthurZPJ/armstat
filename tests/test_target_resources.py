#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""Hardware-independent regressions for ARM64 target resource acceptance."""

from collections import Counter
import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import target_resources as resources


def inventory(cpus=128, states=2, shared_frequency=False, uncore=0, power=0,
              power_candidates=None):
    targets = Counter({"/proc/stat": 1, "/proc/schedstat": 1})
    for cpu in range(cpus):
        target = "/policy0/cpuinfo_cur_freq" if shared_frequency else f"/cpu{cpu}/frequency"
        targets[target] += 1
        for state in range(states):
            targets[f"/cpu{cpu}/state{state}/time"] += 1
    for slot in range(uncore):
        targets[f"/uncore{slot}/frequency"] += 1
    for meter in range(power):
        targets[f"/power{meter}/power1_average"] += 1
    counts = {"frequency": cpus, "idle_time": cpus * states, "proc": 2}
    if uncore:
        counts["uncore"] = uncore
    if power:
        counts["power"] = power
    return {"cpu_ids": list(range(cpus)), "targets": dict(targets),
            "counts": counts, "pmu_fds": cpus * 2,
            "uncore_candidates": uncore,
            "power_candidates": power if power_candidates is None else power_candidates}


def logical_fds(source_inventory):
    fds = {"0": "/dev/null", "1": "/tmp/capture.json", "2": "/tmp/capture.stderr"}
    next_fd = 3
    for target, count in source_inventory["targets"].items():
        for _ in range(count):
            fds[str(next_fd)] = target
            next_fd += 1
    for _ in range(source_inventory["pmu_fds"]):
        fds[str(next_fd)] = "anon_inode:[perf_event]"
        next_fd += 1
    return fds


class Clock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now = round(self.now + seconds, 7)


def run_monitor(initial, duration=5.2, fd_callback=None, inventory_callback=None,
                explicit=None, inherited=None, rss=4096):
    clock = Clock()
    if inherited is None:
        inherited = {"0": "/dev/null", "1": "/parent/stdout", "2": "/parent/stderr"}
    plan = {"version": 1, "inventory": initial, "inherited_fds": inherited}
    fd_callback = fd_callback or (lambda now: logical_fds(initial))
    inventory_callback = inventory_callback or (lambda now: initial)
    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(resources.time, "monotonic", clock.monotonic))
        stack.enter_context(patch.object(resources.time, "sleep", clock.sleep))
        stack.enter_context(patch.object(resources, "read_process",
                                       side_effect=lambda *args: ("S", rss) if clock.now < duration
                                       else ("Z", None)))
        stack.enter_context(patch.object(resources, "read_fd_targets",
                                       side_effect=lambda *args: fd_callback(clock.now)))
        stack.enter_context(patch.object(resources, "discover_inventory",
                                       side_effect=lambda *args: inventory_callback(clock.now)))
        return resources.monitor(123, plan, 16384, explicit)


def make_uncore_system(directory, devices, present="0\n"):
    base = Path(directory)
    cpu_root = base / "sys/devices/system/cpu"
    cpu_root.mkdir(parents=True)
    (cpu_root / "present").write_text(present, encoding="ascii")
    proc = base / "proc"
    proc.mkdir()
    for name in ("stat", "schedstat", "interrupts"):
        (proc / name).touch()
    devfreq = base / "sys/class/devfreq"
    devfreq.mkdir(parents=True)
    for name, has_cur_freq in devices.items():
        device = devfreq / name
        device.mkdir()
        if has_cur_freq:
            (device / "cur_freq").touch()
    return base, proc


def cur_freq_target(base, name):
    return str((base / "sys/class/devfreq" / name / "cur_freq").resolve())


def discovered_uncore_targets(result, base):
    root = str((base / "sys/class/devfreq").resolve()) + "/"
    return {target for target in result["targets"] if target.startswith(root)}


def make_power_system(directory, meters, present="0\n"):
    base = Path(directory)
    cpu_root = base / "sys/devices/system/cpu"
    cpu_root.mkdir(parents=True)
    (cpu_root / "present").write_text(present, encoding="ascii")
    proc = base / "proc"
    proc.mkdir()
    for name in ("stat", "schedstat", "interrupts"):
        (proc / name).touch()
    hwmon_root = base / "sys/class/hwmon"
    hwmon_root.mkdir(parents=True)
    for name, spec in meters.items():
        if isinstance(spec, str):
            spec = {"kind": spec}
        chip = hwmon_root / name
        chip.mkdir()
        (chip / "name").write_text(spec.get("name", "power_meter") + "\n",
                                   encoding="ascii")
        kind = spec.get("kind", "direct")
        if kind in ("direct", "both"):
            (chip / "power1_average").touch()
        if kind in ("device", "both"):
            (chip / "device").mkdir()
            (chip / "device/power1_average").touch()
        if kind not in ("direct", "device", "both", "none"):
            raise ValueError(kind)
        if spec.get("label"):
            (chip / "power1_label").write_text(spec["label"] + "\n",
                                               encoding="ascii")
    return base, proc


def power_target(base, hwmon, nested=False):
    path = base / "sys/class/hwmon" / hwmon
    if nested:
        path /= "device"
    return str((path / "power1_average").resolve())


def discovered_power_targets(result, base):
    root = str((base / "sys/class/hwmon").resolve()) + "/"
    return [target for target in result["targets"] if target.startswith(root)]


def make_memory_system(directory, devices, present="0\n"):
    base = Path(directory)
    cpu_root = base / "sys/devices/system/cpu"
    cpu_root.mkdir(parents=True)
    (cpu_root / "present").write_text(present, encoding="ascii")
    proc = base / "proc"
    proc.mkdir()
    for name in ("stat", "schedstat", "interrupts"):
        (proc / name).touch()
    memory_root = base / "sys/class/memory"
    memory_root.mkdir(parents=True)
    for name, has_counter in devices.items():
        device = memory_root / name
        device.mkdir()
        if has_counter:
            (device / "mem_bytes_read").touch()
    return base, proc


def make_temperature_system(directory, thermal, hwmon, present="0\n"):
    """Build a sysfs tree; specs are labels, True (present, no label), or None."""
    base = Path(directory)
    cpu_root = base / "sys/devices/system/cpu"
    cpu_root.mkdir(parents=True)
    (cpu_root / "present").write_text(present, encoding="ascii")
    proc = base / "proc"
    proc.mkdir()
    for name in ("stat", "schedstat", "interrupts"):
        (proc / name).touch()
    thermal_root = base / "sys/class/thermal"
    thermal_root.mkdir(parents=True)
    for zone, spec in thermal.items():
        zone_dir = thermal_root / f"thermal_zone{zone}"
        zone_dir.mkdir()
        if spec is not None:
            (zone_dir / "temp").touch()
            if isinstance(spec, str):
                (zone_dir / "type").write_text(spec + "\n", encoding="ascii")
    hwmon_root = base / "sys/class/hwmon"
    hwmon_root.mkdir(parents=True)
    for index, channels in hwmon.items():
        chip = hwmon_root / f"hwmon{index}"
        chip.mkdir()
        for channel, spec in channels.items():
            if spec is not None:
                (chip / f"temp{channel}_input").touch()
                if isinstance(spec, str):
                    (chip / f"temp{channel}_label").write_text(
                        spec + "\n", encoding="ascii")
    return base, proc


class BudgetTests(unittest.TestCase):
    def test_large_cpu_caches_are_included(self):
        inherited = {"0": "stdin", "1": "stdout", "2": "stderr"}
        for cpus in (128, 256, 1024):
            for states in (2, 8):
                with self.subTest(cpus=cpus, states=states):
                    source_inventory = inventory(cpus, states)
                    expected = 3 + 64 + cpus * (3 + states)
                    self.assertEqual(resources.automatic_fd_limit(source_inventory, inherited), expected)
                    self.assertLessEqual(len(logical_fds(source_inventory)), expected)
                    self.assertGreater(len(logical_fds(source_inventory)), max(256, 2 * cpus + 64))

    def test_shared_frequency_policy_preserves_cpu_multiplicity(self):
        source_inventory = inventory(128, 2, shared_frequency=True)
        self.assertEqual(source_inventory["targets"]["/policy0/cpuinfo_cur_freq"], 128)
        fds = logical_fds(source_inventory)
        self.assertEqual(resources.residual_fd_count(fds, source_inventory, {"0": "/dev/null"}), 0)
        fds["9000"] = "/policy0/cpuinfo_cur_freq"
        self.assertEqual(resources.residual_fd_count(fds, source_inventory, {"0": "/dev/null"}), 1)

    def test_explicit_override_is_never_raised(self):
        self.assertEqual(resources.fd_limit(inventory(1024, 8), {}, 10), 10)
        with self.assertRaisesRegex(resources.ResourceError, "FD limit"):
            run_monitor(inventory(128, 2), explicit=10)

    def test_budget_does_not_assume_inherited_soft_rlimit_is_final(self):
        # A PMU can raise a low soft limit under a higher hard limit. Neither
        # limit participates in the independent demand calculation.
        source_inventory = inventory(256, 8)
        low_soft, high_hard = 128, 4096
        limit = resources.automatic_fd_limit(source_inventory, {})
        self.assertGreater(limit, low_soft)
        self.assertLess(limit, high_hard)

    def test_stdio_redirection_and_other_inherited_fds(self):
        source_inventory = inventory(1, 0)
        fds = logical_fds(source_inventory)
        fds["40"] = "pipe:[1234]"
        inherited = {"0": "/dev/null", "1": "old stdout", "2": "old stderr",
                     "40": "pipe:[1234]"}
        self.assertEqual(resources.residual_fd_count(fds, source_inventory, inherited), 0)
        fds["41"] = "pipe:[1234]"
        self.assertEqual(resources.residual_fd_count(fds, source_inventory, inherited), 1)
        fds["40"] = "pipe:[changed]"
        self.assertEqual(resources.residual_fd_count(fds, source_inventory, inherited), 2)

    def test_fd_zero_can_be_a_cache_and_consumes_its_allowance(self):
        source_inventory = inventory(1, 0)
        fds = {"0": "/cpu0/frequency", "1": "stdout", "2": "stderr",
               "3": "/cpu0/frequency"}
        self.assertEqual(resources.residual_fd_count(fds, source_inventory, {}), 1)
        fds["0"] = "pipe:[unaccounted]"
        self.assertEqual(resources.residual_fd_count(fds, source_inventory, {}), 1)

    def test_uncore_uids_are_budgeted_and_accounted(self):
        inherited = {"0": "/dev/null", "1": "/tmp/out", "2": "/tmp/err"}
        source_inventory = inventory(128, 2, uncore=2)
        # Each of the two uncore UID caches adds one FD to the automatic ceiling.
        expected = 3 + 64 + 128 * (3 + 2) + 2
        self.assertEqual(
            resources.automatic_fd_limit(source_inventory, inherited), expected)
        fds = logical_fds(source_inventory)
        self.assertEqual(
            resources.residual_fd_count(fds, source_inventory, inherited), 0)
        fds["9000"] = "/uncore0/frequency"
        self.assertEqual(
            resources.residual_fd_count(fds, source_inventory, inherited), 1)

    def test_power_meters_are_budgeted_and_accounted(self):
        inherited = {"0": "/dev/null", "1": "/tmp/out", "2": "/tmp/err"}
        source_inventory = inventory(128, 2, uncore=2, power=6,
                                     power_candidates=9)
        # Every cached meter source adds one FD; extra candidates create no field.
        expected = 3 + 64 + 128 * (3 + 2) + 2 + 6
        self.assertEqual(
            resources.automatic_fd_limit(source_inventory, inherited), expected)
        self.assertEqual(source_inventory["power_candidates"], 9)
        fds = logical_fds(source_inventory)
        self.assertEqual(
            resources.residual_fd_count(fds, source_inventory, inherited), 0)
        fds["9000"] = "/power0/power1_average"
        self.assertEqual(
            resources.residual_fd_count(fds, source_inventory, inherited), 1)

    def test_temperature_sources_are_covered_by_reserve_not_ceiling(self):
        with tempfile.TemporaryDirectory() as directory:
            base, proc = make_temperature_system(
                directory, thermal={0: True, 1: True, 2: True, 3: True},
                hwmon={0: {1: True, 2: True, 3: True}}, present="0-127\n")
            discovered = resources.discover_inventory(base / "sys", proc)
            self.assertEqual(discovered["counts"]["temp"], 7)
            inherited = {"0": "/dev/null", "1": "/tmp/out", "2": "/tmp/err"}
            # The 64-slot reserve covers procfs and all cached temperature
            # descriptors; only per-CPU and perf descriptors raise the ceiling.
            self.assertEqual(
                resources.automatic_fd_limit(discovered, inherited),
                3 + 64 + 2 * 128)
            fds = logical_fds(discovered)
            self.assertEqual(
                resources.residual_fd_count(fds, discovered, inherited), 0)
            fds["9000"] = str(
                (base / "sys/class/thermal/thermal_zone0/temp").resolve())
            self.assertEqual(
                resources.residual_fd_count(fds, discovered, inherited), 1)

    def test_memory_bandwidth_sources_are_not_discovered_or_budgeted(self):
        with tempfile.TemporaryDirectory() as directory:
            # A single readable mem_bytes_read used to be a budgeted MemBW
            # target; it must no longer be discovered or accounted.
            base, proc = make_memory_system(
                directory, {"mem0": True, "mem1": False}, present="0-127\n")
            discovered = resources.discover_inventory(base / "sys", proc)
            self.assertNotIn("membw", discovered["counts"])
            self.assertFalse(any("mem_bytes_read" in target
                                 for target in discovered["targets"]))
            inherited = {"0": "/dev/null", "1": "/tmp/out", "2": "/tmp/err"}
            self.assertEqual(
                resources.automatic_fd_limit(discovered, inherited),
                3 + 64 + 2 * 128)
            fds = logical_fds(discovered)
            self.assertEqual(
                resources.residual_fd_count(fds, discovered, inherited), 0)
            fds["9000"] = str(
                (base / "sys/class/memory/mem0/mem_bytes_read").resolve())
            # An unexpected memory source descriptor is residual, not an
            # allowance covered by the inventory.
            self.assertEqual(
                resources.residual_fd_count(fds, discovered, inherited), 1)


class InventoryTests(unittest.TestCase):
    def test_sparse_heterogeneous_states_and_policy_aliases(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            cpu_root = base / "sys/devices/system/cpu"
            cpu_root.mkdir(parents=True)
            (cpu_root / "present").write_text("0,128,1023-1025\n")
            policy = cpu_root / "cpufreq/policy0"
            policy.mkdir(parents=True)
            (policy / "cpuinfo_cur_freq").touch()
            for cpu, states in ((0, (0, 2, 8, 15)), (128, (0,)), (1023, (0, 1))):
                cpu_dir = cpu_root / f"cpu{cpu}"
                cpu_dir.mkdir()
                (cpu_dir / "cpufreq").symlink_to(policy, target_is_directory=True)
                for state in states:
                    state_dir = cpu_dir / f"cpuidle/state{state}"
                    state_dir.mkdir(parents=True)
                    (state_dir / "time").touch()
                    (state_dir / "usage").touch()
            proc = base / "proc"
            proc.mkdir()
            (proc / "stat").touch()
            (proc / "schedstat").touch()
            (proc / "interrupts").touch()
            result = resources.discover_inventory(base / "sys", proc)
            self.assertEqual(result["cpu_ids"], [0, 128, 1023])
            self.assertEqual(result["counts"]["frequency"], 3)
            self.assertEqual(result["counts"]["idle_time"], 5)
            self.assertEqual(result["counts"]["proc"], 3)
            self.assertEqual(result["uncore_candidates"], 0)
            self.assertNotIn("uncore", result["counts"])
            self.assertEqual(result["power_candidates"], 0)
            self.assertNotIn("power", result["counts"])
            self.assertEqual(result["targets"][str((policy / "cpuinfo_cur_freq").resolve())], 3)
            self.assertFalse(any("usage" in target for target in result["targets"]))
            self.assertFalse(any("state8" in target or "state15" in target
                                 for target in result["targets"]))

    def test_uncore_hisi_uids_are_discovered_and_budgeted(self):
        with tempfile.TemporaryDirectory() as directory:
            base, proc = make_uncore_system(directory, {
                "HISI04F1:00": True,
                "HISI04F1:01": True,
                "HISI04F1:04": True,
                "cpufreq0": True,
            }, present="0-127\n")
            result = resources.discover_inventory(base / "sys", proc)
            self.assertEqual(result["uncore_candidates"], 3)
            self.assertEqual(result["counts"]["uncore"], 2)
            expected = {
                cur_freq_target(base, "HISI04F1:00"),
                cur_freq_target(base, "HISI04F1:01"),
            }
            self.assertEqual(discovered_uncore_targets(result, base), expected)
            for target in expected:
                self.assertEqual(result["targets"][target], 1)
            # 128 CPUs reserve two perf FDs each; the two UID caches add two.
            self.assertEqual(
                resources.automatic_fd_limit(
                    result, {"0": "/dev/null", "1": "/tmp/out", "2": "/tmp/err"}),
                3 + 64 + 2 * 128 + 2)

    def test_uncore_hisi_uid_parsing_is_strict_and_case_insensitive(self):
        with tempfile.TemporaryDirectory() as directory:
            base, proc = make_uncore_system(directory, {
                "HISI04F1:00": True,
                "hisi04f1:02": True,
                "HISI04F1:0a": True,
                "HISI04F1:0": True,
                "HISI04F1:000": True,
                "HISI04F1:0g": True,
            })
            result = resources.discover_inventory(base / "sys", proc)
            self.assertEqual(result["uncore_candidates"], 3)
            self.assertEqual(result["counts"]["uncore"], 2)
            self.assertEqual(discovered_uncore_targets(result, base), {
                cur_freq_target(base, "HISI04F1:00"),
                cur_freq_target(base, "hisi04f1:02"),
            })

    def test_uncore_keyword_boundaries_avoid_unrelated_names(self):
        with tempfile.TemporaryDirectory() as directory:
            base, proc = make_uncore_system(directory, {
                "nanoc": True,
                "nocfoo": True,
                "gpu_noc": True,
                "ccix0": True,
                "noc0": True,
            })
            result = resources.discover_inventory(base / "sys", proc)
            self.assertEqual(result["uncore_candidates"], 3)
            self.assertEqual(result["counts"]["uncore"], 3)
            self.assertEqual(discovered_uncore_targets(result, base), {
                cur_freq_target(base, "ccix0"),
                cur_freq_target(base, "gpu_noc"),
                cur_freq_target(base, "noc0"),
            })

    def test_uncore_legacy_keywords_fill_remaining_uid_slots(self):
        with tempfile.TemporaryDirectory() as directory:
            base, proc = make_uncore_system(directory, {
                "HISI04F1:01": True,
                "HISI04F1:03": True,
                "uncore0": True,
                "FABRIC1": True,
                "noc2": True,
                "interconnect3": True,
                "cpufreq0": True,
            })
            result = resources.discover_inventory(base / "sys", proc)
            self.assertEqual(result["uncore_candidates"], 6)
            self.assertEqual(result["counts"]["uncore"], 4)
            self.assertEqual(discovered_uncore_targets(result, base), {
                cur_freq_target(base, "FABRIC1"),
                cur_freq_target(base, "HISI04F1:01"),
                cur_freq_target(base, "interconnect3"),
                cur_freq_target(base, "HISI04F1:03"),
            })

    def test_uncore_legacy_keyword_fallback_is_case_insensitive(self):
        with tempfile.TemporaryDirectory() as directory:
            base, proc = make_uncore_system(directory, {
                "uncore0": True,
                "Interconnect-1": True,
                "FABRIC2": True,
                "noc3": True,
                "cci4": True,
                "ccn5": True,
                "cmn6": True,
                "devfreq0": True,
                ".uncore_hidden": True,
                "HISI04F1:0": True,
                "HISI04F1:000": True,
            })
            result = resources.discover_inventory(base / "sys", proc)
            self.assertEqual(result["uncore_candidates"], 7)
            self.assertEqual(result["counts"]["uncore"], 4)
            self.assertEqual(discovered_uncore_targets(result, base), {
                cur_freq_target(base, "FABRIC2"),
                cur_freq_target(base, "Interconnect-1"),
                cur_freq_target(base, "cci4"),
                cur_freq_target(base, "ccn5"),
            })

    def test_uncore_candidates_require_cur_freq(self):
        with tempfile.TemporaryDirectory() as directory:
            base, proc = make_uncore_system(directory, {
                "HISI04F1:00": False,
                "HISI04F1:01": True,
                "uncore0": False,
                "fabric0": True,
                "noc0": True,
            })
            result = resources.discover_inventory(base / "sys", proc)
            self.assertEqual(result["uncore_candidates"], 3)
            self.assertEqual(result["counts"]["uncore"], 3)
            self.assertEqual(discovered_uncore_targets(result, base), {
                cur_freq_target(base, "fabric0"),
                cur_freq_target(base, "HISI04F1:01"),
                cur_freq_target(base, "noc0"),
            })

    def test_uncore_more_than_four_candidates_use_four_slots(self):
        with tempfile.TemporaryDirectory() as directory:
            devices = {f"HISI04F1:0{uid}": True for uid in range(4)}
            devices.update({f"uncore{index}": True for index in range(10)})
            base, proc = make_uncore_system(directory, devices)
            result = resources.discover_inventory(base / "sys", proc)
            self.assertEqual(result["uncore_candidates"], 14)
            self.assertEqual(result["counts"]["uncore"], 4)
            self.assertEqual(discovered_uncore_targets(result, base), {
                cur_freq_target(base, f"HISI04F1:0{uid}") for uid in range(4)
            })

    def test_uncore_candidate_count_beyond_cache_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            devices = {f"uncore{index:02d}": True for index in range(20)}
            base, proc = make_uncore_system(directory, devices)
            result = resources.discover_inventory(base / "sys", proc)
            self.assertEqual(result["uncore_candidates"], 20)
            self.assertEqual(result["counts"]["uncore"], 4)
            targets = discovered_uncore_targets(result, base)
            self.assertEqual(len(targets), 4)
            self.assertTrue(targets <= {
                cur_freq_target(base, name) for name in devices
            })

    def test_uncore_hisi_uid_survives_more_than_sixteen_legacy_candidates(self):
        with tempfile.TemporaryDirectory() as directory:
            devices = {
                f"A_uncore{index:02d}": True for index in range(16)
            }
            devices["HISI04F1:02"] = True
            base, proc = make_uncore_system(directory, devices)
            result = resources.discover_inventory(base / "sys", proc)
            self.assertEqual(result["uncore_candidates"], 17)
            self.assertEqual(result["counts"]["uncore"], 4)
            self.assertEqual(discovered_uncore_targets(result, base), {
                cur_freq_target(base, "HISI04F1:02"),
                cur_freq_target(base, "A_uncore00"),
                cur_freq_target(base, "A_uncore01"),
                cur_freq_target(base, "A_uncore02"),
            })

    def test_power_meters_direct_and_device_paths_use_numeric_hwmon_order(self):
        with tempfile.TemporaryDirectory() as directory:
            base, proc = make_power_system(directory, {
                "hwmon10": "device",
                "hwmon2": "direct",
                "hwmon0": {"kind": "direct", "label": "SOMEPOWER"},
            }, present="0-127\n")
            result = resources.discover_inventory(base / "sys", proc)
            self.assertEqual(result["power_candidates"], 3)
            self.assertEqual(result["counts"]["power"], 3)
            self.assertEqual(discovered_power_targets(result, base), [
                power_target(base, "hwmon0"),
                power_target(base, "hwmon2"),
                power_target(base, "hwmon10", nested=True),
            ])
            for target in discovered_power_targets(result, base):
                self.assertEqual(result["targets"][target], 1)
            self.assertEqual(
                resources.automatic_fd_limit(
                    result, {"0": "/dev/null", "1": "/tmp/out", "2": "/tmp/err"}),
                3 + 64 + 2 * 128 + 3)

    def test_power_meter_device_fallback_and_direct_preference(self):
        with tempfile.TemporaryDirectory() as directory:
            base, proc = make_power_system(directory, {
                "hwmon0": {"kind": "both", "label": "total"},
                "hwmon1": "device",
                "hwmon2": "none",
                "hwmon3": {"kind": "direct", "name": "other_sensor"},
            })
            result = resources.discover_inventory(base / "sys", proc)
            self.assertEqual(result["power_candidates"], 2)
            self.assertEqual(result["counts"]["power"], 2)
            self.assertEqual(discovered_power_targets(result, base), [
                power_target(base, "hwmon0"),
                power_target(base, "hwmon1", nested=True),
            ])

    def test_power_meters_require_name_and_average_source(self):
        with tempfile.TemporaryDirectory() as directory:
            base, proc = make_power_system(directory, {
                "hwmon0": "none",
                "hwmon1": {"kind": "direct", "name": "power_meter_extra"},
                "hwmon2": "device",
                "hwmon3": "direct",
                "hwmonx": "direct",
            })
            result = resources.discover_inventory(base / "sys", proc)
            self.assertEqual(result["power_candidates"], 2)
            self.assertEqual(result["counts"]["power"], 2)
            self.assertEqual(discovered_power_targets(result, base), [
                power_target(base, "hwmon2", nested=True),
                power_target(base, "hwmon3"),
            ])

    def test_power_meter_labels_do_not_affect_discovery_or_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            base, proc = make_power_system(directory, {
                "hwmon0": {"kind": "direct", "label": "total power"},
                "hwmon1": {"kind": "direct", "label": "total power"},
                "hwmon2": {"kind": "device", "label": "  "},
                "hwmon3": {"kind": "direct", "label": "P12V"},
                "hwmon4": {"kind": "none", "label": "orphan"},
            }, present="0-127\n")
            result = resources.discover_inventory(base / "sys", proc)
            self.assertEqual(result["power_candidates"], 4)
            self.assertEqual(result["counts"]["power"], 4)
            self.assertEqual(discovered_power_targets(result, base), [
                power_target(base, "hwmon0"),
                power_target(base, "hwmon1"),
                power_target(base, "hwmon2", nested=True),
                power_target(base, "hwmon3"),
            ])
            self.assertEqual(
                resources.automatic_fd_limit(
                    result, {"0": "/dev/null", "1": "/tmp/out", "2": "/tmp/err"}),
                3 + 64 + 2 * 128 + 4)

    def test_power_more_than_six_candidates_use_lowest_six_hwmon_indices(self):
        with tempfile.TemporaryDirectory() as directory:
            meters = {f"hwmon{index}": "direct"
                      for index in (10, 2, 0, 11, 1, 3, 12, 4)}
            base, proc = make_power_system(directory, meters)
            result = resources.discover_inventory(base / "sys", proc)
            self.assertEqual(result["power_candidates"], 8)
            self.assertEqual(result["counts"]["power"], 6)
            self.assertEqual(discovered_power_targets(result, base), [
                power_target(base, f"hwmon{index}")
                for index in (0, 1, 2, 3, 4, 10)
            ])
            self.assertNotIn(power_target(base, "hwmon11"), result["targets"])
            self.assertNotIn(power_target(base, "hwmon12"), result["targets"])

    def test_power_candidate_count_beyond_probe_candidate_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            meters = {f"hwmon{index}": "device" for index in range(20)}
            base, proc = make_power_system(directory, meters)
            result = resources.discover_inventory(base / "sys", proc)
            self.assertEqual(result["power_candidates"], 20)
            self.assertEqual(result["counts"]["power"], 6)
            self.assertEqual(discovered_power_targets(result, base), [
                power_target(base, f"hwmon{index}", nested=True)
                for index in range(6)
            ])

    def test_cpu_list_validation_and_representation(self):
        self.assertEqual(resources.cpu_ids("0-2,128,1023-1025,2048"), [0, 1, 2, 128, 1023])
        for invalid in ("", "2-1", "-1", "0,,1", "not-a-cpu", "0-1-2"):
            with self.subTest(invalid=invalid):
                with self.assertRaises(resources.ResourceError):
                    resources.cpu_ids(invalid)

    def test_temperature_inventory_tracks_labeled_sensor_discovery(self):
        with tempfile.TemporaryDirectory() as directory:
            base, proc = make_temperature_system(
                directory,
                thermal={0: "soc-thermal", 2: "board"},
                hwmon={0: {1: "board", 3: True}, 1: {1: "cluster"}},
            )
            for node in (0, 2):
                (base / f"sys/devices/system/node/node{node}").mkdir(parents=True)

            discovered = resources.discover_inventory(base / "sys", proc)
            self.assertEqual(discovered["counts"]["temp"], 5)
            self.assertEqual(resources.discover_temperature(base / "sys"), [
                base / "sys/class/thermal/thermal_zone0/temp",
                base / "sys/class/thermal/thermal_zone2/temp",
                base / "sys/class/hwmon/hwmon0/temp1_input",
                base / "sys/class/hwmon/hwmon0/temp3_input",
                base / "sys/class/hwmon/hwmon1/temp1_input",
            ])

    def test_temperature_discovery_orders_numerically_and_caps_at_sixteen(self):
        with tempfile.TemporaryDirectory() as directory:
            base, proc = make_temperature_system(
                directory,
                thermal={0: True, 2: True, 10: True, 12: True},
                hwmon={0: {channel: True
                           for channel in (1, 2, 10, 11, 3, 4, 5, 6)},
                       2: {channel: True for channel in range(1, 5)},
                       10: {1: True}},
                present="0-127\n")
            expected = [
                base / f"sys/class/thermal/thermal_zone{zone}/temp"
                for zone in (0, 2, 10, 12)
            ] + [
                base / f"sys/class/hwmon/hwmon0/temp{channel}_input"
                for channel in (1, 2, 3, 4, 5, 6, 10, 11)
            ] + [
                base / f"sys/class/hwmon/hwmon2/temp{channel}_input"
                for channel in range(1, 5)
            ]
            self.assertEqual(len(expected), 16)
            self.assertEqual(resources.discover_temperature(base / "sys"),
                             expected)
            discovered = resources.discover_inventory(base / "sys", proc)
            self.assertEqual(discovered["counts"]["temp"], 16)
            self.assertEqual(len(discovered["targets"]), 16 + 3)
            self.assertNotIn(
                str((base / "sys/class/hwmon/hwmon10/temp1_input").resolve()),
                discovered["targets"])

    def test_temperature_discovery_skips_missing_and_non_numeric_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            base, proc = make_temperature_system(
                directory,
                thermal={0: True, 1: None, 2: True},
                hwmon={0: {1: True, 2: None}, 1: {1: True}},
            )
            thermal_root = base / "sys/class/thermal"
            for name in ("thermal_zoneX", "thermal_zone"):
                (thermal_root / name).mkdir()
                (thermal_root / name / "temp").touch()
            # The C collector rebuilds canonical paths from parsed ids, so a
            # non-canonical zone directory does not select its own temp file.
            (thermal_root / "thermal_zone01").mkdir()
            (thermal_root / "thermal_zone01/temp").touch()
            hwmon_root = base / "sys/class/hwmon"
            (hwmon_root / "hwmonx").mkdir()
            (hwmon_root / "hwmonx/temp1_input").touch()
            (hwmon_root / "hwmon2").write_text("not a directory\n",
                                               encoding="ascii")
            (thermal_root / "thermal_zone9").write_text("not a directory\n",
                                                        encoding="ascii")
            (hwmon_root / "hwmon0/temp1_inputx").touch()
            (hwmon_root / "hwmon0/temp_input").touch()
            expected = [
                base / "sys/class/thermal/thermal_zone0/temp",
                base / "sys/class/thermal/thermal_zone2/temp",
                base / "sys/class/hwmon/hwmon0/temp1_input",
                base / "sys/class/hwmon/hwmon1/temp1_input",
            ]
            self.assertEqual(resources.discover_temperature(base / "sys"),
                             expected)
            discovered = resources.discover_inventory(base / "sys", proc)
            self.assertEqual(discovered["counts"]["temp"], 4)


class GrowthTests(unittest.TestCase):
    def test_normal_capture_and_short_observation(self):
        result = run_monitor(inventory(128, 2))
        self.assertTrue(result["growth_checked"])
        self.assertEqual(result["residual_window_minima"], [0, 0, 0, 0])
        result = run_monitor(inventory(1, 0), duration=0.3)
        self.assertFalse(result["growth_checked"])
        self.assertEqual(result["growth_windows"], 0)
        self.assertIn("not checked", result["growth_note"])

    def test_noncache_fd_growth_fails(self):
        source_inventory = inventory(1, 0)

        def fds(now):
            result = logical_fds(source_inventory)
            for extra in range(max(0, int(now) - 1)):
                result[str(100 + extra)] = f"pipe:[leak{extra}]"
            return result

        with self.assertRaisesRegex(resources.ResourceError, "unaccounted FD growth"):
            run_monitor(source_inventory, fd_callback=fds)

    def test_duplicate_cache_fd_growth_fails(self):
        source_inventory = inventory(1, 0)

        def fds(now):
            result = logical_fds(source_inventory)
            for extra in range(max(0, int(now) - 1)):
                result[str(100 + extra)] = "/cpu0/frequency"
            return result

        with self.assertRaisesRegex(resources.ResourceError, "unaccounted FD growth"):
            run_monitor(source_inventory, fd_callback=fds)

    def test_startup_or_warmup_burst_cannot_use_unused_pmu_allowance(self):
        source_inventory = inventory(128, 0)
        ordinary = {"0": "/dev/null", "1": "capture", "2": "diagnostics", "3": "/proc/stat"}

        def fds(now, start):
            result = dict(ordinary)
            if now >= start:
                result.update({str(100 + extra): "/dev/null" for extra in range(70)})
            return result

        for start in (0, 0.4):
            with self.subTest(start=start):
                with self.assertRaisesRegex(resources.ResourceError, "unaccounted FD reserve"):
                    run_monitor(source_inventory, fd_callback=lambda now: fds(now, start))

    def test_large_legitimate_recovery_between_inventory_scans_is_rechecked(self):
        original = inventory(128, 0)
        recovered = inventory(128, 2)

        def current(now):
            return original if now < 0.3 else recovered

        result = run_monitor(original, fd_callback=lambda now: logical_fds(current(now)),
                             inventory_callback=current)
        self.assertTrue(result["growth_checked"])
        self.assertEqual(result["inventory_resets"], 1)
        self.assertTrue(all(value == 0 for value in result["residual_window_minima"]))

    def test_recovery_after_scan_before_fd_snapshot_is_rechecked(self):
        original = inventory(128, 0)
        recovered = inventory(128, 2)
        scans = 0

        def current(now):
            nonlocal scans
            scans += 1
            return original if scans == 1 else recovered

        result = run_monitor(original, fd_callback=lambda now: logical_fds(recovered),
                             inventory_callback=current)
        self.assertTrue(result["growth_checked"])
        self.assertEqual(result["inventory_resets"], 1)
        self.assertEqual(result["residual_baseline"], 0)

    def test_persistent_jump_of_three_fds_fails(self):
        source_inventory = inventory(1, 0)

        def fds(now):
            result = logical_fds(source_inventory)
            if now >= 2.1:
                result.update({str(100 + extra): f"pipe:[leak{extra}]" for extra in range(3)})
            return result

        with self.assertRaisesRegex(resources.ResourceError, "unaccounted FD growth"):
            run_monitor(source_inventory, duration=6.2, fd_callback=fds)

    def test_short_configuration_read_spikes_do_not_fail(self):
        source_inventory = inventory(1, 0)

        def fds(now):
            result = logical_fds(source_inventory)
            if round(now * 10) % 10 == 5:
                result.update({str(100 + extra): f"/cpu0/config{extra}" for extra in range(5)})
            return result

        result = run_monitor(source_inventory, fd_callback=fds)
        self.assertTrue(result["growth_checked"])
        self.assertEqual(result["residual_window_minima"], [0, 0, 0, 0])

    def test_recovered_source_and_hotplug_reset_stable_windows(self):
        original = inventory(1, 0)
        recovered = inventory(1, 2)
        hotplugged = inventory(128, 2)

        def current(now):
            return original if now < 2 else recovered if now < 4 else hotplugged

        result = run_monitor(original, duration=9.2,
                             fd_callback=lambda now: logical_fds(current(now)),
                             inventory_callback=current)
        self.assertTrue(result["growth_checked"])
        self.assertEqual(result["inventory_resets"], 2)
        self.assertEqual(result["max_open_fds"], resources.automatic_fd_limit(hotplugged, {"0": "", "1": "", "2": ""}))
        self.assertTrue(all(value == 0 for value in result["residual_window_minima"]))

    def test_independent_ceiling_does_not_shrink_on_removal(self):
        original = inventory(128, 2)
        removed = inventory(1, 0)
        result = run_monitor(original, duration=0.3,
                             inventory_callback=lambda now: removed)
        self.assertEqual(result["max_open_fds"], resources.automatic_fd_limit(original, {"0": "", "1": "", "2": ""}))
        self.assertEqual(result["inventory_resets"], 1)

    def test_removed_sources_have_bounded_rebuild_grace(self):
        original = inventory(128, 2)
        removed = inventory(1, 0)

        def fds(now):
            source_inventory = original if now < 1.5 else removed
            result = logical_fds(source_inventory)
            if now < 1.5:
                result = {fd: target + " (deleted)" if target.startswith("/cpu") else target
                          for fd, target in result.items()}
            return result

        result = run_monitor(original, duration=5.2, fd_callback=fds,
                             inventory_callback=lambda now: removed)
        self.assertTrue(result["growth_checked"])
        with self.assertRaisesRegex(resources.ResourceError, "unaccounted FD reserve"):
            run_monitor(original, duration=5.2, inventory_callback=lambda now: removed)

    def test_exit_before_observation_and_empty_fd_view_fail(self):
        with self.assertRaisesRegex(resources.ResourceError, "before.*observed"):
            run_monitor(inventory(1, 0), duration=0)
        with self.assertRaisesRegex(resources.ResourceError, "any.*FDs"):
            run_monitor(inventory(1, 0), fd_callback=lambda now: {})

    def test_rss_threshold_and_resource_read_errors_fail(self):
        with self.assertRaisesRegex(resources.ResourceError, "RSS limit"):
            run_monitor(inventory(1, 0), rss=20000)
        with patch.object(Path, "iterdir", side_effect=PermissionError("denied")):
            with self.assertRaises(PermissionError):
                resources.read_fd_targets(123)
        with patch.object(Path, "resolve", side_effect=PermissionError("denied")):
            self.assertIsNone(resources.existing_target("/sys/denied"))
        with patch.object(Path, "read_text", side_effect=PermissionError("denied")):
            with self.assertRaises(PermissionError):
                resources.read_process(123)

    def test_exit_transition_without_rss_is_rechecked(self):
        with patch.object(Path, "read_text", side_effect=["State:\tR (running)\n",
                                                        "State:\tZ (zombie)\n"]):
            with patch.object(resources.time, "sleep"):
                self.assertEqual(resources.read_process(123), ("Z", None))
        with patch.object(Path, "read_text", side_effect=["State:\tD (disk sleep)\n",
                                                        "State:\tS (sleeping)\nVmRSS:\t123 kB\n"]):
            with patch.object(resources.time, "sleep"):
                self.assertEqual(resources.read_process(123), ("S", 123))
        with patch.object(Path, "read_text", return_value="State:\tR (running)\n"):
            with patch.object(resources.time, "sleep"):
                with self.assertRaisesRegex(resources.ResourceError, "RSS"):
                    resources.read_process(123)
        for state in ("X", "x"):
            with patch.object(Path, "read_text", return_value=f"State:\t{state} (dead)\n"):
                self.assertEqual(resources.read_process(123), (state, None))

    def test_fd_readlink_race_does_not_hide_permission_errors(self):
        paths = [Path("/proc/123/fd/3"), Path("/proc/123/fd/4")]
        with patch.object(Path, "iterdir", return_value=iter(paths)):
            with patch.object(resources.os, "readlink", side_effect=[FileNotFoundError(), "/proc/stat"]):
                self.assertEqual(resources.read_fd_targets(123), {"4": "/proc/stat"})
        with patch.object(Path, "iterdir", return_value=iter(paths)):
            with patch.object(resources.os, "readlink", side_effect=PermissionError("denied")):
                with self.assertRaises(PermissionError):
                    resources.read_fd_targets(123)

    def test_human_report_explains_budget_and_unchecked_growth(self):
        result = run_monitor(inventory(128, 2, uncore=2, power=3), duration=0.3)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            resources.print_monitor_result(result)
        self.assertIn("CPUs=128, current=128, LPI=256, perf=256", output.getvalue())
        self.assertIn("uncore=2, power=3", output.getvalue())
        self.assertNotIn("membw", output.getvalue())
        self.assertIn("FD growth not checked", output.getvalue())


if __name__ == "__main__":
    unittest.main()
