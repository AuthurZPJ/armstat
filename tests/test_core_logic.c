// SPDX-License-Identifier: GPL-2.0
/*
 * Unit tests for core calculation logic: aggregator idle%, cpuidle interval accounting.
 *
 * These tests use synthetic sys_snapshot data so they run without real
 * hardware. They validate the formulas, not the data sources.
 */

#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <limits.h>
#include <unistd.h>
#include <sys/resource.h>
#include <sys/wait.h>

#include "collector.h"
#include "aggregator.h"
#include "formatter.h"
#include "cpu_inventory.h"
#include "idle_backend.h"
#include "cpuidle.h"
#include "power.h"
#include "pmu.h"
#include "sysstat.h"
#include "sysfs_util.h"
#include "idle_display.h"
#include "sampling_deadline.h"

/* Minimal seed for a single-CPU catalog so tracked_idx=0 → cpu_id=0 */
static void seed_one_cpu(void)
{
	struct cpu_inventory_seed cpus[1] = {
		{0, 1, 1, 0, 0, 0},
	};

	cpu_inventory_seed(cpus, 1);
}

static void seed_two_cpus_sparse_packages(void)
{
	struct cpu_inventory_seed cpus[2] = {
		{0, 1, 1, 2, 0, 0},
		{1, 1, 1, 4, 0, 0},
	};

	cpu_inventory_seed(cpus, 2);
}

static void init_single_cpu_snapshot(struct sys_snapshot *snap)
{
	memset(snap, 0, sizeof(*snap));
	snap->cpu_count = 1;
	snap->effective_cpu_count = 1;
	snap->interval_delta_us = 1000000ULL;
}

static void replace_test_file_contents(int fd, const char *text)
{
	size_t len = strlen(text);

	assert(ftruncate(fd, 0) == 0);
	assert(lseek(fd, 0, SEEK_SET) == 0);
	assert(write(fd, text, len) == (ssize_t)len);
}

static void test_checked_numeric_readers_reject_malformed_values(void)
{
	char path[] = "/tmp/armstat-numeric.XXXXXX";
	char oversized[200];
	unsigned long long ull;
	int value;
	int fd = mkstemp(path);

	assert(fd >= 0);
	replace_test_file_contents(fd, "42\n");
	assert(sysfs_read_int_checked(path, &value) == 0 && value == 42);
	assert(sysfs_read_ull_checked(path, &ull) == 0 && ull == 42);
	assert(fd_read_ull_checked(fd, &ull) == 0 && ull == 42);

	replace_test_file_contents(fd, "-1\n");
	assert(sysfs_read_int_checked(path, &value) == 0 && value == -1);
	assert(fd_read_int_checked(fd, &value) == 0 && value == -1);
	assert(sysfs_read_ull_checked(path, &ull) < 0 && ull == 0);
	assert(fd_read_ull_checked(fd, &ull) < 0 && ull == 0);

	replace_test_file_contents(fd, "12garbage\n");
	assert(sysfs_read_int_checked(path, &value) < 0 && value == 0);
	assert(sysfs_read_ull_checked(path, &ull) < 0 && ull == 0);
	assert(fd_read_ull_checked(fd, &ull) < 0 && ull == 0);

	replace_test_file_contents(fd, "18446744073709551616\n");
	assert(sysfs_read_ull_checked(path, &ull) < 0 && ull == 0);
	assert(fd_read_ull_checked(fd, &ull) < 0 && ull == 0);

	memset(oversized, ' ', sizeof(oversized));
	oversized[0] = '4';
	oversized[1] = '2';
	oversized[sizeof(oversized) - 2] = 'x';
	oversized[sizeof(oversized) - 1] = '\0';
	replace_test_file_contents(fd, oversized);
	assert(sysfs_read_int_checked(path, &value) < 0 && value == 0);
	assert(sysfs_read_ull_checked(path, &ull) < 0 && ull == 0);
	assert(fd_read_int_checked(fd, &value) < 0 && value == 0);
	assert(fd_read_ull_checked(fd, &ull) < 0 && ull == 0);

	replace_test_file_contents(fd, "2147483648\n");
	assert(sysfs_read_int_checked(path, &value) < 0 && value == 0);
	assert(fd_read_int_checked(fd, &value) < 0 && value == 0);

	assert(close(fd) == 0);
	assert(unlink(path) == 0);
}

static void test_checked_string_reader_rejects_truncation(void)
{
	char path[] = "/tmp/armstat-string.XXXXXX";
	char buf[16];
	int fd = mkstemp(path);

	assert(fd >= 0);
	replace_test_file_contents(fd, "performance\n");
	assert(strcmp(sysfs_read_str(path, buf, sizeof(buf)), "performance") == 0);

	replace_test_file_contents(fd, "powersave");
	assert(strcmp(sysfs_read_str(path, buf, sizeof(buf)), "powersave") == 0);

	replace_test_file_contents(fd, "governor-name-too-long\n");
	assert(sysfs_read_str(path, buf, sizeof(buf))[0] == '\0');
	assert(sysfs_read_str(path, buf, 1)[0] == '\0');

	assert(close(fd) == 0);
	assert(unlink(path) == 0);
}

static void test_idle_states_are_independent(void)
{
	struct idle_state states[MAX_VISIBLE_IDLE_STATES + 1];
	const struct idle_state *matrix[1] = {states};
	double out[MAX_VISIBLE_IDLE_STATES];
	int visible[MAX_VISIBLE_IDLE_STATES] = {1, 1};

	memset(states, 0, sizeof(states));
	states[0].available = 1;
	states[0].percentage = 20.0;
	states[1].available = 1;
	states[1].percentage = 60.0;
	states[MAX_VISIBLE_IDLE_STATES].available = 1;
	states[MAX_VISIBLE_IDLE_STATES].percentage = 30.0;

	compute_idle_state_display(out, matrix, 0,
				   MAX_VISIBLE_IDLE_STATES + 1, visible);
	assert(out[0] == 20.0 && out[1] == 60.0);
	assert(isnan(out[2]));

	/* Column selection and unavailable neighbors do not redistribute time. */
	visible[0] = 0;
	compute_idle_state_display(out, matrix, 0, 2, visible);
	assert(isnan(out[0]) && out[1] == 60.0);
	visible[0] = 1;
	states[1].percentage = NAN;
	compute_idle_state_display(out, matrix, 0, 2, visible);
	assert(out[0] == 20.0 && isnan(out[1]));
	states[1].percentage = 200.0;
	compute_idle_state_display(out, matrix, 0, 2, visible);
	assert(out[0] == 20.0 && out[1] == 200.0);
	states[1].disabled = 1;
	compute_idle_state_display(out, matrix, 0, 2, visible);
	assert(out[0] == 20.0 && isnan(out[1]));

	/* Invalid inputs and absent CPUs stay unavailable. */
	states[0].percentage = INFINITY;
	compute_idle_state_display(out, matrix, 0, 2, visible);
	assert(isnan(out[0]));
	states[0].percentage = -1.0;
	compute_idle_state_display(out, matrix, 0, 2, visible);
	assert(isnan(out[0]));
	compute_idle_state_display(out, NULL, 0, 2, visible);
	assert(isnan(out[0]) && isnan(out[1]));
}

