/* SPDX-License-Identifier: GPL-2.0 */
/*
 * armstat.c - ARM Server monitoring tool: main loop and module lifecycle
 *
 * Delegates CLI parsing to armstat_cli.c.  This file is responsible for:
 *   - module initialization / cleanup ordering
 *   - the sampling interval loop
 *   - signal handling and priority boost
 *   - the --probe one-shot capability dump
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <errno.h>
#include <signal.h>
#include <time.h>
#include <limits.h>
#include <sys/resource.h>
#include <sys/wait.h>
#include <fcntl.h>

#include "armstat_cli.h"
#include "collector.h"
#include "aggregator.h"
#include "diagnostics.h"
#include "evidence.h"
#include "formatter.h"
#include "formatter_section.h"
#include "topology.h"
#include "power.h"
#include "pmu.h"
#include "cpuidle.h"
#include "cpu_inventory.h"
#include "sysstat.h"
#include "idle_backend.h"
#include "sampling_deadline.h"
#include "command.h"
#include "formatter_raw.h"
#include "sample_cache.h"
#include "probe.h"

/* ============================================================================
 * MODULE INITIALIZATION
 * ============================================================================ */

static volatile sig_atomic_t done = 0;
static volatile sig_atomic_t received_signal = 0;
static unsigned long long last_emitted_intervals;

static void signal_handler(int sig)
{
	received_signal = sig;
	done = 1;
}

static const char *signal_name(int signum)
{
	switch (signum) {
	case SIGINT:
		return "SIGINT";
	case SIGTERM:
		return "SIGTERM";
	case SIGHUP:
		return "SIGHUP";
	case SIGQUIT:
		return "SIGQUIT";
	default:
		return "signal";
	}
}

static int install_signal_handler(int signum, int respect_ignore)
{
	struct sigaction old_action;
	struct sigaction action;

	if (respect_ignore && sigaction(signum, NULL, &old_action) == 0 &&
	    old_action.sa_handler == SIG_IGN)
		return 0;

	memset(&action, 0, sizeof(action));
	action.sa_handler = signal_handler;
	sigemptyset(&action.sa_mask);
	action.sa_flags = SA_RESTART;
	if (sigaction(signum, &action, NULL) < 0) {
		diag_error("runtime.signal_setup", NULL,
			   "failed to install signal handlers: %s",
			   strerror(errno));
		return -1;
	}
	return 0;
}

static int install_interval_signal_handlers(void)
{
	/*
	 * INT/TERM/QUIT always stop a capture, even when a non-interactive shell
	 * inherited them as SIG_IGN for background jobs. HUP keeps an inherited
	 * SIG_IGN so nohup-style callers are not terminated by terminal hangup.
	 */
	if (install_signal_handler(SIGINT, 0) < 0 ||
	    install_signal_handler(SIGTERM, 0) < 0 ||
	    install_signal_handler(SIGHUP, 1) < 0 ||
	    install_signal_handler(SIGQUIT, 0) < 0)
		return -1;
	return 0;
}

static int ignore_sigpipe(void)
{
	struct sigaction sa;

	memset(&sa, 0, sizeof(sa));
	sa.sa_handler = SIG_IGN;
	sigemptyset(&sa.sa_mask);
	if (sigaction(SIGPIPE, &sa, NULL) < 0) {
		diag_error("runtime.sigpipe_setup", NULL,
			   "failed to ignore SIGPIPE: %s", strerror(errno));
		return -1;
	}

	return 0;
}

static int open_output_stream(const char *output_file)
{
	int saved_errno;

	if (!output_file)
		return 0;
	if (strcmp(output_file, "-") == 0)
		return 0;

	if (!freopen(output_file, "w", stdout)) {
		saved_errno = errno;
		diag_error("runtime.output_open",
			   "check the output path and permissions",
			   "cannot open output file %s: %s",
			   output_file, strerror(saved_errno));
		return -1;
	}

	return 0;
}

static int finalize_stdout_output(void)
{
	if (fflush(stdout) == EOF || ferror(stdout)) {
		diag_error("runtime.output_finalize", NULL,
			   "failed to finalize output: %s",
			   strerror(errno ? errno : EIO));
		return -1;
	}
	return 0;
}

/*
 * Best-effort priority boost for interval sampling.
 *
 * Match turbostat's intent: try to reduce self-induced scheduling jitter by
 * raising the process priority, but never fail armstat if permission is
 * missing. On Linux this generally requires elevated privileges to reach -20.
 *
 * Returns the previous nice value on success, or a value < -20 on failure.
 */
