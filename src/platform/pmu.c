/* SPDX-License-Identifier: GPL-2.0 */
/*
 * ARM PMU event monitoring via perf_event_open
 *
 * The implementation intentionally follows the turbostat model more closely:
 *   - counters are opened per tracked CPU, not hard-coded to CPU0
 *   - raw readings are collected per CPU and aggregated later by aggregator.c
 *   - summary values are derived from the tracked CPU set instead of being
 *     treated as "CPU0 pretending to be system-wide"
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/ioctl.h>
#include <sys/syscall.h>
#include <errno.h>
#include <limits.h>
#include <ctype.h>
#include <sys/resource.h>
#include <fcntl.h>

#include "pmu.h"
#include "cpu_inventory.h"
#include "diagnostics.h"

/*
 * Minimal perf_event UAPI subset needed by armstat.
 *
 * We intentionally keep a local, layout-compatible prefix of
 * struct perf_event_attr here instead of including the kernel tree's
 * <linux/perf_event.h>. The tool is built inside the Linux source tree, and
 * pulling the in-tree UAPI header from userland can drag in arch-specific
 * asm headers that do not exist on the build host. The first 64 bytes below
 * match PERF_ATTR_SIZE_VER0, which is sufficient for type/config/read_format
 * and the flags armstat needs.
 */

#define PERF_TYPE_HARDWARE	0
#define PERF_TYPE_RAW		4

#define PERF_COUNT_HW_CPU_CYCLES		0
#define PERF_COUNT_HW_INSTRUCTIONS		1
#define PERF_COUNT_HW_CACHE_REFERENCES		2
#define PERF_COUNT_HW_CACHE_MISSES		3
#define PERF_COUNT_HW_BRANCH_INSTRUCTIONS	4
#define PERF_COUNT_HW_BRANCH_MISSES		5

#define PERF_EVENT_IOC_ENABLE		0x2400
#define PERF_EVENT_IOC_RESET		0x2403
#define PERF_IOC_FLAG_GROUP		1

#define PERF_FORMAT_TOTAL_TIME_ENABLED	(1ULL << 0)
#define PERF_FORMAT_TOTAL_TIME_RUNNING	(1ULL << 1)
#define PERF_FORMAT_GROUP		(1ULL << 3)

#define PERF_ATTR_FLAG_DISABLED		(1ULL << 0)
#define PERF_ATTR_FLAG_EXCLUDE_KERNEL	(1ULL << 5)
#define PERF_ATTR_FLAG_EXCLUDE_HV	(1ULL << 6)

#define PERF_ATTR_SIZE_VER0		64

struct perf_event_attr {
	uint32_t type;
	uint32_t size;
	uint64_t config;
	uint64_t sample_period;
	uint64_t sample_type;
	uint64_t read_format;
	uint64_t flags;
	uint32_t wakeup_events;
	uint32_t bp_type;
	uint64_t config1;
};

/* Armv8 architectural PMUv3 event codes (Linux arm_pmuv3 definitions). */
#define ARMV8_PMU_L1I_CACHE_REFILL	0x01
#define ARMV8_PMU_L1D_CACHE_REFILL	0x03
#define ARMV8_PMU_L1D_CACHE		0x04
#define ARMV8_PMU_LD_RETIRED		0x06
#define ARMV8_PMU_ST_RETIRED		0x07
#define ARMV8_PMU_MEM_ACCESS		0x13
#define ARMV8_PMU_L1I_CACHE		0x14
#define ARMV8_PMU_L2D_CACHE		0x16
#define ARMV8_PMU_L2D_CACHE_REFILL	0x17
#define ARMV8_PMU_L3D_CACHE_REFILL	0x2A
#define ARMV8_PMU_L3D_CACHE		0x2B

/* perf_event_open syscall number */
#ifndef __NR_perf_event_open
#ifdef __aarch64__
#define __NR_perf_event_open 241
#else
#define __NR_perf_event_open 364
#endif
#endif

static struct pmu_event pmu_events[MAX_PMU_EVENTS];
static int pmu_event_count;
static int pmu_cpu_count;
static int pmu_fds[MAX_PRESENT_CPUS][MAX_PMU_EVENTS];
static uint64_t pmu_prev_raw[MAX_PRESENT_CPUS][MAX_PMU_EVENTS];
static uint64_t pmu_scaled_totals[MAX_PRESENT_CPUS][MAX_PMU_EVENTS];
static uint64_t pmu_prev_time_enabled[MAX_PRESENT_CPUS];
static uint64_t pmu_prev_time_running[MAX_PRESENT_CPUS];
static int pmu_has_baseline[MAX_PRESENT_CPUS];
static char *pmu_event_spec;
static int pmu_diagnostics = 1;
static int pmu_unscheduled_reported;
static unsigned int pmu_unscheduled_streak;
static int pmu_partial_unscheduled_reported;
static unsigned int pmu_partial_unscheduled_streak;