static void test_cpuidle_interval_delta_helpers(void)
{
	assert(isnan(cpuidle_residency_percent(120, 1, 100, 0, 1000000)));
	assert(isnan(cpuidle_residency_percent(90, 1, 100, 1, 1000000)));
	assert(isnan(cpuidle_residency_percent(120, 1, 100, 1, 0)));
	assert(cpuidle_residency_percent(600000, 1, 100000, 1,
					 1000000) == 50.0);
	assert(cpuidle_residency_percent(2100000, 1, 100000, 1,
					 1000000) == 200.0);
	/* A continuous idle period is charged only when the state exits. */
	assert(cpuidle_residency_percent(100000, 1, 100000, 1,
					 1000000) == 0.0);

	assert(isnan(cpuidle_usage_per_sec(12, 0, 10, 1, 1000000)));
	assert(isnan(cpuidle_usage_per_sec(8, 1, 10, 1, 1000000)));
	assert(cpuidle_usage_per_sec(15, 1, 10, 1, 500000) == 10.0);
}

static double jiffies_percent(unsigned long long jiffies,
			      unsigned long long delta_us)
{
	unsigned long long delta_jiffies_us;

	delta_jiffies_us = (jiffies * 1000000ULL) / get_kernel_hz();
	return (double)delta_jiffies_us * 100.0 / (double)delta_us;
}

static void assert_procstat_ratio(int schedstat,
				  unsigned long long baseline_idle,
				  unsigned long long idle_delta,
				  unsigned long long iowait_delta,
				  int check_iowait)
{
	struct sys_snapshot snap;
	struct interval_stats stats;
	unsigned long long idle_jiffies = baseline_idle;
	unsigned long long iowait_jiffies = 0;
	unsigned long long runtime_ns = 0;
	unsigned char runtime_valid = 1;

	seed_one_cpu();
	set_busy_source_mode(schedstat ? BUSY_SOURCE_SCHEDSTAT :
			     BUSY_SOURCE_PROCSTAT);
	init_aggregator();
	init_single_cpu_snapshot(&snap);
	snap.authoritative_idle_jiffies = &idle_jiffies;
	snap.authoritative_iowait_jiffies = &iowait_jiffies;
	snap.authoritative_runtime_ns = &runtime_ns;
	if (schedstat)
		snap.authoritative_runtime_valid = &runtime_valid;
	calculate_interval_stats(&snap, &stats);

	if (schedstat) {
		/* Runtime above wall clock must clamp to 100% busy. */
		runtime_ns = 2000000000ULL;
		calculate_interval_stats(&snap, &stats);
		assert(fabs(stats.per_cpu_idle[0] - 0.0) < 0.01);
		assert(fabs(stats.per_cpu_busy[0] - 100.0) < 0.01);
	} else {
		double expected_idle;
		double expected_iowait;

		idle_jiffies += idle_delta;
		iowait_jiffies += iowait_delta;
		calculate_interval_stats(&snap, &stats);
		expected_idle = jiffies_percent(idle_delta,
					       snap.interval_delta_us);
		expected_iowait = jiffies_percent(iowait_delta,
						 snap.interval_delta_us);
		assert(fabs(stats.per_cpu_idle[0] - expected_idle) < 0.01);
		assert(fabs(stats.per_cpu_busy[0] -
			   (100.0 - expected_idle)) < 0.01);
		if (check_iowait)
			assert(fabs(stats.per_cpu_iowait[0] -
				   expected_iowait) < 0.01);
	}
	cleanup_aggregator();
}

static void test_frequency_sample_handles_max_value(void)
{
	struct cpu_freq_info freq;
	struct sys_snapshot snap;
	struct interval_stats stats;
	double expected_mhz;

	seed_one_cpu();
	init_aggregator();
	memset(&freq, 0, sizeof(freq));
	memset(&snap, 0, sizeof(snap));
	snap.cpu_count = 1;
	snap.effective_cpu_count = 1;
	snap.freqs = &freq;
	freq.cur_freq_valid = 1;
	freq.cur_freq = UINT_MAX - 2U;
	calculate_interval_stats(&snap, &stats);

	freq.cur_freq = UINT_MAX;
	calculate_interval_stats(&snap, &stats);
	expected_mhz = UINT_MAX / 1000.0;
	assert(fabs(stats.per_cpu_mhz[0] - expected_mhz) < 0.001);
	assert(fabs(stats.avg_mhz - expected_mhz) < 0.001);
	cleanup_aggregator();
}

/* ============================================================================
 * Aggregator idle% tests
 * ============================================================================ */

static void test_aggregator_ratios(void)
{
	unsigned long long hz = (unsigned long long)get_kernel_hz();

	/* 1s idle out of 1s interval = 100% idle. */
	assert_procstat_ratio(0, hz, hz, 0, 0);
	/* Half an interval idle. */
	assert_procstat_ratio(0, hz, hz / 2ULL, 0, 0);
	/* iowait is a subset of idle. */
	assert_procstat_ratio(0, hz, hz / 5ULL, hz / 10ULL, 1);
	/* schedstat runtime above wall clock clamps to 100% busy. */
	assert_procstat_ratio(1, 0, 0, 0, 0);
}

static void test_aggregator_sparse_package_ids(void)
{
	struct sys_snapshot snap;
	struct interval_stats stats;
	unsigned long long idle_jiffies[2] = {0, 0};
	unsigned long long iowait_jiffies[2] = {0, 0};
	unsigned long long runtime_ns[2] = {0, 0};

	seed_two_cpus_sparse_packages();
	set_busy_source_mode(BUSY_SOURCE_PROCSTAT);
	init_aggregator();

	memset(&snap, 0, sizeof(snap));
	snap.cpu_count = 2;
	snap.effective_cpu_count = 2;
	snap.interval_delta_us = 1000000ULL;
	snap.authoritative_idle_jiffies = idle_jiffies;
	snap.authoritative_iowait_jiffies = iowait_jiffies;
	snap.authoritative_runtime_ns = runtime_ns;

	calculate_interval_stats(&snap, &stats);

	assert(stats.package_count == 2);
	assert(stats.packages[0].package_id == 2);
	assert(stats.packages[0].cpu_count == 1);
	assert(stats.packages[1].package_id == 4);
	assert(stats.packages[1].cpu_count == 1);

	cleanup_aggregator();
}

static void test_package_aggregation_does_not_silently_stop_at_sixteen(void)
{
	struct cpu_inventory_seed cpus[17];
	struct sys_snapshot snap;
	struct interval_stats stats;

	for (int i = 0; i < 17; i++) {
		cpus[i].cpu_id = i;
		cpus[i].present = 1;
		cpus[i].online = 1;
		cpus[i].package_id = 100 + i;
		cpus[i].core_id = 0;
		cpus[i].numa_node = 0;
	}
	assert(cpu_inventory_seed(cpus, 17) == 0);
	init_aggregator();
	memset(&snap, 0, sizeof(snap));
	snap.cpu_count = 17;
	snap.effective_cpu_count = 17;

	calculate_interval_stats(&snap, &stats);
	assert(stats.package_count == 17);
	assert(stats.packages[16].package_id == 116);
	assert(stats.packages[16].cpu_count == 1);
	cleanup_aggregator();
}

