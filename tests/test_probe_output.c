/* SPDX-License-Identifier: GPL-2.0 */
/*
 * test_probe_output.c - Text and JSON serializers for --probe reports.
 *
 * Collection needs real sysfs/perf, but serialization is pure: construct a
 * report and verify both output contracts, including null/escaping behavior.
 */

#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "probe.h"

static void set_text(char *dst, size_t dst_len, const char *src)
{
	assert(strlen(src) < dst_len);
	memcpy(dst, src, strlen(src) + 1);
}

static char *capture_output(void (*print)(const struct probe_report *),
			    const struct probe_report *report)
{
	FILE *file;
	int saved_fd;
	long size;
	char *text;

	fflush(stdout);
	file = tmpfile();
	assert(file != NULL);
	saved_fd = dup(STDOUT_FILENO);
	assert(saved_fd >= 0);
	assert(dup2(fileno(file), STDOUT_FILENO) >= 0);

	print(report);

	fflush(stdout);
	assert(dup2(saved_fd, STDOUT_FILENO) >= 0);
	close(saved_fd);
	assert(fseek(file, 0, SEEK_END) == 0);
	size = ftell(file);
	assert(size >= 0);
	rewind(file);
	text = malloc((size_t)size + 1);
	assert(text != NULL);
	assert(fread(text, 1, (size_t)size, file) == (size_t)size);
	text[size] = '\0';
	fclose(file);
	return text;
}