#define PMU_UNSCHEDULED_WARN_INTERVALS 2U

void set_pmu_diagnostics(int enable)
{
	pmu_diagnostics = !!enable;
}

int pmu_diagnostics_enabled(void)
{
	return pmu_diagnostics;
}

enum pmu_group_interval pmu_classify_group_interval(uint64_t enabled_delta,
						    uint64_t running_delta)
{
	if (enabled_delta == 0)
		return PMU_GROUP_INTERVAL_NO_TIME;
	if (running_delta == 0)
		return PMU_GROUP_INTERVAL_UNSCHEDULED;

	return PMU_GROUP_INTERVAL_RAN;
}

static char *trim_event_name(char *event)
{
	char *end;

	while (*event == ' ' || *event == '\t')
		event++;

	if (*event == '\0')
		return event;

	end = event + strlen(event) - 1;
	while (end > event && (*end == ' ' || *end == '\t')) {
		*end = '\0';
		end--;
	}

	return event;
}

static long perf_event_open(struct perf_event_attr *hw_event, pid_t pid,
			    int cpu, int group_fd, unsigned long flags)
{
#if defined(__linux__)
	return syscall(__NR_perf_event_open, hw_event, pid, cpu,
		       group_fd, flags);
#else
	(void)hw_event;
	(void)pid;
	(void)cpu;
	(void)group_fd;
	(void)flags;
	errno = ENOSYS;
	return -1;
#endif
}

static int perf_event_open_compat(struct perf_event_attr *attr, int cpu_id,
				  int group_fd)
{
	struct perf_event_attr local_attr;
	long fd;

	local_attr = *attr;
	fd = perf_event_open(&local_attr, -1, cpu_id, group_fd, 0);
	if (fd >= 0)
		goto opened;

	/*
	 * Older kernels reject unsupported perf_event_attr sizes with E2BIG and
	 * overwrite attr.size with the size they understand. Retry with that
	 * kernel-reported size so PMU monitoring still works on older ARM
	 * server kernels.
	 */
	if (errno == E2BIG && local_attr.size > 0 &&
	    local_attr.size < sizeof(local_attr)) {
		unsigned int kernel_size = local_attr.size;

		memset((char *)&local_attr + kernel_size, 0,
		       sizeof(local_attr) - kernel_size);
		local_attr.size = kernel_size;

		fd = perf_event_open(&local_attr, -1, cpu_id, group_fd, 0);
		if (fd >= 0)
			goto opened;
	}

	return -1;

opened:
	if (fcntl((int)fd, F_SETFD, FD_CLOEXEC) < 0) {
		int saved_errno = errno;

		close((int)fd);
		errno = saved_errno;
		return -1;
	}
	return (int)fd;
}

struct perf_group_read_data {
	uint64_t nr;
	uint64_t time_enabled;
	uint64_t time_running;
	uint64_t values[MAX_PMU_EVENTS];
};

/*
 * Built-in PMU event catalog.
 *
 * Each entry maps an armstat event name to a perf_event_attr type and config.
 * The table is searched linearly — it is small enough (< 20 entries) that a
 * hash or binary search would be over-engineering.
 */
