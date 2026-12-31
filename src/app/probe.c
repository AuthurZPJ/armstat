/* SPDX-License-Identifier: GPL-2.0 */
/*
 * probe.c - Platform identity and capability report for --probe.
 *
 * The same report is rendered as key/value text (human and legacy target
 * parsing) or as a JSON object for automation. PMU checks are open-only on the
 * first tracked CPU; scheduling is verified during an actual capture.
 */

#include <ctype.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/types.h>
#include <sys/utsname.h>

#include "probe.h"
#include "collector.h"
#include "cpufreq.h"
#include "cpuidle.h"
#include "cpu_inventory.h"
#include "idle_backend.h"
#include "pmu.h"
#include "power.h"
#include "sysfs_util.h"
#include "topology.h"

#ifndef ARMSTAT_VERSION
#define ARMSTAT_VERSION "development"
#endif

static void copy_text(char *dst, size_t dst_len, const char *src)
{
	size_t len;

	if (!dst || dst_len == 0)
		return;
	if (!src) {
		dst[0] = '\0';
		return;
	}
	len = strlen(src);
	if (len >= dst_len)
		len = dst_len - 1;
	memcpy(dst, src, len);
	dst[len] = '\0';
}

static void trim_text(char *text)
{
	char *start = text;
	char *end;

	while (*start == ' ' || *start == '\t')
		start++;
	end = start + strlen(start);
	while (end > start && (end[-1] == ' ' || end[-1] == '\t' ||
			       end[-1] == '\n' || end[-1] == '\r'))
		end--;
	*end = '\0';
	if (start != text)
		memmove(text, start, (size_t)(end - start) + 1);
}

static int read_cpuinfo_value(const char *primary, const char *fallback,
			      char *out, size_t out_len)
{
	FILE *file;
	char line[512];
	int found = 0;

	file = fopen("/proc/cpuinfo", "r");
	if (!file)
		return 0;

	while (fgets(line, sizeof(line), file)) {
		char *colon = strchr(line, ':');
		char *key;
		char *key_end;
		char *value;

		if (!colon)
			continue;
		*colon = '\0';
		key = line;
		while (*key == ' ' || *key == '\t')
			key++;
		key_end = key + strlen(key);
		while (key_end > key && (key_end[-1] == ' ' ||
					 key_end[-1] == '\t'))
			*--key_end = '\0';
		if (strcmp(key, primary) != 0 &&
		    (!fallback || strcmp(key, fallback) != 0))
			continue;
		value = colon + 1;
		trim_text(value);
		if (*value) {
			copy_text(out, out_len, value);
			found = 1;
			break;
		}
	}
	fclose(file);
	return found;
}

static void collect_identity(struct probe_report *report)
{
	struct utsname uts;
	char hostname[256];
	char buffer[256];
	int paranoid;

	copy_text(report->armstat_version, sizeof(report->armstat_version),
		  ARMSTAT_VERSION);

	if (uname(&uts) == 0) {
		if (uts.machine[0]) {
			copy_text(report->arch, sizeof(report->arch), uts.machine);
			report->has_arch = 1;
		}
		if (uts.release[0]) {
			copy_text(report->kernel_release,
				  sizeof(report->kernel_release), uts.release);
			report->has_kernel_release = 1;
		}
	}

	memset(hostname, 0, sizeof(hostname));
	if (gethostname(hostname, sizeof(hostname)) == 0) {
		hostname[sizeof(hostname) - 1] = '\0';
		if (hostname[0]) {
			copy_text(report->hostname, sizeof(report->hostname),
				  hostname);
			report->has_hostname = 1;
		}
	}

	buffer[0] = '\0';
	if (read_cpuinfo_value("Model name", "Hardware", buffer,
			       sizeof(buffer)) ||
	    (sysfs_read_str("/sys/firmware/devicetree/base/model", buffer,
			    sizeof(buffer)) && buffer[0])) {
		copy_text(report->cpu_model, sizeof(report->cpu_model), buffer);
		report->has_cpu_model = 1;
	}
	if (read_cpuinfo_value("CPU implementer", NULL, buffer, sizeof(buffer))) {
		copy_text(report->cpu_implementer,
			  sizeof(report->cpu_implementer), buffer);
		report->has_cpu_implementer = 1;
	}
	if (read_cpuinfo_value("CPU part", NULL, buffer, sizeof(buffer))) {
		copy_text(report->cpu_part, sizeof(report->cpu_part), buffer);
		report->has_cpu_part = 1;
	}
	if (sysfs_read_str("/sys/devices/system/cpu/cpu0/regs/identification/midr_el1",
			   buffer, sizeof(buffer)) && buffer[0]) {
		copy_text(report->midr, sizeof(report->midr), buffer);
		report->has_midr = 1;
	}

	report->euid = (int)geteuid();
	if (sysfs_read_int_checked("/proc/sys/kernel/perf_event_paranoid",
				   &paranoid) == 0) {
		report->perf_event_paranoid = paranoid;
		report->has_perf_event_paranoid = 1;
	}
}

