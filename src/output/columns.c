/* SPDX-License-Identifier: GPL-2.0 */
/*
 * columns.c - Column visibility and field registry
 *
 * Owns the show_* group-visibility flags, the idle-state and summary-temp
 * series visibility + override bitmasks, the idle-state label storage, and
 * the all_fields[] descriptor table. The value getters referenced by the
 * table are defined in formatter_values.c and declared in the private
 * formatter_fields.h sub-header.
 *
 * See columns.h for the interface contract.
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>

#include "columns.h"
#include "formatter_fields.h"
#include "formatter_section.h"
#include "cpufreq.h"
#include "cpuidle.h"
#include "power.h"

#define ARRAY_SIZE(arr) ((int)(sizeof(arr) / sizeof((arr)[0])))

/* ============================================================================
 * COLUMN VISIBILITY FLAGS
 * ============================================================================ */

/* Column visibility flags - exposed to main for -s/-H options */
int show_cpu = 0;
int show_freq = 1;
int show_freq_config = 0;
int show_idle = 1;
int show_idle_usage = 0;
int show_iowait = 0;
int show_power = 1;
int show_temp = 1;
int show_pmu = 0;
int show_sysstat = 0;
int show_membw = 0;
int show_package = 1;
int show_core = 0;
int show_numa = 0;
int show_ipc = 1;
int show_energy = 0;

/* Startup availability is separate from explicit field selection. */
static int ipc_field_availability = 1;

/* Idle state visibility - dynamically set based on actual state count */
int show_idle_state[8] = {1, 1, 0, 0, 0, 0, 0, 0};

/* Summary idle state visibility - same as CPU idle but for SUM row */
int show_summary_idle_state[8] = {1, 1, 0, 0, 0, 0, 0, 0};

/* Idle state labels - updated from cpuidle state names when available */
static char idle_state_labels[8][16] = {
	"LPI-0", "LPI-1", "LPI-2", "LPI-3",
	"LPI-4", "LPI-5", "LPI-6", "LPI-7"
};
static char idle_state_usage_labels[8][24] = {
	"LPI-0_usage", "LPI-1_usage", "LPI-2_usage", "LPI-3_usage",
	"LPI-4_usage", "LPI-5_usage", "LPI-6_usage", "LPI-7_usage"
};
/* Summary temperature text labels follow discovered sensor labels. */
static char summary_temp_labels[4][32] = {
	"Temp0", "Temp1", "Temp2", "Temp3"
};

static void set_default_idle_state_labels(void)
{
	for (int i = 0; i < ARRAY_SIZE(idle_state_labels); i++) {
		snprintf(idle_state_labels[i], sizeof(idle_state_labels[i]), "LPI-%d", i);
		snprintf(idle_state_usage_labels[i],
			 sizeof(idle_state_usage_labels[i]), "LPI-%d_usage", i);
	}
}

static void set_idle_state_columns_visible(int count)
{
	for (int i = 0; i < ARRAY_SIZE(show_idle_state); i++) {
		int enabled = (i < count);
		show_idle_state[i] = enabled;
		show_summary_idle_state[i] = enabled;
	}
}

static void clear_idle_state_columns(void)
{
	set_idle_state_columns_visible(0);
}

/* ============================================================================
 * FIELD TABLE MACROS
 * ============================================================================ */