static const struct pmu_event_catalog {
	const char *name;
	const char *description;
	const char *unit;
	int           type;
	unsigned long long config;
} pmu_catalog[] = {
	/* Hardware events */
	{ "cycles",
	  "CPU cycles counted during the interval (perf generic hardware event).",
	  "count/interval", PERF_TYPE_HARDWARE, PERF_COUNT_HW_CPU_CYCLES },
	{ "instructions",
	  "Instructions retired during the interval (perf generic hardware event).",
	  "count/interval", PERF_TYPE_HARDWARE, PERF_COUNT_HW_INSTRUCTIONS },
	{ "cache-references",
	  "Cache accesses counted during the interval (perf generic hardware event).",
	  "count/interval", PERF_TYPE_HARDWARE, PERF_COUNT_HW_CACHE_REFERENCES },
	{ "cache-misses",
	  "Cache misses counted during the interval (perf generic hardware event).",
	  "count/interval", PERF_TYPE_HARDWARE, PERF_COUNT_HW_CACHE_MISSES },
	{ "branches",
	  "Branch instructions retired during the interval (perf generic hardware event).",
	  "count/interval", PERF_TYPE_HARDWARE, PERF_COUNT_HW_BRANCH_INSTRUCTIONS },
	{ "branch-misses",
	  "Branch instructions mispredicted during the interval (perf generic hardware event).",
	  "count/interval", PERF_TYPE_HARDWARE, PERF_COUNT_HW_BRANCH_MISSES },
	/* ARMv8 raw events */
	{ "mem-access",
	  "Memory access operations during the interval (Armv8 PMU raw event 0x13).",
	  "count/interval", PERF_TYPE_RAW, ARMV8_PMU_MEM_ACCESS },
	{ "mem-read",
	  "Retired load instructions during the interval (Armv8 PMU raw event 0x06); not bytes.",
	  "count/interval", PERF_TYPE_RAW, ARMV8_PMU_LD_RETIRED },
	{ "mem-write",
	  "Retired store instructions during the interval (Armv8 PMU raw event 0x07); not bytes.",
	  "count/interval", PERF_TYPE_RAW, ARMV8_PMU_ST_RETIRED },
	{ "l1d-cache-refill",
	  "L1 data cache refills during the interval (Armv8 PMU raw event 0x03).",
	  "count/interval", PERF_TYPE_RAW, ARMV8_PMU_L1D_CACHE_REFILL },
	{ "l1d-cache",
	  "L1 data cache accesses during the interval (Armv8 PMU raw event 0x04).",
	  "count/interval", PERF_TYPE_RAW, ARMV8_PMU_L1D_CACHE },
	{ "l1i-cache-refill",
	  "L1 instruction cache refills during the interval (Armv8 PMU raw event 0x01).",
	  "count/interval", PERF_TYPE_RAW, ARMV8_PMU_L1I_CACHE_REFILL },
	{ "l1i-cache",
	  "L1 instruction cache accesses during the interval (Armv8 PMU raw event 0x14).",
	  "count/interval", PERF_TYPE_RAW, ARMV8_PMU_L1I_CACHE },
	{ "l2d-cache-refill",
	  "L2 data cache refills during the interval (Armv8 PMU raw event 0x17).",
	  "count/interval", PERF_TYPE_RAW, ARMV8_PMU_L2D_CACHE_REFILL },
	{ "l2d-cache",
	  "L2 data cache accesses during the interval (Armv8 PMU raw event 0x16).",
	  "count/interval", PERF_TYPE_RAW, ARMV8_PMU_L2D_CACHE },
	{ "l3d-cache-refill",
	  "L3 data cache refills during the interval (Armv8 PMU raw event 0x2A).",
	  "count/interval", PERF_TYPE_RAW, ARMV8_PMU_L3D_CACHE_REFILL },
	{ "l3d-cache",
	  "L3 data cache accesses during the interval (Armv8 PMU raw event 0x2B).",
	  "count/interval", PERF_TYPE_RAW, ARMV8_PMU_L3D_CACHE },
};
#define PMU_CATALOG_SIZE ((int)(sizeof(pmu_catalog) / sizeof(pmu_catalog[0])))

static int lookup_arm_event(const char *name, int *type,
			    unsigned long long *config)
{
	for (int i = 0; i < PMU_CATALOG_SIZE; i++) {
		if (strcmp(name, pmu_catalog[i].name) == 0) {
			if (type)
				*type = pmu_catalog[i].type;
			if (config)
				*config = pmu_catalog[i].config;
			return 0;
		}
	}
	return -1;
}

int resolve_pmu_event(const char *event, int *type,
			      unsigned long long *config)
{
	char *end = NULL;
	unsigned long long raw;

	if (!event || !config)
		return -1;

	if (lookup_arm_event(event, type, config) == 0)
		return 0;

	if (event[0] != '0' || (event[1] != 'x' && event[1] != 'X') ||
	    event[2] == '\0')
		return -1;
	for (const char *p = event + 2; *p; p++) {
		if (!isxdigit((unsigned char)*p))
			return -1;
	}

	errno = 0;
	raw = strtoull(event + 2, &end, 16);
	if (errno == ERANGE || end == event + 2 || *end != '\0')
		return -1;

	*config = raw;
	if (type)
		*type = PERF_TYPE_RAW;
	return 0;
}

static void clear_pmu_metadata(void)
{
	for (int i = 0; i < pmu_event_count; i++) {
		if (pmu_events[i].name) {
			free((void *)pmu_events[i].name);
			pmu_events[i].name = NULL;
		}
		pmu_events[i].type = 0;
		pmu_events[i].config = 0;
	}

	pmu_event_count = 0;
}