static void collect_cpu(struct probe_report *report)
{
	int tracked = get_tracked_cpu_count();

	report->online_cpus = cpu_catalog_online_count();
	report->tracked_cpus = cpu_catalog_tracked_count();
	report->selected_cpu_count = 0;
	for (int i = 0; i < tracked && i < MAX_CPUS; i++) {
		int cpu_id = get_cpu_id_by_tracked_idx(i);

		if (cpu_id < 0)
			continue;
		report->selected_cpus[report->selected_cpu_count++] = cpu_id;
	}
	report->sockets = get_socket_count();
	report->cores_per_socket = get_cores_per_socket();
	report->cpus_per_core = get_cpus_per_core();
	report->numa_nodes = get_numa_node_count();
}

static void collect_idle(struct probe_report *report)
{
	int states = get_global_idle_state_count();

	copy_text(report->idle_backend, sizeof(report->idle_backend),
		  is_cpuidle_enabled() && states > 0 ?
		  "busy:procstat/schedstat + cpuidle(LPI)" :
		  "busy:procstat/schedstat");
	copy_text(report->busy_source_requested,
		  sizeof(report->busy_source_requested),
		  get_busy_source_mode_name());
	copy_text(report->busy_source_effective,
		  sizeof(report->busy_source_effective),
		  get_busy_source_effective_name());
	report->nohz_full_cpus = get_nohz_full_cpu_count();
	report->idle_states = states;
	report->idle_state_name_count = 0;
	for (int state = 0; state < states &&
	     state < PROBE_MAX_IDLE_NAMES; state++) {
		const char *name = get_idle_state_name(state);

		if (name && *name) {
			copy_text(report->idle_state_names[state],
				  sizeof(report->idle_state_names[state]), name);
		} else {
			snprintf(report->idle_state_names[state],
				 sizeof(report->idle_state_names[state]),
				 "LPI-%d", state);
		}
		report->idle_state_name_count = state + 1;
	}
}

static void collect_uncore(struct probe_report *report)
{
	unsigned long long hz = 0;

	report->uncore_freq_supported = has_uncore_freq_support();
	report->uncore_freq_candidate_count =
		get_uncore_freq_candidate_count();
	for (int i = 0; i < report->uncore_freq_candidate_count &&
	     i < PROBE_MAX_CANDIDATES; i++) {
		const char *device = get_uncore_freq_candidate_device(i);

		if (device)
			copy_text(report->uncore_freq_candidates[i],
				  sizeof(report->uncore_freq_candidates[i]),
				  device);
	}
	if (!report->uncore_freq_supported)
		return;
	{
		const char *device = get_uncore_freq_device_name();

		if (device) {
			copy_text(report->uncore_freq_device,
				  sizeof(report->uncore_freq_device), device);
			report->has_uncore_freq_device = 1;
		}
	}
	if (read_uncore_freq(&hz) == 0) {
		report->uncore_freq_mhz = hz / 1000000.0;
		report->has_uncore_freq_mhz = 1;
	}
}

