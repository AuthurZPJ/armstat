/* SPDX-License-Identifier: GPL-2.0 */
/*
 * test_pmu_diagnostics.c - PMU read-path and startup diagnostics tests
 *
 * Includes pmu.c with renamed public symbols and a mock read() so the
 * scheduling classifier, warning state machine, and startup errno/fd cleanup
 * can be exercised on hosts without perf_event_open.
 */

#include <assert.h>
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/ioctl.h>
#include <sys/resource.h>
#include <sys/syscall.h>
#include <sys/types.h>

#include "cpu_inventory.h"
#include "pmu.h"

/* Rename public PMU symbols so including pmu.c does not collide with pmu.o. */
#define set_pmu_diagnostics fixture_set_pmu_diagnostics
#define pmu_diagnostics_enabled fixture_pmu_diagnostics_enabled
#define init_pmu_events fixture_init_pmu_events
#define validate_pmu_event_list fixture_validate_pmu_event_list
#define resolve_pmu_event fixture_resolve_pmu_event
#define probe_pmu_event fixture_probe_pmu_event
#define probe_pmu_event_detailed fixture_probe_pmu_event_detailed
#define probe_pmu_events fixture_probe_pmu_events
#define list_builtin_pmu_events fixture_list_builtin_pmu_events
#define get_builtin_pmu_event_count fixture_get_builtin_pmu_event_count
#define get_builtin_pmu_event_name fixture_get_builtin_pmu_event_name
#define read_all_pmu_counters fixture_read_all_pmu_counters
#define pmu_accumulate_interval_counts fixture_pmu_accumulate_interval_counts
#define pmu_classify_group_interval fixture_pmu_classify_group_interval
#define rebuild_pmu_events fixture_rebuild_pmu_events
#define pmu_is_active fixture_pmu_is_active
#define close_pmu_events fixture_close_pmu_events
#define get_pmu_event_count fixture_get_pmu_event_count
#define get_pmu_event_name fixture_get_pmu_event_name
#define read fixture_read
#define ioctl fixture_ioctl
#define syscall fixture_syscall

static ssize_t fixture_read(int fd, void *buf, size_t count);
static int fixture_ioctl(int fd, unsigned long request, ...);
#if defined(__linux__)
static long fixture_syscall(long number, ...);
#endif
void fixture_set_pmu_diagnostics(int enable);
int fixture_pmu_diagnostics_enabled(void);
int fixture_init_pmu_events(const char *events);
int fixture_validate_pmu_event_list(const char *events);
int fixture_resolve_pmu_event(const char *event, int *type,
			      unsigned long long *config);
int fixture_probe_pmu_event(const char *event);
int fixture_probe_pmu_event_detailed(const char *event, int *cpu_id,
				     int *err_out);
int fixture_probe_pmu_events(const char *events, int *cpu_id, int *err_out,
			     int *event_count);
void fixture_list_builtin_pmu_events(void);
int fixture_get_builtin_pmu_event_count(void);
const char *fixture_get_builtin_pmu_event_name(int index);
int fixture_read_all_pmu_counters(uint64_t (*values)[MAX_PMU_EVENTS],
				  unsigned char *valid, int max_cpus);
int fixture_pmu_accumulate_interval_counts(uint64_t *totals,
					   const uint64_t *deltas,
					   int count, uint64_t time_enabled,
					   uint64_t time_running);
enum pmu_group_interval fixture_pmu_classify_group_interval(uint64_t enabled_delta,
							    uint64_t running_delta);
int fixture_rebuild_pmu_events(void);
int fixture_pmu_is_active(void);
void fixture_close_pmu_events(void);
int fixture_get_pmu_event_count(void);
const char *fixture_get_pmu_event_name(int index);

#include "../src/platform/pmu.c"

#undef set_pmu_diagnostics
#undef pmu_diagnostics_enabled
#undef init_pmu_events
#undef validate_pmu_event_list
#undef resolve_pmu_event
#undef probe_pmu_event
#undef probe_pmu_event_detailed
#undef probe_pmu_events
#undef list_builtin_pmu_events
#undef get_builtin_pmu_event_count
#undef get_builtin_pmu_event_name
#undef read_all_pmu_counters
#undef pmu_accumulate_interval_counts
#undef pmu_classify_group_interval
#undef rebuild_pmu_events
#undef pmu_is_active
#undef close_pmu_events
#undef get_pmu_event_count
#undef get_pmu_event_name
#undef read
#undef ioctl
#undef syscall

struct fake_group {
	uint64_t enabled;
	uint64_t running;
	uint64_t values[MAX_PMU_EVENTS];
};