static int parse_pmu_event_list_internal(const char *events, int populate)
{
	char *event_list;
	char *event;
	char *seen_events[MAX_PMU_EVENTS];
	char *saveptr = NULL;
	int idx = 0;

	if (!events || !*events || list_has_empty_token(events, 1)) {
		diag_error("pmu.event_list_empty",
			   "pass at least one event name, for example cycles,instructions.",
			   "PMU event list must not be empty");
		return -1;
	}

	event_list = strdup(events);
	if (!event_list)
		return -1;

	if (populate)
		pmu_event_count = 0;

	event = strtok_r(event_list, ",", &saveptr);
	while (event) {
		int type;
		unsigned long long config;

		event = trim_event_name(event);
		if (*event == '\0') {
			diag_error("pmu.event_list_empty_token",
				   "remove empty entries from the comma-separated event list.",
				   "PMU event list contains an empty token");
			goto fail;
		}
		if (idx >= MAX_PMU_EVENTS) {
			char next[64];

			snprintf(next, sizeof(next),
				 "reduce the event list to at most %d events.",
				 MAX_PMU_EVENTS);
			diag_error("pmu.too_many_events", next,
				   "too many PMU events (maximum %d)",
				   MAX_PMU_EVENTS);
			goto fail;
		}
		if (resolve_pmu_event(event, &type, &config) < 0) {
			diag_error("pmu.unknown_event",
				   "run 'armstat --list' to see built-in PMU event names, or check the event name for typos.",
				   "unknown PMU event '%s'", event);
			goto fail;
		}
		for (int i = 0; i < idx; i++) {
			if (strcmp(seen_events[i], event) == 0) {
				diag_error("pmu.duplicate_event",
					   "remove the repeated event name.",
					   "duplicate PMU event '%s'", event);
				goto fail;
			}
		}
		seen_events[idx] = event;

		if (populate) {
			pmu_events[idx].name = strdup(event);
			if (!pmu_events[idx].name)
				goto fail;
			pmu_events[idx].type = type;
			pmu_events[idx].config = config;
			pmu_event_count = idx + 1;
		}

		idx++;
		event = strtok_r(NULL, ",", &saveptr);
	}

	free(event_list);
	if (idx <= 0) {
		diag_error("pmu.event_list_empty",
			   "pass at least one event name, for example cycles,instructions.",
			   "PMU event list must not be empty");
		if (populate)
			clear_pmu_metadata();
		return -1;
	}

	return 0;

fail:
	free(event_list);
	if (populate)
		clear_pmu_metadata();
	return -1;
}

int validate_pmu_event_list(const char *events)
{
	return parse_pmu_event_list_internal(events, 0);
}

void list_builtin_pmu_events(void)
{
	for (int i = 0; i < PMU_CATALOG_SIZE; i++)
		printf("  %s\n", pmu_catalog[i].name);
}

int get_builtin_pmu_event_count(void)
{
	return PMU_CATALOG_SIZE;
}

const char *get_builtin_pmu_event_name(int index)
{
	if (index < 0 || index >= PMU_CATALOG_SIZE)
		return NULL;
	return pmu_catalog[index].name;
}

/*
 * test_pmu_diagnostics.c includes this file with public symbols renamed.
 * Skip these newer getters unless the including test has also renamed them,
 * so the test object does not define duplicate global symbols.
 */
#if !defined(get_builtin_pmu_event_name) || \
    (defined(get_builtin_pmu_event_description) && \
     defined(get_builtin_pmu_event_unit))
const char *get_builtin_pmu_event_description(int index)
{
	if (index < 0 || index >= PMU_CATALOG_SIZE)
		return NULL;
	return pmu_catalog[index].description;
}

const char *get_builtin_pmu_event_unit(int index)
{
	if (index < 0 || index >= PMU_CATALOG_SIZE)
		return NULL;
	return pmu_catalog[index].unit;
}
#endif

static void clear_pmu_fds(void)
{
	for (int cpu = 0; cpu < pmu_cpu_count; cpu++) {
		for (int event = 0; event < pmu_event_count; event++) {
			if (pmu_fds[cpu][event] >= 0) {
				close(pmu_fds[cpu][event]);
				pmu_fds[cpu][event] = -1;
			}
		}
	}

	pmu_cpu_count = 0;
}

static void clear_pmu_runtime_state(void)
{
	memset(pmu_prev_raw, 0, sizeof(pmu_prev_raw));
	memset(pmu_scaled_totals, 0, sizeof(pmu_scaled_totals));
	memset(pmu_prev_time_enabled, 0, sizeof(pmu_prev_time_enabled));
	memset(pmu_prev_time_running, 0, sizeof(pmu_prev_time_running));
	memset(pmu_has_baseline, 0, sizeof(pmu_has_baseline));
	pmu_unscheduled_reported = 0;
	pmu_unscheduled_streak = 0;
	pmu_partial_unscheduled_reported = 0;
	pmu_partial_unscheduled_streak = 0;
}