static void test_procstat_failure_is_unavailable_and_rebaselines(void)
{
	struct sys_snapshot snap;
	struct interval_stats stats;
	unsigned long long idle_jiffies;
	unsigned long long iowait_jiffies = 0;
	unsigned long long runtime_ns = 0;
	unsigned char procstat_valid = 1;

	seed_one_cpu();
	set_busy_source_mode(BUSY_SOURCE_PROCSTAT);
	init_aggregator();

	init_single_cpu_snapshot(&snap);
	idle_jiffies = (unsigned long long)get_kernel_hz();
	snap.authoritative_idle_jiffies = &idle_jiffies;
	snap.authoritative_iowait_jiffies = &iowait_jiffies;
	snap.authoritative_procstat_valid = &procstat_valid;
	snap.authoritative_runtime_ns = &runtime_ns;

	/* Establish a good baseline. */
	calculate_interval_stats(&snap, &stats);

	/* A failed read must not become a false 100% busy interval. */
	procstat_valid = 0;
	calculate_interval_stats(&snap, &stats);
	assert(isnan(stats.per_cpu_idle[0]));
	assert(isnan(stats.per_cpu_busy[0]));
	assert(isnan(stats.avg_idle_percent));
	assert(isnan(stats.busy_percent));

	/* The first good reading after failure is a new baseline. */
	procstat_valid = 1;
	idle_jiffies += (unsigned long long)get_kernel_hz() * 2ULL;
	calculate_interval_stats(&snap, &stats);
	assert(isnan(stats.per_cpu_idle[0]));
	assert(isnan(stats.per_cpu_busy[0]));

	/* Normal interval math resumes on the following good reading. */
	idle_jiffies += (unsigned long long)get_kernel_hz();
	calculate_interval_stats(&snap, &stats);
	assert(fabs(stats.per_cpu_idle[0] - 100.0) < 0.01);
	assert(fabs(stats.per_cpu_busy[0]) < 0.01);

	cleanup_aggregator();
}

static void test_procstat_jiffy_conversion_overflow_is_unavailable(void)
{
	struct sys_snapshot snap;
	struct interval_stats stats;
	unsigned long long idle_jiffies = 0;
	unsigned long long iowait_jiffies = 0;
	unsigned long long runtime_ns = 0;
	unsigned char procstat_valid = 1;

	seed_one_cpu();
	set_busy_source_mode(BUSY_SOURCE_PROCSTAT);
	init_aggregator();
	init_single_cpu_snapshot(&snap);
	snap.authoritative_idle_jiffies = &idle_jiffies;
	snap.authoritative_iowait_jiffies = &iowait_jiffies;
	snap.authoritative_procstat_valid = &procstat_valid;
	snap.authoritative_runtime_ns = &runtime_ns;

	calculate_interval_stats(&snap, &stats);
	idle_jiffies = ULLONG_MAX / 1000000ULL + 1ULL;
	iowait_jiffies = ULLONG_MAX / 1000000ULL + 1ULL;
	calculate_interval_stats(&snap, &stats);

	assert(isnan(stats.per_cpu_idle[0]));
	assert(isnan(stats.per_cpu_busy[0]));
	assert(isnan(stats.per_cpu_iowait[0]));
	assert(isnan(stats.avg_idle_percent));
	assert(isnan(stats.avg_iowait_percent));
	cleanup_aggregator();
}

static void test_proc_stat_idle_includes_iowait(void)
{
	int cpu_id = -1;
	unsigned long long idle = 0;
	unsigned long long iowait = 0;

	assert(sysstat_parse_cpu_line("cpu7 10 2 3 40 5 6 7 8 9\n",
				       &cpu_id, &idle, &iowait) == 0);
	assert(cpu_id == 7);
	assert(idle == 45);
	assert(iowait == 5);

	assert(sysstat_parse_cpu_line("cpu2 10 2 3 40\n",
				       &cpu_id, &idle, &iowait) == 0);
	assert(cpu_id == 2);
	assert(idle == 40);
	assert(iowait == 0);

	assert(sysstat_parse_cpu_line("cpu 10 2 3 40 5\n",
				       &cpu_id, &idle, &iowait) < 0);
	assert(sysstat_parse_cpu_line("cpu0 10 2\n",
				       &cpu_id, &idle, &iowait) < 0);
	assert(sysstat_parse_cpu_line("cpu0 10 2 3 -1\n",
				       &cpu_id, &idle, &iowait) < 0);
	assert(sysstat_parse_cpu_line(
		"cpu0 10 2 3 18446744073709551616\n",
		&cpu_id, &idle, &iowait) < 0);
	assert(sysstat_parse_cpu_line("cpu0 10 2 3 40x\n",
				       &cpu_id, &idle, &iowait) < 0);

	assert(sysstat_parse_cpu_line(
		"cpu0 0 0 0 18446744073709551615 1\n",
		&cpu_id, &idle, &iowait) == 0);
	assert(idle == ULLONG_MAX);
}

static void test_schedstat_runtime_uses_documented_field_seven(void)
{
	int cpu_id;
	unsigned long long runtime_ns;

	assert(sysstat_parse_schedstat_cpu_line(
		"cpu7 1 2 3 4 5 6 7000000000 8 9\n",
		&cpu_id, &runtime_ns) == 0);
	assert(cpu_id == 7);
	assert(runtime_ns == 7000000000ULL);

	assert(sysstat_parse_schedstat_cpu_line(
		"cpu7 1 2 3 4 5 6 7000000000 8\n",
		&cpu_id, &runtime_ns) < 0);
	assert(sysstat_parse_schedstat_cpu_line(
		"cpu7 1 2 3 4 5 6 7000000000 8 9 junk\n",
		&cpu_id, &runtime_ns) < 0);
	assert(sysstat_parse_schedstat_cpu_line(
		"cpu+7 1 2 3 4 5 6 7000000000 8 9\n",
		&cpu_id, &runtime_ns) < 0);
	assert(sysstat_parse_schedstat_cpu_line(
		"cpu999999999999999999999 1 2 3 4 5 6 7 8 9\n",
		&cpu_id, &runtime_ns) < 0);
	assert(sysstat_parse_schedstat_cpu_line(
		"cpu7 1 2 3 4 5 6 -1 8 9\n",
		&cpu_id, &runtime_ns) < 0);
	assert(sysstat_parse_schedstat_cpu_line(
		"cpu7 1 2 3 4 5 6 18446744073709551616 8 9\n",
		&cpu_id, &runtime_ns) < 0);
}

static void test_sysstat_reader_rejects_invalid_arguments(void)
{
	unsigned long long values[MAX_CPUS];
	unsigned char valid[MAX_CPUS];

	assert(read_ctx_switches(NULL) < 0);
	assert(read_interrupts(NULL) < 0);
	assert(read_soft_interrupts(NULL) < 0);
	assert(read_all_proc_stat_cpu_idle_checked(values, values, valid, 0) < 0);
	assert(read_all_proc_stat_cpu_idle_checked(values, values, valid,
						   MAX_CPUS + 1) < 0);
	assert(read_all_schedstat_cpu_runtime_checked(values, valid, -1) < 0);
	assert(read_all_schedstat_cpu_runtime_checked(values, valid,
						      MAX_CPUS + 1) < 0);
	assert(read_all_proc_interrupts_cpu_counts_checked(values, valid, 0) < 0);
	assert(read_all_proc_interrupts_cpu_counts_checked(values, valid,
							   MAX_CPUS + 1) < 0);
}