static int boost_sampling_priority(int target_nice)
{
	int original_priority;
	int current_priority;

	errno = 0;
	original_priority = getpriority(PRIO_PROCESS, 0);
	if (errno && original_priority == -1)
		return -21;

	if (setpriority(PRIO_PROCESS, 0, target_nice) != 0)
		return -21;

	errno = 0;
	current_priority = getpriority(PRIO_PROCESS, 0);
	if (errno && current_priority == -1)
		return -21;
	if (current_priority != target_nice)
		return -21;

	return original_priority;
}

static void report_collector_init_failure(const char *context, int error)
{
	const char *next = context ?
		"check /sys and /proc mounts/permissions and fix any configuration error above; run 'armstat --list' for field metadata." :
		"check /sys and /proc mounts/permissions, fix any configuration error above, or run 'armstat --probe'.";
	char message[512];
	int length;

	length = snprintf(message, sizeof(message),
			  "Failed to init collector%s%s",
			  context ? " for " : "", context ? context : "");
	if (error)
		snprintf(message + length, sizeof(message) - (size_t)length,
			 "\n  Last system error: %s", strerror(error));
	snprintf(message + strlen(message), sizeof(message) - strlen(message),
		 "\n  armstat requires ARM64 Linux with sysfs/procfs access.");
	diag_error("runtime.collector_init", next, "%s", message);
}

static int run_probe(struct armstat_options *opts)
{
	struct probe_report report;
	int status = -1;
	const char *requested_events;

	/* Probe discovers capabilities independently of display selections. */
	reset_columns();
	enable_cpuidle(1);
	errno = 0;
	if (init_collector() < 0) {
		int saved_errno = errno;

		report_collector_init_failure("probe", saved_errno);
		return -1;
	}

	if (init_topology() < 0)
		diag_warning("runtime.probe_topology",
			     "Failed to init topology for probe");

	requested_events = opts->pmu_events && !opts->pmu_auto ?
		opts->pmu_events : NULL;
	probe_report_collect(&report, opts->no_perf, requested_events);

	/* Do not truncate an existing output until platform probing can run. */
	if (open_output_stream(opts->output_file) < 0)
		goto out;

	if (opts->format == FORMAT_JSON)
		probe_report_print_json(&report);
	else
		probe_report_print_text(&report);
	if (finalize_stdout_output() < 0)
		goto out;
	status = 0;

out:
	close_topology();
	close_pmu_events();
	close_sysstat_fds();
	cleanup_collector();
	return status;
}

/* Diagnostic snapshots collect all available proc/sysfs sources. */
static void configure_diagnostic_columns(void)
{
	clear_columns();
	set_section_summary_mode(0);
	set_section_default_summary_output(1);
	enable_cpu(1);
	enable_freq(1);
	enable_freq_config(1);
	enable_idle(1);
	enable_idle_usage(1);
	enable_iowait(1);
	enable_cpuidle(1);
	enable_power(1);
	enable_temp(1);
	enable_sysstat(1);
}

static int init_collection_and_topology(const struct armstat_options *opts)
{
	/* Initialize collector and topology before depending on either. */
	if (opts->debug) diag_debug("Initializing collector...");
	errno = 0;
	if (init_collector() < 0) {
		int saved_errno = errno;

		report_collector_init_failure(NULL, saved_errno);
		return -1;
	}

	if (get_busy_source_mode() == BUSY_SOURCE_TASK_CLOCK) {
		diag_warning("runtime.busy_source_task_clock",
			     "--busy-source task-clock now uses /proc/schedstat runtime\n"
			     "  as a compatibility replacement for unreliable CPU-wide perf task-clock");
	}
	if (get_busy_source_mode() == BUSY_SOURCE_SCHEDSTAT ||
	    get_busy_source_mode() == BUSY_SOURCE_TASK_CLOCK) {
		diag_warning("runtime.busy_source_schedstat",
			     "schedstat runtime is settled at task switches; "
			     "Busy/Idle may miss continuously running tasks.\n"
			     "  Use --busy-source auto for normal CPU utilization monitoring.");
	} else if (opts->debug && get_busy_source_mode() == BUSY_SOURCE_AUTO) {
		diag_debug("Debug: auto busy-source uses /proc/stat on all tracked CPUs");
	}

	if (opts->debug) diag_debug("Initializing topology...");
	if (init_topology() < 0)
		diag_warning("runtime.topology_init", "Failed to init topology");

	return 0;
}