static void collect_sensors(struct probe_report *report)
{
	long long power_mw;
	const char *source;
	int temp_values[16];
	unsigned int temp_valid_mask = 0;

	if (read_total_power_mw(&power_mw) == 0) {
		report->package_power_mw = power_mw;
		report->has_package_power_mw = 1;
	}
	source = get_package_power_source_path();
	if (source) {
		copy_text(report->package_power_source,
			  sizeof(report->package_power_source), source);
		report->has_package_power_source = 1;
	}
	report->package_power_candidate_count =
		get_package_power_candidate_count();
	for (int i = 0; i < report->package_power_candidate_count &&
	     i < PROBE_MAX_CANDIDATES; i++) {
		source = get_package_power_candidate_path(i);
		if (source)
			copy_text(report->package_power_candidates[i],
				  sizeof(report->package_power_candidates[i]),
				  source);
	}

	copy_text(report->temperature_policy,
		  sizeof(report->temperature_policy), get_temp_policy_name());
	report->temp_cpu_mapping = get_temp_cpu_mapping_active();
	report->per_core_power = get_per_core_power_support();
	read_all_temps_checked(temp_values, &temp_valid_mask, 16);
	report->temp_sensor_count = 0;
	for (int slot = 0; slot < get_temp_slot_count() &&
	     report->temp_sensor_count < PROBE_MAX_CANDIDATES; slot++) {
		struct probe_temp_sensor *sensor =
			&report->temp_sensors[report->temp_sensor_count];
		const char *label = get_temp_sensor_label(slot);
		const char *path = get_temp_sensor_path(slot);
		const char *sensor_source = get_temp_sensor_source(slot);
		int numa_node;

		if (!label)
			continue;
		memset(sensor, 0, sizeof(*sensor));
		sensor->slot = slot;
		copy_text(sensor->label, sizeof(sensor->label), label);
		copy_text(sensor->path, sizeof(sensor->path), path);
		copy_text(sensor->source, sizeof(sensor->source), sensor_source);
		if (temp_valid_mask & (1U << slot)) {
			sensor->has_value = 1;
			sensor->value_mc = temp_values[slot];
		}
		numa_node = get_temp_sensor_numa_node(slot);
		if (numa_node >= 0) {
			sensor->has_numa_node = 1;
			sensor->numa_node = numa_node;
		}
		report->temp_sensor_count++;
	}

	report->mem_bw_supported = get_mem_bw_support();
	source = get_mem_bw_source_path();
	if (source) {
		copy_text(report->mem_bw_source, sizeof(report->mem_bw_source),
			  source);
		report->has_mem_bw_source = 1;
	}
	report->mem_bw_candidate_count = get_mem_bw_candidate_count();
	for (int i = 0; i < report->mem_bw_candidate_count &&
	     i < PROBE_MAX_CANDIDATES; i++) {
		source = get_mem_bw_candidate_path(i);
		if (source)
			copy_text(report->mem_bw_candidates[i],
				  sizeof(report->mem_bw_candidates[i]), source);
	}
}

static void collect_cpufreq(struct probe_report *report)
{
	struct cpufreq_probe_info info;

	if (get_cpufreq_probe_info(&info) < 0 || !info.cpu_available) {
		copy_text(report->freq_source, sizeof(report->freq_source),
			  "none");
		return;
	}
	report->cpufreq_available = 1;
	report->cpufreq_cpu = info.cpu_id;
	if (info.driver[0]) {
		copy_text(report->cpufreq_driver,
			  sizeof(report->cpufreq_driver), info.driver);
		report->has_cpufreq_driver = 1;
	}
	report->cpuinfo_cur_freq_available = info.cpuinfo_cur_freq_available;
	report->scaling_cur_freq_available = info.scaling_cur_freq_available;
	copy_text(report->freq_source, sizeof(report->freq_source),
		  info.cpuinfo_cur_freq_available ?
		  "cpuinfo_cur_freq" : "none");
}

static void split_requested_events(const char *events,
				   struct probe_report *report)
{
	char copy[512];
	char *saveptr = NULL;
	char *token;

	report->has_pmu_requested = 0;
	report->pmu_requested_event_count = 0;
	if (!events || !*events)
		return;
	copy_text(copy, sizeof(copy), events);
	for (token = strtok_r(copy, ",", &saveptr); token &&
	     report->pmu_requested_event_count < MAX_PMU_EVENTS;
	     token = strtok_r(NULL, ",", &saveptr)) {
		trim_text(token);
		if (!*token)
			continue;
		copy_text(report->pmu_requested_events[
			  report->pmu_requested_event_count],
			  sizeof(report->pmu_requested_events[0]), token);
		report->pmu_requested_event_count++;
	}
	report->has_pmu_requested = report->pmu_requested_event_count > 0;
}

static void collect_pmu(struct probe_report *report, int no_perf,
			const char *requested_events)
{
	int cpu_id = -1;
	int probe_errno = 0;
	int result;

	report->no_perf = no_perf;
	report->pmu_probe_cpu = -1;
	report->pmu_requested_open = -1;
	split_requested_events(requested_events, report);

	if (no_perf) {
		copy_text(report->pmu_note, sizeof(report->pmu_note),
			  "disabled by --no-perf; perf was not probed");
		return;
	}

	result = probe_pmu_event_detailed("cycles", &cpu_id, &probe_errno);
	report->pmu_cycles_available = result == 0;
	report->pmu_probe_cpu = cpu_id;
	report->pmu_cycles_errno = result == 0 ? 0 :
		(probe_errno ? probe_errno : EIO);

	if (report->has_pmu_requested) {
		int req_cpu = -1;
		int req_errno = 0;
		int req_count = 0;

		result = probe_pmu_events(requested_events, &req_cpu,
					  &req_errno, &req_count);
		if (req_cpu >= 0)
			report->pmu_probe_cpu = req_cpu;
		report->pmu_requested_open = result == 0;
		report->pmu_requested_errno = result == 0 ? 0 :
			(req_errno ? req_errno : EIO);
	}

	if (!report->pmu_cycles_available) {
		if (report->has_pmu_requested &&
		    report->pmu_requested_open > 0)
			copy_text(report->pmu_note, sizeof(report->pmu_note),
				  "cycles unavailable, but the requested event group opened; open-only check on the first selected CPU; scheduling is verified during collection");
		else
			copy_text(report->pmu_note, sizeof(report->pmu_note),
				  "unavailable; check perf permissions, kernel PMU support, and perf_event_open(2)");
	} else if (report->has_pmu_requested &&
		   report->pmu_requested_open == 0) {
		copy_text(report->pmu_note, sizeof(report->pmu_note),
			  "cycles opened, but the requested event group could not be opened; see pmu_requested_errno; scheduling is verified during collection");
	} else if (report->has_pmu_requested) {
		copy_text(report->pmu_note, sizeof(report->pmu_note),
			  "cycles and the requested event group opened; open-only check on the first selected CPU; scheduling is verified during collection");
	} else {
		copy_text(report->pmu_note, sizeof(report->pmu_note),
			  "open-only check on the first selected CPU; scheduling is verified during collection");
	}
}

