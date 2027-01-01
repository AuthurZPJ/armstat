/* SPDX-License-Identifier: GPL-2.0 */
/*
 * formatter.h - Output formatting layer
 *
 * RESPONSIBLE FOR:
 *   - Text/JSON/NDJSON/CSV output formatting
 *   - Header printing
 *   - Row formatting
 *
 * NOT RESPONSIBLE FOR:
 *   - Reading sysfs/proc
 *   - Calculating statistics
 */

#ifndef ARMSTAT_FORMATTER_H
#define ARMSTAT_FORMATTER_H

#include <time.h>

#include "columns.h"
#include "collector.h"
#include "aggregator.h"
#include "cpufreq.h"

/* Output format types */
#define FORMAT_TEXT  0
#define FORMAT_JSON  1
#define FORMAT_CSV   2
#define FORMAT_NDJSON 3

/*
 * CPU row data - per-CPU intermediate model
 *
 * interval_record owns every per-interval dynamic value here; serializers read
 * them directly instead of chasing raw/stats pointers. Static identity fields
 * (package/core/NUMA node) are still looked up lazily at output time from the
 * topology caches via the tracked CPU id.
 */
struct cpu_row {
	/* Index in the collector's tracked-CPU arrays, not a Linux CPU ID. */
	int tracked_idx;

	/* Owned per-interval frequency snapshot (cur/min/max, governor, boost) */
	struct cpu_freq_info freq;

	double idle_percent;
	double iowait_percent;
	double busy_percent;
	double ipc;                /* NAN when unavailable */
	double irq;                /* NAN when unavailable */

	/* Display-adjusted per-idle-state residency (NAN when column hidden) */
	double idle_state_pct[MAX_VISIBLE_IDLE_STATES];
	double idle_state_usage[MAX_VISIBLE_IDLE_STATES];

	/* Owned per-CPU PMU counters */
	unsigned long long pmu[MAX_PMU_EVENTS];
	int pmu_valid;
};

/*
 * Summary data - system-wide aggregated statistics
 */
struct summary_data {
	/* Frequency */
	double avg_mhz;
	double uncore_freq_mhz;
	double busy_percent;
	double idle_percent;
	double iowait_percent;
	double total_busy_percent;
	double any_busy_min_percent;
	double any_busy_max_percent;

	/* Power/Energy */
	double power_mw;
	double energy_joules;

	/* Memory bandwidth */
	double mem_bw;

	/* Sysstat */
	double ctx_switches;
	double interrupts;
	double soft_interrupts;

	/* PMU events (aggregated in summary mode) */
	unsigned long long pmu[MAX_PMU_EVENTS];
	int pmu_valid;

	/* IPC */
	double ipc;
};

/*
 * Interval record - unified intermediate model
 * Built from sys_snapshot + interval_stats, consumed by serializers
 *
 * The record owns all selected per-interval values (CPU rows, package rows,
 * summary idle-state residency, NUMA temps) so serializers never dereference
 * the raw snapshot or interval stats after build. Unselected row scopes are
 * not materialized. Static identity fields (package, core, numa_node) are
 * looked up at output time via the topology caches.
 */
struct interval_record {
	unsigned long long interval;
	time_t timestamp;
	unsigned long long timestamp_ns;
	unsigned long long duration_us; /* Measured monotonic interval duration */

	/* PMU event count - global, used for column alignment in text/CSV */
	int pmu_event_count;

	/* Summary (system-wide) data */
	struct summary_data summary;

	/* Owned summary-scope values not part of summary_data */
	double summary_idle_state_pct[MAX_VISIBLE_IDLE_STATES];
	int temps[16];                /* milli-C per temperature sensor slot */
	int temp_count;
	unsigned int temp_valid_mask;

	/* Owned per-package aggregation rows */
	int package_count;
	struct package_row packages[MAX_PACKAGES];

	/* Per-CPU rows (tracked sampling set, dynamic allocation) */
	struct cpu_row *cpu_rows;
	int cpu_row_count;

	/* Flag: cpu_rows is a temp allocation (not from pool) */
	int cpu_rows_is_temp;
};

/*
 * Build interval_record from raw data
 */
struct interval_record *build_interval_record(
	const struct sys_snapshot *raw,
	const struct interval_stats *stats,
	unsigned long long iteration);

/*
 * Free interval_record
 */
void free_interval_record(struct interval_record *rec);

/*
 * Get the real Linux CPU ID for a row in the record.
 * Hides the tracked_idx → cpu_id translation from the serializers.
 * Returns -1 if rec is NULL or row_idx is out of bounds.
 */
int get_cpu_row_id(const struct interval_record *rec, int row_idx);

/*
 * Text serializer
 */
void serialize_text(const struct interval_record *rec);

/* JSON stream serializer. Call close_machine_json() when the stream ends. */
void serialize_json(const struct interval_record *rec);

/* One complete JSON object followed by a newline; no stream wrapper. */
void serialize_ndjson(const struct interval_record *rec);

/*
 * CSV serializer
 */
/* Returns -1 before writing a row if the CSV column layout has changed. */
int serialize_csv(const struct interval_record *rec);

/*
 * Setup memory pool for interval_record
 * Called by main to pre-allocate the CPU rows the selected mode can emit.
 * Returns 0 on success or -1 without replacing an existing pool on failure.
 */
int setup_formatter_pool(int max_cpus);

/*
 * Text serializer configuration
 */
#define TEXT_HEADER_AUTO (-1)
/* Suppress all text presentation; the CLI banner-only -q does not use this. */
void set_text_quiet(int quiet);
/* TEXT_HEADER_AUTO uses terminal geometry; nonnegative values count samples. */
void set_text_header_interval(int interval);

/* CPU list filtering now lives in cpu_inventory; see cpu_inventory.h */

/*
 * Cleanup formatter pool
 */
void cleanup_formatter_pool(void);
void cleanup_text_values(void);

/*
 * Close the JSON output array (must be called once when JSON mode ends)
 */
void close_machine_json(void);

/* Reset JSON/CSV stream state before starting an independent output stream. */
void reset_machine_state(void);

#endif /* ARMSTAT_FORMATTER_H */