static void check_busy_bounds_case(unsigned long long idle_delta0,
				   unsigned long long idle_delta1,
				   unsigned long long delta_us,
				   int valid0, int valid1,
				   double expected_total,
				   double expected_min,
				   double expected_max,
				   double expected_busy_avg)
{
	struct sys_snapshot snap;
	struct interval_stats stats;
	unsigned long long idle[2] = {0, 0};
	unsigned long long iowait[2] = {0, 0};
	unsigned long long runtime[2] = {0, 0};
	unsigned char procstat_valid[2] = {1, 1};

	seed_two_cpus_sparse_packages();
	set_busy_source_mode(BUSY_SOURCE_PROCSTAT);
	init_aggregator();

	memset(&snap, 0, sizeof(snap));
	snap.cpu_count = 2;
	snap.effective_cpu_count = 2;
	snap.interval_delta_us = delta_us;
	snap.authoritative_idle_jiffies = idle;
	snap.authoritative_iowait_jiffies = iowait;
	snap.authoritative_procstat_valid = procstat_valid;
	snap.authoritative_runtime_ns = runtime;

	/* Establish the baseline. */
	calculate_interval_stats(&snap, &stats);

	idle[0] = idle_delta0;
	idle[1] = idle_delta1;
	procstat_valid[0] = valid0;
	procstat_valid[1] = valid1;
	calculate_interval_stats(&snap, &stats);

	if (isnan(expected_total)) {
		assert(isnan(stats.total_busy_percent));
		assert(isnan(stats.any_busy_min_percent));
		assert(isnan(stats.any_busy_max_percent));
		assert(isnan(stats.busy_percent));
	} else {
		assert(fabs(stats.total_busy_percent - expected_total) < 0.01);
		assert(fabs(stats.any_busy_min_percent - expected_min) < 0.01);
		assert(fabs(stats.any_busy_max_percent - expected_max) < 0.01);
		assert(fabs(stats.busy_percent - expected_busy_avg) < 0.01);
		assert(stats.any_busy_min_percent <=
		       stats.any_busy_max_percent + 0.01);
		assert(stats.total_busy_percent >=
		       stats.any_busy_min_percent - 0.01);
		{
			double capped_total = stats.total_busy_percent < 100.0 ?
				stats.total_busy_percent : 100.0;

			assert(fabs(stats.any_busy_max_percent -
				    capped_total) < 0.01);
		}
	}
	cleanup_aggregator();
}

static void test_total_and_any_busy_bounds(void)
{
	unsigned long long hz = (unsigned long long)get_kernel_hz();

	/* Busy 100%/0%: total 100, min 100, max 100, average 50. */
	check_busy_bounds_case(0, hz, 1000000ULL, 1, 1,
			       100.0, 100.0, 100.0, 50.0);
	/* Busy 25%/25%: total 50, min 25, max 50, average 25. */
	check_busy_bounds_case(3 * hz, 3 * hz, 4000000ULL, 1, 1,
			       50.0, 25.0, 50.0, 25.0);
	/* Busy 60%/60%: total 120, min 60, max 100, average 60. */
	check_busy_bounds_case(2 * hz, 2 * hz, 5000000ULL, 1, 1,
			       120.0, 60.0, 100.0, 60.0);
	/* Only valid CPUs participate: CPU0 busy 25%, CPU1 invalid. */
	check_busy_bounds_case(3 * hz, 0, 4000000ULL, 1, 0,
			       25.0, 25.0, 25.0, 25.0);
	/* No valid CPU leaves all bounds unavailable. */
	check_busy_bounds_case(0, 0, 1000000ULL, 0, 0,
			       NAN, NAN, NAN, NAN);
}

static void test_interrupts_parser(void)
{
	int cpu_ids[MAX_CPUS];
	int cpu_count = -1;
	unsigned long long counts[MAX_CPUS];
	unsigned char valid[MAX_CPUS];
	FILE *fp;
	static const char sample[] =
		"           CPU0       CPU2\n"
		"  1:         10         20     GICv3  30 Level     arch_timer\n"
		"  2:          5          7     GICv3  27 Level     arch_timer\n"
		"IPI0:         1          2       Rescheduling interrupts\n"
		"Err:          0\n"
		"ERR:          0\n"
		"MIS:          0\n";
	static const char overflow[] =
		"CPU0 CPU1\n"
		"  1: 18446744073709551615 0\n"
		"  2: 1 0\n";
	static const char no_rows[] =
		"CPU0 CPU1\n"
		"Err: 0\n"
		"ERR: 0\n"
		"MIS: 0\n";
	static const char single_cpu[] =
		"           CPU0\n"
		"  1:         10     GICv3  30 Level     arch_timer\n"
		"IPI0:         2       Rescheduling interrupts\n"
		"Err:          5\n";
	static const char single_cpu_err_only[] =
		"CPU0\n"
		"Err: 5\n";

	assert(sysstat_parse_interrupts_header(
		"           CPU0       CPU2       CPU7\n",
		cpu_ids, MAX_CPUS, &cpu_count) == 0);
	assert(cpu_count == 3);
	assert(cpu_ids[0] == 0 && cpu_ids[1] == 2 && cpu_ids[2] == 7);
	assert(sysstat_parse_interrupts_header("CPU0 CPU1\n", cpu_ids, 2,
					       &cpu_count) == 0);
	assert(cpu_count == 2);
	assert(sysstat_parse_interrupts_header("CPU0 CPU0\n", cpu_ids, MAX_CPUS,
					       &cpu_count) < 0);
	assert(sysstat_parse_interrupts_header("CPU0 CPU1024\n", cpu_ids,
					       MAX_CPUS, &cpu_count) < 0);
	assert(sysstat_parse_interrupts_header("CPU0 CPU1\n", cpu_ids, 1,
					       &cpu_count) < 0);
	assert(sysstat_parse_interrupts_header("CPU0 foo\n", cpu_ids, MAX_CPUS,
					       &cpu_count) < 0);
	assert(sysstat_parse_interrupts_header("cpu0\n", cpu_ids, MAX_CPUS,
					       &cpu_count) < 0);
	assert(sysstat_parse_interrupts_header("CPU0x\n", cpu_ids, MAX_CPUS,
					       &cpu_count) < 0);
	assert(sysstat_parse_interrupts_header("", cpu_ids, MAX_CPUS,
					       &cpu_count) < 0);
	assert(sysstat_parse_interrupts_header(NULL, cpu_ids, MAX_CPUS,
					       &cpu_count) < 0);

	assert(sysstat_parse_interrupts_line(
		"  1: 3 4 5 GICv3 30 Level arch_timer\n", 3, counts) == 0);
	assert(counts[0] == 3 && counts[1] == 4 && counts[2] == 5);
	assert(sysstat_parse_interrupts_line(
		"IPI0: 10 20 30 Rescheduling interrupts\n", 3, counts) == 0);
	assert(counts[0] == 10 && counts[1] == 20 && counts[2] == 30);
	assert(sysstat_parse_interrupts_line("ERR: 0\n", 3, counts) == 1);
	assert(sysstat_parse_interrupts_line("MIS: 0\n", 3, counts) == 1);
	assert(sysstat_parse_interrupts_line("ERR: 1 2 3\n", 3, counts) == 1);
	assert(sysstat_parse_interrupts_line("Err: 5\n", 1, counts) == 1);
	assert(sysstat_parse_interrupts_line("Err: 5\n", 2, counts) == 1);
	assert(sysstat_parse_interrupts_line("Err: 1 2 3\n", 3, counts) == 1);
	assert(sysstat_parse_interrupts_line("ERR: 0\n", 1, counts) == 1);
	assert(sysstat_parse_interrupts_line("MIS: 0\n", 1, counts) == 1);
	assert(sysstat_parse_interrupts_line("err: 5\n", 1, counts) == 1);
	assert(sysstat_parse_interrupts_line("mis: 5\n", 1, counts) == 1);
	assert(sysstat_parse_interrupts_line("Err : 5\n", 1, counts) == 1);
	assert(sysstat_parse_interrupts_line("NMI: 1 2 3\n", 3, counts) == 0);
	assert(counts[0] == 1 && counts[1] == 2 && counts[2] == 3);
	assert(sysstat_parse_interrupts_line("NMI: 1 2\n", 3, counts) == 1);
	assert(sysstat_parse_interrupts_line("NMI: 1 2 x\n", 3, counts) == 1);
	assert(sysstat_parse_interrupts_line("no colon\n", 3, counts) == 1);
	assert(sysstat_parse_interrupts_line(
		"  1: 18446744073709551616 0 0\n", 3, counts) < 0);
	assert(sysstat_parse_interrupts_line("  1: 1 2 3 trailing\n", 3,
					     counts) == 0);
	assert(sysstat_parse_interrupts_line("  1: 1 2 3\n", 0, counts) < 0);

	fp = tmpfile();
	assert(fp != NULL);
	fputs(sample, fp);
	rewind(fp);
	memset(counts, 0, sizeof(counts));
	memset(valid, 0, sizeof(valid));
	assert(sysstat_parse_interrupts_stream(fp, counts, valid,
					       MAX_CPUS) == 0);
	assert(valid[0] && valid[2] && !valid[1]);
	assert(counts[0] == 16 && counts[2] == 29);
	fclose(fp);

	fp = tmpfile();
	assert(fp != NULL);
	fputs(single_cpu, fp);
	rewind(fp);
	memset(counts, 0, sizeof(counts));
	memset(valid, 0, sizeof(valid));
	assert(sysstat_parse_interrupts_stream(fp, counts, valid,
					       MAX_CPUS) == 0);
	assert(valid[0] && !valid[1]);
	assert(counts[0] == 12);
	fclose(fp);

	fp = tmpfile();
	assert(fp != NULL);
	fputs(single_cpu_err_only, fp);
	rewind(fp);
	assert(sysstat_parse_interrupts_stream(fp, counts, valid,
					       MAX_CPUS) < 0);
	fclose(fp);

	fp = tmpfile();
	assert(fp != NULL);
	fputs(overflow, fp);
	rewind(fp);
	assert(sysstat_parse_interrupts_stream(fp, counts, valid,
					       MAX_CPUS) < 0);
	fclose(fp);

	fp = tmpfile();
	assert(fp != NULL);
	fputs(no_rows, fp);
	rewind(fp);
	assert(sysstat_parse_interrupts_stream(fp, counts, valid,
					       MAX_CPUS) < 0);
	fclose(fp);

	fp = tmpfile();
	assert(fp != NULL);
	fputs("CPU0 CPU1024\n  1: 1 2\n", fp);
	rewind(fp);
	assert(sysstat_parse_interrupts_stream(fp, counts, valid,
					       MAX_CPUS) < 0);
	fclose(fp);
}

