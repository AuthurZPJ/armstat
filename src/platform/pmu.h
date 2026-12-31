/* SPDX-License-Identifier: GPL-2.0 */
/*
 * ARM PMU event monitoring interface
 *
 * Provides functions for monitoring CPU performance monitoring unit (PMU)
 * events through Linux perf_event_open() syscall.
 */

#ifndef ARMSTAT_PMU_H
#define ARMSTAT_PMU_H

#include <stdint.h>
#include "collector.h"

struct pmu_event {
	const char *name;
	int type;
	unsigned long long config;
};

/* Runtime diagnostics default on; the setting survives init/rebuild/close. */
void set_pmu_diagnostics(int enable);
int pmu_diagnostics_enabled(void);

/* Initialize PMU events */
int init_pmu_events(const char *events);

/* Validate a comma-separated event list without opening perf fds. */
int validate_pmu_event_list(const char *events);

/* Resolve one built-in name or hexadecimal raw event without opening perf. */
int resolve_pmu_event(const char *event, int *type,
			      unsigned long long *config);

/* Probe one event and report the probed CPU and open errno. */
int probe_pmu_event_detailed(const char *event, int *cpu_id, int *err_out);
/*
 * Probe an explicit event list as one open-only group on the first tracked
 * CPU. Scheduling is not checked; actual collection verifies that.
 */
int probe_pmu_events(const char *events, int *cpu_id, int *err_out,
		     int *event_count);

/* Print built-in PMU event names. */
void list_builtin_pmu_events(void);
int get_builtin_pmu_event_count(void);
const char *get_builtin_pmu_event_name(int index);
/* Built-in PMU event semantics and unit for --list and AI tooling. */
const char *get_builtin_pmu_event_description(int index);
const char *get_builtin_pmu_event_unit(int index);

/* Read PMU counters */
int read_all_pmu_counters(uint64_t (*values)[MAX_PMU_EVENTS],
			  unsigned char *valid, int max_cpus);

/* Scale one group interval exactly; invalid/overflow intervals clear totals. */
int pmu_accumulate_interval_counts(uint64_t *totals, const uint64_t *deltas,
				   int count, uint64_t time_enabled,
				   uint64_t time_running);

/*
 * Classify one measured group interval from its perf time deltas.
 *
 * PMU_GROUP_INTERVAL_NO_TIME means the group did not accumulate any enabled
 * time in this interval. PMU_GROUP_INTERVAL_UNSCHEDULED means enabled time
 * advanced while running time did not, so the group was opened but never
 * scheduled on that CPU.
 */
enum pmu_group_interval {
	PMU_GROUP_INTERVAL_NO_TIME = 0,
	PMU_GROUP_INTERVAL_RAN,
	PMU_GROUP_INTERVAL_UNSCHEDULED,
};

enum pmu_group_interval pmu_classify_group_interval(uint64_t enabled_delta,
						    uint64_t running_delta);

/* Rebuild PMU file descriptors after CPU hotplug */
int rebuild_pmu_events(void);

/* Check whether PMU counters are active */
int pmu_is_active(void);

/* Close PMU events */
void close_pmu_events(void);

/* Get number of PMU events */
int get_pmu_event_count(void);

/* Get PMU event name by index */
const char *get_pmu_event_name(int index);

#endif /* ARMSTAT_PMU_H */