static struct fake_group fake_reads[32];
static int fake_read_count;
static int fake_read_index;

static void add_fake_read(uint64_t enabled, uint64_t running,
			  uint64_t value0, uint64_t value1)
{
	struct fake_group *group;

	assert(fake_read_count < (int)(sizeof(fake_reads) /
				      sizeof(fake_reads[0])));
	group = &fake_reads[fake_read_count++];
	memset(group, 0, sizeof(*group));
	group->enabled = enabled;
	group->running = running;
	group->values[0] = value0;
	group->values[1] = value1;
}

static ssize_t fixture_read(int fd, void *buf, size_t count)
{
	struct perf_group_read_data *group_data = buf;
	const struct fake_group *fake;
	size_t bytes;

	(void)fd;
	if (fake_read_index >= fake_read_count)
		return 0;

	fake = &fake_reads[fake_read_index++];
	bytes = (size_t)(3 + pmu_event_count) * sizeof(uint64_t);
	assert(count >= bytes);
	memset(buf, 0, count);
	group_data->nr = (uint64_t)pmu_event_count;
	group_data->time_enabled = fake->enabled;
	group_data->time_running = fake->running;
	for (int event = 0; event < pmu_event_count; event++)
		group_data->values[event] = fake->values[event];
	return (ssize_t)bytes;
}

static int fixture_ioctl(int fd, unsigned long request, ...)
{
	(void)fd;
	(void)request;
	return 0;
}

struct stderr_capture {
	FILE *file;
	int saved_fd;
};

static void begin_stderr_capture(struct stderr_capture *capture)
{
	fflush(stderr);
	capture->file = tmpfile();
	assert(capture->file != NULL);
	capture->saved_fd = dup(STDERR_FILENO);
	assert(capture->saved_fd >= 0);
	assert(dup2(fileno(capture->file), STDERR_FILENO) >= 0);
}

static char *end_stderr_capture(struct stderr_capture *capture)
{
	long size;
	char *text;

	fflush(stderr);
	assert(dup2(capture->saved_fd, STDERR_FILENO) >= 0);
	close(capture->saved_fd);
	assert(fseek(capture->file, 0, SEEK_END) == 0);
	size = ftell(capture->file);
	assert(size >= 0);
	rewind(capture->file);
	text = malloc((size_t)size + 1);
	assert(text != NULL);
	assert(fread(text, 1, (size_t)size, capture->file) == (size_t)size);
	text[size] = '\0';
	fclose(capture->file);
	return text;
}

static int count_occurrences(const char *text, const char *needle)
{
	int count = 0;
	size_t needle_len = strlen(needle);

	for (const char *p = text; (p = strstr(p, needle)) != NULL; p += needle_len)
		count++;
	return count;
}

static void reset_pmu_fixture(void)
{
	/* Avoid closing fake fd numbers from a previous scenario. */
	pmu_cpu_count = 0;
	fixture_close_pmu_events();
	fake_read_count = 0;
	fake_read_index = 0;
	pmu_event_count = 2;
	pmu_cpu_count = 1;
	pmu_diagnostics = 1;
	pmu_unscheduled_reported = 0;
	pmu_unscheduled_streak = 0;
	pmu_partial_unscheduled_reported = 0;
	pmu_partial_unscheduled_streak = 0;
	memset(pmu_has_baseline, 0, sizeof(pmu_has_baseline));
	memset(pmu_prev_raw, 0, sizeof(pmu_prev_raw));
	memset(pmu_scaled_totals, 0, sizeof(pmu_scaled_totals));
	memset(pmu_prev_time_enabled, 0, sizeof(pmu_prev_time_enabled));
	memset(pmu_prev_time_running, 0, sizeof(pmu_prev_time_running));
	memset(pmu_fds, 0xff, sizeof(pmu_fds));
	pmu_fds[0][0] = 100;
	pmu_fds[0][1] = 101;
}

static int read_fixture_pmu(uint64_t values[2][MAX_PMU_EVENTS],
			    unsigned char valid[2], int max_cpus)
{
	return fixture_read_all_pmu_counters(values, valid, max_cpus);
}

static void test_classification(void)
{
	assert(fixture_pmu_classify_group_interval(0, 0) ==
	       PMU_GROUP_INTERVAL_NO_TIME);
	assert(fixture_pmu_classify_group_interval(0, 100) ==
	       PMU_GROUP_INTERVAL_NO_TIME);
	assert(fixture_pmu_classify_group_interval(100, 0) ==
	       PMU_GROUP_INTERVAL_UNSCHEDULED);
	assert(fixture_pmu_classify_group_interval(100, 100) ==
	       PMU_GROUP_INTERVAL_RAN);
	assert(fixture_pmu_classify_group_interval(100, 50) ==
	       PMU_GROUP_INTERVAL_RAN);
	assert(fixture_pmu_classify_group_interval(UINT64_MAX, UINT64_MAX) ==
	       PMU_GROUP_INTERVAL_RAN);
}