static int init_aggregation_and_formatting(const struct armstat_options *opts)
{
	if (opts->debug) diag_debug("Initializing aggregator...");
	if (init_aggregator() < 0) {
		diag_error("runtime.aggregator_init", NULL,
			   "Failed to init aggregator");
		return -1;
	}

	if (opts->debug) diag_debug("Initializing formatter...");
	update_idle_state_visibility();
	update_temp_field_visibility();
	update_power_field_labels();
	set_aggregator_package_output(!section_is_summary_mode() &&
				      section_emit_package());

	initialize_selected_pmu(opts, init_pmu_events);

	if (!opts->dump_raw && !section_has_output()) {
		diag_error("runtime.no_output_columns",
			   "run 'armstat --list' for field scopes and 'armstat --probe' for platform capabilities.\n"
			   "  If you used -S with CPU-only fields, drop -S or add summary fields; check -s/-H selections.",
			   "selected columns cannot produce data in this mode/platform");
		return -1;
	}

	return 0;
}

static void boost_interval_priority(const struct armstat_options *opts)
{
	/*
	 * Like turbostat, best-effort elevate our own priority for interval
	 * mode. Ignore failure; lack of privilege is common and not fatal.
	 */
	const int target_nice = -20;  /* highest normal nice priority */
	int original_priority = -21;

	if (!opts->command_argv && !opts->dump_raw)
		original_priority = boost_sampling_priority(target_nice);
	if (opts->debug && !opts->command_argv && !opts->dump_raw) {
		if (original_priority < -20)
			diag_debug("Priority boost unavailable; continuing at current nice");
		else
			diag_debug("Sampling priority boosted: nice %d -> -20",
				   original_priority);
	}
}

static int collect_baseline_and_open_output(
	const struct armstat_options *opts, struct sys_snapshot *snapshot)
{
	/* Phase 1: Establish baseline */
	if (collect_snapshot(snapshot) < 0) {
		diag_error("runtime.baseline_collect", NULL,
			   "failed to collect baseline snapshot");
		return -1;
	}
	if (opts->dump_raw)
		return open_output_stream(opts->output_file);

	/* Allocate per-CPU record storage only when this mode can emit CPU rows. */
	if (setup_formatter_pool(!section_is_summary_mode() && section_emit_cpu() ?
				 sys_snapshot_get_effective_cpu_count(snapshot) : 0) < 0) {
		diag_error("runtime.formatter_pool", NULL,
			   "failed to allocate formatter pool");
		return -1;
	}

	/*
	 * Phase 1b: Warm up aggregator with baseline for correct first interval delta
	 * This sets prev_counters so the FIRST real interval has correct deltas
	 * (CtxSw, IRQs, PMU, etc.)
	 */
	{
		struct interval_stats baseline_stats;
		calculate_interval_stats(snapshot, &baseline_stats);
	}

	/* Preserve an existing output file unless initialization fully succeeds. */
	if (open_output_stream(opts->output_file) < 0)
		return -1;
	/*
	 * dup2 replaces fd 1, still owned by stdout until process exit. GCC's
	 * FD analyzer does not associate the replacement with that FILE owner.
	 */
#if defined(__GNUC__) && !defined(__clang__) && __GNUC__ >= 13
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wanalyzer-fd-leak"
#endif
	if (opts->command_argv && !opts->output_file &&
	    dup2(STDERR_FILENO, STDOUT_FILENO) < 0) {
		diag_error("runtime.command_redirect", NULL,
			   "cannot direct command statistics to stderr: %s",
			   strerror(errno));
		return -1;
	}
#if defined(__GNUC__) && !defined(__clang__) && __GNUC__ >= 13
#pragma GCC diagnostic pop
#endif

	/* Print interval header only after stdout is on its final destination. */
	if (!opts->command_argv)
		print_interval_header(opts, opts->interval);

	return 0;
}

/*
 * Initialize all subsystems, then establish the baseline and output stream.
 * Call order matters: signals and column selection must be ready before any
 * collector or formatter state exists.
 */
static int init_modules(struct armstat_options *opts, struct sys_snapshot *snapshot)
{
	/*
	 * Install handlers before collector setup so a stop request arriving
	 * while the baseline is being prepared still finalizes output cleanly.
	 */
	if (install_interval_signal_handlers() < 0)
		return -1;

	set_diagnostic_counter_collection(opts->dump_raw);

	if (opts->dump_raw)
		configure_diagnostic_columns();

	if (init_collection_and_topology(opts) < 0)
		return -1;
	if (init_aggregation_and_formatting(opts) < 0)
		return -1;
	boost_interval_priority(opts);

	return collect_baseline_and_open_output(opts, snapshot);
}