static void test_per_cpu_irq_delta_and_rebaseline(void)
{
	struct cpu_inventory_seed cpus[2] = {
		{2, 1, 1, 0, 0, 0},
		{7, 1, 1, 1, 1, 0},
	};
	struct sys_snapshot snap;
	struct interval_stats stats;

	assert(cpu_inventory_seed(cpus, 2) == 0);
	init_aggregator();
	memset(&snap, 0, sizeof(snap));
	snap.cpu_count = 2;
	snap.effective_cpu_count = 2;
	snap.interval_delta_us = 1000000ULL;

	/* Per-CPU totals are indexed by real CPU ID (2 and 7). */
	snap.counters.per_cpu_irq_valid[2] = 1;
	snap.counters.per_cpu_irq_valid[7] = 1;
	snap.counters.per_cpu_irq[2] = 100;
	snap.counters.per_cpu_irq[7] = 200;
	calculate_interval_stats(&snap, &stats);
	assert(isnan(stats.per_cpu_irq[0]) && isnan(stats.per_cpu_irq[1]));

	snap.counters.per_cpu_irq[2] = 130;
	snap.counters.per_cpu_irq[7] = 250;
	calculate_interval_stats(&snap, &stats);
	assert(stats.per_cpu_irq[0] == 30.0);
	assert(stats.per_cpu_irq[1] == 50.0);
	/* CPU IRQ is independent of the summary /proc/stat sysstat deltas. */
	assert(isnan(stats.ctx_switches));
	assert(isnan(stats.interrupts));
	assert(isnan(stats.soft_interrupts));

	/* A non-monotonic CPU is unavailable; the other CPU still computes. */
	snap.counters.per_cpu_irq[2] = 120;
	snap.counters.per_cpu_irq[7] = 260;
	calculate_interval_stats(&snap, &stats);
	assert(isnan(stats.per_cpu_irq[0]));
	assert(stats.per_cpu_irq[1] == 10.0);

	/* An invalid CPU is unavailable and re-baselines on recovery. */
	snap.counters.per_cpu_irq_valid[2] = 0;
	snap.counters.per_cpu_irq[2] = 200;
	snap.counters.per_cpu_irq[7] = 270;
	calculate_interval_stats(&snap, &stats);
	assert(isnan(stats.per_cpu_irq[0]));
	assert(stats.per_cpu_irq[1] == 10.0);

	snap.counters.per_cpu_irq_valid[2] = 1;
	snap.counters.per_cpu_irq[2] = 300;
	snap.counters.per_cpu_irq[7] = 280;
	calculate_interval_stats(&snap, &stats);
	assert(isnan(stats.per_cpu_irq[0]));
	assert(stats.per_cpu_irq[1] == 10.0);

	snap.counters.per_cpu_irq[2] = 305;
	snap.counters.per_cpu_irq[7] = 285;
	calculate_interval_stats(&snap, &stats);
	assert(stats.per_cpu_irq[0] == 5.0);
	assert(stats.per_cpu_irq[1] == 5.0);

	/* Hotplug/reset baselines must not mix pre- and post-rebuild counters. */
	reset_aggregator();
	snap.counters.per_cpu_irq[2] = 310;
	snap.counters.per_cpu_irq[7] = 290;
	calculate_interval_stats(&snap, &stats);
	assert(isnan(stats.per_cpu_irq[0]) && isnan(stats.per_cpu_irq[1]));
	snap.counters.per_cpu_irq[2] = 315;
	snap.counters.per_cpu_irq[7] = 295;
	calculate_interval_stats(&snap, &stats);
	assert(stats.per_cpu_irq[0] == 5.0);
	assert(stats.per_cpu_irq[1] == 5.0);

	cleanup_aggregator();
}

static void test_power_failure_is_unavailable_and_rebaselines(void)
{
	reset_power_interval();
	update_power_interval_stats(0, 0, 100000, 1);
	assert(fabs(get_interval_avg_power_mw(0) - 100000.0) < 0.01);

	/* Meters are independent: one meter's update never touches another. */
	update_power_interval_stats(1, 0, 50000, 1);
	assert(fabs(get_interval_avg_power_mw(1) - 50000.0) < 0.01);
	assert(fabs(get_interval_avg_power_mw(0) - 100000.0) < 0.01);

	update_power_interval_stats(0, 1000000, 120000, 1);
	assert(fabs(get_interval_avg_power_mw(0) - 110000.0) < 0.01);
	assert(fabs(get_interval_avg_power_mw(1) - 50000.0) < 0.01);

	/* A zero-delta resample reports the current reading without bridging. */
	update_power_interval_stats(1, 0, 60000, 1);
	assert(fabs(get_interval_avg_power_mw(1) - 60000.0) < 0.01);

	update_power_interval_stats(0, 1000000, 0, 0);
	assert(isnan(get_interval_avg_power_mw(0)));
	assert(fabs(get_interval_avg_power_mw(1) - 60000.0) < 0.01);

	update_power_interval_stats(0, 1000000, 130000, 1);
	assert(isnan(get_interval_avg_power_mw(0)));

	update_power_interval_stats(0, 1000000, 140000, 1);
	assert(fabs(get_interval_avg_power_mw(0) - 135000.0) < 0.01);
	assert(fabs(get_interval_avg_power_mw(1) - 60000.0) < 0.01);

	/* Out-of-range slots are ignored and read back as unavailable. */
	update_power_interval_stats(-1, 1000000, 1, 1);
	update_power_interval_stats(MAX_POWER_METERS, 1000000, 1, 1);
	assert(isnan(get_interval_avg_power_mw(-1)));
	assert(isnan(get_interval_avg_power_mw(MAX_POWER_METERS)));

	reset_power_interval();
	for (int i = 0; i < MAX_POWER_METERS; i++)
		assert(isnan(get_interval_avg_power_mw(i)));
}