static void test_all_cpus_unscheduled_warning_rearms_after_recovery(void)
{
	uint64_t values[2][MAX_PMU_EVENTS];
	unsigned char valid[2];
	struct stderr_capture capture;
	char *diagnostics;
	int result;

	reset_pmu_fixture();
	/* Baseline, two unscheduled intervals, a third unscheduled interval,
	 * recovery, then a new two-interval unscheduled episode. */
	add_fake_read(100, 0, 0, 0);
	add_fake_read(200, 0, 0, 0);
	add_fake_read(300, 0, 0, 0);
	add_fake_read(400, 0, 0, 0);
	add_fake_read(500, 100, 10, 20);
	add_fake_read(600, 100, 10, 20);
	add_fake_read(700, 100, 10, 20);

	begin_stderr_capture(&capture);
	result = read_fixture_pmu(values, valid, 2);
	assert(result < 0 && valid[0] == 0);
	result = read_fixture_pmu(values, valid, 2);
	assert(result < 0 && valid[0] == 0);
	result = read_fixture_pmu(values, valid, 2);
	assert(result < 0 && valid[0] == 0);
	result = read_fixture_pmu(values, valid, 2);
	assert(result < 0 && valid[0] == 0);
	result = read_fixture_pmu(values, valid, 2);
	assert(result == 0 && valid[0] == 1);
	assert(values[0][0] == 10 && values[0][1] == 20);
	result = read_fixture_pmu(values, valid, 2);
	assert(result < 0 && valid[0] == 0);
	result = read_fixture_pmu(values, valid, 2);
	assert(result < 0 && valid[0] == 0);
	diagnostics = end_stderr_capture(&capture);

	assert(count_occurrences(diagnostics,
				 "was not scheduled on all 1 measured CPU(s)") == 2);
	assert(count_occurrences(diagnostics, "2 consecutive intervals") == 2);
	assert(strstr(diagnostics, "remain unavailable") == NULL);
	assert(strstr(diagnostics, "time_running did not advance") != NULL);
	free(diagnostics);
	pmu_cpu_count = 0;
	fixture_close_pmu_events();
}

static void test_partial_unscheduled_warning_rearms_after_recovery(void)
{
	uint64_t values[2][MAX_PMU_EVENTS];
	unsigned char valid[2];
	struct stderr_capture capture;
	char *diagnostics;
	int result;

	reset_pmu_fixture();
	pmu_cpu_count = 2;
	memset(pmu_fds, 0xff, sizeof(pmu_fds));
	pmu_fds[0][0] = 100;
	pmu_fds[1][0] = 101;

	/* CPU0 runs; CPU1 is unscheduled. Baseline for both, three partial
	 * intervals, a fully valid interval, then a new partial episode. */
	add_fake_read(100, 100, 10, 20);
	add_fake_read(100, 100, 10, 20);
	add_fake_read(200, 200, 20, 40);
	add_fake_read(200, 100, 10, 20);
	add_fake_read(300, 300, 30, 60);
	add_fake_read(300, 100, 10, 20);
	add_fake_read(400, 400, 40, 80);
	add_fake_read(400, 100, 10, 20);
	add_fake_read(500, 500, 50, 100);
	add_fake_read(500, 200, 20, 40);
	add_fake_read(600, 600, 60, 120);
	add_fake_read(600, 200, 20, 40);
	add_fake_read(700, 700, 70, 140);
	add_fake_read(700, 200, 20, 40);

	begin_stderr_capture(&capture);
	result = read_fixture_pmu(values, valid, 2);
	assert(result < 0 && valid[0] == 0 && valid[1] == 0);
	result = read_fixture_pmu(values, valid, 2);
	assert(result == 0 && valid[0] == 1 && valid[1] == 0);
	result = read_fixture_pmu(values, valid, 2);
	assert(result == 0 && valid[0] == 1 && valid[1] == 0);
	result = read_fixture_pmu(values, valid, 2);
	assert(result == 0 && valid[0] == 1 && valid[1] == 0);
	result = read_fixture_pmu(values, valid, 2);
	assert(result == 0 && valid[0] == 1 && valid[1] == 1);
	result = read_fixture_pmu(values, valid, 2);
	assert(result == 0 && valid[0] == 1 && valid[1] == 0);
	result = read_fixture_pmu(values, valid, 2);
	assert(result == 0 && valid[0] == 1 && valid[1] == 0);
	diagnostics = end_stderr_capture(&capture);

	assert(count_occurrences(diagnostics,
				 "was not scheduled on 1 of 2 measured CPU(s)") == 2);
	assert(count_occurrences(diagnostics, "2 consecutive intervals") == 2);
	assert(strstr(diagnostics, "summary PMU/IPC requires all selected CPUs") != NULL);
	free(diagnostics);
	pmu_cpu_count = 0;
	fixture_close_pmu_events();
}