void probe_report_collect(struct probe_report *report, int no_perf,
			  const char *requested_events)
{
	memset(report, 0, sizeof(*report));
	report->pmu_probe_cpu = -1;
	report->pmu_requested_open = -1;
	collect_identity(report);
	collect_cpu(report);
	collect_idle(report);
	collect_cpufreq(report);
	collect_uncore(report);
	collect_sensors(report);
	collect_pmu(report, no_perf, requested_events);
}

static const char *yes_no(int value)
{
	return value ? "yes" : "no";
}

static void print_optional_text(const char *key, int present,
				const char *value)
{
	printf("  %s: %s\n", key, present && value && *value ? value :
	       "unavailable");
}

static void print_cpu_list(const struct probe_report *report)
{
	int i = 0;

	if (report->selected_cpu_count <= 0) {
		printf("none");
		return;
	}
	while (i < report->selected_cpu_count) {
		int start = report->selected_cpus[i];
		int end = start;

		while (i + 1 < report->selected_cpu_count &&
		       report->selected_cpus[i + 1] == end + 1) {
			end = report->selected_cpus[++i];
		}
		if (start == end)
			printf("%d", start);
		else
			printf("%d-%d", start, end);
		if (++i < report->selected_cpu_count)
			putchar(',');
	}
}

static void print_errno_text(const char *key, int error)
{
	if (error)
		printf("  %s: %d (%s)\n", key, error, strerror(error));
	else
		printf("  %s: none\n", key);
}