static void fill_full_report(struct probe_report *report)
{
	memset(report, 0, sizeof(*report));
	set_text(report->armstat_version, sizeof(report->armstat_version),
		 "1.2.3");
	report->has_hostname = 1;
	set_text(report->hostname, sizeof(report->hostname), "node-\"one\"");
	report->has_arch = 1;
	set_text(report->arch, sizeof(report->arch), "aarch64");
	report->has_kernel_release = 1;
	set_text(report->kernel_release, sizeof(report->kernel_release),
		 "6.6.0-test");
	report->has_cpu_model = 1;
	set_text(report->cpu_model, sizeof(report->cpu_model), "Kunpeng-920");
	report->has_cpu_implementer = 1;
	set_text(report->cpu_implementer, sizeof(report->cpu_implementer),
		 "0x48");
	report->has_cpu_part = 1;
	set_text(report->cpu_part, sizeof(report->cpu_part), "0xd01");
	report->has_midr = 1;
	set_text(report->midr, sizeof(report->midr), "0x480fd010");
	report->euid = 0;
	report->has_perf_event_paranoid = 1;
	report->perf_event_paranoid = 2;
	report->online_cpus = 128;
	report->tracked_cpus = 3;
	report->selected_cpu_count = 3;
	report->selected_cpus[0] = 0;
	report->selected_cpus[1] = 1;
	report->selected_cpus[2] = 4;
	report->sockets = 2;
	report->cores_per_socket = 64;
	report->cpus_per_core = 1;
	report->numa_nodes = 4;
	set_text(report->idle_backend, sizeof(report->idle_backend),
		 "busy:procstat/schedstat + cpuidle(LPI)");
	set_text(report->busy_source_requested,
		 sizeof(report->busy_source_requested), "auto");
	set_text(report->busy_source_effective,
		 sizeof(report->busy_source_effective), "procstat");
	report->nohz_full_cpus = 2;
	report->idle_states = 2;
	report->idle_state_name_count = 2;
	set_text(report->idle_state_names[0],
		 sizeof(report->idle_state_names[0]), "LPI-0");
	set_text(report->idle_state_names[1],
		 sizeof(report->idle_state_names[1]), "LPI-1");

	report->cpufreq_available = 1;
	report->cpufreq_cpu = 0;
	report->has_cpufreq_driver = 1;
	set_text(report->cpufreq_driver, sizeof(report->cpufreq_driver),
		 "cpufreq-dt");
	report->cpuinfo_cur_freq_available = 1;
	report->scaling_cur_freq_available = 1;
	set_text(report->freq_source, sizeof(report->freq_source),
		 "cpuinfo_cur_freq");

	report->uncore_freq_supported = 1;
	report->has_uncore_freq_device = 1;
	set_text(report->uncore_freq_device,
		 sizeof(report->uncore_freq_device), "HISI04F1:00");
	report->has_uncore_freq_mhz = 1;
	report->uncore_freq_mhz = 1242.5;
	report->uncore_freq_candidate_count = 3;
	set_text(report->uncore_freq_candidates[0],
		 sizeof(report->uncore_freq_candidates[0]), "HISI04F1:00");
	set_text(report->uncore_freq_candidates[1],
		 sizeof(report->uncore_freq_candidates[1]), "HISI04F1:02");
	set_text(report->uncore_freq_candidates[2],
		 sizeof(report->uncore_freq_candidates[2]), "ddr0");
	report->uncore_device_count = 2;
	set_text(report->uncore_devices[0].uid,
		 sizeof(report->uncore_devices[0].uid), "00");
	set_text(report->uncore_devices[0].device,
		 sizeof(report->uncore_devices[0].device), "HISI04F1:00");
	report->uncore_devices[0].has_mhz = 1;
	report->uncore_devices[0].mhz = 1242.5;
	set_text(report->uncore_devices[1].uid,
		 sizeof(report->uncore_devices[1].uid), "02");
	set_text(report->uncore_devices[1].device,
		 sizeof(report->uncore_devices[1].device), "HISI04F1:02");

	report->has_package_power_mw = 1;
	report->package_power_mw = 42000;
	report->has_package_power_source = 1;
	set_text(report->package_power_source,
		 sizeof(report->package_power_source),
		 "/sys/class/hwmon/hwmon0/power1_average");
	report->package_power_candidate_count = 3;
	set_text(report->package_power_candidates[0],
		 sizeof(report->package_power_candidates[0]),
		 "/sys/class/hwmon/hwmon0/power1_average");
	set_text(report->package_power_candidates[1],
		 sizeof(report->package_power_candidates[1]),
		 "/sys/class/hwmon/hwmon1/power1_average");
	set_text(report->package_power_candidates[2],
		 sizeof(report->package_power_candidates[2]),
		 "/sys/class/hwmon/hwmon2/device/power1_average");
	report->power_meter_count = 2;
	report->power_meters[0].index = 0;
	set_text(report->power_meters[0].label,
		 sizeof(report->power_meters[0].label), "PSU0");
	set_text(report->power_meters[0].source,
		 sizeof(report->power_meters[0].source),
		 "/sys/class/hwmon/hwmon0/power1_average");
	report->power_meters[0].has_mw = 1;
	report->power_meters[0].mw = 42000;
	/* The text key uses the array slot, while _index carries meter->index. */
	report->power_meters[1].index = 3;
	set_text(report->power_meters[1].label,
		 sizeof(report->power_meters[1].label), "PSU1");
	set_text(report->power_meters[1].source,
		 sizeof(report->power_meters[1].source),
		 "/sys/class/hwmon/hwmon1/device/power1_average");

	set_text(report->temperature_policy,
		 sizeof(report->temperature_policy), "sensors");
	report->per_core_power = 0;
	report->temp_sensor_count = 2;
	report->temp_sensors[0].slot = 0;
	set_text(report->temp_sensors[0].label,
		 sizeof(report->temp_sensors[0].label), "soc-thermal");
	set_text(report->temp_sensors[0].source,
		 sizeof(report->temp_sensors[0].source), "thermal_zone");
	set_text(report->temp_sensors[0].path,
		 sizeof(report->temp_sensors[0].path),
		 "/sys/class/thermal/thermal_zone0/temp");
	report->temp_sensors[0].has_value = 1;
	report->temp_sensors[0].value_mc = 45000;
	report->temp_sensors[1].slot = 1;
	set_text(report->temp_sensors[1].label,
		 sizeof(report->temp_sensors[1].label),
		 "temp1");
	set_text(report->temp_sensors[1].source,
		 sizeof(report->temp_sensors[1].source), "hwmon");
	set_text(report->temp_sensors[1].path,
		 sizeof(report->temp_sensors[1].path),
		 "/sys/class/hwmon/hwmon0/temp1_input");
	report->temp_sensors[1].has_value = 1;
	report->temp_sensors[1].value_mc = 38000;

	report->no_perf = 0;
	report->pmu_cycles_available = 1;
	report->pmu_probe_cpu = 0;
	report->pmu_cycles_errno = 0;
	report->has_pmu_requested = 1;
	report->pmu_requested_event_count = 2;
	set_text(report->pmu_requested_events[0],
		 sizeof(report->pmu_requested_events[0]), "cycles");
	set_text(report->pmu_requested_events[1],
		 sizeof(report->pmu_requested_events[1]), "instructions");
	report->pmu_requested_open = 1;
	report->pmu_requested_errno = 0;
	set_text(report->pmu_note, sizeof(report->pmu_note),
		 "open-only check on the first selected CPU; scheduling is verified during collection");
}

