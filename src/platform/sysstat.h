/* SPDX-License-Identifier: GPL-2.0 */
#ifndef ARMSTAT_SYSSTAT_H
#define ARMSTAT_SYSSTAT_H

#include <stdio.h>
#include <stdint.h>

/* Invalidate /proc/stat cache for fresh read (call at start of each interval) */
void invalidate_proc_stat_cache(void);

/* Read context switch count */
int read_ctx_switches(unsigned long long *count);

/* Read total interrupt count */
int read_interrupts(unsigned long long *count);

/* Read total soft interrupt count */
int read_soft_interrupts(unsigned long long *count);

/*
 * Read all CPU idle times from /proc/stat, also reporting which sparse CPU
 * slots were actually present. Returns highest CPU ID seen + 1, or -1.
 */
int read_all_proc_stat_cpu_idle_checked(unsigned long long *idles,
					 unsigned long long *iowaits,
					 unsigned char *valid,
					 int max_cpus);

/*
 * Parse one per-CPU /proc/stat line.
 *
 * The returned idle value includes iowait, matching armstat's contract that
 * IOWait% is a subset of Idle% rather than additional busy time.
 */
int sysstat_parse_cpu_line(const char *line, int *cpu_id,
			   unsigned long long *idle_jiffies,
			   unsigned long long *iowait_jiffies);

/* Parse the stable nine-field per-CPU schedstat record (runtime is field 7). */
int sysstat_parse_schedstat_cpu_line(const char *line, int *cpu_id,
				     unsigned long long *runtime_ns);

/*
 * Read per-CPU runtime from /proc/schedstat, also reporting which sparse CPU
 * slots were present. Returns highest CPU ID seen + 1, or -1.
 */
int read_all_schedstat_cpu_runtime_checked(unsigned long long *runtime_ns,
					    unsigned char *valid,
					    int max_cpus);

/*
 * Parse the CPU header line of /proc/interrupts into sparse real CPU IDs.
 * Returns 0 on success, -1 for an empty/invalid/duplicate/out-of-range header.
 */
int sysstat_parse_interrupts_header(const char *line, int *cpu_ids,
				    int max_cpus, int *cpu_count);

/*
 * Parse one /proc/interrupts line.
 * Returns 0 when a complete per-CPU count row was parsed into counts (one
 * entry per header CPU column), 1 when the line is not a complete per-CPU row
 * and should be ignored (including ARM64 Err and x86 ERR/MIS global rows), or
 * -1 on counter overflow/invalid arguments.
 */
int sysstat_parse_interrupts_line(const char *line, int cpu_count,
				  unsigned long long *counts);

/*
 * Parse a complete /proc/interrupts stream (header first, then rows) and
 * return per-CPU totals indexed by real CPU ID. counts and valid must have
 * max_cpus entries. Returns 0 on success, -1 when unavailable or invalid.
 */
int sysstat_parse_interrupts_stream(FILE *fp, unsigned long long *counts,
				    unsigned char *valid, int max_cpus);

/*
 * Read per-CPU IRQ totals from /proc/interrupts, indexed by real CPU ID.
 * Returns highest CPU ID seen + 1, or -1 when unavailable.
 */
int read_all_proc_interrupts_cpu_counts_checked(unsigned long long *counts,
						unsigned char *valid,
						int max_cpus);

/*
 * get_kernel_hz - Get kernel HZ (clock ticks per second)
 * Uses sysconf(_SC_CLK_TCK), falling back to Linux USER_HZ=100.
 */
int get_kernel_hz(void);

/* Close cached file descriptors */
void close_sysstat_fds(void);

#endif /* ARMSTAT_SYSSTAT_H */
