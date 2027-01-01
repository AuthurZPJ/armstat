/* SPDX-License-Identifier: GPL-2.0 */
/*
 * System statistics: IRQ, context switches, etc.
 *
 * Monitors system-level events:
 *   - Context switches
 *   - Hardware interrupts (IRQ)
 *   - Soft interrupts
 *   - SMI (System Management Interrupt) - mainly x86
 *
 * Data sources:
 *   - /proc/stat (aggregate system stats)
 *   - /proc/interrupts (per-IRQ counts)
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <ctype.h>
#include <strings.h>
#include <errno.h>
#include <limits.h>
#include <fcntl.h>
#include <sys/types.h>

#include "sysstat.h"
#include "collector.h"

/*
 * FD caching for hot path files
 * Avoids repeated fopen/fclose on every sampling interval
 */
#define MAX_SYSSTAT_FDS	3
/* MAX_CPUS is defined in collector.h — single source of truth */
static struct {
	const char *path;
	FILE *fp;
	int valid;
} sysstat_fds[MAX_SYSSTAT_FDS] = {
	{ "/proc/stat", NULL, 0 },
	{ "/proc/schedstat", NULL, 0 },
	{ "/proc/interrupts", NULL, 0 },
};

static FILE *get_sysstat_fp(const char *path)
{
	int i;

	for (i = 0; i < MAX_SYSSTAT_FDS && sysstat_fds[i].path; i++) {
		if (strcmp(sysstat_fds[i].path, path) == 0) {
			if (sysstat_fds[i].valid && sysstat_fds[i].fp) {
				/*
				 * A cached procfs stream can become unusable after a
				 * transient read or seek error.  Reuse it only when the
				 * seek succeeds; otherwise close and reopen the path below.
				 */
				if (fseek(sysstat_fds[i].fp, 0, SEEK_SET) == 0) {
					clearerr(sysstat_fds[i].fp);
					return sysstat_fds[i].fp;
				}
				fclose(sysstat_fds[i].fp);
				sysstat_fds[i].fp = NULL;
				sysstat_fds[i].valid = 0;
			}
			/* Open and cache */
			sysstat_fds[i].fp = fopen(path, "r");
			if (sysstat_fds[i].fp) {
				if (fcntl(fileno(sysstat_fds[i].fp), F_SETFD,
					  FD_CLOEXEC) < 0) {
					fclose(sysstat_fds[i].fp);
					sysstat_fds[i].fp = NULL;
					return NULL;
				}
				sysstat_fds[i].valid = 1;
				return sysstat_fds[i].fp;
			}
			return NULL;
		}
	}

	/* Callers use only the fixed cached paths above. */
	return NULL;
}

void close_sysstat_fds(void)
{
	int i;
	for (i = 0; i < MAX_SYSSTAT_FDS && sysstat_fds[i].path; i++) {
		if (sysstat_fds[i].fp) {
			fclose(sysstat_fds[i].fp);
			sysstat_fds[i].fp = NULL;
			sysstat_fds[i].valid = 0;
		}
	}
}

/*
 * Cached parsed values from /proc/stat
 * Avoids parsing the file 3 times per interval
 */
static int proc_stat_valid = 0;
static unsigned long long cached_ctxt = 0;
static unsigned long long cached_intr = 0;
static unsigned long long cached_softirq = 0;
static unsigned long long cached_cpu_idle[MAX_CPUS];
static unsigned long long cached_cpu_iowait[MAX_CPUS];
static unsigned char cached_cpu_valid[MAX_CPUS];
static int cached_highest_cpu_idx = -1;
static int cached_ctxt_valid;
static int cached_intr_valid;
static int cached_softirq_valid;
static int schedstat_valid = 0;
static unsigned long long cached_schedstat_runtime[MAX_CPUS];
static unsigned char cached_schedstat_valid[MAX_CPUS];
static int cached_schedstat_highest_cpu_idx = -1;
static int interrupts_valid = 0;
static unsigned long long cached_interrupts_counts[MAX_CPUS];
static unsigned char cached_interrupts_valid[MAX_CPUS];
static int cached_interrupts_highest_cpu_idx = -1;