static void test_full_text_output(void)
{
	struct probe_report report;
	char *text;

	fill_full_report(&report);
	text = capture_output(probe_report_print_text, &report);

	assert(strstr(text, "armstat probe\n") == text);
	assert(strstr(text, "probe_schema_version: 2\n") != NULL);
	assert(strstr(text, "hostname: node-\"one\"\n") != NULL);
	assert(strstr(text, "cpu_model: Kunpeng-920\n") != NULL);
	assert(strstr(text, "selected_cpus: 0-1,4\n") != NULL);
	assert(strstr(text, "cpufreq_driver: cpufreq-dt\n") != NULL);
	assert(strstr(text, "freq_source: cpuinfo_cur_freq\n") != NULL);
	assert(strstr(text, "uncore_freq_supported: yes\n") != NULL);
	assert(strstr(text, "uncore_freq_device: HISI04F1:00\n") != NULL);
	assert(strstr(text, "uncore_freq_mhz: 1242.50\n") != NULL);
	assert(strstr(text, "uncore_freq_candidate_0: HISI04F1:00\n") != NULL);
	assert(strstr(text, "uncore_freq_candidate_1: HISI04F1:02\n") != NULL);
	assert(strstr(text, "uncore_freq_candidate_2: ddr0\n") != NULL);
	assert(strstr(text, "uncore_device_0_uid: 00\n") != NULL);
	assert(strstr(text, "uncore_device_0_device: HISI04F1:00\n") != NULL);
	assert(strstr(text, "uncore_device_0_mhz: 1242.50\n") != NULL);
	assert(strstr(text, "uncore_device_1_uid: 02\n") != NULL);
	assert(strstr(text, "uncore_device_1_device: HISI04F1:02\n") != NULL);
	assert(strstr(text, "uncore_device_1_mhz: unavailable\n") != NULL);
	assert(strstr(text, "uncore_device_2_") == NULL);
	assert(strstr(text, "package_power_candidate_1: "
			   "/sys/class/hwmon/hwmon1/power1_average\n") != NULL);
	assert(strstr(text, "package_power_candidate_2: "
			   "/sys/class/hwmon/hwmon2/device/power1_average\n") != NULL);
	assert(strstr(text, "package_power_note:") == NULL);
	assert(strstr(text, "package_power_mw: 42000\n") != NULL);
	assert(strstr(text, "package_power_source: "
			   "/sys/class/hwmon/hwmon0/power1_average\n") != NULL);
	assert(strstr(text, "power_meter_0_index: 0\n") != NULL);
	assert(strstr(text, "power_meter_0_label: PSU0\n") != NULL);
	assert(strstr(text, "power_meter_0_source: "
			   "/sys/class/hwmon/hwmon0/power1_average\n") != NULL);
	assert(strstr(text, "power_meter_0_mw: 42000\n") != NULL);
	assert(strstr(text, "power_meter_1_index: 3\n") != NULL);
	assert(strstr(text, "power_meter_1_label: PSU1\n") != NULL);
	assert(strstr(text, "power_meter_1_source: "
			   "/sys/class/hwmon/hwmon1/device/power1_average\n") != NULL);
	assert(strstr(text, "power_meter_1_mw: unavailable\n") != NULL);
	assert(strstr(text, "power_meter_2_") == NULL);
	assert(strstr(text, "temperature_policy: sensors\n") != NULL);
	assert(strstr(text, "temp_cpu_mapping:") == NULL);
	assert(strstr(text, "temp_sensors: 2\n") != NULL);
	assert(strstr(text, "temp_sensor_0_label: soc-thermal\n") != NULL);
	assert(strstr(text, "temp_sensor_0_value_mc: 45000\n") != NULL);
	assert(strstr(text, "temp_sensor_1_label: temp1\n") != NULL);
	assert(strstr(text, "temp_sensor_1_source: hwmon\n") != NULL);
	assert(strstr(text, "temp_sensor_1_path: "
			   "/sys/class/hwmon/hwmon0/temp1_input\n") != NULL);
	assert(strstr(text, "mem_bw") == NULL);
	assert(strstr(text, "pmu_requested_events: cycles,instructions\n") != NULL);
	assert(strstr(text, "pmu_requested_open: yes\n") != NULL);
	assert(strstr(text, "pmu_cycles_errno: none\n") != NULL);
	assert(strstr(text, "pmu_note: open-only check") != NULL);
	free(text);
}