/* ============================================================================
 * MAIN LOOP
 * ============================================================================ */

/*
 * Sleep for the requested interval, retrying on signal interruption.
 * Returns 1 if the caller should abort (done flag set), 0 if sleep completed,
 * or -1 on an unrecoverable sleep error.
 */
static int safe_interval_sleep(const struct timespec *ts)
{
	struct timespec remaining = *ts;

	while (!done && nanosleep(&remaining, &remaining) == -1) {
		if (errno != EINTR) {
			diag_error("runtime.interval_sleep", NULL,
				   "interval sleep failed: %s", strerror(errno));
			return -1;
		}
	}
	return done ? 1 : 0;
}

static int monotonic_now_ns(unsigned long long *now_ns)
{
	struct timespec ts;

	if (!now_ns)
		return -1;
	if (clock_gettime(CLOCK_MONOTONIC, &ts) < 0) {
		diag_error("runtime.clock", NULL,
			   "clock_gettime(CLOCK_MONOTONIC) failed: %s",
			   strerror(errno));
		return -1;
	}
	*now_ns = (unsigned long long)ts.tv_sec * 1000000000ULL +
		  (unsigned long long)ts.tv_nsec;
	return 0;
}

static int safe_sleep_until(unsigned long long deadline_ns)
{
	unsigned long long now_ns;
	unsigned long long remaining_ns;
	struct timespec remaining;

	if (monotonic_now_ns(&now_ns) < 0)
		return -1;
	if (now_ns >= deadline_ns)
		return done ? 1 : 0;

	remaining_ns = deadline_ns - now_ns;
	remaining.tv_sec = (time_t)(remaining_ns / 1000000000ULL);
	remaining.tv_nsec = (long)(remaining_ns % 1000000000ULL);
	return safe_interval_sleep(&remaining);
}

static int advance_sampling_deadline(unsigned long long *deadline_ns,
				     unsigned long long interval_ns,
				     unsigned long long *skipped)
{
	unsigned long long now_ns;

	if (monotonic_now_ns(&now_ns) < 0)
		return -1;
	if (sampling_deadline_advance_counted(deadline_ns, interval_ns, now_ns,
					      skipped) < 0) {
		diag_error("runtime.deadline_overflow", NULL,
			   "sampling deadline overflow");
		return -1;
	}
	return 0;
}

struct interval_timing {
	unsigned long long stage_start_ns;
	unsigned long long collected_ns;
	unsigned long long aggregated_ns;
	unsigned long long output_ns;
};

static int initialize_sampling_deadline(const struct armstat_options *opts,
					const struct sys_snapshot *snapshot,
					unsigned long long *interval_ns,
					unsigned long long *next_deadline_ns)
{
	*interval_ns = (unsigned long long)(opts->interval * 1000000000.0 + 0.5);
	if (*interval_ns == 0)
		*interval_ns = 1;
	if (sampling_deadline_init(snapshot->sample_monotonic_ns, *interval_ns,
				   next_deadline_ns) < 0) {
		diag_error("runtime.deadline_overflow", NULL,
			   "sampling deadline overflow");
		return -1;
	}
	return 0;
}

/*
 * Consume a snapshot whose measured interval is still zero (the initial
 * baseline or a post-topology-change rebuild) and sleep to its next deadline.
 * Returns -1 on error, 1 when a stop was requested, and 0 otherwise.
 */
static int consume_sampling_gap(struct sys_snapshot *snapshot,
				unsigned long long interval_ns,
				unsigned long long *next_deadline_ns)
{
	struct interval_stats stats;
	int sleep_result;

	/* Consume the rebuilt snapshot as the new internal baseline. */
	calculate_interval_stats(snapshot, &stats);
	*next_deadline_ns = snapshot->sample_monotonic_ns;
	if (advance_sampling_deadline(next_deadline_ns, interval_ns, NULL) < 0)
		return -1;
	sleep_result = safe_sleep_until(*next_deadline_ns);
	if (sleep_result != 0) {
		if (sleep_result < 0)
			return -1;
		return 1;
	}
	return 0;
}