#define SCHEDSTAT_MIN_SUPPORTED_VERSION 10
#define SCHEDSTAT_MAX_SUPPORTED_VERSION 17

static int parse_next_ull(const char **cursor, unsigned long long *value)
{
	const char *start;
	char *end;

	if (!cursor || !*cursor || !value)
		return -1;

	start = *cursor;
	while (isspace((unsigned char)*start))
		start++;
	if (*start == '\0' || *start == '-')
		return -1;

	errno = 0;
	*value = strtoull(start, &end, 10);
	if (end == start || errno == ERANGE ||
	    (*end != '\0' && !isspace((unsigned char)*end)))
		return -1;

	*cursor = end;
	return 0;
}

static int cursor_has_value(const char *cursor)
{
	while (cursor && isspace((unsigned char)*cursor))
		cursor++;
	return cursor && *cursor != '\0';
}

int sysstat_parse_cpu_line(const char *line, int *cpu_id,
			   unsigned long long *idle_jiffies,
			   unsigned long long *iowait_jiffies)
{
	unsigned long long user;
	unsigned long long nice;
	unsigned long long system;
	unsigned long long idle;
	unsigned long long iowait = 0;
	const char *cursor;
	char *end = NULL;
	long parsed_cpu;

	if (!line || !cpu_id || !idle_jiffies || !iowait_jiffies)
		return -1;
	if (strncmp(line, "cpu", 3) != 0 ||
	    !isdigit((unsigned char)line[3]))
		return -1;

	errno = 0;
	parsed_cpu = strtol(line + 3, &end, 10);
	if (errno || end == line + 3 || parsed_cpu < 0 ||
	    parsed_cpu > INT_MAX || !end || !isspace((unsigned char)*end))
		return -1;

	cursor = end;
	if (parse_next_ull(&cursor, &user) < 0 ||
	    parse_next_ull(&cursor, &nice) < 0 ||
	    parse_next_ull(&cursor, &system) < 0 ||
	    parse_next_ull(&cursor, &idle) < 0)
		return -1;
	if (cursor_has_value(cursor) &&
	    parse_next_ull(&cursor, &iowait) < 0)
		return -1;

	*cpu_id = (int)parsed_cpu;
	*iowait_jiffies = iowait;
	*idle_jiffies = idle > ULLONG_MAX - iowait ?
		ULLONG_MAX : idle + iowait;
	return 0;
}

int sysstat_parse_schedstat_cpu_line(const char *line, int *cpu_id,
				     unsigned long long *runtime_ns)
{
	unsigned long long fields[9];
	const char *cursor;
	char *end = NULL;
	long parsed_cpu;
	int i;

	if (!line || !cpu_id || !runtime_ns)
		return -1;
	if (strncmp(line, "cpu", 3) != 0 ||
	    !isdigit((unsigned char)line[3]))
		return -1;

	errno = 0;
	parsed_cpu = strtol(line + 3, &end, 10);
	if (errno || end == line + 3 || parsed_cpu < 0 ||
	    parsed_cpu >= MAX_CPUS || !end || !isspace((unsigned char)*end))
		return -1;

	cursor = end;
	for (i = 0; i < 9; i++) {
		if (parse_next_ull(&cursor, &fields[i]) < 0)
			return -1;
	}
	if (cursor_has_value(cursor))
		return -1;

	*cpu_id = (int)parsed_cpu;
	*runtime_ns = fields[6];
	return 0;
}

/*
 * invalidate_proc_stat_cache - Invalidate /proc/stat cache for fresh read
 * Must be called at the start of each collection interval
 */
void invalidate_proc_stat_cache(void)
{
	proc_stat_valid = 0;
	schedstat_valid = 0;
	interrupts_valid = 0;
}