static void test_full_json_output(void)
{
	struct probe_report report;
	char *json;

	fill_full_report(&report);
	json = capture_output(probe_report_print_json, &report);

	assert(strstr(json, "\"probe_schema_version\": 2") != NULL);
	assert(strstr(json, "\"hostname\": \"node-\\\"one\\\"\"") != NULL);
	assert(strstr(json, "\"cpu_model\": \"Kunpeng-920\"") != NULL);
	assert(strstr(json, "\"midr\": \"0x480fd010\"") != NULL);
	assert(strstr(json, "\"selected\": [0, 1, 4]") != NULL);
	assert(strstr(json, "\"states\": 2") != NULL);
	assert(strstr(json, "\"names\": [\"LPI-0\", \"LPI-1\"]") != NULL);
	assert(strstr(json, "\"driver\": \"cpufreq-dt\"") != NULL);
	assert(strstr(json, "\"source\": \"cpuinfo_cur_freq\"") != NULL);
	assert(strstr(json, "\"mhz\": 1242.50") != NULL);
	assert(strstr(json, "\"supported\": true") != NULL);
	assert(strstr(json, "\"device\": \"HISI04F1:00\"") != NULL);
	assert(strstr(json, "\"candidate_count\": 3") != NULL);
	assert(strstr(json, "\"candidates\": [\"HISI04F1:00\", "
			   "\"HISI04F1:02\", \"ddr0\"]") != NULL);
	assert(strstr(json, "\"devices\": [{\"uid\": \"00\", "
			   "\"device\": \"HISI04F1:00\", \"mhz\": 1242.50}, "
			   "{\"uid\": \"02\", \"device\": \"HISI04F1:02\", "
			   "\"mhz\": null}]") != NULL);
	assert(strstr(json, "\"mw\": 42000") != NULL);
	assert(strstr(json, "\"candidates\": ["
			   "\"/sys/class/hwmon/hwmon0/power1_average\", "
			   "\"/sys/class/hwmon/hwmon1/power1_average\", "
			   "\"/sys/class/hwmon/hwmon2/device/power1_average\"]")
	       != NULL);
	assert(strstr(json, "\"meters\": [{\"index\": 0, \"label\": \"PSU0\", "
			   "\"source\": \"/sys/class/hwmon/hwmon0/power1_average\", "
			   "\"mw\": 42000}, {\"index\": 3, \"label\": \"PSU1\", "
			   "\"source\": \"/sys/class/hwmon/hwmon1/device/power1_average\", "
			   "\"mw\": null}]") != NULL);
	assert(strstr(json, "package_power_note") == NULL);
	assert(strstr(json, "\"policy\": \"sensors\"") != NULL);
	assert(strstr(json, "cpu_temp_mapping") == NULL);
	assert(strstr(json, "\"numa_node\"") == NULL);
	assert(strstr(json, "\"sensor_count\": 2") != NULL);
	assert(strstr(json, "\"sensors\": [{\"slot\": 0, \"label\": \"soc-thermal\", "
			   "\"source\": \"thermal_zone\", "
			   "\"path\": \"/sys/class/thermal/thermal_zone0/temp\", "
			   "\"value_mc\": 45000}") != NULL);
	assert(strstr(json, "\"label\": \"temp1\"") != NULL);
	assert(strstr(json, "memory_bandwidth") == NULL);
	assert(strstr(json, "mem_bw") == NULL);
	assert(strstr(json, "\"requested_events\": [\"cycles\", \"instructions\"]") != NULL);
	assert(strstr(json, "\"requested_open\": true") != NULL);
	assert(strstr(json, "\"cycles\": true") != NULL);
	assert(strstr(json, "\"cycles_errno\": null") != NULL);
	assert(strstr(json, "\"probe_cpu\": 0") != NULL);
	free(json);
}