static int emit_interval(const struct armstat_options *opts,
			 struct sys_snapshot *snapshot,
			 struct interval_stats *stats,
			 unsigned long long iteration,
			 unsigned long long *emitted)
{
	struct interval_record *rec;
	int output_status = 0;

	/* Output — dispatch directly to the serializer for this format */
	rec = build_interval_record(snapshot, stats, iteration);
	if (!rec) {
		diag_error("runtime.record_build", NULL,
			   "failed to build interval output record");
		return -1;
	}

	switch (opts->format) {
	case FORMAT_JSON:
		serialize_json(rec);
		break;
	case FORMAT_NDJSON:
		serialize_ndjson(rec);
		break;
	case FORMAT_CSV:
		if (serialize_csv(rec) < 0)
			output_status = -1;
		break;
	default:
		serialize_text(rec);
		break;
	}
	free_interval_record(rec);
	if (output_status < 0)
		return -1;

	if (fflush(stdout) == EOF || ferror(stdout))
		return -1;
	(*emitted)++;
	return 0;
}

static void log_interval_timing(const struct armstat_options *opts,
				unsigned long long iteration,
				const struct interval_timing *timing,
				unsigned long long skipped)
{
	struct sample_cache_slow_stats slow;
	char sweep[48];

	if (!opts->debug || !timing->stage_start_ns ||
	    timing->collected_ns < timing->stage_start_ns ||
	    timing->aggregated_ns < timing->collected_ns ||
	    timing->output_ns < timing->aggregated_ns)
		return;

	get_sample_cache_slow_stats(&slow);
	if (slow.last_sweep_us)
		snprintf(sweep, sizeof(sweep), "%.3f ms",
			 slow.last_sweep_us / 1000.0);
	else
		snprintf(sweep, sizeof(sweep), "pending");
	diag_debug("Debug: interval %llu collect=%.3f ms "
		"aggregate=%.3f ms output=%.3f ms skipped=%llu "
		"slow=%.3f ms budget=%.3f ms refreshed=%u config_reads=%u "
		"sweep=%s age=%.3f ms stale=%u unavailable=%u",
		iteration,
		(timing->collected_ns - timing->stage_start_ns) / 1000000.0,
		(timing->aggregated_ns - timing->collected_ns) / 1000000.0,
		(timing->output_ns - timing->aggregated_ns) / 1000000.0,
		skipped, slow.work_us / 1000.0, slow.time_budget_us / 1000.0,
		slow.refreshed_cpus, slow.config_reads, sweep,
		slow.max_age_us / 1000.0, slow.stale_cpus,
		slow.unavailable_cpus);
}

static int finish_sampling_output(const struct armstat_options *opts,
				  int status, unsigned long long emitted)
{
	/* Close output format (close the JSON array) */
	if (opts->format == FORMAT_JSON)
		close_machine_json();

	if (finalize_stdout_output() < 0)
		status = -1;
	if (status == 0 && received_signal && opts->iterations > 0 &&
	    emitted < (unsigned long long)opts->iterations)
		diag_info("armstat: interrupted by %s after %llu of %d requested intervals",
			  signal_name(received_signal), emitted,
			  opts->iterations);

	return status;
}

/*
 * Run the main sampling loop
 */
