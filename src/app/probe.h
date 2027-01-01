/* SPDX-License-Identifier: GPL-2.0 */
/*
 * probe.h - Platform identity and capability report for --probe.
 */

#ifndef ARMSTAT_PROBE_H
#define ARMSTAT_PROBE_H

#include "collector.h"

#define PROBE_SCHEMA_VERSION 2
#define PROBE_MAX_CANDIDATES 16
#define PROBE_MAX_IDLE_NAMES 16
#define PROBE_PATH_LEN 512
#define PROBE_NAME_LEN 128
#define PROBE_TEMP_LABEL_LEN 160

struct probe_temp_sensor {
	int slot;
	char label[PROBE_TEMP_LABEL_LEN];
	char path[PROBE_PATH_LEN];
	char source[16];
	int has_value;
	int value_mc;
};

struct probe_uncore_device {
	char uid[4];
	char device[256];
	int has_mhz;
	double mhz;
};

struct probe_power_meter {
	int index;
	char label[160];
	char source[PROBE_PATH_LEN];
	int has_mw;
	long long mw;
};

struct probe_report {
	char armstat_version[32];
	int has_hostname;
	char hostname[256];
	int has_arch;
	char arch[64];
	int has_kernel_release;
	char kernel_release[128];
	int has_cpu_model;
	char cpu_model[PROBE_NAME_LEN];
	int has_cpu_implementer;
	char cpu_implementer[32];
	int has_cpu_part;
	char cpu_part[32];
	int has_midr;
	char midr[32];
	int euid;
	int has_perf_event_paranoid;
	int perf_event_paranoid;

	int online_cpus;
	int tracked_cpus;
	int selected_cpu_count;
	int selected_cpus[MAX_CPUS];
	int sockets;
	int cores_per_socket;
	int cpus_per_core;
	int numa_nodes;

	char idle_backend[64];
	char busy_source_requested[32];
	char busy_source_effective[32];
	int nohz_full_cpus;
	int idle_states;
	int idle_state_name_count;
	char idle_state_names[PROBE_MAX_IDLE_NAMES][32];

	int uncore_freq_supported;
	int has_uncore_freq_device;
	char uncore_freq_device[256];
	int has_uncore_freq_mhz;
	double uncore_freq_mhz;
	int uncore_freq_candidate_count;
	char uncore_freq_candidates[PROBE_MAX_CANDIDATES][256];
	int uncore_device_count;
	struct probe_uncore_device uncore_devices[MAX_UNCORE_FREQS];

	int has_package_power_mw;
	long long package_power_mw;
	int has_package_power_source;
	char package_power_source[PROBE_PATH_LEN];
	int package_power_candidate_count;
	char package_power_candidates[PROBE_MAX_CANDIDATES][PROBE_PATH_LEN];
	int power_meter_count;
	struct probe_power_meter power_meters[MAX_POWER_METERS];

	char temperature_policy[32];
	int temp_sensor_count;
	struct probe_temp_sensor temp_sensors[PROBE_MAX_CANDIDATES];
	int per_core_power;

	int cpufreq_available;
	int cpufreq_cpu;
	int has_cpufreq_driver;
	char cpufreq_driver[32];
	int cpuinfo_cur_freq_available;
	int scaling_cur_freq_available;
	char freq_source[32];

	int no_perf;
	int pmu_cycles_available;
	int pmu_probe_cpu;
	int pmu_cycles_errno;
	int has_pmu_requested;
	int pmu_requested_event_count;
	char pmu_requested_events[MAX_PMU_EVENTS][64];
	int pmu_requested_open;
	int pmu_requested_errno;
	char pmu_note[256];
};

/* Gather identity, topology, source candidates, cpufreq, and PMU open-only
 * results. Collector/topology must already be initialized. */
void probe_report_collect(struct probe_report *report, int no_perf,
			  const char *requested_events);

void probe_report_print_text(const struct probe_report *report);
void probe_report_print_json(const struct probe_report *report);

#endif /* ARMSTAT_PROBE_H */