static void test_unavailable_json_and_text(void)
{
	struct probe_report report;
	char *json;
	char *text;

	memset(&report, 0, sizeof(report));
	set_text(report.armstat_version, sizeof(report.armstat_version),
		 "1.2.3");
	report.euid = 1000;
	set_text(report.idle_backend, sizeof(report.idle_backend),
		 "busy:procstat/schedstat");
	set_text(report.busy_source_requested,
		 sizeof(report.busy_source_requested), "auto");
	set_text(report.busy_source_effective,
		 sizeof(report.busy_source_effective), "procstat");
	set_text(report.temperature_policy,
		 sizeof(report.temperature_policy), "sensors");
	set_text(report.freq_source, sizeof(report.freq_source), "none");
	report.pmu_probe_cpu = -1;
	report.pmu_cycles_available = 0;
	report.pmu_cycles_errno = EACCES;
	report.has_pmu_requested = 1;
	report.pmu_requested_event_count = 1;
	set_text(report.pmu_requested_events[0],
		 sizeof(report.pmu_requested_events[0]), "cache-misses");
	report.pmu_requested_open = 0;
	report.pmu_requested_errno = EINVAL;
	set_text(report.pmu_note, sizeof(report.pmu_note),
		 "unavailable; check perf permissions, kernel PMU support, and perf_event_open(2)");

	json = capture_output(probe_report_print_json, &report);
	assert(strstr(json, "\"hostname\": null") != NULL);
	assert(strstr(json, "\"perf_event_paranoid\": null") != NULL);
	assert(strstr(json, "\"selected\": []") != NULL);
	assert(strstr(json, "\"available\": false") != NULL);
	assert(strstr(json, "\"cpu\": null") != NULL);
	assert(strstr(json, "\"cpuinfo_cur_freq\": null") != NULL);
	assert(strstr(json, "\"probe_cpu\": null") != NULL);
	assert(strstr(json, "\"cycles\": false") != NULL);
	assert(strstr(json, "\"cycles_errno\": 13") != NULL);
	assert(strstr(json, "\"cycles_error\": \"Permission denied\",\n") != NULL);
	assert(strstr(json, "\"requested_open\": false") != NULL);
	assert(strstr(json, "\"requested_errno\": 22") != NULL);
	assert(strstr(json, "\"requested_error\": \"Invalid argument\",\n") != NULL);
	assert(strstr(json, "\"policy\": \"sensors\"") != NULL);
	assert(strstr(json, "\"sensor_count\": 0") != NULL);
	assert(strstr(json, "cpu_temp_mapping") == NULL);
	assert(strstr(json, "\"numa_node\"") == NULL);
	assert(strstr(json, "\"sensors\": []") != NULL);
	assert(strstr(json, "\"source\": null") != NULL);
	assert(strstr(json, "\"devices\": []") != NULL);
	assert(strstr(json, "\"meters\": []") != NULL);
	assert(strstr(json, "\"mw\": null") != NULL);
	assert(strstr(json, "memory_bandwidth") == NULL);
	assert(strstr(json, "mem_bw") == NULL);
	free(json);

	text = capture_output(probe_report_print_text, &report);
	assert(strstr(text, "hostname: unavailable\n") != NULL);
	assert(strstr(text, "perf_event_paranoid: unavailable\n") != NULL);
	assert(strstr(text, "selected_cpus: none\n") != NULL);
	assert(strstr(text, "cpufreq_cpu: unavailable\n") != NULL);
	assert(strstr(text, "freq_source: none\n") != NULL);
	assert(strstr(text, "temperature_policy: sensors\n") != NULL);
	assert(strstr(text, "_numa_node:") == NULL);
	assert(strstr(text, "temp_sensors: 0\n") != NULL);
	assert(strstr(text, "pmu_cycles: no\n") != NULL);
	assert(strstr(text, "pmu_probe_cpu: unavailable\n") != NULL);
	assert(strstr(text, "pmu_cycles_errno: 13 (") != NULL);
	assert(strstr(text, "pmu_requested_events: cache-misses\n") != NULL);
	assert(strstr(text, "pmu_requested_open: no\n") != NULL);
	assert(strstr(text, "pmu_requested_errno: 22 (") != NULL);
	assert(strstr(text, "uncore_freq_supported: no\n") != NULL);
	assert(strstr(text, "uncore_device_0_") == NULL);
	assert(strstr(text, "package_power_mw: unavailable\n") != NULL);
	assert(strstr(text, "package_power_note:") == NULL);
	assert(strstr(text, "package_power_candidate_0:") == NULL);
	assert(strstr(text, "power_meter_0_") == NULL);
	assert(strstr(text, "mem_bw") == NULL);
	free(text);
}