static int run_loop(struct armstat_options *opts, struct sys_snapshot *snapshot)
{
	struct interval_stats stats;
	unsigned long long interval_ns;
	unsigned long long next_deadline_ns;
	unsigned long long emitted = 0;
	unsigned long long iteration = 1;
	int sleep_result;
	int status = 0;

	last_emitted_intervals = 0;
	if (initialize_sampling_deadline(opts, snapshot, &interval_ns,
					 &next_deadline_ns) < 0)
		return -1;

	/* Wait for the first deadline measured from the baseline snapshot. */
	sleep_result = safe_sleep_until(next_deadline_ns);
	if (sleep_result != 0) {
		if (sleep_result < 0)
			status = -1;
		goto out;
	}

	while (!done) {
		struct interval_timing timing = {0};
		unsigned long long skipped = 0;
		int last_interval = opts->iterations > 0 &&
			iteration >= (unsigned int)opts->iterations;

		if (opts->debug)
			monotonic_now_ns(&timing.stage_start_ns);
		/* Collect raw data */
		if (collect_snapshot(snapshot) < 0) {
			diag_error("runtime.collector", NULL,
				   "sampling stopped after collector failure");
			status = -1;
			break;
		}
		if (opts->debug)
			monotonic_now_ns(&timing.collected_ns);

		/*
		 * A zero-length interval means we are still on the initial baseline
		 * sample or just rebuilt runtime state after CPU topology change.
		 * Do not render it as a normal interval, otherwise users see
		 * misleading rows such as Idle%=0 / Busy%=100 for what is really an
		 * incomplete baseline.
		 */
		if (sys_snapshot_get_interval_delta_us(snapshot) == 0) {
			int gap_result = consume_sampling_gap(snapshot, interval_ns,
							      &next_deadline_ns);

			if (gap_result < 0)
				status = -1;
			if (gap_result != 0)
				break;
			continue;
		}

		/* Calculate interval statistics */
		calculate_interval_stats(snapshot, &stats);
		if (opts->debug)
			monotonic_now_ns(&timing.aggregated_ns);

		if (emit_interval(opts, snapshot, &stats, iteration, &emitted) < 0) {
			status = -1;
			break;
		}

		if (opts->debug)
			monotonic_now_ns(&timing.output_ns);
		/* Hold an absolute cadence, skipping slots passed during output. */
		if (!last_interval &&
		    advance_sampling_deadline(&next_deadline_ns, interval_ns,
					      &skipped) < 0) {
			status = -1;
			break;
		}
		log_interval_timing(opts, iteration, &timing, skipped);

		/* Check exit condition */
		if (last_interval)
			break;
		if (iteration == ULLONG_MAX) {
			diag_error("runtime.sequence_exhausted", NULL,
				   "interval sequence exhausted");
			status = -1;
			break;
		}

		sleep_result = safe_sleep_until(next_deadline_ns);
		if (sleep_result != 0) {
			if (sleep_result < 0)
				status = -1;
			break;
		}
		iteration++;
	}

out:
	last_emitted_intervals = emitted;
	return finish_sampling_output(opts, status, emitted);
}

static int command_baseline(void *context)
{
	struct sys_snapshot *snapshot = context;
	struct interval_stats stats;

	if (done) {
		errno = EINTR;
		return -1;
	}
	if (collect_snapshot(snapshot) < 0) {
		diag_error("runtime.command_baseline", NULL,
			   "failed to collect command baseline snapshot");
		return -1;
	}
	/* Exclude initialization and reset power/counter baselines at launch. */
	reset_aggregator();
	snapshot->interval_delta_us = 0;
	calculate_interval_stats(snapshot, &stats);
	return 0;
}

static int run_command(struct armstat_options *opts,
		       struct sys_snapshot *snapshot, int child_stdout_fd)
{
	struct interval_stats stats;
	struct interval_record *rec;
	int command_status;
	int output_status = 0;

	command_status = run_monitored_command(opts->command_argv, child_stdout_fd,
					       command_baseline, snapshot);
	if (command_status < 0)
		return -1;
	if (collect_snapshot(snapshot) < 0) {
		diag_error("runtime.command_completion", NULL,
			   "failed to collect command completion snapshot");
		return -1;
	}
	if (!sys_snapshot_get_interval_delta_us(snapshot)) {
		diag_error("runtime.command_interval", NULL,
			   "command interval unavailable after CPU topology change");
		return -1;
	}
	calculate_interval_stats(snapshot, &stats);
	rec = build_interval_record(snapshot, &stats, 1);
	if (!rec) {
		diag_error("runtime.command_record", NULL,
			   "failed to build command output record");
		return -1;
	}
	if (opts->format == FORMAT_JSON) {
		serialize_json(rec);
		close_machine_json();
	} else if (opts->format == FORMAT_NDJSON) {
		serialize_ndjson(rec);
	} else if (opts->format == FORMAT_CSV) {
		output_status = serialize_csv(rec);
	} else {
		/* The banner reports the measured window, rather than the default -i. */
		print_interval_header(opts, snapshot->interval_delta_us / 1000000.0);
		serialize_text(rec);
	}
	free_interval_record(rec);
	if (finalize_stdout_output() < 0 || output_status < 0)
		return -1;
	return command_status;
}

/* ============================================================================
 * CLEANUP
 * ============================================================================ */

/*
 * Cleanup all subsystems
 */
static void cleanup_modules(struct armstat_options *opts)
{
	(void)opts;

	close_pmu_events();
	close_sysstat_fds();
	close_topology();
	cleanup_collector();
	cleanup_aggregator();
	cleanup_formatter_pool();
}

/* ============================================================================
 * MAIN ENTRY POINT
 * ============================================================================ */