static void reset_pmu_state(void)
{
	clear_pmu_fds();
	clear_pmu_runtime_state();
	clear_pmu_metadata();

	if (pmu_event_spec) {
		free(pmu_event_spec);
		pmu_event_spec = NULL;
	}
}

static void clear_pmu_open_state(void)
{
	clear_pmu_fds();
	clear_pmu_runtime_state();
}

static int parse_pmu_event_list(const char *events)
{
	return parse_pmu_event_list_internal(events, 1);
}

static int open_pmu_fd_for_cpu(const struct pmu_event *event, int cpu_id,
			       int group_fd)
{
	struct perf_event_attr pe;

	memset(&pe, 0, sizeof(pe));
	pe.type = event->type;
	pe.size = PERF_ATTR_SIZE_VER0;
	pe.config = event->config;
	/*
	 * Match perf group semantics: the leader starts disabled and controls
	 * the group, members join enabled and are toggled by leader ioctls.
	 */
	if (group_fd == -1)
		pe.flags |= PERF_ATTR_FLAG_DISABLED;

	/*
	 * turbostat's perf counters are system-observation counters, not a
	 * userspace-only profile. Keep kernel/hypervisor included here so the
	 * counter domain matches the CPU execution domain the rest of armstat
	 * reports on.
	 */
	pe.read_format = PERF_FORMAT_GROUP |
			 PERF_FORMAT_TOTAL_TIME_ENABLED |
			 PERF_FORMAT_TOTAL_TIME_RUNNING;

	return perf_event_open_compat(&pe, cpu_id, group_fd);
}

int probe_pmu_event_detailed(const char *event_name, int *cpu_id_out,
			     int *err_out)
{
	struct pmu_event event;
	int cpu_id;
	int fd;

	if (cpu_id_out)
		*cpu_id_out = -1;
	if (err_out)
		*err_out = 0;

	memset(&event, 0, sizeof(event));
	errno = 0;
	if (resolve_pmu_event(event_name, &event.type, &event.config) < 0) {
		if (err_out)
			*err_out = EINVAL;
		errno = EINVAL;
		return -1;
	}

	cpu_id = get_cpu_id_by_tracked_idx(0);
	if (cpu_id_out)
		*cpu_id_out = cpu_id;
	if (cpu_id < 0) {
		if (err_out)
			*err_out = ENODEV;
		errno = ENODEV;
		return -1;
	}

	fd = open_pmu_fd_for_cpu(&event, cpu_id, -1);
	if (fd < 0) {
		int saved_errno = errno ? errno : EIO;

		if (err_out)
			*err_out = saved_errno;
		errno = saved_errno;
		return -1;
	}
	close(fd);
	errno = 0;
	return 0;
}

int probe_pmu_events(const char *events, int *cpu_id_out, int *err_out,
		     int *event_count_out)
{
	int fds[MAX_PMU_EVENTS];
	int opened = 0;
	int saved_errno = 0;
	int cpu_id = -1;

	if (cpu_id_out)
		*cpu_id_out = -1;
	if (err_out)
		*err_out = 0;
	if (event_count_out)
		*event_count_out = 0;

	/* Probe-only: start from a clean PMU epoch and leave no runtime state. */
	reset_pmu_state();
	errno = 0;
	if (!events || !*events) {
		saved_errno = EINVAL;
		goto out;
	}
	if (parse_pmu_event_list(events) < 0) {
		saved_errno = errno ? errno : EINVAL;
		goto out;
	}
	if (event_count_out)
		*event_count_out = pmu_event_count;

	cpu_id = get_cpu_id_by_tracked_idx(0);
	if (cpu_id_out)
		*cpu_id_out = cpu_id;
	if (cpu_id < 0) {
		saved_errno = ENODEV;
		goto out;
	}

	for (int event = 0; event < pmu_event_count; event++) {
		int group_fd = event == 0 ? -1 : fds[0];
		int fd = open_pmu_fd_for_cpu(&pmu_events[event], cpu_id,
					     group_fd);

		if (fd < 0) {
			saved_errno = errno ? errno : EIO;
			break;
		}
		fds[opened++] = fd;
	}

out:
	for (int i = 0; i < opened; i++)
		close(fds[i]);
	reset_pmu_state();
	if (err_out)
		*err_out = saved_errno;
	errno = saved_errno;
	return saved_errno == 0 ? 0 : -1;
}