void probe_report_print_text(const struct probe_report *report)
{
	printf("armstat probe\n");
	printf("  probe_schema_version: %d\n", PROBE_SCHEMA_VERSION);
	printf("  armstat_version: %s\n", report->armstat_version);
	print_optional_text("hostname", report->has_hostname,
			    report->hostname);
	print_optional_text("arch", report->has_arch, report->arch);
	print_optional_text("kernel_release", report->has_kernel_release,
			    report->kernel_release);
	print_optional_text("cpu_model", report->has_cpu_model,
			    report->cpu_model);
	print_optional_text("cpu_implementer", report->has_cpu_implementer,
			    report->cpu_implementer);
	print_optional_text("cpu_part", report->has_cpu_part,
			    report->cpu_part);
	print_optional_text("midr", report->has_midr, report->midr);
	printf("  euid: %d\n", report->euid);
	if (report->has_perf_event_paranoid)
		printf("  perf_event_paranoid: %d\n",
		       report->perf_event_paranoid);
	else
		printf("  perf_event_paranoid: unavailable\n");

	printf("  online_cpus: %d\n", report->online_cpus);
	printf("  tracked_cpus: %d\n", report->tracked_cpus);
	printf("  selected_cpus: ");
	print_cpu_list(report);
	putchar('\n');
	printf("  sockets: %d\n", report->sockets);
	printf("  cores_per_socket: %d\n", report->cores_per_socket);
	printf("  cpus_per_core: %d\n", report->cpus_per_core);
	printf("  numa_nodes: %d\n", report->numa_nodes);
	printf("  idle_backend: %s\n", report->idle_backend);
	printf("  busy_source_requested: %s\n", report->busy_source_requested);
	printf("  busy_source_effective: %s\n", report->busy_source_effective);
	printf("  nohz_full_cpus: %d\n", report->nohz_full_cpus);
	printf("  idle_states: %d\n", report->idle_states);
	for (int state = 0; state < report->idle_state_name_count; state++)
		printf("  idle_state_%d_name: %s\n", state,
		       report->idle_state_names[state]);

	if (report->cpufreq_available) {
		printf("  cpufreq_cpu: %d\n", report->cpufreq_cpu);
		print_optional_text("cpufreq_driver",
				    report->has_cpufreq_driver,
				    report->cpufreq_driver);
		printf("  cpufreq_cpuinfo_cur_freq: %s\n",
		       yes_no(report->cpuinfo_cur_freq_available));
		printf("  cpufreq_scaling_cur_freq: %s\n",
		       yes_no(report->scaling_cur_freq_available));
	} else {
		printf("  cpufreq_cpu: unavailable\n");
		printf("  cpufreq_driver: unavailable\n");
		printf("  cpufreq_cpuinfo_cur_freq: unavailable\n");
		printf("  cpufreq_scaling_cur_freq: unavailable\n");
	}
	printf("  freq_source: %s\n",
	       report->freq_source[0] ? report->freq_source : "none");

	printf("  uncore_freq_supported: %s\n",
	       yes_no(report->uncore_freq_supported));
	if (report->has_uncore_freq_device)
		printf("  uncore_freq_device: %s\n",
		       report->uncore_freq_device);
	if (report->has_uncore_freq_mhz)
		printf("  uncore_freq_mhz: %.2f\n", report->uncore_freq_mhz);
	printf("  uncore_freq_candidates: %d\n",
	       report->uncore_freq_candidate_count);
	for (int i = 0; i < report->uncore_freq_candidate_count &&
	     i < PROBE_MAX_CANDIDATES; i++)
		printf("  uncore_freq_candidate_%d: %s\n", i,
		       report->uncore_freq_candidates[i]);

	if (report->has_package_power_mw)
		printf("  package_power_mw: %lld\n", report->package_power_mw);
	else
		printf("  package_power_mw: unavailable\n");
	if (report->has_package_power_source)
		printf("  package_power_source: %s\n",
		       report->package_power_source);
	printf("  package_power_candidates: %d\n",
	       report->package_power_candidate_count);
	if (report->package_power_candidate_count > 1)
		printf("  package_power_note: ambiguous; expected exactly one "
		       "power_meter/power1_average source\n");
	for (int i = 0; i < report->package_power_candidate_count &&
	     i < PROBE_MAX_CANDIDATES; i++)
		printf("  package_power_candidate_%d: %s\n", i,
		       report->package_power_candidates[i]);

	printf("  temperature_policy: %s\n", report->temperature_policy);
	printf("  temp_cpu_mapping: %s\n",
	       yes_no(report->temp_cpu_mapping));
	printf("  temp_sensors: %d\n", report->temp_sensor_count);
	printf("  per_core_power: %s\n", yes_no(report->per_core_power));
	for (int i = 0; i < report->temp_sensor_count &&
	     i < PROBE_MAX_CANDIDATES; i++) {
		const struct probe_temp_sensor *sensor =
			&report->temp_sensors[i];

		printf("  temp_sensor_%d_slot: %d\n", i, sensor->slot);
		printf("  temp_sensor_%d_label: %s\n", i, sensor->label);
		printf("  temp_sensor_%d_source: %s\n", i, sensor->source);
		printf("  temp_sensor_%d_path: %s\n", i, sensor->path);
		if (sensor->has_value)
			printf("  temp_sensor_%d_value_mc: %d\n", i,
			       sensor->value_mc);
		else
			printf("  temp_sensor_%d_value_mc: unavailable\n", i);
		if (sensor->has_numa_node)
			printf("  temp_sensor_%d_numa_node: %d\n", i,
			       sensor->numa_node);
	}

	printf("  mem_bw_supported: %s\n",
	       yes_no(report->mem_bw_supported));
	if (report->has_mem_bw_source)
		printf("  mem_bw_source: %s\n", report->mem_bw_source);
	printf("  mem_bw_candidates: %d\n", report->mem_bw_candidate_count);
	if (report->mem_bw_candidate_count > 1)
		printf("  mem_bw_note: ambiguous; expected exactly one "
		       "mem_bytes_read source\n");
	for (int i = 0; i < report->mem_bw_candidate_count &&
	     i < PROBE_MAX_CANDIDATES; i++)
		printf("  mem_bw_candidate_%d: %s\n", i,
		       report->mem_bw_candidates[i]);

	printf("  pmu_cycles: %s\n", yes_no(report->pmu_cycles_available));
	if (report->pmu_probe_cpu >= 0)
		printf("  pmu_probe_cpu: %d\n", report->pmu_probe_cpu);
	else
		printf("  pmu_probe_cpu: unavailable\n");
	print_errno_text("pmu_cycles_errno", report->pmu_cycles_errno);
	if (report->has_pmu_requested) {
		printf("  pmu_requested_events: ");
		for (int i = 0; i < report->pmu_requested_event_count; i++) {
			if (i)
				putchar(',');
			printf("%s", report->pmu_requested_events[i]);
		}
		putchar('\n');
		if (report->pmu_requested_open >= 0)
			printf("  pmu_requested_open: %s\n",
			       yes_no(report->pmu_requested_open));
		else
			printf("  pmu_requested_open: unavailable\n");
		print_errno_text("pmu_requested_errno",
				 report->pmu_requested_errno);
	} else {
		printf("  pmu_requested_events: none\n");
		printf("  pmu_requested_open: unavailable\n");
		printf("  pmu_requested_errno: none\n");
	}
	printf("  pmu_note: %s\n", report->pmu_note);
}