static void test_sampling_time_arithmetic(void)
{
	unsigned long long deadline;

	assert(sampling_interval_delta_us(0, 1000, 0) == 0);
	assert(sampling_interval_delta_us(1000, 1250, 0) == 250);
	assert(sampling_interval_delta_us(1000, 1000, 0) == 0);
	assert(sampling_interval_delta_us(1000, 900, 0) == 0);
	assert(sampling_interval_delta_us(1000, 1250, 1) == 0);

	assert(sampling_deadline_init(1000, 100, &deadline) == 0);
	assert(deadline == 1100);

	/* Normal work before the next slot preserves the original phase. */
	assert(sampling_deadline_advance(&deadline, 100, 1150) == 0);
	assert(deadline == 1200);

	/* An expired slot is skipped instead of triggering catch-up sampling. */
	assert(sampling_deadline_advance(&deadline, 100, 1300) == 0);
	assert(deadline == 1400);

	/* Multiple missed periods advance directly to the first future slot. */
	assert(sampling_deadline_advance(&deadline, 100, 1755) == 0);
	assert(deadline == 1800);

	assert(sampling_deadline_init(0, 0, &deadline) < 0);
	assert(sampling_deadline_init(ULLONG_MAX, 1, &deadline) < 0);
	deadline = ULLONG_MAX - 50;
	assert(sampling_deadline_advance(&deadline, 100, 0) < 0);
	assert(deadline == ULLONG_MAX - 50);
}


static void test_sampling_deadline_reports_skipped_intervals(void)
{
	unsigned long long deadline = 1100;
	unsigned long long skipped = 99;

	assert(sampling_deadline_advance_counted(&deadline, 100, 1150,
						 &skipped) == 0);
	assert(deadline == 1200 && skipped == 0);
	assert(sampling_deadline_advance_counted(&deadline, 100, 1300,
						 &skipped) == 0);
	assert(deadline == 1400 && skipped == 1);
	assert(sampling_deadline_advance_counted(&deadline, 100, 1755,
						 &skipped) == 0);
	assert(deadline == 1800 && skipped == 3);

	/* The last representable future deadline is valid. */
	deadline = ULLONG_MAX - 100;
	assert(sampling_deadline_advance_counted(&deadline, 50,
						 ULLONG_MAX - 1, &skipped) == 0);
	assert(deadline == ULLONG_MAX && skipped == 1);

	/* Invalid/overflow paths leave both output arguments unchanged. */
	skipped = 77;
	assert(sampling_deadline_advance_counted(&deadline, 1, 0,
						 &skipped) < 0);
	assert(deadline == ULLONG_MAX && skipped == 77);
	deadline = ULLONG_MAX - 100;
	assert(sampling_deadline_advance_counted(&deadline, 50,
						 ULLONG_MAX, &skipped) < 0);
	assert(deadline == ULLONG_MAX - 100 && skipped == 77);
	assert(sampling_deadline_advance_counted(&deadline, 0, 0,
						 &skipped) < 0);
	assert(deadline == ULLONG_MAX - 100 && skipped == 77);
	assert(sampling_deadline_advance_counted(NULL, 100, 0,
						 &skipped) < 0);
	assert(skipped == 77);

	deadline = 0;
	assert(sampling_deadline_advance_counted(&deadline, 1,
						 ULLONG_MAX, &skipped) < 0);
	assert(deadline == 0 && skipped == 77);
	assert(sampling_deadline_advance_counted(&deadline, 100, 150,
						 NULL) == 0);
	assert(deadline == 200);
}

static void test_sysstat_failure_is_unavailable_and_rebaselines(void)
{
	struct sys_snapshot snap;
	struct interval_stats stats;

	seed_one_cpu();
	init_aggregator();
	init_single_cpu_snapshot(&snap);
	snap.counters.ctx_switches = 100;
	snap.counters.interrupts = 200;
	snap.counters.soft_interrupts = 300;
	snap.counters.sysstat_valid = 1;
	calculate_interval_stats(&snap, &stats);

	snap.counters.ctx_switches += 10;
	snap.counters.interrupts += 20;
	snap.counters.soft_interrupts += 30;
	calculate_interval_stats(&snap, &stats);
	assert(stats.ctx_switches == 10.0);
	assert(stats.interrupts == 20.0);
	assert(stats.soft_interrupts == 30.0);
	/* Summary sysstat does not imply per-CPU IRQ data. */
	assert(isnan(stats.per_cpu_irq[0]));

	snap.counters.sysstat_valid = 0;
	calculate_interval_stats(&snap, &stats);
	assert(isnan(stats.ctx_switches));
	assert(isnan(stats.interrupts));
	assert(isnan(stats.soft_interrupts));

	snap.counters.sysstat_valid = 1;
	snap.counters.ctx_switches += 40;
	snap.counters.interrupts += 50;
	snap.counters.soft_interrupts += 60;
	calculate_interval_stats(&snap, &stats);
	assert(isnan(stats.ctx_switches));

	snap.counters.ctx_switches += 1;
	snap.counters.interrupts += 2;
	snap.counters.soft_interrupts += 3;
	calculate_interval_stats(&snap, &stats);
	assert(stats.ctx_switches == 1.0);
	assert(stats.interrupts == 2.0);
	assert(stats.soft_interrupts == 3.0);

	cleanup_aggregator();
}

static void test_pmu_failure_and_counter_reset_are_unavailable(void)
{
	struct sys_snapshot snap;
	struct interval_stats stats;
	uint64_t per_cpu[1][MAX_PMU_EVENTS] = {{0}};
	unsigned char per_cpu_valid[1] = {1};

	seed_one_cpu();
	init_aggregator();
	init_single_cpu_snapshot(&snap);
	snap.counters.pmu_count = 1;
	snap.counters.pmu_per_cpu = per_cpu;
	snap.counters.pmu_per_cpu_valid = per_cpu_valid;
	snap.counters.pmu_valid = 1;
	snap.counters.pmu[0] = 100;
	per_cpu[0][0] = 100;

	calculate_interval_stats(&snap, &stats);
	assert(stats.pmu_valid == 1);
	assert(stats.per_cpu_pmu_valid[0] == 1);
	assert(stats.pmu_delta[0] == 100);
	assert(stats.per_cpu_pmu[0][0] == 100);

	snap.counters.pmu_valid = 0;
	per_cpu_valid[0] = 0;
	calculate_interval_stats(&snap, &stats);
	assert(stats.pmu_valid == 0);
	assert(stats.per_cpu_pmu_valid[0] == 0);

	snap.counters.pmu_valid = 1;
	per_cpu_valid[0] = 1;
	snap.counters.pmu[0] = 125;
	per_cpu[0][0] = 125;
	calculate_interval_stats(&snap, &stats);
	assert(stats.pmu_valid == 1);
	assert(stats.per_cpu_pmu_valid[0] == 1);
	assert(stats.pmu_delta[0] == 25);
	assert(stats.per_cpu_pmu[0][0] == 25);

	/* A reset/wrap must never be rendered as a zero-valued valid sample. */
	snap.counters.pmu[0] = 1;
	per_cpu[0][0] = 1;
	calculate_interval_stats(&snap, &stats);
	assert(stats.pmu_valid == 0);
	assert(stats.per_cpu_pmu_valid[0] == 0);

	cleanup_aggregator();
}