static void test_unscheduled_warning_respects_diagnostics_gate(void)
{
	uint64_t values[2][MAX_PMU_EVENTS];
	unsigned char valid[2];
	struct stderr_capture capture;
	char *diagnostics;

	reset_pmu_fixture();
	pmu_diagnostics = 0;
	add_fake_read(100, 0, 0, 0);
	add_fake_read(200, 0, 0, 0);
	add_fake_read(300, 0, 0, 0);

	begin_stderr_capture(&capture);
	assert(read_fixture_pmu(values, valid, 2) < 0);
	assert(read_fixture_pmu(values, valid, 2) < 0);
	assert(read_fixture_pmu(values, valid, 2) < 0);
	diagnostics = end_stderr_capture(&capture);

	assert(diagnostics[0] == '\0');
	free(diagnostics);
	pmu_cpu_count = 0;
	fixture_close_pmu_events();
}

#if defined(__linux__)
static int fixture_open_fds[8];
static int fixture_open_fd_count;
static int fixture_syscall_calls;
static int fixture_syscall_fail_at = -1;
static int fixture_syscall_errno = EIO;

static long fixture_syscall(long number, ...)
{
	va_list args;
	void *attr;
	int pid;
	int cpu;
	int group_fd;
	unsigned long flags;
	int fd;

	(void)number;
	va_start(args, number);
	attr = va_arg(args, void *);
	pid = va_arg(args, int);
	cpu = va_arg(args, int);
	group_fd = va_arg(args, int);
	flags = va_arg(args, unsigned long);
	va_end(args);
	(void)attr;
	(void)pid;
	(void)cpu;
	(void)group_fd;
	(void)flags;

	if (fixture_syscall_calls++ == fixture_syscall_fail_at) {
		errno = fixture_syscall_errno;
		return -1;
	}
	fd = open("/dev/null", O_RDONLY | O_CLOEXEC);
	if (fd >= 0 && fixture_open_fd_count < (int)(sizeof(fixture_open_fds) /
						     sizeof(fixture_open_fds[0])))
		fixture_open_fds[fixture_open_fd_count++] = fd;
	return fd;
}

static void reset_probe_api_fixture(void)
{
	pmu_cpu_count = 0;
	fixture_close_pmu_events();
	pmu_diagnostics = 0;
	fixture_open_fd_count = 0;
	fixture_syscall_calls = 0;
	fixture_syscall_fail_at = -1;
	fixture_syscall_errno = EIO;
}

static void assert_fixture_fds_closed(void)
{
	for (int i = 0; i < fixture_open_fd_count; i++) {
		errno = 0;
		assert(fcntl(fixture_open_fds[i], F_GETFD) == -1);
		assert(errno == EBADF);
	}
}