static void print_json_string(FILE *out, const char *value)
{
	const unsigned char *p = (const unsigned char *)(value ? value : "");

	fputc('"', out);
	for (; *p; p++) {
		switch (*p) {
		case '\\':
			fputs("\\\\", out);
			break;
		case '"':
			fputs("\\\"", out);
			break;
		case '\b':
			fputs("\\b", out);
			break;
		case '\f':
			fputs("\\f", out);
			break;
		case '\n':
			fputs("\\n", out);
			break;
		case '\r':
			fputs("\\r", out);
			break;
		case '\t':
			fputs("\\t", out);
			break;
		default:
			if (*p < 0x20)
				fprintf(out, "\\u%04x", *p);
			else
				fputc(*p, out);
			break;
		}
	}
	fputc('"', out);
}

static void print_json_optional_string(FILE *out, int present,
				       const char *value)
{
	if (!present || !value || !*value)
		fputs("null", out);
	else
		print_json_string(out, value);
}

static void print_json_top_prefix(FILE *out, const char *key, int *first)
{
	if (!*first)
		fputs(",\n", out);
	*first = 0;
	fprintf(out, "  \"%s\": ", key);
}

static void print_json_top_string(FILE *out, const char *key, int *first,
				  int present, const char *value)
{
	print_json_top_prefix(out, key, first);
	print_json_optional_string(out, present, value);
}

static void print_json_cpu(FILE *out, const struct probe_report *report)
{
	fputs("{\n", out);
	fprintf(out, "    \"online\": %d,\n", report->online_cpus);
	fprintf(out, "    \"tracked\": %d,\n", report->tracked_cpus);
	fputs("    \"selected\": [", out);
	for (int i = 0; i < report->selected_cpu_count; i++) {
		if (i)
			fputs(", ", out);
		fprintf(out, "%d", report->selected_cpus[i]);
	}
	fputs("],\n", out);
	fprintf(out, "    \"sockets\": %d,\n", report->sockets);
	fprintf(out, "    \"cores_per_socket\": %d,\n",
		report->cores_per_socket);
	fprintf(out, "    \"cpus_per_core\": %d,\n", report->cpus_per_core);
	fprintf(out, "    \"numa_nodes\": %d\n", report->numa_nodes);
	fputs("  }", out);
}

static void print_json_idle(FILE *out, const struct probe_report *report)
{
	fputs("{\n", out);
	fputs("    \"backend\": ", out);
	print_json_string(out, report->idle_backend);
	fprintf(out, ",\n    \"states\": %d,\n", report->idle_states);
	fputs("    \"names\": [", out);
	for (int i = 0; i < report->idle_state_name_count; i++) {
		if (i)
			fputs(", ", out);
		print_json_string(out, report->idle_state_names[i]);
	}
	fputs("]\n  }", out);
}

static void print_json_busy_source(FILE *out,
				   const struct probe_report *report)
{
	fputs("{\n    \"requested\": ", out);
	print_json_string(out, report->busy_source_requested);
	fputs(",\n    \"effective\": ", out);
	print_json_string(out, report->busy_source_effective);
	fputs("\n  }", out);
}

static void print_json_cpufreq(FILE *out, const struct probe_report *report)
{
	fputs("{\n", out);
	fprintf(out, "    \"available\": %s,\n",
		report->cpufreq_available ? "true" : "false");
	if (report->cpufreq_available) {
		fprintf(out, "    \"cpu\": %d,\n", report->cpufreq_cpu);
		fputs("    \"driver\": ", out);
		print_json_optional_string(out, report->has_cpufreq_driver,
					   report->cpufreq_driver);
		fprintf(out, ",\n    \"cpuinfo_cur_freq\": %s,\n",
			report->cpuinfo_cur_freq_available ? "true" : "false");
		fprintf(out, "    \"scaling_cur_freq\": %s,\n",
			report->scaling_cur_freq_available ? "true" : "false");
		fputs("    \"source\": ", out);
		print_json_string(out, report->freq_source[0] ?
				  report->freq_source : "none");
		fputc('\n', out);
	} else {
		fputs("    \"cpu\": null,\n", out);
		fputs("    \"driver\": null,\n", out);
		fputs("    \"cpuinfo_cur_freq\": null,\n", out);
		fputs("    \"scaling_cur_freq\": null,\n", out);
		fputs("    \"source\": null\n", out);
	}
	fputs("  }", out);
}