static void refresh_proc_stat(void)
{
	FILE *fp = get_sysstat_fp("/proc/stat");
	unsigned long long next_ctxt = 0;
	unsigned long long next_intr = 0;
	unsigned long long next_softirq = 0;
	static unsigned long long next_cpu_idle[MAX_CPUS];
	static unsigned long long next_cpu_iowait[MAX_CPUS];
	static unsigned char next_cpu_valid[MAX_CPUS];
	int next_highest_cpu_idx = -1;
	int saw_data = 0;
	int saw_ctxt = 0;
	int saw_intr = 0;
	int saw_softirq = 0;

	if (!fp)
		return;

	char line[PROC_LINE_MAX];
	memset(next_cpu_idle, 0, sizeof(next_cpu_idle));
	memset(next_cpu_iowait, 0, sizeof(next_cpu_iowait));
	memset(next_cpu_valid, 0, sizeof(next_cpu_valid));

	while (fgets(line, sizeof(line), fp)) {
		const char *cursor;

		if (strncmp(line, "cpu", 3) == 0 && line[3] >= '0' && line[3] <= '9') {
			int cpu_idx;
			unsigned long long idle_jiffies;
			unsigned long long iowait_jiffies;

			if (sysstat_parse_cpu_line(line, &cpu_idx, &idle_jiffies,
						    &iowait_jiffies) == 0 &&
			    cpu_idx < MAX_CPUS) {
				next_cpu_idle[cpu_idx] = idle_jiffies;
				next_cpu_iowait[cpu_idx] = iowait_jiffies;
				next_cpu_valid[cpu_idx] = 1;
				if (cpu_idx > next_highest_cpu_idx)
					next_highest_cpu_idx = cpu_idx;
				saw_data = 1;
			}
		} else if (strncmp(line, "ctxt ", 5) == 0) {
			cursor = line + 5;
			if (parse_next_ull(&cursor, &next_ctxt) == 0) {
				saw_data = 1;
				saw_ctxt = 1;
			}
		} else if (strncmp(line, "intr ", 5) == 0) {
			cursor = line + 5;
			if (parse_next_ull(&cursor, &next_intr) == 0) {
				saw_data = 1;
				saw_intr = 1;
			}
		} else if (strncmp(line, "softirq ", 8) == 0) {
			cursor = line + 8;
			if (parse_next_ull(&cursor, &next_softirq) == 0) {
				saw_data = 1;
				saw_softirq = 1;
			}
		}
	}

	/* Never publish a partial procfs snapshot after an I/O error. */
	if (ferror(fp) || !saw_data)
		return;

	cached_ctxt = next_ctxt;
	cached_intr = next_intr;
	cached_softirq = next_softirq;
	cached_highest_cpu_idx = next_highest_cpu_idx;
	cached_ctxt_valid = saw_ctxt;
	cached_intr_valid = saw_intr;
	cached_softirq_valid = saw_softirq;
	memcpy(cached_cpu_idle, next_cpu_idle, sizeof(cached_cpu_idle));
	memcpy(cached_cpu_iowait, next_cpu_iowait, sizeof(cached_cpu_iowait));
	memcpy(cached_cpu_valid, next_cpu_valid, sizeof(cached_cpu_valid));
	proc_stat_valid = 1;
}

static int read_proc_stat_counter(unsigned long long *count,
				  const unsigned long long *value,
				  const int *valid)
{
	if (!count)
		return -1;

	/* Only refresh if not yet cached this interval (single read for all fields) */
	if (!proc_stat_valid)
		refresh_proc_stat();
	if (!proc_stat_valid || !*valid)
		return -1;
	*count = *value;
	return 0;
}

int read_ctx_switches(unsigned long long *count)
{
	return read_proc_stat_counter(count, &cached_ctxt, &cached_ctxt_valid);
}

int read_interrupts(unsigned long long *count)
{
	return read_proc_stat_counter(count, &cached_intr, &cached_intr_valid);
}

int read_soft_interrupts(unsigned long long *count)
{
	return read_proc_stat_counter(count, &cached_softirq,
				      &cached_softirq_valid);
}