static void test_pmu_scaling_is_exact_and_overflow_recovers(void)
{
	uint64_t totals[2] = {0, 0};
	uint64_t deltas[2] = {9007199254740993ULL, 7};
	struct sys_snapshot snap;
	struct interval_stats stats;
	uint64_t per_cpu[1][MAX_PMU_EVENTS] = {{0}};
	unsigned char valid[1] = {1};

	/* Above double's exact-integer range, including a half-integer result. */
	assert(pmu_accumulate_interval_counts(totals, deltas, 2, 3, 2) == 0);
	assert(totals[0] == 13510798882111490ULL);
	assert(totals[1] == 11);

	/* Even an unscaled UINT64_MAX fits exactly. */
	totals[0] = 0;
	deltas[0] = UINT64_MAX;
	assert(pmu_accumulate_interval_counts(totals, deltas, 1, 1, 1) == 0);
	assert(totals[0] == UINT64_MAX);

	/* Scaling overflow clears the entire group, not a clipped/partial value. */
	totals[1] = 123;
	assert(pmu_accumulate_interval_counts(totals, deltas, 2, 2, 1) < 0);
	assert(totals[0] == 0 && totals[1] == 0);

	/* The second event overflows after the first event would have succeeded. */
	totals[0] = 10;
	totals[1] = UINT64_MAX - 6;
	deltas[0] = 5;
	deltas[1] = 7;
	assert(pmu_accumulate_interval_counts(totals, deltas, 2, 1, 1) < 0);
	assert(totals[0] == 0 && totals[1] == 0);

	assert(pmu_accumulate_interval_counts(totals, deltas, 2, 1, 2) < 0);
	assert(pmu_accumulate_interval_counts(totals, deltas, 2, 1, 0) < 0);
	assert(pmu_accumulate_interval_counts(totals, deltas, 0, 1, 1) < 0);
	assert(pmu_accumulate_interval_counts(totals, deltas,
		MAX_PMU_EVENTS + 1, 1, 1) < 0);

	/* Verify an epoch reset reaches the aggregator as a gap, then recovers. */
	seed_one_cpu();
	init_aggregator();
	init_single_cpu_snapshot(&snap);
	snap.counters.pmu_count = 2;
	snap.counters.pmu_per_cpu = per_cpu;
	snap.counters.pmu_per_cpu_valid = valid;
	snap.counters.pmu_valid = 1;
	per_cpu[0][0] = UINT64_MAX - 1;
	per_cpu[0][1] = 100;
	calculate_interval_stats(&snap, &stats);

	valid[0] = pmu_accumulate_interval_counts(per_cpu[0], deltas, 2, 1, 1) == 0;
	snap.counters.pmu_valid = valid[0];
	calculate_interval_stats(&snap, &stats);
	assert(stats.pmu_valid == 0 && stats.per_cpu_pmu_valid[0] == 0);
	assert(per_cpu[0][0] == 0 && per_cpu[0][1] == 0);

	valid[0] = pmu_accumulate_interval_counts(per_cpu[0], deltas, 2, 1, 1) == 0;
	snap.counters.pmu_valid = valid[0];
	calculate_interval_stats(&snap, &stats);
	assert(stats.pmu_valid == 1 && stats.per_cpu_pmu_valid[0] == 1);
	assert(stats.pmu_delta[0] == 5 && stats.pmu_delta[1] == 7);
	assert(stats.per_cpu_pmu[0][0] == 5 && stats.per_cpu_pmu[0][1] == 7);
	cleanup_aggregator();
}

static void test_summary_pmu_survives_lifetime_sum_overflow(void)
{
	struct sys_snapshot snap = {0};
	struct interval_stats stats;
	uint64_t per_cpu[2][MAX_PMU_EVENTS] = {{0}};
	unsigned char valid[2] = {1, 1};

	seed_one_cpu();
	init_aggregator();
	snap.cpu_count = 2;
	snap.effective_cpu_count = 2;
	snap.interval_delta_us = 1000000ULL;
	snap.counters.pmu_count = 1;
	snap.counters.pmu_per_cpu = per_cpu;
	snap.counters.pmu_per_cpu_valid = valid;
	snap.counters.pmu_valid = 1;
	snap.counters.pmu[0] = ULLONG_MAX;
	per_cpu[0][0] = ULLONG_MAX / 2 + 1;
	per_cpu[1][0] = ULLONG_MAX / 2 + 1;
	calculate_interval_stats(&snap, &stats);
	/* The interval itself overflows: never publish a partial summary. */
	assert(!stats.pmu_valid);

	per_cpu[0][0] += 75;
	per_cpu[1][0] += 25;
	calculate_interval_stats(&snap, &stats);
	assert(stats.pmu_valid);
	assert(stats.pmu_delta[0] == 100);

	/* A single reset must invalidate the whole summary even if its sum rose. */
	per_cpu[0][0] = 1;
	per_cpu[1][0] += 200;
	calculate_interval_stats(&snap, &stats);
	assert(!stats.pmu_valid);
	assert(!stats.per_cpu_pmu_valid[0]);
	assert(stats.per_cpu_pmu_valid[1]);

	per_cpu[0][0] += 30;
	per_cpu[1][0] += 40;
	calculate_interval_stats(&snap, &stats);
	assert(stats.pmu_valid);
	assert(stats.pmu_delta[0] == 70);
	cleanup_aggregator();
}

static void test_ipc_requires_cycles_and_instructions(void)
{
	struct sys_snapshot snap;
	struct interval_stats stats;

	seed_one_cpu();
	init_aggregator();
	(void)init_pmu_events("cycles");
	assert(get_pmu_event_count() == 1);
	init_single_cpu_snapshot(&snap);
	snap.counters.pmu_count = 1;
	snap.counters.pmu_valid = 1;
	snap.counters.pmu[0] = 100;

	calculate_interval_stats(&snap, &stats);
	assert(stats.pmu_valid == 1);
	assert(isnan(stats.ipc));

	close_pmu_events();
	cleanup_aggregator();
}

static void test_pmu_raises_soft_fd_limit_for_large_tracked_set(void)
{
	pid_t pid = fork();
	int status;

	assert(pid >= 0);
	if (pid == 0) {
		struct cpu_inventory_seed cpus[64];
		struct rlimit limit;
		struct rlimit lowered;
		rlim_t expected = 64 * 2 + 64;

		if (getrlimit(RLIMIT_NOFILE, &limit) < 0 || limit.rlim_max < 64)
			_exit(0);
		lowered = limit;
		lowered.rlim_cur = 64;
		if (setrlimit(RLIMIT_NOFILE, &lowered) < 0)
			_exit(0);

		for (int i = 0; i < 64; i++) {
			cpus[i].cpu_id = i;
			cpus[i].present = 1;
			cpus[i].online = 1;
			cpus[i].package_id = 0;
			cpus[i].core_id = i;
			cpus[i].numa_node = 0;
		}
		cpu_inventory_seed(cpus, 64);
		(void)init_pmu_events("cycles,instructions");
		if (getrlimit(RLIMIT_NOFILE, &limit) < 0)
			_exit(1);
		if (limit.rlim_max != RLIM_INFINITY && expected > limit.rlim_max)
			expected = limit.rlim_max;
		close_pmu_events();
		_exit(limit.rlim_cur >= expected ? 0 : 1);
	}

	assert(waitpid(pid, &status, 0) == pid);
	assert(WIFEXITED(status));
	assert(WEXITSTATUS(status) == 0);
}