static int run_listing_mode(const struct armstat_options *opts)
{
	if (open_output_stream(opts->output_file) < 0)
		return 1;
	if (opts->format == FORMAT_JSON)
		list_counters_json();
	else
		list_counters();
	return finalize_stdout_output() < 0 ? 1 : 0;
}

static int preserve_command_stdout(int *child_stdout_fd)
{
	/* Save command stdout before the monitor opens or redirects its output. */
	*child_stdout_fd = dup(STDOUT_FILENO);
	if (*child_stdout_fd < 0 ||
	    fcntl(*child_stdout_fd, F_SETFD, FD_CLOEXEC) < 0) {
		int saved_errno = errno;

		diag_error("runtime.command_stdout", NULL,
			   "cannot preserve command stdout: %s",
			   strerror(saved_errno));
		if (*child_stdout_fd >= 0) {
			close(*child_stdout_fd);
			*child_stdout_fd = -1;
		}
		return -1;
	}
	return 0;
}

static int run_selected_mode(struct armstat_options *opts,
			     struct sys_snapshot *snapshot, int child_stdout_fd)
{
	int run_result;

	if (opts->dump_raw) {
		run_result = serialize_raw_snapshot(snapshot);
		if (finalize_stdout_output() < 0)
			run_result = -1;
	} else if (opts->command_argv) {
		if (done) {
			diag_error("runtime.command_interrupted", NULL,
				   "interrupted by %s before command launch",
				   signal_name(received_signal));
			run_result = -1;
		} else {
			run_result = run_command(opts, snapshot, child_stdout_fd);
		}
	} else {
		run_result = run_loop(opts, snapshot);
	}
	return run_result;
}

static int collect_bundle_probe(struct armstat_options *opts,
				const struct evidence_bundle *bundle)
{
	struct armstat_options probe_opts = *opts;
	pid_t pid;
	int status;

	probe_opts.probe_only = 1;
	probe_opts.format = FORMAT_JSON;
	probe_opts.output_file = (char *)bundle->probe_path;
	probe_opts.bundle_dir = NULL;
	probe_opts.require_complete = 0;

	pid = fork();
	if (pid < 0) {
		diag_error("bundle.probe_fork", NULL,
			   "cannot start probe sidecar process: %s",
			   strerror(errno));
		return -1;
	}
	if (pid == 0) {
		int probe_result = run_probe(&probe_opts);

		fflush(NULL);
		_exit(probe_result < 0 ? 1 : 0);
	}

	for (;;) {
		if (waitpid(pid, &status, 0) == pid)
			break;
		if (errno == EINTR)
			continue;
		diag_error("bundle.probe_wait", NULL,
			   "failed to wait for probe sidecar: %s",
			   strerror(errno));
		return -1;
	}
	if (!WIFEXITED(status) || WEXITSTATUS(status) != 0) {
		diag_error("bundle.probe_failed",
			   "fix the probe diagnostics above, then retry; verify platform access and PMU/IPC selection",
			   "probe sidecar collection failed");
		return -1;
	}
	return 0;
}

static int capture_complete_for_exit(const struct armstat_options *opts,
				     int exit_code)
{
	if (exit_code != 0)
		return 0;
	if (opts->iterations <= 0)
		return 1;
	return last_emitted_intervals >= (unsigned long long)opts->iterations;
}

static void emit_main_result(const struct armstat_options *opts, int exit_code,
			     int capture_mode)
{
	enum diagnostics_status status;
	long long requested = -1;
	long long emitted = -1;
	int complete = -1;
	const char *interrupted_by = NULL;

	if (capture_mode) {
		requested = opts->iterations;
		emitted = (long long)last_emitted_intervals;
		complete = capture_complete_for_exit(opts, exit_code);
		if (received_signal)
			interrupted_by = signal_name(received_signal);
		if (requested > 0 && received_signal &&
		    last_emitted_intervals < (unsigned long long)requested)
			status = DIAGNOSTICS_STATUS_INTERRUPTED;
		else if (exit_code != 0)
			status = DIAGNOSTICS_STATUS_ERROR;
		else
			status = DIAGNOSTICS_STATUS_OK;
	} else {
		status = exit_code == 0 ? DIAGNOSTICS_STATUS_OK :
			DIAGNOSTICS_STATUS_ERROR;
	}
	diagnostics_emit_result(exit_code, status, requested, emitted, complete,
				interrupted_by);
}