int read_all_proc_stat_cpu_idle_checked(unsigned long long *idles,
					 unsigned long long *iowaits,
					 unsigned char *valid,
					 int max_cpus)
{
	int available;
	int copy_count;

	if (max_cpus <= 0 || max_cpus > MAX_CPUS)
		return -1;
	if (valid)
		memset(valid, 0, max_cpus * sizeof(*valid));

	if (!proc_stat_valid)
		refresh_proc_stat();

	if (!proc_stat_valid || cached_highest_cpu_idx < 0)
		return -1;

	available = cached_highest_cpu_idx + 1;
	copy_count = available < max_cpus ? available : max_cpus;

	if (idles)
		memcpy(idles, cached_cpu_idle, copy_count * sizeof(*idles));
	if (iowaits)
		memcpy(iowaits, cached_cpu_iowait, copy_count * sizeof(*iowaits));
	if (valid)
		memcpy(valid, cached_cpu_valid, copy_count * sizeof(*valid));

	return available;
}

static void refresh_schedstat(void)
{
	FILE *fp = get_sysstat_fp("/proc/schedstat");
	char line[PROC_LINE_MAX];
	static unsigned long long next_runtime[MAX_CPUS];
	static unsigned char next_valid[MAX_CPUS];
	int next_highest_cpu_idx = -1;
	int saw_data = 0;
	int version = -1;

	if (!fp)
		return;

	memset(next_runtime, 0, sizeof(next_runtime));
	memset(next_valid, 0, sizeof(next_valid));

	while (fgets(line, sizeof(line), fp)) {
		if (strncmp(line, "version ", 8) == 0) {
			const char *cursor = line + 8;
			unsigned long long parsed_version;

			if (parse_next_ull(&cursor, &parsed_version) < 0 ||
			    cursor_has_value(cursor) || parsed_version > INT_MAX)
				version = -1;
			else
				version = (int)parsed_version;
		} else if (strncmp(line, "cpu", 3) == 0 &&
			   line[3] >= '0' && line[3] <= '9') {
			int cpu_idx;
			unsigned long long runtime_ns;

			if (sysstat_parse_schedstat_cpu_line(line, &cpu_idx,
							 &runtime_ns) == 0) {
				next_runtime[cpu_idx] = runtime_ns;
				next_valid[cpu_idx] = 1;
				if (cpu_idx > next_highest_cpu_idx)
					next_highest_cpu_idx = cpu_idx;
				saw_data = 1;
			}
		}
	}

	/* Never publish a partial procfs snapshot after an I/O error. */
	if (ferror(fp) || !saw_data ||
	    version < SCHEDSTAT_MIN_SUPPORTED_VERSION ||
	    version > SCHEDSTAT_MAX_SUPPORTED_VERSION)
		return;

	memcpy(cached_schedstat_runtime, next_runtime,
	       sizeof(cached_schedstat_runtime));
	memcpy(cached_schedstat_valid, next_valid,
	       sizeof(cached_schedstat_valid));
	cached_schedstat_highest_cpu_idx = next_highest_cpu_idx;
	schedstat_valid = 1;
}

int read_all_schedstat_cpu_runtime_checked(unsigned long long *runtime_ns,
					    unsigned char *valid,
					    int max_cpus)
{
	int available;
	int copy_count;

	if (max_cpus <= 0 || max_cpus > MAX_CPUS)
		return -1;
	if (valid)
		memset(valid, 0, max_cpus * sizeof(*valid));

	if (!schedstat_valid)
		refresh_schedstat();

	if (!schedstat_valid || cached_schedstat_highest_cpu_idx < 0)
		return -1;

	available = cached_schedstat_highest_cpu_idx + 1;
	copy_count = available < max_cpus ? available : max_cpus;

	if (runtime_ns)
		memcpy(runtime_ns, cached_schedstat_runtime,
		       copy_count * sizeof(*runtime_ns));
	if (valid)
		memcpy(valid, cached_schedstat_valid,
		       copy_count * sizeof(*valid));

	return available;
}