static void test_probe_pmu_events_success_and_failures(void)
{
	struct cpu_inventory_seed cpus[2] = {
		{ .cpu_id = 0, .present = 1, .online = 1 },
		{ .cpu_id = 4, .present = 1, .online = 1 },
	};
	int cpu_id;
	int error;
	int count;

	assert(set_cpu_inventory_filter(NULL) == 0);
	assert(cpu_inventory_seed(cpus, 2) == 0);

	/* Successful open-only group probe closes every fd and leaves no state. */
	reset_probe_api_fixture();
	assert(fixture_probe_pmu_events("cycles,instructions", &cpu_id,
					&error, &count) == 0);
	assert(cpu_id == 0 && error == 0 && count == 2);
	assert(fixture_syscall_calls == 2 && fixture_open_fd_count == 2);
	assert_fixture_fds_closed();
	assert(fixture_get_pmu_event_count() == 0);
	assert(!fixture_pmu_is_active());
	assert(pmu_cpu_count == 0);
	assert(pmu_event_spec == NULL);

	/* Leader failure: no fd opened; errno and event count are reported. */
	reset_probe_api_fixture();
	fixture_syscall_fail_at = 0;
	fixture_syscall_errno = EACCES;
	assert(fixture_probe_pmu_events("cycles,instructions", &cpu_id,
					&error, &count) == -1);
	assert(cpu_id == 0 && error == EACCES && count == 2);
	assert(fixture_syscall_calls == 1 && fixture_open_fd_count == 0);
	assert(fixture_get_pmu_event_count() == 0);
	assert(pmu_cpu_count == 0);

	/* Member failure: the already opened leader is closed before return. */
	reset_probe_api_fixture();
	fixture_syscall_fail_at = 1;
	fixture_syscall_errno = EMFILE;
	assert(fixture_probe_pmu_events("cycles,instructions", &cpu_id,
					&error, &count) == -1);
	assert(cpu_id == 0 && error == EMFILE && count == 2);
	assert(fixture_syscall_calls == 2 && fixture_open_fd_count == 1);
	assert_fixture_fds_closed();
	assert(fixture_get_pmu_event_count() == 0);
	assert(pmu_cpu_count == 0);

	/* A parse failure must not inherit a stale errno from the caller. */
	reset_probe_api_fixture();
	errno = EACCES;
	assert(fixture_probe_pmu_events("bogus-event", &cpu_id,
					&error, &count) == -1);
	assert(cpu_id == -1 && error == EINVAL && errno == EINVAL);
	assert(fixture_open_fd_count == 0);
	assert(fixture_get_pmu_event_count() == 0);

	/* Detailed single-event probe reports the CPU, errno, and closes its fd. */
	reset_probe_api_fixture();
	cpu_id = -1;
	error = -1;
	assert(fixture_probe_pmu_event_detailed("cycles", &cpu_id, &error) == 0);
	assert(cpu_id == 0 && error == 0);
	assert(fixture_syscall_calls == 1 && fixture_open_fd_count == 1);
	assert_fixture_fds_closed();

	/* No tracked CPU: both probe APIs report ENODEV without opening perf. */
	assert(set_cpu_inventory_filter("1023") == 0);
	assert(cpu_inventory_seed(cpus, 2) == 0);
	assert(get_tracked_cpu_count() == 0);
	reset_probe_api_fixture();
	assert(fixture_probe_pmu_event_detailed("cycles", &cpu_id, &error) == -1);
	assert(cpu_id == -1 && error == ENODEV);
	assert(fixture_probe_pmu_events("cycles", &cpu_id, &error, &count) == -1);
	assert(cpu_id == -1 && error == ENODEV && count == 1);
	assert(fixture_syscall_calls == 0);
	assert(set_cpu_inventory_filter(NULL) == 0);

	fixture_close_pmu_events();
	cleanup_cpu_inventory();
}

static void test_init_failure_preserves_errno_and_closes_opened_fds(void)
{
	struct cpu_inventory_seed cpus[2] = {
		{ .cpu_id = 0, .present = 1, .online = 1 },
		{ .cpu_id = 4, .present = 1, .online = 1 },
	};
	struct stderr_capture capture;
	char *diagnostics;
	int result;
	int saved_errno;

	reset_pmu_fixture();
	assert(set_cpu_inventory_filter(NULL) == 0);
	assert(cpu_inventory_seed(cpus, 2) == 0);
	pmu_diagnostics = 0;
	fixture_open_fd_count = 0;
	fixture_syscall_calls = 0;
	fixture_syscall_fail_at = 3;  /* second event on CPU1 */
	fixture_syscall_errno = EMFILE;

	begin_stderr_capture(&capture);
	errno = 0;
	result = fixture_init_pmu_events("cycles,instructions");
	saved_errno = errno;
	diagnostics = end_stderr_capture(&capture);

	assert(result < 0);
	assert(saved_errno == EMFILE);
	assert(fixture_syscall_calls == 4);
	assert(fixture_open_fd_count == 3);
	assert(fixture_get_pmu_event_count() == 2);
	assert(pmu_cpu_count == 0);
	for (int i = 0; i < fixture_open_fd_count; i++) {
		errno = 0;
		assert(fcntl(fixture_open_fds[i], F_GETFD) == -1);
		assert(errno == EBADF);
	}
	assert(diagnostics[0] == '\0');

	free(diagnostics);
	fixture_close_pmu_events();
	cleanup_cpu_inventory();
}
#endif

int main(void)
{
	test_classification();
	test_all_cpus_unscheduled_warning_rearms_after_recovery();
	test_partial_unscheduled_warning_rearms_after_recovery();
	test_unscheduled_warning_respects_diagnostics_gate();
#if defined(__linux__)
	test_probe_pmu_events_success_and_failures();
	test_init_failure_preserves_errno_and_closes_opened_fds();
#endif
	puts("PMU diagnostics tests passed");
	return 0;
}