int main(int argc, char *argv[])
{
	struct armstat_options opts = default_options;
	struct sys_snapshot snapshot;
	struct evidence_bundle bundle = {0};
	int parse_result;
	int run_result = 0;
	int child_stdout_fd = -1;
	int exit_code = 0;
	int capture_mode = 0;
	int bundle_prepared = 0;

	diagnostics_prescan_argv(argc, argv);
	diagnostics_set_mode(DIAGNOSTICS_MODE_CLI);
	/* Turn a closed output pipe into a checked EPIPE and orderly cleanup. */
	if (ignore_sigpipe() < 0) {
		exit_code = 1;
		goto finish;
	}

	/* Parse command line */
	parse_result = parse_args(argc, argv, &opts);
	if (parse_result) {
		if (parse_result < 0)
			exit_code = 1;
		else
			exit_code = finalize_stdout_output() < 0 ? 1 : 0;
		goto finish;
	}

	/* Listing static metadata does not probe the host platform. */
	if (opts.list_counters) {
		diagnostics_set_mode(DIAGNOSTICS_MODE_LIST);
		exit_code = run_listing_mode(&opts);
		goto finish;
	}

	if (opts.probe_only) {
		diagnostics_set_mode(DIAGNOSTICS_MODE_PROBE);
	} else if (opts.dump_raw) {
		diagnostics_set_mode(DIAGNOSTICS_MODE_DUMP_RAW);
	} else if (opts.command_argv) {
		diagnostics_set_mode(DIAGNOSTICS_MODE_COMMAND);
	} else if (opts.bundle_dir) {
		diagnostics_set_mode(DIAGNOSTICS_MODE_BUNDLE);
		capture_mode = 1;
	} else {
		diagnostics_set_mode(DIAGNOSTICS_MODE_INTERVAL);
		capture_mode = 1;
	}
	last_emitted_intervals = 0;

#if !defined(__aarch64__) || !defined(__linux__)
	diag_warning("runtime.platform_warning",
		     "armstat targets ARM64 Linux; most telemetry sources will be unavailable on other platforms.");
#endif

	if (apply_default_pmu_events(&opts) < 0) {
		exit_code = 1;
		goto finish;
	}

	if (opts.probe_only) {
		exit_code = run_probe(&opts) < 0 ? 1 : 0;
		goto finish;
	}
	if (opts.command_argv &&
	    preserve_command_stdout(&child_stdout_fd) < 0) {
		exit_code = 1;
		goto finish;
	}

	if (opts.bundle_dir) {
		if (evidence_bundle_create(&bundle, opts.bundle_dir,
					   opts.format) < 0) {
			exit_code = 1;
			goto finish;
		}
		bundle_prepared = 1;
		if (collect_bundle_probe(&opts, &bundle) < 0 ||
		    evidence_bundle_write_fields(&bundle) < 0 ||
		    evidence_bundle_write_version(&bundle) < 0) {
			evidence_bundle_cleanup_partial(&bundle);
			bundle_prepared = 0;
			exit_code = 1;
			goto finish;
		}
		opts.output_file = bundle.capture_path;
	}

	/* Initialize all modules */
	if (init_modules(&opts, &snapshot) < 0) {
		cleanup_modules(&opts);
		if (child_stdout_fd >= 0)
			close(child_stdout_fd);
		exit_code = 1;
		goto finish;
	}

	/* Run main sampling loop */
	run_result = run_selected_mode(&opts, &snapshot, child_stdout_fd);
	if (child_stdout_fd >= 0)
		close(child_stdout_fd);

	/* Cleanup */
	cleanup_modules(&opts);

	if (capture_mode && run_result == 0 && opts.require_complete &&
	    opts.iterations > 0 &&
	    last_emitted_intervals < (unsigned long long)opts.iterations) {
		diag_error("runtime.incomplete_capture",
			   "increase -n N or rerun without interruption",
			   "capture incomplete: emitted %llu of %d requested intervals",
			   last_emitted_intervals, opts.iterations);
		run_result = -1;
	}
	exit_code = run_result < 0 ? 1 : run_result;

finish:
	if (bundle_prepared) {
		if (evidence_bundle_write_manifest(&bundle, argc, argv,
						   opts.format,
						   opts.iterations,
						   last_emitted_intervals,
						   capture_complete_for_exit(&opts,
									     exit_code),
						   exit_code,
						   received_signal ?
						   signal_name(received_signal) :
						   NULL) < 0)
			exit_code = 1;
	}
	emit_main_result(&opts, exit_code, capture_mode);
	return exit_code;
}