static void print_json_uncore(FILE *out, const struct probe_report *report)
{
	fputs("{\n", out);
	fprintf(out, "    \"supported\": %s,\n",
		report->uncore_freq_supported ? "true" : "false");
	fputs("    \"device\": ", out);
	print_json_optional_string(out, report->has_uncore_freq_device,
				   report->uncore_freq_device);
	fputs(",\n    \"mhz\": ", out);
	if (report->has_uncore_freq_mhz)
		fprintf(out, "%.2f", report->uncore_freq_mhz);
	else
		fputs("null", out);
	fprintf(out, ",\n    \"candidate_count\": %d,\n",
		report->uncore_freq_candidate_count);
	fputs("    \"candidates\": [", out);
	for (int i = 0; i < report->uncore_freq_candidate_count &&
	     i < PROBE_MAX_CANDIDATES; i++) {
		if (i)
			fputs(", ", out);
		print_json_string(out, report->uncore_freq_candidates[i]);
	}
	fputs("]\n  }", out);
}

static void print_json_package_power(FILE *out,
				     const struct probe_report *report)
{
	fputs("{\n", out);
	fprintf(out, "    \"available\": %s,\n",
		report->has_package_power_mw ? "true" : "false");
	if (report->has_package_power_mw)
		fprintf(out, "    \"mw\": %lld,\n", report->package_power_mw);
	else
		fputs("    \"mw\": null,\n", out);
	fputs("    \"source\": ", out);
	print_json_optional_string(out, report->has_package_power_source,
				   report->package_power_source);
	fprintf(out, ",\n    \"candidate_count\": %d,\n",
		report->package_power_candidate_count);
	fputs("    \"candidates\": [", out);
	for (int i = 0; i < report->package_power_candidate_count &&
	     i < PROBE_MAX_CANDIDATES; i++) {
		if (i)
			fputs(", ", out);
		print_json_string(out, report->package_power_candidates[i]);
	}
	fputs("]\n  }", out);
}

static void print_json_temperature(FILE *out,
				   const struct probe_report *report)
{
	fputs("{\n", out);
	fputs("    \"policy\": ", out);
	print_json_string(out, report->temperature_policy);
	fprintf(out, ",\n    \"cpu_temp_mapping\": %s,\n",
		report->temp_cpu_mapping ? "true" : "false");
	fprintf(out, "    \"sensor_count\": %d,\n",
		report->temp_sensor_count);
	fprintf(out, "    \"per_core_power\": %s,\n",
		report->per_core_power ? "true" : "false");
	fputs("    \"sensors\": [", out);
	for (int i = 0; i < report->temp_sensor_count &&
	     i < PROBE_MAX_CANDIDATES; i++) {
		const struct probe_temp_sensor *sensor =
			&report->temp_sensors[i];

		if (i)
			fputs(", ", out);
		fputs("{\"slot\": ", out);
		fprintf(out, "%d, \"label\": ", sensor->slot);
		print_json_string(out, sensor->label);
		fputs(", \"source\": ", out);
		print_json_string(out, sensor->source);
		fputs(", \"path\": ", out);
		print_json_string(out, sensor->path);
		fputs(", \"value_mc\": ", out);
		if (sensor->has_value)
			fprintf(out, "%d", sensor->value_mc);
		else
			fputs("null", out);
		fputs(", \"numa_node\": ", out);
		if (sensor->has_numa_node)
			fprintf(out, "%d", sensor->numa_node);
		else
			fputs("null", out);
		fputc('}', out);
	}
	fputs("]\n  }", out);
}

static void print_json_mem_bw(FILE *out, const struct probe_report *report)
{
	fputs("{\n", out);
	fprintf(out, "    \"supported\": %s,\n",
		report->mem_bw_supported ? "true" : "false");
	fputs("    \"source\": ", out);
	print_json_optional_string(out, report->has_mem_bw_source,
				   report->mem_bw_source);
	fprintf(out, ",\n    \"candidate_count\": %d,\n",
		report->mem_bw_candidate_count);
	fputs("    \"candidates\": [", out);
	for (int i = 0; i < report->mem_bw_candidate_count &&
	     i < PROBE_MAX_CANDIDATES; i++) {
		if (i)
			fputs(", ", out);
		print_json_string(out, report->mem_bw_candidates[i]);
	}
	fputs("]\n  }", out);
}