static void test_package_mapping_refreshes_topology_and_output_selection(void)
{
	struct cpu_inventory_seed cpus[4] = {
		{20, 1, 1, INT_MAX, 0, 0},
		{0, 1, 1, 90, 0, 0},
		{4, 1, 1, INT_MAX, 0, 0},
		{8, 1, 1, -1, 0, 0},
	};
	struct cpu_freq_info freqs[4];
	struct sys_snapshot snap;
	struct interval_stats stats;
	struct cpu_inventory_seed replacement = {4, 1, 1, 100, 0, 0};

	assert(set_cpu_inventory_filter(NULL) == 0);
	assert(cpu_inventory_seed(cpus, 4) == 0);
	set_aggregator_package_output(1);
	init_aggregator();
	memset(&snap, 0, sizeof(snap));
	memset(freqs, 0, sizeof(freqs));
	snap.cpu_count = 4;
	snap.effective_cpu_count = 4;
	snap.freqs = freqs;
	for (int i = 0; i < 4; i++) {
		freqs[i].cur_freq = (unsigned int)(i + 1) * 1000000U;
		freqs[i].cur_freq_valid = 1;
	}
	calculate_interval_stats(&snap, &stats);
	assert(stats.package_count == 2);
	assert(stats.packages[0].package_id == 90);
	assert(stats.packages[0].cpu_count == 1);
	assert(stats.packages[0].avg_mhz == 1000.0);
	assert(stats.packages[1].package_id == INT_MAX);
	assert(stats.packages[1].cpu_count == 2);
	assert(stats.packages[1].avg_mhz == 3000.0);
	assert(isnan(stats.packages[0].idle_percent));
	assert(isnan(stats.packages[1].busy_percent));

	/* A changed assignment must refresh the map even at the same CPU count. */
	cpu_catalog_get_by_id(0)->package_id = 5;
	cpu_catalog_get_by_id(8)->package_id = INT_MAX;
	calculate_interval_stats(&snap, &stats);
	assert(stats.package_count == 2);
	assert(stats.packages[0].package_id == 5);
	assert(stats.packages[1].package_id == INT_MAX);
	assert(stats.packages[1].cpu_count == 3);
	assert(stats.packages[1].avg_mhz == 3000.0);

	set_aggregator_package_output(0);
	calculate_interval_stats(&snap, &stats);
	assert(stats.package_count == 0);
	assert(stats.avg_mhz == 2500.0);
	assert(stats.per_cpu_mhz[3] == 4000.0);
	set_aggregator_package_output(1);
	calculate_interval_stats(&snap, &stats);
	assert(stats.package_count == 2);
	assert(stats.packages[1].cpu_count == 3);

	/* A replacement catalog and missing source must not expose stale values. */
	assert(cpu_inventory_seed(&replacement, 1) == 0);
	snap.cpu_count = 1;
	snap.effective_cpu_count = 1;
	freqs[0].cur_freq_valid = 0;
	calculate_interval_stats(&snap, &stats);
	assert(stats.package_count == 1);
	assert(stats.packages[0].package_id == 100);
	assert(stats.packages[0].cpu_count == 1);
	assert(isnan(stats.packages[0].avg_mhz));
	assert(isnan(stats.per_cpu_mhz[0]));
	assert(!stats.per_cpu_pmu_valid[0] && !stats.pmu_valid);

	snap.effective_cpu_count = 0;
	calculate_interval_stats(&snap, &stats);
	assert(stats.package_count == 0);
	assert(isnan(stats.avg_mhz));
	cleanup_aggregator();
}

static void test_package_mapping_at_full_filtered_cpu_limit(void)
{
	struct cpu_inventory_seed cpus[MAX_CPUS];
	struct cpu_freq_info freqs[MAX_CPUS];
	struct sys_snapshot snap;
	struct interval_stats stats;

	for (int i = 0; i < MAX_CPUS; i++) {
		int cpu_id = MAX_CPUS - i - 1;

		cpus[i] = (struct cpu_inventory_seed){
			cpu_id, 1, 1, INT_MAX - cpu_id * 1000, 0, 0,
		};
	}
	assert(set_cpu_inventory_filter("0-1023") == 0);
	assert(cpu_inventory_seed(cpus, MAX_CPUS) == 0);
	init_aggregator();
	memset(&snap, 0, sizeof(snap));
	memset(freqs, 0, sizeof(freqs));
	snap.cpu_count = MAX_CPUS;
	snap.effective_cpu_count = MAX_CPUS;
	snap.freqs = freqs;
	for (int i = 0; i < MAX_CPUS; i++) {
		freqs[i].cur_freq = 1000000U + (unsigned int)i * 1000U;
		freqs[i].cur_freq_valid = 1;
	}
	calculate_interval_stats(&snap, &stats);
	assert(stats.package_count == MAX_CPUS);
	for (int i = 0; i < MAX_CPUS; i++) {
		assert(stats.packages[i].package_id == INT_MAX - i * 1000);
		assert(stats.packages[i].cpu_count == 1);
		assert(stats.packages[i].avg_mhz == 1000.0 + i);
		freqs[i].cur_freq_valid = 0;
	}
	calculate_interval_stats(&snap, &stats);
	for (int i = 0; i < MAX_CPUS; i++)
		assert(isnan(stats.packages[i].avg_mhz));
	assert(set_cpu_inventory_filter(NULL) == 0);
	cleanup_aggregator();
}

/* ============================================================================
 * Main
 * ============================================================================ */

int main(void)
{
	test_checked_numeric_readers_reject_malformed_values();
	test_checked_string_reader_rejects_truncation();
	test_idle_states_are_independent();
	test_cpuidle_interval_delta_helpers();
	test_frequency_sample_handles_max_value();
	test_aggregator_ratios();
	test_aggregator_sparse_package_ids();
	test_package_aggregation_does_not_silently_stop_at_sixteen();
	test_package_mapping_refreshes_topology_and_output_selection();
	test_package_mapping_at_full_filtered_cpu_limit();
	test_procstat_failure_is_unavailable_and_rebaselines();
	test_procstat_jiffy_conversion_overflow_is_unavailable();
	test_proc_stat_idle_includes_iowait();
	test_schedstat_runtime_uses_documented_field_seven();
	test_sysstat_reader_rejects_invalid_arguments();
	test_total_and_any_busy_bounds();
	test_interrupts_parser();
	test_per_cpu_irq_delta_and_rebaseline();
	test_power_failure_is_unavailable_and_rebaselines();
	test_sampling_time_arithmetic();
	test_sampling_deadline_reports_skipped_intervals();
	test_sysstat_failure_is_unavailable_and_rebaselines();
	test_pmu_failure_and_counter_reset_are_unavailable();
	test_pmu_scaling_is_exact_and_overflow_recovers();
	test_summary_pmu_survives_lifetime_sum_overflow();
	test_ipc_requires_cycles_and_instructions();
	test_pmu_raises_soft_fd_limit_for_large_tracked_set();

	printf("test_core_logic: all tests passed\n");
	return 0;
}