int sysstat_parse_interrupts_header(const char *line, int *cpu_ids,
				    int max_cpus, int *cpu_count)
{
	const char *cursor;
	int count = 0;

	if (!line || !cpu_ids || !cpu_count || max_cpus <= 0 ||
	    max_cpus > MAX_CPUS)
		return -1;

	cursor = line;
	while (*cursor) {
		const char *end;
		char *parsed_end = NULL;
		unsigned long cpu_id;
		int i;

		while (*cursor == ' ' || *cursor == '\t' || *cursor == '\r' ||
		       *cursor == '\n')
			cursor++;
		if (!*cursor)
			break;
		if (strncmp(cursor, "CPU", 3) != 0 ||
		    !isdigit((unsigned char)cursor[3]))
			return -1;

		errno = 0;
		cpu_id = strtoul(cursor + 3, &parsed_end, 10);
		if (errno || parsed_end == cursor + 3 ||
		    cpu_id >= (unsigned long)max_cpus)
			return -1;
		end = parsed_end;
		if (*end != '\0' && *end != ' ' && *end != '\t' &&
		    *end != '\r' && *end != '\n')
			return -1;
		if (count >= max_cpus)
			return -1;
		for (i = 0; i < count; i++) {
			if (cpu_ids[i] == (int)cpu_id)
				return -1;
		}
		cpu_ids[count++] = (int)cpu_id;
		cursor = end;
	}

	if (count == 0)
		return -1;
	*cpu_count = count;
	return 0;
}

int sysstat_parse_interrupts_line(const char *line, int cpu_count,
				  unsigned long long *counts)
{
	const char *colon;
	const char *cursor;
	const char *label_start;
	const char *label_end;

	if (!line || !counts || cpu_count <= 0 || cpu_count > MAX_CPUS)
		return -1;
	colon = strchr(line, ':');
	if (!colon)
		return 1;

	label_start = line;
	while (*label_start == ' ' || *label_start == '\t')
		label_start++;
	label_end = colon;
	while (label_end > label_start &&
	       (label_end[-1] == ' ' || label_end[-1] == '\t'))
		label_end--;
	if (label_end == label_start)
		return 1;
	/*
	 * Global error/missed counters are not per-CPU IRQ rows: ARM64
	 * prints "Err:", while x86 prints "ERR:" and "MIS:". Match the
	 * label case-insensitively so a single-CPU ARM64 system does not
	 * count "Err:" as CPU0's first interrupt row. Skip these rows even
	 * if a kernel ever prints enough numeric columns for them.
	 */
	if (label_end - label_start == 3 &&
	    (strncasecmp(label_start, "ERR", 3) == 0 ||
	     strncasecmp(label_start, "MIS", 3) == 0))
		return 1;

	cursor = colon + 1;
	for (int i = 0; i < cpu_count; i++) {
		unsigned long long value;
		char *end;

		while (*cursor == ' ' || *cursor == '\t')
			cursor++;
		if (!isdigit((unsigned char)*cursor))
			return 1;
		errno = 0;
		value = strtoull(cursor, &end, 10);
		if (errno == ERANGE)
			return -1;
		if (end == cursor ||
		    (*end != '\0' && *end != ' ' && *end != '\t' &&
		     *end != '\r' && *end != '\n'))
			return 1;
		counts[i] = value;
		cursor = end;
	}

	return 0;
}