static void print_json_pmu(FILE *out, const struct probe_report *report)
{
	fputs("{\n", out);
	fprintf(out, "    \"no_perf\": %s,\n",
		report->no_perf ? "true" : "false");
	fprintf(out, "    \"cycles\": %s,\n",
		report->pmu_cycles_available ? "true" : "false");
	if (report->pmu_probe_cpu >= 0)
		fprintf(out, "    \"probe_cpu\": %d,\n", report->pmu_probe_cpu);
	else
		fputs("    \"probe_cpu\": null,\n", out);
	if (report->pmu_cycles_errno) {
		fprintf(out, "    \"cycles_errno\": %d,\n",
			report->pmu_cycles_errno);
		fputs("    \"cycles_error\": ", out);
		print_json_string(out, strerror(report->pmu_cycles_errno));
		fputs(",\n", out);
	} else {
		fputs("    \"cycles_errno\": null,\n", out);
		fputs("    \"cycles_error\": null,\n", out);
	}
	if (report->has_pmu_requested) {
		fputs("    \"requested_events\": [", out);
		for (int i = 0; i < report->pmu_requested_event_count; i++) {
			if (i)
				fputs(", ", out);
			print_json_string(out, report->pmu_requested_events[i]);
		}
		fputs("],\n", out);
		if (report->pmu_requested_open >= 0)
			fprintf(out, "    \"requested_open\": %s,\n",
				report->pmu_requested_open ? "true" : "false");
		else
			fputs("    \"requested_open\": null,\n", out);
		if (report->pmu_requested_errno) {
			fprintf(out, "    \"requested_errno\": %d,\n",
				report->pmu_requested_errno);
			fputs("    \"requested_error\": ", out);
			print_json_string(out,
					  strerror(report->pmu_requested_errno));
			fputs(",\n", out);
		} else {
			fputs("    \"requested_errno\": null,\n", out);
			fputs("    \"requested_error\": null,\n", out);
		}
	} else {
		fputs("    \"requested_events\": null,\n", out);
		fputs("    \"requested_open\": null,\n", out);
		fputs("    \"requested_errno\": null,\n", out);
		fputs("    \"requested_error\": null,\n", out);
	}
	fputs("    \"note\": ", out);
	print_json_string(out, report->pmu_note);
	fputc('\n', out);
	fputs("  }", out);
}

void probe_report_print_json(const struct probe_report *report)
{
	FILE *out = stdout;
	int first = 1;

	fputs("{\n", out);
	print_json_top_prefix(out, "probe_schema_version", &first);
	fprintf(out, "%d", PROBE_SCHEMA_VERSION);
	print_json_top_string(out, "armstat_version", &first, 1,
			      report->armstat_version);
	print_json_top_string(out, "hostname", &first, report->has_hostname,
			      report->hostname);
	print_json_top_string(out, "arch", &first, report->has_arch,
			      report->arch);
	print_json_top_string(out, "kernel_release", &first,
			      report->has_kernel_release,
			      report->kernel_release);
	print_json_top_string(out, "cpu_model", &first, report->has_cpu_model,
			      report->cpu_model);
	print_json_top_string(out, "cpu_implementer", &first,
			      report->has_cpu_implementer,
			      report->cpu_implementer);
	print_json_top_string(out, "cpu_part", &first, report->has_cpu_part,
			      report->cpu_part);
	print_json_top_string(out, "midr", &first, report->has_midr,
			      report->midr);
	print_json_top_prefix(out, "euid", &first);
	fprintf(out, "%d", report->euid);
	print_json_top_prefix(out, "perf_event_paranoid", &first);
	if (report->has_perf_event_paranoid)
		fprintf(out, "%d", report->perf_event_paranoid);
	else
		fputs("null", out);
	print_json_top_prefix(out, "cpu", &first);
	print_json_cpu(out, report);
	print_json_top_prefix(out, "idle", &first);
	print_json_idle(out, report);
	print_json_top_prefix(out, "busy_source", &first);
	print_json_busy_source(out, report);
	print_json_top_prefix(out, "nohz_full_cpus", &first);
	fprintf(out, "%d", report->nohz_full_cpus);
	print_json_top_prefix(out, "cpufreq", &first);
	print_json_cpufreq(out, report);
	print_json_top_prefix(out, "uncore_frequency", &first);
	print_json_uncore(out, report);
	print_json_top_prefix(out, "package_power", &first);
	print_json_package_power(out, report);
	print_json_top_prefix(out, "temperature", &first);
	print_json_temperature(out, report);
	print_json_top_prefix(out, "memory_bandwidth", &first);
	print_json_mem_bw(out, report);
	print_json_top_prefix(out, "pmu", &first);
	print_json_pmu(out, report);
	fputs("\n}\n", out);
}