#define SUMMARY_IDLE_FIELD(idx)							\
	{"sum_idle_state" #idx, idle_state_labels[idx], "lpi" #idx, "%",	\
	 FIELD_SCOPE_SYSTEM, FIELD_TYPE_DOUBLE, 2, FIELD_GROUP_IDLE,		\
	 FIELD_SERIES_IDLE_STATE_RESIDENCY, idx,				\
	 &show_summary_idle_state[idx],					\
	 "Mean residency percentage of cpuidle state " #idx			\
	 " across selected CPUs.",						\
	 "Requires cpuidle state " #idx " on every selected CPU; missing "	\
	 "or failed state data makes the SUM value unavailable.",		\
	 1,								\
	 .getter.get_double = get_summary_idle_state##idx}

#define TEMP_VDIE_FIELD(idx)							\
	{"temp_vdie" #idx, summary_temp_labels[idx], "temp" #idx, "degC",	\
	 FIELD_SCOPE_SYSTEM, FIELD_TYPE_DOUBLE, 2, FIELD_GROUP_TEMP,		\
	 FIELD_SERIES_SUMMARY_TEMP, idx,					\
	 &show_temp,							\
	 "Temperature of discovered sensor slot " #idx				\
	 " in degrees Celsius (stable summary slot; text headers use the "	\
	 "discovered label).",							\
	 "Requires a discovered temperature sensor in slot " #idx		\
	 " (one of the first four sensors); absent slots are hidden and "	\
	 "failed readings are unavailable.",					\
	 1,								\
	 .getter.get_double = get_temp_vdie##idx}

#define CPU_IDLE_USAGE_FIELD(idx)						\
	{"idle_state_usage" #idx, idle_state_usage_labels[idx], "lpi" #idx "_usage", "/s", \
	 FIELD_SCOPE_CPU, FIELD_TYPE_DOUBLE, 2, FIELD_GROUP_IDLE_USAGE,	\
	 FIELD_SERIES_IDLE_STATE_USAGE, idx,					\
	 &show_idle_state[idx],						\
	 "State-entry rate of cpuidle state " #idx				\
	 " during the interval, in entries per second.",			\
	 "Requires cpuidle state " #idx " on the CPU; unavailable when the "	\
	 "state is missing, disabled, or its counter read fails.",		\
	 0,								\
	 .getter.get_double = get_cpu_idle_state_usage##idx}

#define CPU_IDLE_FIELD(idx)							\
	{"idle_state" #idx, idle_state_labels[idx], "lpi" #idx, "%",		\
	 FIELD_SCOPE_CPU, FIELD_TYPE_DOUBLE, 2, FIELD_GROUP_IDLE,		\
	 FIELD_SERIES_IDLE_STATE_RESIDENCY, idx,				\
	 &show_idle_state[idx],						\
	 "Residency percentage of cpuidle state " #idx			\
	 " during the interval.",						\
	 "Requires cpuidle state " #idx " on the CPU; unavailable when the "	\
	 "state is missing, disabled, or its counter read fails.",		\
	 1,								\
	 .getter.get_double = get_cpu_idle_state##idx}

#define SYSTEM_DOUBLE_FIELD(id, label, json_label, unit_name, precision, group_mask, enabled_ptr, getter_fn, description, availability, common) \
	{ id, label, json_label, unit_name, FIELD_SCOPE_SYSTEM, FIELD_TYPE_DOUBLE, precision, \
	  group_mask, FIELD_SERIES_NONE, -1,				\
	  enabled_ptr, description, availability, common,			\
	  .getter.get_double = getter_fn }

#define CPU_INT_FIELD(id, label, json_label, unit_name, group_mask, enabled_ptr, getter_fn, description, availability, common) \
	{ id, label, json_label, unit_name, FIELD_SCOPE_CPU, FIELD_TYPE_INT, 0, \
	  group_mask, FIELD_SERIES_NONE, -1,				\
	  enabled_ptr, description, availability, common,			\
	  .getter.get_int = getter_fn }

#define CPU_DOUBLE_FIELD(id, label, json_label, unit_name, precision, group_mask, enabled_ptr, getter_fn, description, availability, common) \
	{ id, label, json_label, unit_name, FIELD_SCOPE_CPU, FIELD_TYPE_DOUBLE, precision, \
	  group_mask, FIELD_SERIES_NONE, -1,				\
	  enabled_ptr, description, availability, common,			\
	  .getter.get_double = getter_fn }

#define CPU_STRING_FIELD(id, label, json_label, unit_name, group_mask, enabled_ptr, getter_fn, description, availability, common) \
	{ id, label, json_label, unit_name, FIELD_SCOPE_CPU, FIELD_TYPE_STRING, 0, \
	  group_mask, FIELD_SERIES_NONE, -1,				\
	  enabled_ptr, description, availability, common,			\
	  .getter.get_string = getter_fn }

#define CPU_BOOL_FIELD(id, label, json_label, group_mask, enabled_ptr, getter_fn, description, availability, common) \
	{ id, label, json_label, "", FIELD_SCOPE_CPU, FIELD_TYPE_BOOL, 0, \
	  group_mask, FIELD_SERIES_NONE, -1,				\
	  enabled_ptr, description, availability, common,			\
	  .getter.get_int = getter_fn }

#define PACKAGE_DOUBLE_FIELD(id, label, json_label, unit_name, precision, group_mask, enabled_ptr, getter_fn, description, availability, common) \
	{ id, label, json_label, unit_name, FIELD_SCOPE_PACKAGE, FIELD_TYPE_DOUBLE, precision, \
	  group_mask, FIELD_SERIES_NONE, -1,				\
	  enabled_ptr, description, availability, common,			\
	  .getter.get_double = getter_fn }

#define PACKAGE_INT_FIELD(id, label, json_label, unit_name, group_mask, enabled_ptr, getter_fn, description, availability, common) \
	{ id, label, json_label, unit_name, FIELD_SCOPE_PACKAGE, FIELD_TYPE_INT, 0, \
	  group_mask, FIELD_SERIES_NONE, -1,				\
	  enabled_ptr, description, availability, common,			\
	  .getter.get_int = getter_fn }

/* ============================================================================
 * FIELD DESCRIPTOR TABLE
 * ============================================================================ */

struct field_desc all_fields[] = {
	/* Per-package fields (not common) */
	PACKAGE_INT_FIELD("pkg_id", "Pkg", "package", "", FIELD_GROUP_PACKAGE,
			  &show_package, get_pkg_package_id,
			  "Package ID of the aggregate row.", NULL, 0),
	PACKAGE_DOUBLE_FIELD("pkg_freq_mhz", "Freq", "freq", "MHz", 2, FIELD_GROUP_FREQ,
			 &show_freq, get_pkg_avg_mhz,
			 "Mean current frequency of valid tracked CPU samples in the package, in MHz (point samples, not an interval average).",
			 "Requires cpufreq and at least one valid current-frequency sample in the package.", 0),
	PACKAGE_DOUBLE_FIELD("pkg_busy_percent", "Busy%", "busy_percent", "%", 2, FIELD_GROUP_IDLE,
			 &show_idle, get_pkg_busy_percent,
			 "Mean busy percentage across valid tracked CPU samples in the package (100 minus package idle).", NULL, 0),
	PACKAGE_DOUBLE_FIELD("pkg_idle_percent", "Idle%", "idle_percent", "%", 2, FIELD_GROUP_IDLE,
			 &show_idle, get_pkg_idle_percent,
			 "Mean idle percentage across valid tracked CPU samples in the package.", NULL, 0),
	PACKAGE_DOUBLE_FIELD("pkg_iowait_percent", "IOWait%", "iowait_percent", "%", 2, FIELD_GROUP_IDLE,
			 &show_iowait, get_pkg_iowait_percent,
			 "Mean iowait percentage across valid tracked CPU samples in the package.", NULL, 0),
	PACKAGE_INT_FIELD("pkg_cpu_count", "CPUs", "cpu_count", "count", FIELD_GROUP_PACKAGE,
		      &show_package, get_pkg_cpu_count,
		      "Number of tracked CPUs in the package.", NULL, 0),

	/* Common system-wide fields (SUM row) */
	SYSTEM_DOUBLE_FIELD("summary_freq_mhz", "Freq", "freq", "MHz", 2, FIELD_GROUP_FREQ,
			    &show_freq, get_summary_avg_mhz,
			    "Mean current frequency of valid selected CPU samples, in MHz (point samples, not an interval average).",
			    "Requires cpufreq and at least one valid current-frequency sample.", 1),
	SYSTEM_DOUBLE_FIELD("uncore_freq", "UncoreFreq", "uncore_freq", "MHz", 2, FIELD_GROUP_FREQ,
			    &show_freq, get_summary_uncore_freq_mhz,
			    "Uncore frequency from the matching devfreq device, in MHz (summary only; current point sample).",
			    "Requires a unique matching /sys/class/devfreq device with a readable cur_freq.", 1),
	SYSTEM_DOUBLE_FIELD("busy_percent", "Busy%", "busy_percent", "%", 2, FIELD_GROUP_IDLE,
			    &show_idle, get_summary_busy_percent,
			    "Mean busy percentage across valid selected CPU samples (100 minus idle).", NULL, 1),
	SYSTEM_DOUBLE_FIELD("ipc", "IPC", "ipc", "instructions/cycle", 2, FIELD_GROUP_IPC,
			    &show_ipc, get_summary_ipc,
			    "Instructions per cycle for the interval (aggregate instructions divided by cycles).",
			    "Requires active perf-backed cycles and instructions events with valid data from every selected CPU and nonzero cycles.", 1),
	SYSTEM_DOUBLE_FIELD("power_mw", "Power", "power", "mW", 2, FIELD_GROUP_POWER,
			    &show_power, get_summary_power_mw,
			    "Package power averaged from the interval endpoints, in milliwatts.",
			    "Requires exactly one matching power_meter/power1_average sensor.", 1),
	TEMP_VDIE_FIELD(0),
	TEMP_VDIE_FIELD(1),
	TEMP_VDIE_FIELD(2),
	TEMP_VDIE_FIELD(3),
	SUMMARY_IDLE_FIELD(0),
	SUMMARY_IDLE_FIELD(1),
	SUMMARY_IDLE_FIELD(2),
	SUMMARY_IDLE_FIELD(3),
	SUMMARY_IDLE_FIELD(4),
	SUMMARY_IDLE_FIELD(5),
	SUMMARY_IDLE_FIELD(6),
	SUMMARY_IDLE_FIELD(7),

	/* Uncommon system-wide fields */
	SYSTEM_DOUBLE_FIELD("idle_percent", "Idle%", "idle_percent", "%", 2, FIELD_GROUP_IDLE,
			    &show_idle, get_summary_idle_percent,
			    "Mean idle percentage across valid selected CPU samples; procstat idle includes iowait, while schedstat derives idle from task runtime.",
			    NULL, 0),
	SYSTEM_DOUBLE_FIELD("iowait_percent", "IOWait%", "iowait_percent", "%", 2, FIELD_GROUP_IDLE,
			    &show_iowait, get_summary_iowait_percent,
			    "Mean iowait percentage across valid selected CPU samples from /proc/stat.", NULL, 0),
	SYSTEM_DOUBLE_FIELD("total_busy_percent", "TotlBusy%", "total_busy_percent", "%", 2, FIELD_GROUP_IDLE,
			    &show_idle, get_summary_total_busy_percent,
			    "Sum of per-CPU Busy% across valid selected CPUs (software statistic; range 0..100*Nvalid).",
			    "Requires valid per-CPU Busy/Idle samples from at least one selected CPU; invalid CPUs are excluded.", 0),
	SYSTEM_DOUBLE_FIELD("any_busy_min_percent", "AnyBusyMin%", "any_busy_min_percent", "%", 2, FIELD_GROUP_IDLE,
			    &show_idle, get_summary_any_busy_min_percent,
			    "Lower bound on at-least-one-busy across valid selected CPUs: maximum per-CPU Busy% (software statistic, not a hardware Any%C0 counter).",
			    "Requires valid per-CPU Busy/Idle samples from at least one selected CPU; invalid CPUs are excluded.", 0),
	SYSTEM_DOUBLE_FIELD("any_busy_max_percent", "AnyBusyMax%", "any_busy_max_percent", "%", 2, FIELD_GROUP_IDLE,
			    &show_idle, get_summary_any_busy_max_percent,
			    "Upper bound on at-least-one-busy across valid selected CPUs: min(100, TotlBusy%) (software statistic, not a hardware Any%C0 counter).",
			    "Requires valid per-CPU Busy/Idle samples from at least one selected CPU; invalid CPUs are excluded.", 0),
	SYSTEM_DOUBLE_FIELD("energy_joules", "Energy", "energy", "J", 2, FIELD_GROUP_ENERGY,
			    &show_energy, get_summary_energy_joules,
			    "Energy for the interval in joules, derived from average power and measured interval duration.",
			    "Requires valid power readings at both interval endpoints; unavailable when power is unavailable or the interval is zero-length.", 0),
	SYSTEM_DOUBLE_FIELD("mem_bw", "MemBW", "mem_bw", "MiB/s", 2, FIELD_GROUP_MEMBW,
			    &show_membw, get_summary_mem_bw,
			    "Memory read bandwidth in MiB/s from the memory bandwidth counter.",
			    "Requires exactly one matching /sys/class/memory/mem*/mem_bytes_read source and valid consecutive counter samples.", 0),
	SYSTEM_DOUBLE_FIELD("ctx_switches", "CtxSw", "ctx_switches", "count/interval", 0, FIELD_GROUP_SYSSTAT,
			    &show_sysstat, get_summary_ctx_switches,
			    "Context switches during the interval (delta of /proc/stat ctxt).", NULL, 0),
	SYSTEM_DOUBLE_FIELD("interrupts", "IRQs", "interrupts", "count/interval", 0, FIELD_GROUP_SYSSTAT,
			    &show_sysstat, get_summary_interrupts,
			    "Interrupts serviced during the interval (delta of /proc/stat intr).", NULL, 0),
	SYSTEM_DOUBLE_FIELD("soft_interrupts", "SoftIRQs", "soft_interrupts", "count/interval", 0, FIELD_GROUP_SYSSTAT,
			    &show_sysstat, get_summary_soft_interrupts,
			    "Soft interrupts serviced during the interval (delta of /proc/stat softirq).", NULL, 0),

	/* Common per-CPU fields */
	CPU_INT_FIELD("package", "Pkg", "package", "", FIELD_GROUP_PACKAGE,
		      &show_package, get_cpu_package,
		      "Package ID of the CPU.", NULL, 1),
	CPU_INT_FIELD("core", "Core", "core", "", FIELD_GROUP_CORE,
		      &show_core, get_cpu_core,
		      "Core ID of the CPU.", NULL, 1),
	CPU_INT_FIELD("numa_node", "Node", "node", "", FIELD_GROUP_NUMA,
		      &show_numa, get_cpu_numa_node,
		      "NUMA node ID of the CPU.", NULL, 1),
	CPU_DOUBLE_FIELD("freq_mhz", "Freq", "freq", "MHz", 2, FIELD_GROUP_FREQ,
			 &show_freq, get_cpu_freq_mhz,
			 "Current CPU frequency in MHz from cpufreq (cpuinfo_cur_freq point sample).",
			 "Requires cpufreq and a valid cpuinfo_cur_freq sample.", 1),
	CPU_DOUBLE_FIELD("min_freq_mhz", "Min", "min", "MHz", 2, FIELD_GROUP_FREQ_CONFIG,
			 &show_freq_config, get_cpu_min_freq_mhz,
			 "Configured minimum CPU frequency in MHz (scaling_min_freq).",
			 "Requires cpufreq scaling_min_freq.", 1),
	CPU_DOUBLE_FIELD("max_freq_mhz", "Max", "max", "MHz", 2, FIELD_GROUP_FREQ_CONFIG,
			 &show_freq_config, get_cpu_max_freq_mhz,
			 "Configured maximum CPU frequency in MHz (scaling_max_freq).",
			 "Requires cpufreq scaling_max_freq.", 1),
	CPU_STRING_FIELD("governor", "Governor", "governor", "", FIELD_GROUP_FREQ_CONFIG,
			 &show_freq_config, get_cpu_governor,
			 "Active cpufreq governor name for the CPU.",
			 "Requires cpufreq scaling_governor.", 1),
	CPU_BOOL_FIELD("boost", "Boost", "boost", FIELD_GROUP_FREQ_CONFIG,
			 &show_freq_config, get_cpu_boost,
			 "Whether cpufreq boost is enabled for the CPU (1 = enabled, 0 = disabled).",
			 "Requires a readable per-CPU or global cpufreq boost file.", 1),
	CPU_DOUBLE_FIELD("cpu_busy_percent", "Busy%", "busy_percent", "%", 2, FIELD_GROUP_IDLE,
			 &show_idle, get_cpu_busy_percent,
			 "Busy percentage of the CPU during the interval (100 minus idle).", NULL, 1),
	CPU_DOUBLE_FIELD("cpu_ipc", "IPC", "ipc", "instructions/cycle", 2, FIELD_GROUP_IPC,
			 &show_ipc, get_cpu_ipc,
			 "Instructions per cycle for the CPU during the interval (instructions divided by cycles).",
			 "Requires active perf-backed cycles and instructions events for the CPU with valid data and nonzero cycles.", 1),
	CPU_IDLE_FIELD(0),
	CPU_IDLE_FIELD(1),
	CPU_IDLE_FIELD(2),
	CPU_IDLE_FIELD(3),
	CPU_IDLE_FIELD(4),
	CPU_IDLE_FIELD(5),
	CPU_IDLE_FIELD(6),
	CPU_IDLE_FIELD(7),

	/* Uncommon per-CPU fields */
	CPU_IDLE_USAGE_FIELD(0),
	CPU_IDLE_USAGE_FIELD(1),
	CPU_IDLE_USAGE_FIELD(2),
	CPU_IDLE_USAGE_FIELD(3),
	CPU_IDLE_USAGE_FIELD(4),
	CPU_IDLE_USAGE_FIELD(5),
	CPU_IDLE_USAGE_FIELD(6),
	CPU_IDLE_USAGE_FIELD(7),
	CPU_DOUBLE_FIELD("cpu_idle_percent", "Idle%", "idle_percent", "%", 2, FIELD_GROUP_IDLE,
			 &show_idle, get_cpu_idle_percent,
			 "Idle percentage of the CPU during the interval; procstat idle includes iowait, while schedstat derives idle from task runtime.",
			 NULL, 0),
	CPU_DOUBLE_FIELD("cpu_iowait_percent", "IOWait%", "iowait_percent", "%", 2, FIELD_GROUP_IDLE,
			 &show_iowait, get_cpu_iowait_percent,
			 "Iowait percentage of the CPU during the interval from /proc/stat.", NULL, 0),
	CPU_DOUBLE_FIELD("cpu_irq", "IRQ", "irq", "count/interval", 0, FIELD_GROUP_SYSSTAT,
			 &show_sysstat, get_cpu_irq,
			 "Per-CPU interrupt count during the interval, summed from complete per-CPU rows of /proc/interrupts.",
			 "Requires readable /proc/interrupts with complete per-CPU count rows for the CPU and valid consecutive samples; unavailable when the source is missing or counters reset.",
			 0),
};
#define NUM_FIELDS (int)(sizeof(all_fields) / sizeof(all_fields[0]))
_Static_assert(NUM_FIELDS <= 64,
	       "NUM_FIELDS exceeds uint64_t bitmask capacity");

/*
 * Field override bitmasks.
 *
 * field_show_mask: bit set -> explicitly show this field
 * field_hide_mask: bit set -> explicitly hide this field
 * both clear: inherit from group flag (show_* variable)
 *
 * If any show bit is set, whitelist semantics apply: only fields with
 * their show bit set are visible.
 */
static uint64_t field_show_mask;
static uint64_t field_hide_mask;
static int cpu_row_hide_override;
static int package_row_hide_override;

#undef SUMMARY_IDLE_FIELD
#undef TEMP_VDIE_FIELD
#undef CPU_IDLE_USAGE_FIELD
#undef CPU_IDLE_FIELD
#undef SYSTEM_DOUBLE_FIELD
#undef CPU_INT_FIELD
#undef CPU_DOUBLE_FIELD
#undef CPU_STRING_FIELD
#undef CPU_BOOL_FIELD
#undef PACKAGE_DOUBLE_FIELD
#undef PACKAGE_INT_FIELD

static int field_is_effectively_enabled(int field_index)
{
	const struct field_desc *field;

	if (field_index < 0 || field_index >= NUM_FIELDS)
		return 0;

	field = &all_fields[field_index];

	if ((field->group_mask & FIELD_GROUP_IPC) && !ipc_field_availability)
		return 0;

	/*
	 * Uncore frequency is part of the frequency group, but it should only
	 * take a default column slot when the platform actually exposes a usable
	 * devfreq-backed uncore source.
	 */
	if (field->id && strcmp(field->id, "uncore_freq") == 0 &&
	    !has_uncore_freq_support())
		return 0;

	if (field_series_is_idle_state(field->series) &&
	    !*field->enabled_ptr)
		return 0;

	/*
	 * Summary temperature availability is orthogonal to selection. The group
	 * flag (or an exact-field override) decides whether the user selected the
	 * field; the discovered sensor-slot mask decides whether it can exist on
	 * this platform. Keeping those decisions separate prevents a runtime
	 * visibility refresh from erasing an explicit `-s TempN` request.
	 */
	if (field->series == FIELD_SERIES_SUMMARY_TEMP &&
	    (field->series_index < 0 || field->series_index >= 4 ||
	     !(get_temp_slot_mask() & (1U << field->series_index))))
		return 0;

	if (field_hide_mask & (1ULL << field_index))
		return 0;
	if (field_show_mask & (1ULL << field_index))
		return 1;
	if (field_show_mask)
		return 0;  /* whitelist: only explicitly shown fields */
	if (field->series == FIELD_SERIES_IDLE_STATE_RESIDENCY)
		return show_idle && *field->enabled_ptr;
	if (field->series == FIELD_SERIES_IDLE_STATE_USAGE)
		return show_idle_usage && *field->enabled_ptr;
	return *field->enabled_ptr;
}

void clear_field_overrides(void)
{
	field_show_mask = 0;
	field_hide_mask = 0;
}

void set_field_override_by_index(int field_index, int enable, int whitelist)
{
	uint64_t bit;

	if (field_index < 0 || field_index >= NUM_FIELDS)
		return;

	bit = 1ULL << field_index;
	if (enable) {
		if (whitelist || field_show_mask)
			field_show_mask |= bit;
		field_hide_mask &= ~bit;
	} else {
		field_hide_mask |= bit;
		field_show_mask &= ~bit;
	}
}

int field_is_hidden_by_override(int field_index)
{
	if (field_index < 0 || field_index >= NUM_FIELDS)
		return 0;

	return (field_hide_mask & (1ULL << field_index)) != 0;
}

void clear_row_hide_overrides(void)
{
	cpu_row_hide_override = 0;
	package_row_hide_override = 0;
}

void set_cpu_row_hide_override(int hidden)
{
	cpu_row_hide_override = !!hidden;
}

int cpu_row_hide_override_active(void)
{
	return cpu_row_hide_override;
}

void set_package_row_hide_override(int hidden)
{
	package_row_hide_override = !!hidden;
}

int package_row_hide_override_active(void)
{
	return package_row_hide_override;
}

void set_ipc_field_availability(int available)
{
	ipc_field_availability = !!available;
}

/*
 * Add the fields flagged common for the requested scopes, plus energy when
 * -J requested it in a common view. Existing show selections and explicit
 * hide overrides are preserved so CLI order semantics stay intact.
 */
void select_common_fields(unsigned int scopes, int include_energy)
{
	uint64_t common = 0;

	for (int i = 0; i < NUM_FIELDS; i++) {
		const struct field_desc *field = &all_fields[i];
		uint64_t bit = 1ULL << i;

		if (field->common &&
		    (scopes & FIELD_SCOPE_MASK(field->scope)))
			common |= bit;
		else if (include_energy &&
			 (field->group_mask & FIELD_GROUP_ENERGY))
			common |= bit;
	}

	field_show_mask = (field_show_mask | common) & ~field_hide_mask;
	set_idle_state_columns_visible(MAX_VISIBLE_IDLE_STATES);
}

/*
 * Get field descriptor by ID
 */
struct field_desc *get_field_desc(const char *field_id)
{
	for (int i = 0; i < NUM_FIELDS; i++) {
		if (strcmp(all_fields[i].id, field_id) == 0)
			return &all_fields[i];
	}
	return NULL;
}

/*
 * Get all fields
 */
struct field_desc *get_all_fields(void)
{
	return all_fields;
}

int get_field_count(void)
{
	return NUM_FIELDS;
}

/*
 * Check if any fields of a given scope are enabled
 */
int any_fields_enabled(enum field_scope scope)
{
	for (int i = 0; i < NUM_FIELDS; i++) {
		if (all_fields[i].scope == scope && field_is_effectively_enabled(i))
			return 1;
	}
	return 0;
}

/*
 * Get enabled fields for a scope
 */
void get_enabled_fields(enum field_scope scope, struct field_desc **fields, int *count)
{
	*count = 0;
	for (int i = 0; i < NUM_FIELDS; i++) {
		if (all_fields[i].scope == scope && field_is_effectively_enabled(i)) {
			fields[(*count)++] = &all_fields[i];
		}
	}
}

unsigned int get_enabled_series_mask(enum field_scope scope,
				     enum field_series series)
{
	unsigned int mask = 0;

	for (int i = 0; i < NUM_FIELDS; i++) {
		if (all_fields[i].scope != scope || all_fields[i].series != series ||
		    all_fields[i].series_index < 0 ||
		    all_fields[i].series_index >= 32 ||
		    !field_is_effectively_enabled(i))
			continue;
		mask |= 1U << all_fields[i].series_index;
	}

	return mask;
}

unsigned int get_requested_series_mask(enum field_scope scope,
				       enum field_series series)
{
	unsigned int mask = 0;

	if (!field_series_is_idle_state(series))
		return 0;
	for (int i = 0; i < NUM_FIELDS; i++) {
		const struct field_desc *field = &all_fields[i];
		uint64_t bit = 1ULL << i;
		unsigned int state_bit;
		int inherited;

		if (field->scope != scope || field->series != series ||
		    field->series_index < 0 || field->series_index >= 8)
			continue;
		state_bit = 1U << field->series_index;
		if (field_hide_mask & bit)
			continue;
		inherited = series == FIELD_SERIES_IDLE_STATE_USAGE ?
			show_idle_usage : show_idle;
		if ((field_show_mask & bit) || (!field_show_mask && inherited))
			mask |= state_bit;
	}
	return mask;
}

int field_is_scope_identity(const struct field_desc *field)
{
	return field && field->scope == FIELD_SCOPE_PACKAGE && field->id &&
	       strcmp(field->id, "pkg_id") == 0;
}

/* ============================================================================
 * COLUMN ENABLE/DISABLE API
 * ============================================================================ */

/*
 * Update idle state visibility based on actual state count.
 * Call this after cpuidle is initialized to show only existing states.
 */
void update_idle_state_visibility(void)
{
	int state_count = get_global_idle_state_count();

	/* If cpuidle is not enabled/available, hide per-state residency columns entirely. */
	if (!is_cpuidle_enabled() || state_count <= 0) {
		clear_idle_state_columns();
		set_default_idle_state_labels();
		return;
	}

	for (int i = 0; i < ARRAY_SIZE(show_idle_state); i++) {
		const char *name = get_idle_state_name(i);
		int available = (i < state_count);

		if (name && *name) {
			snprintf(idle_state_labels[i], sizeof(idle_state_labels[i]), "%s", name);
		} else {
			snprintf(idle_state_labels[i], sizeof(idle_state_labels[i]), "LPI-%d", i);
		}
		snprintf(idle_state_usage_labels[i],
			 sizeof(idle_state_usage_labels[i]), "%.*s_usage",
			 (int)(sizeof(idle_state_usage_labels[i]) -
			       sizeof("_usage")),
			 idle_state_labels[i]);

		show_idle_state[i] = available;
		show_summary_idle_state[i] = available;
	}
}

void enable_cpu(int e)    { show_cpu    = e; }
void enable_freq(int e)   { show_freq   = e; }
void enable_freq_config(int e) { show_freq_config = e; }
void enable_idle(int e)
{
	show_idle = e;
	update_idle_state_visibility();
}
void enable_idle_usage(int e) { show_idle_usage = e; }
void enable_iowait(int e) { show_iowait = e; }
void enable_power(int e)  { show_power  = e; }
void enable_temp(int e)   { show_temp   = e; }
void enable_pmu(int e)    { show_pmu    = e; }
void enable_sysstat(int e){ show_sysstat = e; }
void enable_membw(int e)  { show_membw  = e; }
void enable_numa(int e)   { show_numa   = e; }
void enable_package(int e)
{
	show_package = e;
	set_section_package_output(e);
}
void enable_core(int e)   { show_core   = e; }
void enable_ipc(int e)    { show_ipc    = e; }
void enable_energy(int e) { show_energy = e; }

static int summary_temp_label_in_use(int index, const char *label)
{
	for (int i = 0; i < index; i++) {
		if (strcmp(summary_temp_labels[i], label) == 0)
			return 1;
	}
	return 0;
}

static void update_summary_temp_label(int index)
{
	char candidate[32];
	char unique[32];
	const char *label = get_temp_sensor_label(index);
	size_t out = 0;
	int suffix = 1;

	if (!label || !*label) {
		snprintf(candidate, sizeof(candidate), "Temp%d", index);
	} else {
		for (const unsigned char *p = (const unsigned char *)label;
		     *p && out + 1 < sizeof(candidate); p++) {
			unsigned char c = *p;

			if (c < 0x20 || c == 0x7f || c == ' ' || c == '\t')
				c = '_';
			candidate[out++] = (char)c;
		}
		candidate[out] = '\0';
		if (!out)
			snprintf(candidate, sizeof(candidate), "Temp%d", index);
	}

	snprintf(unique, sizeof(unique), "%s", candidate);
	while (summary_temp_label_in_use(index, unique)) {
		suffix++;
		snprintf(unique, sizeof(unique), "%.*s#%d",
			 (int)sizeof(unique) - 14, candidate, suffix);
	}
	snprintf(summary_temp_labels[index],
		 sizeof(summary_temp_labels[index]), "%s", unique);
}

void update_temp_field_visibility(void)
{
	for (int i = 0; i < ARRAY_SIZE(summary_temp_labels); i++)
		update_summary_temp_label(i);
	/* Availability is evaluated lazily by field_is_effectively_enabled(). */
}

static void set_all_show_flags(int val)
{
	show_cpu    = val;
	show_freq   = val;
	show_freq_config = 0;
	show_idle   = val;
	show_idle_usage = 0;
	show_iowait = 0;
	show_power  = val;
	show_temp   = val;
	show_pmu    = 0;
	show_sysstat= 0;
	show_membw  = 0;
	show_package= 0;
	show_core   = 0;
	show_numa   = 0;
	show_ipc    = val;
	show_energy = 0;
	ipc_field_availability = 1;
}

void reset_columns(void)
{
	set_all_show_flags(1);
	/* Default to SUM common columns; retain package identity for CPU rows. */
	show_cpu = 0;
	show_package = 1;
	set_section_package_output(0);
	update_temp_field_visibility();
	clear_field_overrides();
	clear_row_hide_overrides();
	select_common_fields(FIELD_SCOPE_MASK(FIELD_SCOPE_SYSTEM), 0);
}

void clear_columns(void)
{
	set_all_show_flags(0);
	set_section_package_output(0);
	update_temp_field_visibility();
	clear_field_overrides();
	clear_row_hide_overrides();
	clear_idle_state_columns();
}

/* ============================================================================
 * FIELD VALUE FORMATTING
 * ============================================================================ */

void format_field_value(const struct field_desc *field,
			const struct interval_record *rec,
			int row_idx,
			const char *nan_str,
			char *buf, size_t buf_size)
{
	if (!buf || buf_size == 0)
		return;

	switch (field->type) {
	case FIELD_TYPE_DOUBLE: {
		double val = field->getter.get_double(rec, row_idx);
		if (!isfinite(val))
			snprintf(buf, buf_size, "%s", nan_str ? nan_str : "");
		else
			snprintf(buf, buf_size, "%.*f", field->decimals, val);
		break;
	}
	case FIELD_TYPE_INT:
		snprintf(buf, buf_size, "%d", field->getter.get_int(rec, row_idx));
		break;
	case FIELD_TYPE_STRING: {
		const char *val = field->getter.get_string(rec, row_idx);
		snprintf(buf, buf_size, "%s",
			 val ? val : (nan_str ? nan_str : ""));
		break;
	}
	case FIELD_TYPE_BOOL: {
		int val = field->getter.get_int(rec, row_idx);

		if (val < 0)
			snprintf(buf, buf_size, "%s", nan_str ? nan_str : "");
		else
			snprintf(buf, buf_size, "%d", !!val);
		break;
	}
	default:
		buf[0] = '\0';
		break;
	}
}