int sysstat_parse_interrupts_stream(FILE *fp, unsigned long long *counts,
				    unsigned char *valid, int max_cpus)
{
	unsigned long long totals[MAX_CPUS];
	unsigned char seen[MAX_CPUS];
	int cpu_ids[MAX_CPUS];
	int cpu_count = 0;
	int header_seen = 0;
	int row_count = 0;
	char *line = NULL;
	size_t line_cap = 0;
	ssize_t length;

	if (!fp || !counts || !valid || max_cpus <= 0 || max_cpus > MAX_CPUS)
		return -1;

	memset(totals, 0, sizeof(totals));
	memset(seen, 0, sizeof(seen));
	memset(counts, 0, (size_t)max_cpus * sizeof(*counts));
	memset(valid, 0, (size_t)max_cpus * sizeof(*valid));

	while ((length = getline(&line, &line_cap, fp)) >= 0) {
		unsigned long long row[MAX_CPUS];
		int parsed;

		(void)length;
		if (!header_seen) {
			if (sysstat_parse_interrupts_header(line, cpu_ids,
							    max_cpus,
							    &cpu_count) < 0) {
				free(line);
				return -1;
			}
			header_seen = 1;
			continue;
		}

		parsed = sysstat_parse_interrupts_line(line, cpu_count, row);
		if (parsed > 0)
			continue;
		if (parsed < 0) {
			free(line);
			return -1;
		}
		for (int column = 0; column < cpu_count; column++) {
			int cpu_id = cpu_ids[column];

			if (ULLONG_MAX - totals[cpu_id] < row[column]) {
				free(line);
				return -1;
			}
			totals[cpu_id] += row[column];
			seen[cpu_id] = 1;
		}
		row_count++;
	}
	free(line);

	if (ferror(fp) || !header_seen || row_count == 0)
		return -1;

	for (int i = 0; i < max_cpus; i++) {
		if (seen[i]) {
			counts[i] = totals[i];
			valid[i] = 1;
		}
	}
	return 0;
}

static void refresh_proc_interrupts(void)
{
	FILE *fp = get_sysstat_fp("/proc/interrupts");
	static unsigned long long next_counts[MAX_CPUS];
	static unsigned char next_valid[MAX_CPUS];
	int highest = -1;

	if (!fp)
		return;
	if (sysstat_parse_interrupts_stream(fp, next_counts, next_valid,
					    MAX_CPUS) < 0)
		return;
	for (int i = 0; i < MAX_CPUS; i++) {
		if (next_valid[i] && i > highest)
			highest = i;
	}
	if (highest < 0)
		return;

	memcpy(cached_interrupts_counts, next_counts,
	       sizeof(cached_interrupts_counts));
	memcpy(cached_interrupts_valid, next_valid,
	       sizeof(cached_interrupts_valid));
	cached_interrupts_highest_cpu_idx = highest;
	interrupts_valid = 1;
}

int read_all_proc_interrupts_cpu_counts_checked(unsigned long long *counts,
						unsigned char *valid,
						int max_cpus)
{
	int available;
	int copy_count;

	if (max_cpus <= 0 || max_cpus > MAX_CPUS)
		return -1;
	if (counts)
		memset(counts, 0, (size_t)max_cpus * sizeof(*counts));
	if (valid)
		memset(valid, 0, (size_t)max_cpus * sizeof(*valid));

	if (!interrupts_valid)
		refresh_proc_interrupts();
	if (!interrupts_valid || cached_interrupts_highest_cpu_idx < 0)
		return -1;

	available = cached_interrupts_highest_cpu_idx + 1;
	copy_count = available < max_cpus ? available : max_cpus;
	if (counts)
		memcpy(counts, cached_interrupts_counts,
		       (size_t)copy_count * sizeof(*counts));
	if (valid)
		memcpy(valid, cached_interrupts_valid,
		       (size_t)copy_count * sizeof(*valid));
	return available;
}

/* Cache for HZ value */
static int cached_hz = 0;

/*
 * get_kernel_hz - Get Linux USER_HZ (clock ticks per second)
 *
 * WHY THIS MATTERS: /proc/stat idle times are in jiffies, not microseconds.
 * To convert to usec for delta calculation, use the userspace clock-tick unit
 * reported by sysconf(_SC_CLK_TCK). This is deliberately not CONFIG_HZ or the
 * timer resolution. Linux exposes /proc/stat CPU times in USER_HZ units.
 */
int get_kernel_hz(void)
{
	long hz;

	if (cached_hz > 0)
		return cached_hz;

	hz = sysconf(_SC_CLK_TCK);
	if (hz > 0 && hz <= INT_MAX) {
		cached_hz = (int)hz;
		return cached_hz;
	}

	/* Linux USER_HZ is 100 when sysconf is unexpectedly unavailable. */
	cached_hz = 100;
	return cached_hz;
}