static int scale_pmu_value(uint64_t raw, uint64_t time_enabled,
			   uint64_t time_running, uint64_t *value)
{
	unsigned __int128 scaled;

	if (!time_running || time_running > time_enabled)
		return -1;

	if (time_running == time_enabled) {
		*value = raw;
		return 0;
	}

	/* Exact multiply/divide, rounded to nearest; no floating-point truncation. */
	scaled = (unsigned __int128)raw * time_enabled + time_running / 2;
	scaled /= time_running;

	if (scaled > UINT64_MAX)
		return -1;

	*value = (uint64_t)scaled;
	return 0;
}

int pmu_accumulate_interval_counts(uint64_t *totals, const uint64_t *deltas,
				   int count, uint64_t time_enabled,
				   uint64_t time_running)
{
	uint64_t updated[MAX_PMU_EVENTS];

	if (!totals || !deltas || count <= 0 || count > MAX_PMU_EVENTS)
		return -1;

	for (int event = 0; event < count; event++) {
		uint64_t scaled;

		if (scale_pmu_value(deltas[event], time_enabled, time_running,
				    &scaled) < 0 ||
		    scaled > UINT64_MAX - totals[event]) {
			/* A new cumulative epoch lets the next valid interval recover. */
			memset(totals, 0, count * sizeof(*totals));
			return -1;
		}
		updated[event] = totals[event] + scaled;
	}

	memcpy(totals, updated, count * sizeof(*totals));
	return 0;
}

static void set_pmu_read_baseline(int cpu,
				  const struct perf_group_read_data *group_data)
{
	pmu_prev_time_enabled[cpu] = group_data->time_enabled;
	pmu_prev_time_running[cpu] = group_data->time_running;
	for (int event = 0; event < pmu_event_count; event++)
		pmu_prev_raw[cpu][event] = group_data->values[event];
	pmu_has_baseline[cpu] = 1;
}

static void prepare_pmu_fd_budget(int tracked)
{
	const rlim_t reserve = 64;
	struct rlimit limit;
	struct rlimit updated;
	rlim_t required;
	rlim_t desired;

	if (tracked <= 0 || pmu_event_count <= 0)
		return;
	required = (rlim_t)tracked * (rlim_t)pmu_event_count;
	desired = required + reserve;

	if (getrlimit(RLIMIT_NOFILE, &limit) < 0 ||
	    limit.rlim_cur == RLIM_INFINITY || limit.rlim_cur >= desired)
		return;

	updated = limit;
	updated.rlim_cur = desired;
	if (limit.rlim_max != RLIM_INFINITY &&
	    updated.rlim_cur > limit.rlim_max)
		updated.rlim_cur = limit.rlim_max;
	if (updated.rlim_cur > limit.rlim_cur &&
	    setrlimit(RLIMIT_NOFILE, &updated) == 0)
		limit.rlim_cur = updated.rlim_cur;

	if (pmu_diagnostics && limit.rlim_cur < desired) {
		diag_warning("pmu.fd_limit",
			     "PMU needs up to %llu event fds plus runtime reserve, "
			     "but RLIMIT_NOFILE is %llu; reduce --cpu/events or raise ulimit -n",
			     (unsigned long long)required,
			     (unsigned long long)limit.rlim_cur);
	}
}

static int open_pmu_counters_for_tracked_cpus(void)
{
	int tracked = get_tracked_cpu_count();

	prepare_pmu_fd_budget(tracked);
	memset(pmu_fds, 0xff, sizeof(pmu_fds));
	pmu_cpu_count = 0;

	for (int cpu_idx = 0; cpu_idx < tracked && cpu_idx < MAX_PRESENT_CPUS; cpu_idx++) {
		int cpu_id = get_cpu_id_by_tracked_idx(cpu_idx);
		int leader_fd = -1;

		if (cpu_id < 0)
			continue;

		for (int event = 0; event < pmu_event_count; event++) {
			int group_fd = (event == 0) ? -1 : leader_fd;
			int fd = open_pmu_fd_for_cpu(&pmu_events[event], cpu_id,
						     group_fd);

			if (fd < 0) {
				int saved_errno = errno;

				if (pmu_diagnostics) {
					const char *name = pmu_events[event].name ?
						pmu_events[event].name : "event";

					/*
					 * Preserve the legacy unprefixed human line;
					 * JSON diagnostics still carry a warning code.
					 */
					if (diagnostics_json_enabled())
						diag_warning("pmu.open_failed",
							     "perf_event_open for '%s' on CPU %d failed: %s",
							     name, cpu_id,
							     strerror(saved_errno));
					else
						diag_info("perf_event_open for '%s' on CPU %d failed: %s",
							  name, cpu_id,
							  strerror(saved_errno));
				}
				pmu_cpu_count++;
				clear_pmu_fds();
				errno = saved_errno;
				return -1;
			}

			pmu_fds[pmu_cpu_count][event] = fd;
			if (event == 0)
				leader_fd = fd;
		}

		if (leader_fd >= 0) {
			if (ioctl(leader_fd, PERF_EVENT_IOC_RESET,
				  PERF_IOC_FLAG_GROUP) < 0 ||
			    ioctl(leader_fd, PERF_EVENT_IOC_ENABLE,
				  PERF_IOC_FLAG_GROUP) < 0) {
				int saved_errno = errno;

				if (pmu_diagnostics) {
					/* Preserve the legacy unprefixed human line. */
					if (diagnostics_json_enabled())
						diag_warning("pmu.group_start_failed",
							     "Failed to start PMU group on CPU %d: %s",
							     cpu_id,
							     strerror(saved_errno));
					else
						diag_info("Failed to start PMU group on CPU %d: %s",
							  cpu_id,
							  strerror(saved_errno));
				}
				pmu_cpu_count++;
				clear_pmu_fds();
				errno = saved_errno;
				return -1;
			}
		}

		pmu_cpu_count++;
	}

	return pmu_cpu_count > 0 ? 0 : -1;
}