static void test_temperature_sensor_list_holds_sixteen_slots(void)
{
	struct probe_report report;
	char *text;
	char *json;

	memset(&report, 0, sizeof(report));
	set_text(report.armstat_version, sizeof(report.armstat_version),
		 "1.2.3");
	set_text(report.temperature_policy,
		 sizeof(report.temperature_policy), "sensors");
	report.temp_sensor_count = 16;
	for (int slot = 0; slot < 16; slot++) {
		char label[32], path[128];

		report.temp_sensors[slot].slot = slot;
		snprintf(label, sizeof(label), "temp%d", slot + 1);
		snprintf(path, sizeof(path),
			 "/sys/class/hwmon/hwmon0/temp%d_input", slot + 1);
		set_text(report.temp_sensors[slot].label,
			 sizeof(report.temp_sensors[slot].label), label);
		set_text(report.temp_sensors[slot].source,
			 sizeof(report.temp_sensors[slot].source),
			 slot % 2 ? "hwmon" : "thermal_zone");
		set_text(report.temp_sensors[slot].path,
			 sizeof(report.temp_sensors[slot].path), path);
		report.temp_sensors[slot].has_value = 1;
		report.temp_sensors[slot].value_mc = 30000 + slot * 1000;
	}

	text = capture_output(probe_report_print_text, &report);
	assert(strstr(text, "temp_sensors: 16\n") != NULL);
	assert(strstr(text, "temp_sensor_0_label: temp1\n") != NULL);
	assert(strstr(text, "temp_sensor_15_label: temp16\n") != NULL);
	assert(strstr(text, "temp_sensor_15_value_mc: 45000\n") != NULL);
	assert(strstr(text, "temp_sensor_15_source: hwmon\n") != NULL);
	assert(strstr(text, "temp_sensor_15_path: "
			   "/sys/class/hwmon/hwmon0/temp16_input\n") != NULL);
	assert(strstr(text, "temp_sensor_16_") == NULL);
	free(text);

	json = capture_output(probe_report_print_json, &report);
	assert(strstr(json, "\"sensor_count\": 16") != NULL);
	assert(strstr(json, "\"label\": \"temp16\"") != NULL);
	assert(strstr(json, "\"slot\": 15") != NULL);
	assert(strstr(json, "\"value_mc\": 45000") != NULL);
	free(json);
}

int main(int argc, char **argv)
{
	if (argc == 2) {
		struct probe_report report;
		FILE *out;
		char *json;

		fill_full_report(&report);
		json = capture_output(probe_report_print_json, &report);
		out = fopen(argv[1], "w");
		assert(out != NULL);
		assert(fputs(json, out) >= 0);
		assert(fclose(out) == 0);
		free(json);
		return 0;
	}
	assert(argc == 1);
	test_full_text_output();
	test_full_json_output();
	test_unavailable_json_and_text();
	test_temperature_sensor_list_holds_sixteen_slots();
	puts("probe output tests passed");
	return 0;
}
