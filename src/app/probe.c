/* SPDX-License-Identifier: GPL-2.0 */
/*
 * probe.c - Platform identity and capability report for --probe.
 *
 * The same report is rendered as key/value text (human and legacy target
 * parsing) or as a JSON object for automation. PMU checks are open-only on the
 * first tracked CPU; scheduling is verified during an actual capture.
 */

#include <ctype.h>
#include <stddef.h>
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
#include "formatter_machine.h"
#include "idle_backend.h"
#include "pmu.h"
#include "power.h"
#include "sysfs_util.h"
#include "topology.h"

#ifndef ARMSTAT_VERSION
#define ARMSTAT_VERSION "development"
#endif

#define ARRAY_SIZE(arr) ((int)(sizeof(arr) / sizeof((arr)[0])))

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
			copy_cstring(out, out_len, value);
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

	copy_cstring(report->armstat_version, sizeof(report->armstat_version),
		  ARMSTAT_VERSION);

	if (uname(&uts) == 0) {
		if (uts.machine[0]) {
			copy_cstring(report->arch, sizeof(report->arch), uts.machine);
			report->has_arch = 1;
		}
		if (uts.release[0]) {
			copy_cstring(report->kernel_release,
				  sizeof(report->kernel_release), uts.release);
			report->has_kernel_release = 1;
		}
	}

	memset(hostname, 0, sizeof(hostname));
	if (gethostname(hostname, sizeof(hostname)) == 0) {
		hostname[sizeof(hostname) - 1] = '\0';
		if (hostname[0]) {
			copy_cstring(report->hostname, sizeof(report->hostname),
				  hostname);
			report->has_hostname = 1;
		}
	}

	buffer[0] = '\0';
	if (read_cpuinfo_value("Model name", "Hardware", buffer,
			       sizeof(buffer)) ||
	    (sysfs_read_str("/sys/firmware/devicetree/base/model", buffer,
			    sizeof(buffer)) && buffer[0])) {
		copy_cstring(report->cpu_model, sizeof(report->cpu_model), buffer);
		report->has_cpu_model = 1;
	}
	if (read_cpuinfo_value("CPU implementer", NULL, buffer, sizeof(buffer))) {
		copy_cstring(report->cpu_implementer,
			  sizeof(report->cpu_implementer), buffer);
		report->has_cpu_implementer = 1;
	}
	if (read_cpuinfo_value("CPU part", NULL, buffer, sizeof(buffer))) {
		copy_cstring(report->cpu_part, sizeof(report->cpu_part), buffer);
		report->has_cpu_part = 1;
	}
	if (sysfs_read_str("/sys/devices/system/cpu/cpu0/regs/identification/midr_el1",
			   buffer, sizeof(buffer)) && buffer[0]) {
		copy_cstring(report->midr, sizeof(report->midr), buffer);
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

	copy_cstring(report->idle_backend, sizeof(report->idle_backend),
		  is_cpuidle_enabled() && states > 0 ?
		  "busy:procstat/schedstat + cpuidle(LPI)" :
		  "busy:procstat/schedstat");
	copy_cstring(report->busy_source_requested,
		  sizeof(report->busy_source_requested),
		  get_busy_source_mode_name());
	copy_cstring(report->busy_source_effective,
		  sizeof(report->busy_source_effective),
		  get_busy_source_effective_name());
	report->nohz_full_cpus = get_nohz_full_cpu_count();
	report->idle_states = states;
	report->idle_state_name_count = 0;
	for (int state = 0; state < states &&
	     state < PROBE_MAX_IDLE_NAMES; state++) {
		const char *name = get_idle_state_name(state);

		if (name && *name) {
			copy_cstring(report->idle_state_names[state],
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
	report->uncore_freq_supported = has_uncore_freq_support();
	report->uncore_freq_candidate_count =
		get_uncore_freq_candidate_count();
	for (int i = 0; i < report->uncore_freq_candidate_count &&
	     i < PROBE_MAX_CANDIDATES; i++) {
		const char *device = get_uncore_freq_candidate_device(i);

		if (device)
			copy_cstring(report->uncore_freq_candidates[i],
				  sizeof(report->uncore_freq_candidates[i]),
				  device);
	}
	if (!report->uncore_freq_supported)
		return;
	for (int uid = 0; uid < MAX_UNCORE_FREQS; uid++) {
		const char *device = get_uncore_freq_device_name_uid(uid);
		struct probe_uncore_device *entry;
		unsigned long long hz = 0;

		if (!device)
			continue;
		entry = &report->uncore_devices[report->uncore_device_count++];
		snprintf(entry->uid, sizeof(entry->uid), "%02d", uid);
		copy_cstring(entry->device, sizeof(entry->device), device);
		if (read_uncore_freq(uid, &hz) == 0) {
			entry->mhz = hz / 1000000.0;
			entry->has_mhz = 1;
		}
		if (!report->has_uncore_freq_device) {
			copy_cstring(report->uncore_freq_device,
				     sizeof(report->uncore_freq_device), device);
			report->has_uncore_freq_device = 1;
			if (entry->has_mhz) {
				report->uncore_freq_mhz = entry->mhz;
				report->has_uncore_freq_mhz = 1;
			}
		}
	}
}

static void collect_package_power(struct probe_report *report)
{
	const char *source;
	int count = get_power_meter_count();

	for (int i = 0; i < count && i < MAX_POWER_METERS; i++) {
		struct probe_power_meter *meter =
			&report->power_meters[report->power_meter_count++];
		long long power_mw;
		const char *label = get_power_meter_label(i);

		meter->index = i;
		if (label && *label)
			copy_cstring(meter->label, sizeof(meter->label), label);
		else
			snprintf(meter->label, sizeof(meter->label),
				 "power%d", i + 1);
		source = get_power_meter_source_path(i);
		if (source)
			copy_cstring(meter->source, sizeof(meter->source),
				     source);
		if (read_power_meter_mw(i, &power_mw) == 0) {
			meter->mw = power_mw;
			meter->has_mw = 1;
			if (!report->has_package_power_mw) {
				report->package_power_mw = power_mw;
				report->has_package_power_mw = 1;
				if (meter->source[0]) {
					copy_cstring(report->package_power_source,
						     sizeof(report->package_power_source),
						     meter->source);
					report->has_package_power_source = 1;
				}
			}
		}
	}
	report->package_power_candidate_count =
		get_power_meter_candidate_count();
	for (int i = 0; i < report->package_power_candidate_count &&
	     i < PROBE_MAX_CANDIDATES; i++) {
		source = get_power_meter_candidate_path(i);
		if (source)
			copy_cstring(report->package_power_candidates[i],
				  sizeof(report->package_power_candidates[i]),
				  source);
	}
}

static void collect_temperatures(struct probe_report *report)
{
	int temp_values[16];
	unsigned int temp_valid_mask = 0;

	copy_cstring(report->temperature_policy,
		  sizeof(report->temperature_policy), get_temp_policy_name());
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

		if (!label)
			continue;
		memset(sensor, 0, sizeof(*sensor));
		sensor->slot = slot;
		copy_cstring(sensor->label, sizeof(sensor->label), label);
		copy_cstring(sensor->path, sizeof(sensor->path), path);
		copy_cstring(sensor->source, sizeof(sensor->source), sensor_source);
		if (temp_valid_mask & (1U << slot)) {
			sensor->has_value = 1;
			sensor->value_mc = temp_values[slot];
		}
		report->temp_sensor_count++;
	}
}

static void collect_sensors(struct probe_report *report)
{
	collect_package_power(report);
	collect_temperatures(report);
}

static void collect_cpufreq(struct probe_report *report)
{
	struct cpufreq_probe_info info;

	if (get_cpufreq_probe_info(&info) < 0 || !info.cpu_available) {
		copy_cstring(report->freq_source, sizeof(report->freq_source),
			  "none");
		return;
	}
	report->cpufreq_available = 1;
	report->cpufreq_cpu = info.cpu_id;
	if (info.driver[0]) {
		copy_cstring(report->cpufreq_driver,
			  sizeof(report->cpufreq_driver), info.driver);
		report->has_cpufreq_driver = 1;
	}
	report->cpuinfo_cur_freq_available = info.cpuinfo_cur_freq_available;
	report->scaling_cur_freq_available = info.scaling_cur_freq_available;
	copy_cstring(report->freq_source, sizeof(report->freq_source),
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
	copy_cstring(copy, sizeof(copy), events);
	for (token = strtok_r(copy, ",", &saveptr); token &&
	     report->pmu_requested_event_count < MAX_PMU_EVENTS;
	     token = strtok_r(NULL, ",", &saveptr)) {
		trim_text(token);
		if (!*token)
			continue;
		copy_cstring(report->pmu_requested_events[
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
		copy_cstring(report->pmu_note, sizeof(report->pmu_note),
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
			copy_cstring(report->pmu_note, sizeof(report->pmu_note),
				  "cycles unavailable, but the requested event group opened; open-only check on the first selected CPU; scheduling is verified during collection");
		else
			copy_cstring(report->pmu_note, sizeof(report->pmu_note),
				  "unavailable; check perf permissions, kernel PMU support, and perf_event_open(2)");
	} else if (report->has_pmu_requested &&
		   report->pmu_requested_open == 0) {
		copy_cstring(report->pmu_note, sizeof(report->pmu_note),
			  "cycles opened, but the requested event group could not be opened; see pmu_requested_errno; scheduling is verified during collection");
	} else if (report->has_pmu_requested) {
		copy_cstring(report->pmu_note, sizeof(report->pmu_note),
			  "cycles and the requested event group opened; open-only check on the first selected CPU; scheduling is verified during collection");
	} else {
		copy_cstring(report->pmu_note, sizeof(report->pmu_note),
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

/*
 * Probe serialization schema.
 *
 * Each scalar field is described once, in text output order. The text writer
 * walks the table in order; the JSON writer groups rows by section, preserving
 * section order and the same field order within each section. Nested sensor
 * fields use a small item table. Adding or removing a scalar field therefore
 * changes one metadata row, not separate text and JSON printers.
 */

/* Section enum values, output order, and JSON container names share one list. */
#define PROBE_SECTION_LIST(_) \
	_(TOP, NULL) \
	_(CPU, "cpu") \
	_(IDLE, "idle") \
	_(BUSY_SOURCE, "busy_source") \
	_(NOHZ, NULL) \
	_(CPUFREQ, "cpufreq") \
	_(UNCORE, "uncore_frequency") \
	_(PACKAGE_POWER, "package_power") \
	_(TEMPERATURE, "temperature") \
	_(PMU, "pmu")

enum probe_section {
#define PROBE_SECTION_ENUM(name, json_name) PROBE_SECTION_##name,
	PROBE_SECTION_LIST(PROBE_SECTION_ENUM)
#undef PROBE_SECTION_ENUM
	PROBE_SECTION_COUNT,
};

enum probe_field_kind {
	PK_INT,
	PK_BOOL,
	PK_STRING,
	PK_STRING_JSON_NULL,
	PK_OPT_STRING,
	PK_OPT_STRING_OMIT,
	PK_OPT_LLONG,
	PK_OPT_FLOAT_OMIT,
	PK_NULLABLE_INT,
	PK_OPT_INT,
	PK_INT_AVAILABLE,
	PK_BOOL_AVAILABLE,
	PK_STRING_AVAILABLE,
	PK_CPUFREQ_SOURCE,
	PK_ERRNO_PAIR,
	PK_ERRNO_REQUESTED,
	PK_BOOL_REQUESTED,
	PK_EVENTS_REQUESTED,
	PK_STRING_ARRAY,
	PK_CPU_LIST,
	PK_TEMP_SENSORS,
	PK_UNCORE_DEVICES,
	PK_POWER_METERS,
	PK_TEXT_NOTE,
	PK_CONST_INT,
	PK_BOOL_JSON_ONLY,
};

struct probe_field {
	enum probe_section section;
	const char *text_key;       /* NULL: JSON-only; arrays: printf pattern */
	const char *json_key;       /* NULL: text-only */
	const char *json_error_key; /* second JSON key for errno pairs */
	enum probe_field_kind kind;
	size_t value_offset;
	size_t flag_offset;         /* has_* or availability/requested flag */
	size_t count_offset;        /* array count, or cpufreq driver presence */
	size_t item_size;           /* array element size */
	int max_items;              /* 0: use count as-is */
	int const_value;
	const char *text_value;     /* fixed text for PK_TEXT_NOTE */
};

#define PF(_sec, _text, _json, _kind, _field) \
	{ .section = (_sec), .text_key = (_text), .json_key = (_json), \
	  .kind = (_kind), .value_offset = offsetof(struct probe_report, _field) }
#define PFF(_sec, _text, _json, _kind, _field, _flag) \
	{ .section = (_sec), .text_key = (_text), .json_key = (_json), \
	  .kind = (_kind), .value_offset = offsetof(struct probe_report, _field), \
	  .flag_offset = offsetof(struct probe_report, _flag) }
#define PFFC(_sec, _text, _json, _kind, _field, _flag, _count) \
	{ .section = (_sec), .text_key = (_text), .json_key = (_json), \
	  .kind = (_kind), .value_offset = offsetof(struct probe_report, _field), \
	  .flag_offset = offsetof(struct probe_report, _flag), \
	  .count_offset = offsetof(struct probe_report, _count) }
#define PROBE_ITEM_SIZE(_field) sizeof(((struct probe_report *)0)->_field[0])

#define PFA(_sec, _text, _json, _kind, _field, _count, _item_size, _max) \
	{ .section = (_sec), .text_key = (_text), .json_key = (_json), \
	  .kind = (_kind), .value_offset = offsetof(struct probe_report, _field), \
	  .count_offset = offsetof(struct probe_report, _count), \
	  .item_size = (_item_size), .max_items = (_max) }
#define PFFA(_sec, _text, _json, _kind, _field, _flag, _count, _item_size, _max) \
	{ .section = (_sec), .text_key = (_text), .json_key = (_json), \
	  .kind = (_kind), .value_offset = offsetof(struct probe_report, _field), \
	  .flag_offset = offsetof(struct probe_report, _flag), \
	  .count_offset = offsetof(struct probe_report, _count), \
	  .item_size = (_item_size), .max_items = (_max) }

static const struct probe_field probe_fields[] = {
	/* Identity and process state. */
	{ .section = PROBE_SECTION_TOP,
	  .text_key = "probe_schema_version",
	  .json_key = "probe_schema_version",
	  .kind = PK_CONST_INT, .const_value = PROBE_SCHEMA_VERSION },
	PF(PROBE_SECTION_TOP, "armstat_version", "armstat_version", PK_STRING_JSON_NULL, armstat_version),
	PFF(PROBE_SECTION_TOP, "hostname", "hostname", PK_OPT_STRING, hostname, has_hostname),
	PFF(PROBE_SECTION_TOP, "arch", "arch", PK_OPT_STRING, arch, has_arch),
	PFF(PROBE_SECTION_TOP, "kernel_release", "kernel_release", PK_OPT_STRING, kernel_release, has_kernel_release),
	PFF(PROBE_SECTION_TOP, "cpu_model", "cpu_model", PK_OPT_STRING, cpu_model, has_cpu_model),
	PFF(PROBE_SECTION_TOP, "cpu_implementer", "cpu_implementer", PK_OPT_STRING, cpu_implementer, has_cpu_implementer),
	PFF(PROBE_SECTION_TOP, "cpu_part", "cpu_part", PK_OPT_STRING, cpu_part, has_cpu_part),
	PFF(PROBE_SECTION_TOP, "midr", "midr", PK_OPT_STRING, midr, has_midr),
	PF(PROBE_SECTION_TOP, "euid", "euid", PK_INT, euid),
	PFF(PROBE_SECTION_TOP, "perf_event_paranoid", "perf_event_paranoid", PK_OPT_INT, perf_event_paranoid, has_perf_event_paranoid),

	/* CPU inventory and topology. */
	PF(PROBE_SECTION_CPU, "online_cpus", "online", PK_INT, online_cpus),
	PF(PROBE_SECTION_CPU, "tracked_cpus", "tracked", PK_INT, tracked_cpus),
	PFA(PROBE_SECTION_CPU, "selected_cpus", "selected", PK_CPU_LIST, selected_cpus, selected_cpu_count, sizeof(int), 0),
	PF(PROBE_SECTION_CPU, "sockets", "sockets", PK_INT, sockets),
	PF(PROBE_SECTION_CPU, "cores_per_socket", "cores_per_socket", PK_INT, cores_per_socket),
	PF(PROBE_SECTION_CPU, "cpus_per_core", "cpus_per_core", PK_INT, cpus_per_core),
	PF(PROBE_SECTION_CPU, "numa_nodes", "numa_nodes", PK_INT, numa_nodes),

	/* Busy/Idle policy and cpuidle state names. */
	PF(PROBE_SECTION_IDLE, "idle_backend", "backend", PK_STRING, idle_backend),
	PF(PROBE_SECTION_BUSY_SOURCE, "busy_source_requested", "requested", PK_STRING, busy_source_requested),
	PF(PROBE_SECTION_BUSY_SOURCE, "busy_source_effective", "effective", PK_STRING, busy_source_effective),
	PF(PROBE_SECTION_NOHZ, "nohz_full_cpus", "nohz_full_cpus", PK_INT, nohz_full_cpus),
	PF(PROBE_SECTION_IDLE, "idle_states", "states", PK_INT, idle_states),
	PFA(PROBE_SECTION_IDLE, "idle_state_%d_name", "names", PK_STRING_ARRAY, idle_state_names, idle_state_name_count, PROBE_ITEM_SIZE(idle_state_names), 0),

	/* Current-frequency probe information. */
	PF(PROBE_SECTION_CPUFREQ, NULL, "available", PK_BOOL_JSON_ONLY, cpufreq_available),
	PFF(PROBE_SECTION_CPUFREQ, "cpufreq_cpu", "cpu", PK_INT_AVAILABLE, cpufreq_cpu, cpufreq_available),
	PFFC(PROBE_SECTION_CPUFREQ, "cpufreq_driver", "driver", PK_STRING_AVAILABLE, cpufreq_driver, cpufreq_available, has_cpufreq_driver),
	PFF(PROBE_SECTION_CPUFREQ, "cpufreq_cpuinfo_cur_freq", "cpuinfo_cur_freq", PK_BOOL_AVAILABLE, cpuinfo_cur_freq_available, cpufreq_available),
	PFF(PROBE_SECTION_CPUFREQ, "cpufreq_scaling_cur_freq", "scaling_cur_freq", PK_BOOL_AVAILABLE, scaling_cur_freq_available, cpufreq_available),
	PFF(PROBE_SECTION_CPUFREQ, "freq_source", "source", PK_CPUFREQ_SOURCE, freq_source, cpufreq_available),

	/* Uncore/devfreq frequency. */
	PF(PROBE_SECTION_UNCORE, "uncore_freq_supported", "supported", PK_BOOL, uncore_freq_supported),
	PFF(PROBE_SECTION_UNCORE, "uncore_freq_device", "device", PK_OPT_STRING_OMIT, uncore_freq_device, has_uncore_freq_device),
	PFF(PROBE_SECTION_UNCORE, "uncore_freq_mhz", "mhz", PK_OPT_FLOAT_OMIT, uncore_freq_mhz, has_uncore_freq_mhz),
	PF(PROBE_SECTION_UNCORE, "uncore_freq_candidates", "candidate_count", PK_INT, uncore_freq_candidate_count),
	PFA(PROBE_SECTION_UNCORE, "uncore_freq_candidate_%d", "candidates", PK_STRING_ARRAY, uncore_freq_candidates, uncore_freq_candidate_count, PROBE_ITEM_SIZE(uncore_freq_candidates), PROBE_MAX_CANDIDATES),
	PFA(PROBE_SECTION_UNCORE, "uncore_device", "devices", PK_UNCORE_DEVICES, uncore_devices, uncore_device_count, PROBE_ITEM_SIZE(uncore_devices), MAX_UNCORE_FREQS),

	/* Package power sensor. */
	PF(PROBE_SECTION_PACKAGE_POWER, NULL, "available", PK_BOOL_JSON_ONLY, has_package_power_mw),
	PFF(PROBE_SECTION_PACKAGE_POWER, "package_power_mw", "mw", PK_OPT_LLONG, package_power_mw, has_package_power_mw),
	PFF(PROBE_SECTION_PACKAGE_POWER, "package_power_source", "source", PK_OPT_STRING_OMIT, package_power_source, has_package_power_source),
	PF(PROBE_SECTION_PACKAGE_POWER, "package_power_candidates", "candidate_count", PK_INT, package_power_candidate_count),
	PFA(PROBE_SECTION_PACKAGE_POWER, "package_power_candidate_%d", "candidates", PK_STRING_ARRAY, package_power_candidates, package_power_candidate_count, PROBE_ITEM_SIZE(package_power_candidates), PROBE_MAX_CANDIDATES),
	PFA(PROBE_SECTION_PACKAGE_POWER, "power_meter", "meters", PK_POWER_METERS, power_meters, power_meter_count, PROBE_ITEM_SIZE(power_meters), MAX_POWER_METERS),

	/* Labeled temperature sensors. */
	PF(PROBE_SECTION_TEMPERATURE, "temperature_policy", "policy", PK_STRING, temperature_policy),
	PF(PROBE_SECTION_TEMPERATURE, "temp_sensors", "sensor_count", PK_INT, temp_sensor_count),
	PF(PROBE_SECTION_TEMPERATURE, "per_core_power", "per_core_power", PK_BOOL, per_core_power),
	PFA(PROBE_SECTION_TEMPERATURE, "temp_sensor", "sensors", PK_TEMP_SENSORS, temp_sensors, temp_sensor_count, PROBE_ITEM_SIZE(temp_sensors), PROBE_MAX_CANDIDATES),

	/* PMU open-only probe. */
	PF(PROBE_SECTION_PMU, NULL, "no_perf", PK_BOOL_JSON_ONLY, no_perf),
	PF(PROBE_SECTION_PMU, "pmu_cycles", "cycles", PK_BOOL, pmu_cycles_available),
	PF(PROBE_SECTION_PMU, "pmu_probe_cpu", "probe_cpu", PK_NULLABLE_INT, pmu_probe_cpu),
	{ .section = PROBE_SECTION_PMU, .text_key = "pmu_cycles_errno",
	  .json_key = "cycles_errno", .json_error_key = "cycles_error",
	  .kind = PK_ERRNO_PAIR,
	  .value_offset = offsetof(struct probe_report, pmu_cycles_errno) },
	PFFA(PROBE_SECTION_PMU, "pmu_requested_events", "requested_events", PK_EVENTS_REQUESTED, pmu_requested_events, has_pmu_requested, pmu_requested_event_count, PROBE_ITEM_SIZE(pmu_requested_events), 0),
	PFF(PROBE_SECTION_PMU, "pmu_requested_open", "requested_open", PK_BOOL_REQUESTED, pmu_requested_open, has_pmu_requested),
	{ .section = PROBE_SECTION_PMU, .text_key = "pmu_requested_errno",
	  .json_key = "requested_errno", .json_error_key = "requested_error",
	  .kind = PK_ERRNO_REQUESTED,
	  .value_offset = offsetof(struct probe_report, pmu_requested_errno),
	  .flag_offset = offsetof(struct probe_report, has_pmu_requested) },
	PF(PROBE_SECTION_PMU, "pmu_note", "note", PK_STRING, pmu_note),
};

struct probe_section_desc {
	enum probe_section section;
	const char *json_name; /* NULL: top-level scalar members */
};

static const struct probe_section_desc probe_sections[] = {
#define PROBE_SECTION_ROW(name, json_name) \
	{ PROBE_SECTION_##name, json_name },
	PROBE_SECTION_LIST(PROBE_SECTION_ROW)
#undef PROBE_SECTION_ROW
};
_Static_assert(ARRAY_SIZE(probe_sections) == PROBE_SECTION_COUNT,
	       "probe_sections must cover every probe section");

struct probe_temp_field {
	const char *key;
	enum probe_field_kind kind; /* PK_INT, PK_STRING, or PK_OPT_INT */
	size_t value_offset;
	size_t flag_offset;
};

static const struct probe_temp_field probe_temp_fields[] = {
	{ "slot", PK_INT, offsetof(struct probe_temp_sensor, slot), 0 },
	{ "label", PK_STRING, offsetof(struct probe_temp_sensor, label), 0 },
	{ "source", PK_STRING, offsetof(struct probe_temp_sensor, source), 0 },
	{ "path", PK_STRING, offsetof(struct probe_temp_sensor, path), 0 },
	{ "value_mc", PK_OPT_INT, offsetof(struct probe_temp_sensor, value_mc),
	  offsetof(struct probe_temp_sensor, has_value) },
};

struct probe_uncore_field {
	const char *key;
	enum probe_field_kind kind;
	size_t value_offset;
	size_t flag_offset;
};

static const struct probe_uncore_field probe_uncore_fields[] = {
	{ "uid", PK_STRING, offsetof(struct probe_uncore_device, uid), 0 },
	{ "device", PK_STRING, offsetof(struct probe_uncore_device, device), 0 },
	{ "mhz", PK_OPT_FLOAT_OMIT, offsetof(struct probe_uncore_device, mhz),
	  offsetof(struct probe_uncore_device, has_mhz) },
};

struct probe_power_field {
	const char *key;
	enum probe_field_kind kind;
	size_t value_offset;
	size_t flag_offset;
};

static const struct probe_power_field probe_power_fields[] = {
	{ "index", PK_INT, offsetof(struct probe_power_meter, index), 0 },
	{ "label", PK_STRING, offsetof(struct probe_power_meter, label), 0 },
	{ "source", PK_STRING, offsetof(struct probe_power_meter, source), 0 },
	{ "mw", PK_OPT_LLONG, offsetof(struct probe_power_meter, mw),
	  offsetof(struct probe_power_meter, has_mw) },
};

enum probe_value_type {
	PV_INT,
	PV_LLONG,
	PV_FLOAT,
	PV_BOOL,
	PV_STRING,
};

struct probe_value {
	enum probe_value_type type;
	int text_show;          /* emit a text line for this field */
	int text_unavailable;   /* absent value renders as "unavailable" */
	int present;            /* JSON non-null; text value available */
	long long i;
	double d;
	const char *s;
};

static int probe_read_int(const void *base, size_t offset)
{
	int value;

	memcpy(&value, (const char *)base + offset, sizeof(value));
	return value;
}

static long long probe_read_llong(const void *base, size_t offset)
{
	long long value;

	memcpy(&value, (const char *)base + offset, sizeof(value));
	return value;
}

static double probe_read_double(const void *base, size_t offset)
{
	double value;

	memcpy(&value, (const char *)base + offset, sizeof(value));
	return value;
}

static const char *probe_read_str(const void *base, size_t offset)
{
	return (const char *)base + offset;
}

static void probe_resolve_temp(const struct probe_temp_sensor *sensor,
			       const struct probe_temp_field *field,
			       struct probe_value *value)
{
	memset(value, 0, sizeof(*value));
	value->text_show = 1;
	value->present = 1;
	if (field->kind == PK_STRING) {
		value->type = PV_STRING;
		value->s = probe_read_str(sensor, field->value_offset);
	} else {
		value->type = PV_INT;
		value->i = probe_read_int(sensor, field->value_offset);
		if (field->kind == PK_OPT_INT) {
			value->present = probe_read_int(sensor,
							field->flag_offset);
			value->text_unavailable = 1;
		}
	}
}

static void probe_resolve_uncore(const struct probe_uncore_device *device,
				 const struct probe_uncore_field *field,
				 struct probe_value *value)
{
	memset(value, 0, sizeof(*value));
	value->text_show = 1;
	value->present = 1;
	if (field->kind == PK_STRING) {
		value->type = PV_STRING;
		value->s = probe_read_str(device, field->value_offset);
	} else {
		value->type = PV_FLOAT;
		value->d = probe_read_double(device, field->value_offset);
		value->present = probe_read_int(device, field->flag_offset);
		value->text_unavailable = 1;
	}
}

static void probe_resolve_power(const struct probe_power_meter *meter,
				const struct probe_power_field *field,
				struct probe_value *value)
{
	memset(value, 0, sizeof(*value));
	value->text_show = 1;
	value->present = 1;
	if (field->kind == PK_STRING) {
		value->type = PV_STRING;
		value->s = probe_read_str(meter, field->value_offset);
	} else if (field->kind == PK_INT) {
		value->type = PV_INT;
		value->i = probe_read_int(meter, field->value_offset);
	} else {
		value->type = PV_LLONG;
		value->i = probe_read_llong(meter, field->value_offset);
		value->present = probe_read_int(meter, field->flag_offset);
		value->text_unavailable = 1;
	}
}

static int probe_array_limit(const struct probe_field *field, int count)
{
	if (count <= 0)
		return 0;
	if (field->max_items > 0 && count > field->max_items)
		return field->max_items;
	return count;
}

/*
 * Resolve one scalar field's presence and formatting class once, so text and
 * JSON cannot drift on optional/nullable/availability rules.
 */
static int probe_resolve_scalar(const struct probe_report *report,
				const struct probe_field *field,
				struct probe_value *value)
{
	memset(value, 0, sizeof(*value));
	value->text_show = 1;
	value->present = 1;

	switch (field->kind) {
	case PK_INT:
	case PK_BOOL:
		value->type = field->kind == PK_INT ? PV_INT : PV_BOOL;
		value->i = probe_read_int(report, field->value_offset);
		return 1;
	case PK_STRING:
		value->type = PV_STRING;
		value->s = probe_read_str(report, field->value_offset);
		return 1;
	case PK_STRING_JSON_NULL:
		value->type = PV_STRING;
		value->s = probe_read_str(report, field->value_offset);
		value->present = *value->s != '\0';
		return 1;
	case PK_OPT_STRING:
		value->type = PV_STRING;
		value->s = probe_read_str(report, field->value_offset);
		value->present = probe_read_int(report, field->flag_offset) &&
				 *value->s;
		value->text_unavailable = 1;
		return 1;
	case PK_OPT_STRING_OMIT:
		value->type = PV_STRING;
		value->s = probe_read_str(report, field->value_offset);
		value->text_show = probe_read_int(report, field->flag_offset);
		value->present = value->text_show && *value->s;
		return 1;
	case PK_OPT_LLONG:
		value->type = PV_LLONG;
		value->i = probe_read_llong(report, field->value_offset);
		value->present = probe_read_int(report, field->flag_offset);
		value->text_unavailable = 1;
		return 1;
	case PK_OPT_FLOAT_OMIT:
		value->type = PV_FLOAT;
		value->d = probe_read_double(report, field->value_offset);
		value->text_show = probe_read_int(report, field->flag_offset);
		value->present = value->text_show;
		return 1;
	case PK_NULLABLE_INT:
		value->type = PV_INT;
		value->i = probe_read_int(report, field->value_offset);
		value->present = value->i >= 0;
		value->text_unavailable = 1;
		return 1;
	case PK_OPT_INT:
	case PK_INT_AVAILABLE:
		value->type = PV_INT;
		value->i = probe_read_int(report, field->value_offset);
		value->present = probe_read_int(report, field->flag_offset);
		value->text_unavailable = 1;
		return 1;
	case PK_BOOL_AVAILABLE:
		value->type = PV_BOOL;
		value->i = probe_read_int(report, field->value_offset);
		value->present = probe_read_int(report, field->flag_offset);
		value->text_unavailable = 1;
		return 1;
	case PK_STRING_AVAILABLE:
		value->type = PV_STRING;
		value->s = probe_read_str(report, field->value_offset);
		value->present = probe_read_int(report, field->flag_offset) &&
				 probe_read_int(report, field->count_offset) &&
				 *value->s;
		value->text_unavailable = 1;
		return 1;
	case PK_CPUFREQ_SOURCE:
		value->type = PV_STRING;
		value->s = probe_read_str(report, field->value_offset);
		value->present = probe_read_int(report, field->flag_offset);
		if (!*value->s)
			value->s = "none";
		return 1;
	case PK_BOOL_REQUESTED:
		value->type = PV_BOOL;
		value->i = probe_read_int(report, field->value_offset);
		value->present = probe_read_int(report, field->flag_offset) &&
				 value->i >= 0;
		value->text_unavailable = 1;
		return 1;
	case PK_BOOL_JSON_ONLY:
		value->type = PV_BOOL;
		value->i = probe_read_int(report, field->value_offset);
		value->text_show = 0;
		return 1;
	case PK_CONST_INT:
		value->type = PV_INT;
		value->i = field->const_value;
		return 1;
	case PK_TEXT_NOTE:
		value->type = PV_STRING;
		value->s = field->text_value;
		value->text_show = probe_read_int(report, field->count_offset) > 1;
		return 1;
	default:
		return 0;
	}
}

static void probe_write_value(FILE *out, const struct probe_value *value,
			      int json)
{
	if (!value->present) {
		if (json)
			fputs("null", out);
		else if (value->text_unavailable)
			fputs("unavailable", out);
		else if (value->type == PV_STRING)
			fputs(value->s, out);
		return;
	}

	switch (value->type) {
	case PV_INT:
	case PV_LLONG:
		fprintf(out, "%lld", value->i);
		break;
	case PV_FLOAT:
		fprintf(out, "%.2f", value->d);
		break;
	case PV_BOOL:
		if (json)
			fputs(value->i ? "true" : "false", out);
		else
			fputs(value->i ? "yes" : "no", out);
		break;
	case PV_STRING:
		if (json)
			machine_write_json_string(out, value->s);
		else
			fputs(value->s, out);
		break;
	}
}

static void print_cpu_list(FILE *out, const struct probe_report *report,
			   int count)
{
	int i = 0;

	if (count <= 0) {
		fputs("none", out);
		return;
	}
	while (i < count) {
		int start = report->selected_cpus[i];
		int end = start;

		while (i + 1 < count &&
		       report->selected_cpus[i + 1] == end + 1)
			end = report->selected_cpus[++i];
		if (start == end)
			fprintf(out, "%d", start);
		else
			fprintf(out, "%d-%d", start, end);
		if (++i < count)
			fputc(',', out);
	}
}

/* Indexed text keys in probe_fields[] use a "%d" pattern. */
static void probe_format_indexed_key(char *buf, size_t size,
				     const char *pattern, int index)
{
	const char *mark = strchr(pattern, '%');

	if (!mark) {
		snprintf(buf, size, "%s", pattern);
		return;
	}
	snprintf(buf, size, "%.*s%d%s", (int)(mark - pattern), pattern,
		 index, mark + 2);
}

static void probe_text_errno(FILE *out, const struct probe_report *report,
			     const struct probe_field *field)
{
	int error = probe_read_int(report, field->value_offset);
	int has = field->kind == PK_ERRNO_PAIR ? 1 :
		probe_read_int(report, field->flag_offset);

	fprintf(out, "  %s: ", field->text_key);
	if (has && error)
		fprintf(out, "%d (%s)\n", error, strerror(error));
	else
		fputs("none\n", out);
}

static void probe_text_events(FILE *out, const struct probe_report *report,
			      const struct probe_field *field)
{
	int count = probe_read_int(report, field->count_offset);

	fprintf(out, "  %s: ", field->text_key);
	if (!probe_read_int(report, field->flag_offset)) {
		fputs("none\n", out);
		return;
	}
	for (int i = 0; i < count; i++) {
		if (i)
			fputc(',', out);
		fputs(probe_read_str(report, field->value_offset +
				     (size_t)i * field->item_size), out);
	}
	fputc('\n', out);
}

static void probe_text_temp_sensors(FILE *out,
				    const struct probe_report *report,
				    const struct probe_field *field)
{
	int count = probe_array_limit(field,
				      probe_read_int(report, field->count_offset));

	for (int i = 0; i < count; i++) {
		const struct probe_temp_sensor *sensor =
			&report->temp_sensors[i];

		for (int j = 0; j < ARRAY_SIZE(probe_temp_fields); j++) {
			const struct probe_temp_field *temp =
				&probe_temp_fields[j];
			struct probe_value value;

			fprintf(out, "  temp_sensor_%d_%s: ", i, temp->key);
			probe_resolve_temp(sensor, temp, &value);
			probe_write_value(out, &value, 0);
			fputc('\n', out);
		}
	}
}

static void probe_text_uncore_devices(FILE *out,
				      const struct probe_report *report,
				      const struct probe_field *field)
{
	int count = probe_array_limit(field,
				      probe_read_int(report, field->count_offset));

	for (int i = 0; i < count; i++) {
		const struct probe_uncore_device *device =
			&report->uncore_devices[i];

		for (int j = 0; j < ARRAY_SIZE(probe_uncore_fields); j++) {
			const struct probe_uncore_field *uncore =
				&probe_uncore_fields[j];
			struct probe_value value;

			fprintf(out, "  uncore_device_%d_%s: ", i, uncore->key);
			probe_resolve_uncore(device, uncore, &value);
			probe_write_value(out, &value, 0);
			fputc('\n', out);
		}
	}
}

static void probe_text_power_meters(FILE *out,
				    const struct probe_report *report,
				    const struct probe_field *field)
{
	int count = probe_array_limit(field,
				      probe_read_int(report, field->count_offset));

	for (int i = 0; i < count; i++) {
		const struct probe_power_meter *meter =
			&report->power_meters[i];

		for (int j = 0; j < ARRAY_SIZE(probe_power_fields); j++) {
			const struct probe_power_field *power =
				&probe_power_fields[j];
			struct probe_value value;

			fprintf(out, "  power_meter_%d_%s: ", i, power->key);
			probe_resolve_power(meter, power, &value);
			probe_write_value(out, &value, 0);
			fputc('\n', out);
		}
	}
}

static void probe_text_field(FILE *out, const struct probe_report *report,
			     const struct probe_field *field)
{
	struct probe_value value;

	if (!field->text_key)
		return;

	switch (field->kind) {
	case PK_ERRNO_PAIR:
	case PK_ERRNO_REQUESTED:
		probe_text_errno(out, report, field);
		return;
	case PK_EVENTS_REQUESTED:
		probe_text_events(out, report, field);
		return;
	case PK_STRING_ARRAY: {
		int count = probe_array_limit(field,
					      probe_read_int(report,
							     field->count_offset));

		for (int i = 0; i < count; i++) {
			char key[64];

			probe_format_indexed_key(key, sizeof(key),
						 field->text_key, i);
			fprintf(out, "  %s: %s\n", key,
				probe_read_str(report, field->value_offset +
					       (size_t)i * field->item_size));
		}
		return;
	}
	case PK_CPU_LIST:
		fprintf(out, "  %s: ", field->text_key);
		print_cpu_list(out, report,
			       probe_read_int(report, field->count_offset));
		fputc('\n', out);
		return;
	case PK_TEMP_SENSORS:
		probe_text_temp_sensors(out, report, field);
		return;
	case PK_UNCORE_DEVICES:
		probe_text_uncore_devices(out, report, field);
		return;
	case PK_POWER_METERS:
		probe_text_power_meters(out, report, field);
		return;
	default:
		break;
	}

	if (!probe_resolve_scalar(report, field, &value) || !value.text_show)
		return;
	fprintf(out, "  %s: ", field->text_key);
	probe_write_value(out, &value, 0);
	fputc('\n', out);
}

void probe_report_print_text(const struct probe_report *report)
{
	fputs("armstat probe\n", stdout);
	for (int i = 0; i < ARRAY_SIZE(probe_fields); i++)
		probe_text_field(stdout, report, &probe_fields[i]);
}

static void probe_json_prefix(FILE *out, const char *indent,
			      const char *key, int *first)
{
	if (!*first)
		fputs(",\n", out);
	fprintf(out, "%s\"%s\": ", indent, key);
	*first = 0;
}

static void probe_json_temp_sensors(FILE *out,
				    const struct probe_report *report,
				    const struct probe_field *field)
{
	int count = probe_array_limit(field,
				      probe_read_int(report, field->count_offset));

	fputc('[', out);
	for (int i = 0; i < count; i++) {
		const struct probe_temp_sensor *sensor =
			&report->temp_sensors[i];

		if (i)
			fputs(", ", out);
		fputc('{', out);
		for (int j = 0; j < ARRAY_SIZE(probe_temp_fields); j++) {
			const struct probe_temp_field *temp =
				&probe_temp_fields[j];
			struct probe_value value;

			if (j)
				fputs(", ", out);
			fprintf(out, "\"%s\": ", temp->key);
			probe_resolve_temp(sensor, temp, &value);
			probe_write_value(out, &value, 1);
		}
		fputc('}', out);
	}
	fputc(']', out);
}

static void probe_json_uncore_devices(FILE *out,
				      const struct probe_report *report,
				      const struct probe_field *field)
{
	int count = probe_array_limit(field,
				      probe_read_int(report, field->count_offset));

	fputc('[', out);
	for (int i = 0; i < count; i++) {
		const struct probe_uncore_device *device =
			&report->uncore_devices[i];

		if (i)
			fputs(", ", out);
		fputc('{', out);
		for (int j = 0; j < ARRAY_SIZE(probe_uncore_fields); j++) {
			const struct probe_uncore_field *uncore =
				&probe_uncore_fields[j];
			struct probe_value value;

			if (j)
				fputs(", ", out);
			fprintf(out, "\"%s\": ", uncore->key);
			probe_resolve_uncore(device, uncore, &value);
			probe_write_value(out, &value, 1);
		}
		fputc('}', out);
	}
	fputc(']', out);
}

static void probe_json_power_meters(FILE *out,
				    const struct probe_report *report,
				    const struct probe_field *field)
{
	int count = probe_array_limit(field,
				      probe_read_int(report, field->count_offset));

	fputc('[', out);
	for (int i = 0; i < count; i++) {
		const struct probe_power_meter *meter =
			&report->power_meters[i];

		if (i)
			fputs(", ", out);
		fputc('{', out);
		for (int j = 0; j < ARRAY_SIZE(probe_power_fields); j++) {
			const struct probe_power_field *power =
				&probe_power_fields[j];
			struct probe_value value;

			if (j)
				fputs(", ", out);
			fprintf(out, "\"%s\": ", power->key);
			probe_resolve_power(meter, power, &value);
			probe_write_value(out, &value, 1);
		}
		fputc('}', out);
	}
	fputc(']', out);
}

static void probe_json_errno_pair(FILE *out,
				  const struct probe_report *report,
				  const struct probe_field *field,
				  const char *indent, int *first)
{
	int error = probe_read_int(report, field->value_offset);
	int has = field->kind == PK_ERRNO_PAIR ? 1 :
		probe_read_int(report, field->flag_offset);
	int show = has && error != 0;

	probe_json_prefix(out, indent, field->json_key, first);
	if (show)
		fprintf(out, "%d", error);
	else
		fputs("null", out);
	probe_json_prefix(out, indent, field->json_error_key, first);
	if (show)
		machine_write_json_string(out, strerror(error));
	else
		fputs("null", out);
}

static void probe_json_field(FILE *out, const struct probe_report *report,
			     const struct probe_field *field,
			     const char *indent, int *first)
{
	struct probe_value value;

	if (!field->json_key)
		return;

	switch (field->kind) {
	case PK_ERRNO_PAIR:
	case PK_ERRNO_REQUESTED:
		probe_json_errno_pair(out, report, field, indent, first);
		return;
	case PK_EVENTS_REQUESTED: {
		int count = probe_read_int(report, field->count_offset);

		probe_json_prefix(out, indent, field->json_key, first);
		if (!probe_read_int(report, field->flag_offset)) {
			fputs("null", out);
			return;
		}
		fputc('[', out);
		for (int i = 0; i < count; i++) {
			if (i)
				fputs(", ", out);
			machine_write_json_string(out,
				probe_read_str(report, field->value_offset +
					       (size_t)i * field->item_size));
		}
		fputc(']', out);
		return;
	}
	case PK_STRING_ARRAY: {
		int count = probe_array_limit(field,
					      probe_read_int(report,
							     field->count_offset));

		probe_json_prefix(out, indent, field->json_key, first);
		fputc('[', out);
		for (int i = 0; i < count; i++) {
			if (i)
				fputs(", ", out);
			machine_write_json_string(out,
				probe_read_str(report, field->value_offset +
					       (size_t)i * field->item_size));
		}
		fputc(']', out);
		return;
	}
	case PK_CPU_LIST: {
		int count = probe_read_int(report, field->count_offset);

		probe_json_prefix(out, indent, field->json_key, first);
		fputc('[', out);
		for (int i = 0; i < count; i++) {
			if (i)
				fputs(", ", out);
			fprintf(out, "%d", report->selected_cpus[i]);
		}
		fputc(']', out);
		return;
	}
	case PK_TEMP_SENSORS:
		probe_json_prefix(out, indent, field->json_key, first);
		probe_json_temp_sensors(out, report, field);
		return;
	case PK_UNCORE_DEVICES:
		probe_json_prefix(out, indent, field->json_key, first);
		probe_json_uncore_devices(out, report, field);
		return;
	case PK_POWER_METERS:
		probe_json_prefix(out, indent, field->json_key, first);
		probe_json_power_meters(out, report, field);
		return;
	default:
		break;
	}

	if (!probe_resolve_scalar(report, field, &value))
		return;
	probe_json_prefix(out, indent, field->json_key, first);
	probe_write_value(out, &value, 1);
}

static void probe_json_section(FILE *out, const struct probe_report *report,
			       const struct probe_section_desc *section,
			       int *first_top)
{
	int first_member = 1;

	if (section->json_name) {
		if (!*first_top)
			fputs(",\n", out);
		fprintf(out, "  \"%s\": {\n", section->json_name);
		*first_top = 0;
		for (int i = 0; i < ARRAY_SIZE(probe_fields); i++) {
			const struct probe_field *field = &probe_fields[i];

			if (field->section != section->section ||
			    !field->json_key)
				continue;
			probe_json_field(out, report, field, "    ",
					 &first_member);
		}
		fputs("\n  }", out);
		return;
	}

	for (int i = 0; i < ARRAY_SIZE(probe_fields); i++) {
		const struct probe_field *field = &probe_fields[i];

		if (field->section != section->section || !field->json_key)
			continue;
		probe_json_field(out, report, field, "  ", first_top);
	}
}

void probe_report_print_json(const struct probe_report *report)
{
	int first_top = 1;

	fputs("{\n", stdout);
	for (int i = 0; i < ARRAY_SIZE(probe_sections); i++)
		probe_json_section(stdout, report, &probe_sections[i],
				   &first_top);
	fputs("\n}\n", stdout);
}