int init_pmu_events(const char *events)
{
	reset_pmu_state();

	errno = 0;
	if (parse_pmu_event_list(events) < 0) {
		if (errno == 0)
			errno = EINVAL;
		return -1;
	}

	pmu_event_spec = strdup(events);
	if (!pmu_event_spec) {
		clear_pmu_metadata();
		return -1;
	}

	if (open_pmu_counters_for_tracked_cpus() < 0) {
		int saved_errno = errno;

		/*
		 * Preserve parsed event metadata so the formatter can still render
		 * the requested PMU columns as unavailable instead of making them
		 * disappear entirely. Runtime state and fds are dropped.
		 */
		clear_pmu_open_state();
		errno = saved_errno;
		return -1;
	}

	return 0;
}

int rebuild_pmu_events(void)
{
	if (!pmu_event_spec || pmu_event_count <= 0)
		return 0;

	clear_pmu_fds();
	clear_pmu_runtime_state();
	return open_pmu_counters_for_tracked_cpus();
}

int read_all_pmu_counters(uint64_t (*values)[MAX_PMU_EVENTS],
			  unsigned char *valid, int max_cpus)
{
	int valid_cpus = 0;
	int measured_cpus = 0;
	int unscheduled_cpus = 0;
	int all_unscheduled;
	int partial_unscheduled;

	if (!values || !valid || max_cpus < 0 ||
	    max_cpus > MAX_PRESENT_CPUS)
		return -1;

	for (int cpu = 0; cpu < max_cpus; cpu++) {
		valid[cpu] = 0;
		for (int event = 0; event < pmu_event_count; event++) {
			values[cpu][event] = cpu < pmu_cpu_count ?
				pmu_scaled_totals[cpu][event] : 0;
		}
	}

	for (int cpu = 0; cpu < pmu_cpu_count && cpu < max_cpus; cpu++) {
		struct perf_group_read_data group_data;
		uint64_t deltas[MAX_PMU_EVENTS];
		uint64_t enabled_delta;
		uint64_t running_delta;
		enum pmu_group_interval interval;
		int accumulated;
		int counter_reset = 0;
		ssize_t ret;

		if (pmu_fds[cpu][0] < 0)
			continue;

		memset(&group_data, 0, sizeof(group_data));
		/* Read at least the header (nr + time_enabled + time_running) to
		 * learn how many event values the kernel actually returns. */
		do {
			ret = read(pmu_fds[cpu][0], &group_data,
				   sizeof(group_data));
		} while (ret < 0 && errno == EINTR);
		if (ret < (ssize_t)(sizeof(uint64_t) * 3)) {
			pmu_has_baseline[cpu] = 0;
			continue;
		}
		if (group_data.nr != (uint64_t)pmu_event_count ||
		    ret < (ssize_t)((3 + group_data.nr) * sizeof(uint64_t))) {
			pmu_has_baseline[cpu] = 0;
			continue;
		}

		if (!pmu_has_baseline[cpu]) {
			set_pmu_read_baseline(cpu, &group_data);
			continue;
		}

		if (group_data.time_enabled < pmu_prev_time_enabled[cpu] ||
		    group_data.time_running < pmu_prev_time_running[cpu]) {
			set_pmu_read_baseline(cpu, &group_data);
			continue;
		}
		for (int event = 0; event < pmu_event_count; event++) {
			if (group_data.values[event] < pmu_prev_raw[cpu][event]) {
				set_pmu_read_baseline(cpu, &group_data);
				counter_reset = 1;
				break;
			}
		}
		if (counter_reset)
			continue;

		enabled_delta = group_data.time_enabled -
			pmu_prev_time_enabled[cpu];
		running_delta = group_data.time_running -
			pmu_prev_time_running[cpu];
		interval = pmu_classify_group_interval(enabled_delta,
						       running_delta);
		if (interval != PMU_GROUP_INTERVAL_NO_TIME)
			measured_cpus++;
		if (interval != PMU_GROUP_INTERVAL_RAN) {
			if (interval == PMU_GROUP_INTERVAL_UNSCHEDULED)
				unscheduled_cpus++;
			set_pmu_read_baseline(cpu, &group_data);
			continue;
		}

		for (int event = 0; event < pmu_event_count; event++)
			deltas[event] = group_data.values[event] - pmu_prev_raw[cpu][event];
		accumulated = pmu_accumulate_interval_counts(pmu_scaled_totals[cpu],
			deltas, pmu_event_count,
			enabled_delta, running_delta);
		set_pmu_read_baseline(cpu, &group_data);
		for (int event = 0; event < pmu_event_count; event++)
			values[cpu][event] = pmu_scaled_totals[cpu][event];
		if (accumulated < 0)
			continue;

		valid[cpu] = 1;
		valid_cpus++;
	}

	/*
	 * A group can open successfully yet never be scheduled when it requests
	 * more events than the PMU implements. Require two consecutive unscheduled
	 * intervals before reporting so a transient contention blip does not
	 * produce a misleading warning. A fully scheduled interval re-arms the
	 * diagnostic for a later episode. Automatic IPC stays quiet unless -d
	 * enables diagnostics.
	 *
	 * When only some CPUs are unscheduled, summary PMU/IPC is still invalid
	 * because every selected CPU must be valid. Report that lighter failure
	 * mode once per episode as well.
	 */
	all_unscheduled = measured_cpus > 0 && valid_cpus == 0 &&
		unscheduled_cpus == measured_cpus;
	partial_unscheduled = measured_cpus > 0 && unscheduled_cpus > 0 &&
		!all_unscheduled;

	if (all_unscheduled) {
		pmu_unscheduled_streak++;
	} else {
		pmu_unscheduled_streak = 0;
		pmu_unscheduled_reported = 0;
	}
	if (partial_unscheduled) {
		pmu_partial_unscheduled_streak++;
	} else {
		pmu_partial_unscheduled_streak = 0;
		pmu_partial_unscheduled_reported = 0;
	}

	if (pmu_diagnostics && !pmu_unscheduled_reported &&
	    pmu_unscheduled_streak >= PMU_UNSCHEDULED_WARN_INTERVALS) {
		diag_warning("pmu.group_unscheduled_all",
			     "PMU group with %d event(s) was not scheduled on "
			     "all %d measured CPU(s) for %u consecutive intervals "
			     "(time_running did not advance); the group may exceed the "
			     "PMU's programmable counters or be blocked by another perf "
			     "user. PMU counters are unavailable for these intervals; "
			     "reduce the event list.",
			     pmu_event_count, measured_cpus, pmu_unscheduled_streak);
		pmu_unscheduled_reported = 1;
	}
	if (pmu_diagnostics && !pmu_partial_unscheduled_reported &&
	    pmu_partial_unscheduled_streak >= PMU_UNSCHEDULED_WARN_INTERVALS) {
		diag_warning("pmu.group_unscheduled_partial",
			     "PMU group with %d event(s) was not scheduled on "
			     "%d of %d measured CPU(s) for %u consecutive intervals "
			     "(time_running did not advance on those CPUs); per-CPU "
			     "counters are unavailable there, and summary PMU/IPC "
			     "requires all selected CPUs. The group may exceed the PMU's "
			     "programmable counters or be blocked by another perf user; "
			     "reduce the event list.",
			     pmu_event_count, unscheduled_cpus, measured_cpus,
			     pmu_partial_unscheduled_streak);
		pmu_partial_unscheduled_reported = 1;
	}

	return valid_cpus > 0 ? 0 : -1;
}

void close_pmu_events(void)
{
	reset_pmu_state();
}

int get_pmu_event_count(void)
{
	return pmu_event_count;
}

const char *get_pmu_event_name(int index)
{
	if (index < 0 || index >= pmu_event_count)
		return NULL;

	return pmu_events[index].name;
}

int pmu_is_active(void)
{
	return pmu_event_count > 0 && pmu_cpu_count > 0;
}
