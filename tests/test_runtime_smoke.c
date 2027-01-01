// SPDX-License-Identifier: GPL-2.0
/*
 * Small runtime/output smoke tests using synthetic records.
 *
 * These tests intentionally avoid real sysfs/proc dependencies while still
 * exercising:
 *   - CLI option interactions (-S/-a/-I/--probe/--busy-source)
 *   - JSON/CSV serializer behavior on current schema/version
 */

#include <assert.h>
#include <errno.h>
#include <limits.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "armstat_cli.h"
#include "cpuidle.h"
#include "formatter.h"
#include "formatter_section.h"
#include "idle_backend.h"
#include "cpu_inventory.h"
#include "cpufreq.h"
#include "formatter_fields.h"
#include "pmu.h"
#include "sample_cache.h"
#include "sysstat.h"
#include "topology.h"

static int scope_has_enabled_field(enum field_scope scope, const char *field_id)
{
	struct field_desc *fields[MAX_FIELDS];
	int count;

	get_enabled_fields(scope, fields, &count);
	for (int i = 0; i < count; i++) {
		if (fields[i]->id && strcmp(fields[i]->id, field_id) == 0)
			return 1;
	}
	return 0;
}

/*
 * Count fields structurally selected by the CLI before runtime discovery
 * gating (power/temperature/uncore/idle availability).
 */
static int selected_field_count(enum field_scope scope)
{
	struct field_desc *fields = get_all_fields();
	int count = 0;

	for (int i = 0; i < get_field_count(); i++) {
		if (fields[i].scope == scope &&
		    !field_is_hidden_by_override(i))
			count++;
	}
	return count;
}

static void assert_csv_rows_are_rectangular(const char *csv)
{
	const char *line = csv;
	int expected_cells = -1;

	while (line && *line) {
		const char *p = line;
		int cells = 1;
		int quoted = 0;

		while (*p && *p != '\n') {
			if (*p == '"') {
				if (quoted && p[1] == '"')
					p++;
				else
					quoted = !quoted;
			} else if (*p == ',' && !quoted) {
				cells++;
			}
			p++;
		}
		assert(!quoted);
		if (expected_cells < 0)
			expected_cells = cells;
		else
			assert(cells == expected_cells);
		line = *p == '\n' ? p + 1 : NULL;
	}
}

static int output_line_contains(const char *output, const char *line_key,
				const char *value)
{
	const char *line = output;

	while (line && *line) {
		const char *line_end = strchr(line, '\n');
		const char *key = strstr(line, line_key);
		const char *match = strstr(line, value);

		if (key && match && (!line_end || (key < line_end && match < line_end)))
			return 1;
		line = line_end ? line_end + 1 : NULL;
	}

	return 0;
}

static int count_output_matches(const char *output, const char *needle)
{
	int count = 0;

	for (const char *match = strstr(output, needle); match;
	     match = strstr(match + strlen(needle), needle))
		count++;
	return count;
}

static void reset_test_state(void)
{
	reset_columns();
	clear_field_overrides();
	set_text_quiet(0);
	set_section_summary_mode(0);
	set_section_default_summary_output(1);
	set_text_header_interval(TEXT_HEADER_AUTO);
	enable_pmu(0);
	set_busy_source_mode(BUSY_SOURCE_AUTO);
	set_cpu_inventory_filter(NULL);
	optind = 1;
}

static int parse_test_args_result(int argc, char **argv,
				  struct armstat_options *opts)
{
	*opts = default_options;
	reset_test_state();
	return parse_args(argc, argv, opts);
}

static struct armstat_options parse_test_args(int argc, char **argv)
{
	struct armstat_options opts;

	assert(parse_test_args_result(argc, argv, &opts) == 0);
	assert(apply_default_pmu_events(&opts) == 0);
	return opts;
}

static void seed_single_cpu_inventory(void)
{
	struct cpu_inventory_seed cpus[1] = {
		{0, 1, 1, 0, 0, 0},
	};

	cpu_inventory_seed(cpus, 1);
}

static void seed_two_cpu_inventory(void)
{
	struct cpu_inventory_seed cpus[2] = {
		{0, 1, 1, 0, 0, 0},
		{4, 1, 1, 0, 1, 0},
	};

	cpu_inventory_seed(cpus, 2);
}

static void test_hotplug_rebuild_refreshes_cpufreq_state(void)
{
	set_cpu_inventory_filter(NULL);
	enable_cpuidle(0);
	close_pmu_events();
	free_sample_cache();
	close_cpufreq();

	seed_single_cpu_inventory();
	assert(init_cpufreq() == 0);
	assert(init_sample_cache(1) == 0);
	assert(get_cpufreq_tracked_count() == 1);

	seed_two_cpu_inventory();
	assert(rebuild_hotplug_dependent_state() == 0);
	assert(get_cpufreq_tracked_count() == 2);

	free_sample_cache();
	close_cpufreq();
	close_topology();
}

static void make_synthetic_record(struct interval_record *rec,
				  struct sys_snapshot *raw,
				  struct interval_stats *stats,
				  struct cpu_row *cpu_rows,
				  struct cpu_freq_info *freqs)
{
	memset(rec, 0, sizeof(*rec));
	memset(raw, 0, sizeof(*raw));
	memset(stats, 0, sizeof(*stats));
	memset(cpu_rows, 0, sizeof(*cpu_rows));
	memset(freqs, 0, sizeof(*freqs));

	seed_single_cpu_inventory();

	freqs[0].cpu_id = 0;
	freqs[0].cur_freq = 2200000;
	freqs[0].cur_freq_valid = 1;
	freqs[0].min_freq = 1700000;
	freqs[0].min_freq_valid = 1;
	freqs[0].max_freq = 2200000;
	freqs[0].max_freq_valid = 1;
	freqs[0].boost = 1;
	snprintf(freqs[0].governor, sizeof(freqs[0].governor), "performance");

	raw->cpu_count = 1;
	raw->effective_cpu_count = 1;
	raw->freqs = freqs;
	raw->interval_delta_us = 1000000ULL;
	raw->uncore_freq_hz[0] = 1600000000ULL;
	raw->uncore_freq_valid[0] = 1;
	for (int meter = 0; meter < MAX_POWER_METERS; meter++) {
		raw->power_mw[meter] = 120000 + meter * 1000;
		raw->power_valid[meter] = 1;
	}
	raw->temp_count = 1;
	raw->temps[0] = 45000;
	raw->temp_valid_mask = 1U;

	stats->avg_mhz = 2200.0;
	stats->busy_percent = 1.0;
	stats->avg_idle_percent = 99.0;
	stats->avg_iowait_percent = 0.5;
	stats->total_busy_percent = 2.0;
	stats->any_busy_min_percent = 2.0;
	stats->any_busy_max_percent = 2.0;
	for (int meter = 0; meter < MAX_POWER_METERS; meter++)
		stats->avg_power_mw[meter] = 120000 + meter * 1000;
	stats->ctx_switches = 123;
	stats->interrupts = 456;
	stats->soft_interrupts = 789;
	stats->ipc = 1.75;
	stats->per_cpu_idle[0] = 98.0;
	stats->per_cpu_busy[0] = 2.0;
	stats->per_cpu_iowait[0] = 0.5;
	stats->per_cpu_ipc[0] = 1.25;
	stats->per_cpu_irq[0] = 42.0;

	cpu_rows[0].tracked_idx = 0;
	cpu_rows[0].freq = freqs[0];
	cpu_rows[0].idle_percent = stats->per_cpu_idle[0];
	cpu_rows[0].iowait_percent = stats->per_cpu_iowait[0];
	cpu_rows[0].busy_percent = 100.0 - stats->per_cpu_idle[0];
	cpu_rows[0].ipc = stats->per_cpu_ipc[0];
	cpu_rows[0].irq = stats->per_cpu_irq[0];

	rec->interval = 1;
	rec->timestamp = 1774665600;
	rec->timestamp_ns = 1774665600123456789ULL;
	rec->duration_us = raw->interval_delta_us;
	rec->cpu_row_count = 1;
	rec->cpu_rows = cpu_rows;
	rec->temp_count = 1;
	rec->temps[0] = raw->temps[0];
	rec->temp_valid_mask = 1U;
	rec->summary.avg_mhz = stats->avg_mhz;
	for (int uid = 0; uid < MAX_UNCORE_FREQS; uid++) {
		rec->summary.uncore_freq_mhz[uid] =
			raw->uncore_freq_valid[uid] ?
			raw->uncore_freq_hz[uid] / 1000000.0 : NAN;
	}
	rec->summary.busy_percent = stats->busy_percent;
	rec->summary.idle_percent = stats->avg_idle_percent;
	rec->summary.iowait_percent = stats->avg_iowait_percent;
	rec->summary.total_busy_percent = stats->total_busy_percent;
	rec->summary.any_busy_min_percent = stats->any_busy_min_percent;
	rec->summary.any_busy_max_percent = stats->any_busy_max_percent;
	for (int meter = 0; meter < MAX_POWER_METERS; meter++)
		rec->summary.power_mw[meter] = stats->avg_power_mw[meter];
	rec->summary.ctx_switches = stats->ctx_switches;
	rec->summary.interrupts = stats->interrupts;
	rec->summary.soft_interrupts = stats->soft_interrupts;
	rec->summary.ipc = stats->ipc;
}

static char *capture_stream(FILE *stream, int stream_fd,
			    void (*emit)(void *), void *arg)
{
	FILE *tmp;
	long size;
	char *buf;
	int saved_stream;

	fflush(stream);
	tmp = tmpfile();
	assert(tmp != NULL);
	saved_stream = dup(stream_fd);
	assert(saved_stream >= 0);
	assert(dup2(fileno(tmp), stream_fd) >= 0);

	emit(arg);
	fflush(stream);

	assert(dup2(saved_stream, stream_fd) >= 0);
	close(saved_stream);

	assert(fseek(tmp, 0, SEEK_END) == 0);
	size = ftell(tmp);
	assert(size >= 0);
	assert(fseek(tmp, 0, SEEK_SET) == 0);

	buf = calloc((size_t)size + 1, 1);
	assert(buf != NULL);
	if (size > 0)
		assert(fread(buf, 1, (size_t)size, tmp) == (size_t)size);

	fclose(tmp);
	return buf;
}

static char *capture_stdout(void (*emit)(void *), void *arg)
{
	return capture_stream(stdout, STDOUT_FILENO, emit, arg);
}

static char *capture_stderr(void (*emit)(void *), void *arg)
{
	return capture_stream(stderr, STDERR_FILENO, emit, arg);
}

struct serializer_args {
	const struct interval_record *rec;
};

/*
 * Declare the synthetic record, its backing storage, and default serializer
 * arguments together.  Tests initialize the record with make_synthetic_record()
 * and may then mutate either the record or the backing arrays in place.
 */
#define SINGLE_CPU_SERIALIZER_FIXTURE() \
	struct interval_record rec; \
	struct sys_snapshot raw; \
	struct interval_stats stats; \
	struct cpu_row cpu_rows[1]; \
	struct cpu_freq_info freqs[1]; \
	struct serializer_args args = { .rec = &rec }; \
	char *output

#define MULTI_CPU_SERIALIZER_FIXTURE() \
	struct interval_record rec; \
	struct sys_snapshot raw; \
	struct interval_stats stats; \
	struct cpu_row cpu_rows[3]; \
	struct cpu_freq_info freqs[3]; \
	struct serializer_args args = { .rec = &rec }; \
	char *output

static void emit_csv_mixed_scope(void *arg)
{
	const struct serializer_args *ctx = arg;

	assert(serialize_csv(ctx->rec) == 0);
}

static void emit_rejected_csv_record(void *arg)
{
	const struct serializer_args *ctx = arg;

	assert(serialize_csv(ctx->rec) < 0);
}

static void emit_json_record(void *arg)
{
	const struct serializer_args *ctx = arg;

	serialize_json(ctx->rec);
	close_machine_json();
}

static void emit_ndjson_record(void *arg)
{
	const struct serializer_args *ctx = arg;

	serialize_ndjson(ctx->rec);
}

static void emit_two_ndjson_records(void *arg)
{
	const struct serializer_args *ctx = arg;
	struct interval_record rec = *ctx->rec;

	rec.interval = 1;
	serialize_ndjson(&rec);
	rec.interval = 2;
	serialize_ndjson(&rec);
}

static void emit_text_record(void *arg)
{
	const struct serializer_args *ctx = arg;

	serialize_text(ctx->rec);
}

static void emit_two_text_records(void *arg)
{
	const struct serializer_args *ctx = arg;
	struct interval_record rec = *ctx->rec;

	rec.interval = 1;
	serialize_text(&rec);
	rec.interval = 2;
	serialize_text(&rec);
}

static void emit_close_machine_json(void *arg)
{
	(void)arg;

	close_machine_json();
}

struct header_args {
	const struct armstat_options *opts;
	double interval;
};

static void emit_interval_header(void *arg)
{
	const struct header_args *ctx = arg;

	print_interval_header(ctx->opts, ctx->interval);
}

static void emit_list_counters(void *arg)
{
	(void)arg;

	list_counters();
}

static void test_invalid_interval_args_fail(void)
{
	struct armstat_options opts;
	char *nan_argv[] = {"armstat", "-i", "nan", NULL};
	char *inf_argv[] = {"armstat", "-i", "inf", NULL};
	char *zero_argv[] = {"armstat", "-i", "0", NULL};
	char *sub_microsecond_argv[] = {"armstat", "-i", "0.0000001", NULL};

	assert(parse_test_args_result(3, nan_argv, &opts) < 0);
	assert(parse_test_args_result(3, inf_argv, &opts) < 0);
	assert(parse_test_args_result(3, zero_argv, &opts) < 0);
	assert(parse_test_args_result(3, sub_microsecond_argv, &opts) < 0);
}

static struct armstat_options assert_cli_error(char **argv, const char *message);

static void test_cpu_filter_parse_validation(void)
{
	struct armstat_options opts;
	char *bad_argv[] = {"armstat", "-c", "bad", NULL};
	char *reverse_argv[] = {"armstat", "-c", "3-1", NULL};
	char *empty_argv[] = {"armstat", "-c", "0,,2", NULL};
	char *valid_argv[] = {"armstat", "-c", "0,2-3", NULL};
	char *dots_argv[] = {"armstat", "-c", "0..3", NULL};
	char *core_argv[] = {"armstat", "-c", "core", "--list", NULL};
	char *package_argv[] = {"armstat", "-c", " package ", "--list", NULL};
	char *case_keyword_argv[] = {"armstat", "-c", "CoRe", "--list", NULL};
	char *mixed_argv[] = {"armstat", "-c", "core,package", NULL};
	char *mixed_id_argv[] = {"armstat", "-c", "0,core", NULL};
	char *triple_dot_argv[] = {"armstat", "-c", "0...3", NULL};
	char *double_dash_argv[] = {"armstat", "-c", "0-1-3", NULL};
	char *double_dots_argv[] = {"armstat", "-c", "0..3..5", NULL};
	char *mixed_sep_argv[] = {"armstat", "-c", "0..3-5", NULL};
	char *trailing_dots_argv[] = {"armstat", "-c", "0..", NULL};

	assert_cli_error(bad_argv, "invalid --cpu id 'bad'");
	assert_cli_error(bad_argv, "Next: use real CPU IDs or ranges");
	assert_cli_error(reverse_argv, "invalid --cpu range '3-1'");
	assert_cli_error(reverse_argv, "Next: use start <= end");
	assert_cli_error(empty_argv, "--cpu requires a non-empty CPU list");
	assert_cli_error(empty_argv, "Next: pass real CPU IDs or ranges");
	assert_cli_error(mixed_argv, "--cpu keyword 'core' must be used alone");
	assert_cli_error(mixed_argv, "Next: use core or package alone");
	assert_cli_error(mixed_id_argv, "must be used alone");
	assert_cli_error(triple_dot_argv, "invalid --cpu range '0...3'");
	assert_cli_error(triple_dot_argv, "Next: use start <= end");
	assert_cli_error(double_dash_argv, "invalid --cpu range '0-1-3'");
	assert_cli_error(double_dash_argv, "Next: use a single start-end or start..end");
	assert_cli_error(double_dots_argv, "invalid --cpu range '0..3..5'");
	assert_cli_error(mixed_sep_argv, "invalid --cpu range '0..3-5'");
	assert_cli_error(trailing_dots_argv, "invalid --cpu range '0..'");

	assert(parse_test_args_result(3, valid_argv, &opts) == 0);
	assert(parse_test_args_result(3, dots_argv, &opts) == 0);
	assert(parse_test_args_result(4, core_argv, &opts) == 0);
	assert(parse_test_args_result(4, package_argv, &opts) == 0);
	assert(parse_test_args_result(4, case_keyword_argv, &opts) == 0);
	set_cpu_inventory_filter(NULL);
}

static void test_column_list_parse_validation(void)
{
	struct armstat_options opts;
	char *empty_middle[] = {"armstat", "-s", "freq,,idle", NULL};
	char *empty_trailing[] = {"armstat", "-H", "power,", NULL};
	char *unknown_show[] = {"armstat", "-s", "not-a-field", NULL};
	char *unknown_hide[] = {"armstat", "-H", "not-a-group", NULL};

	assert(parse_test_args_result(3, empty_middle, &opts) < 0);
	assert(parse_test_args_result(3, empty_trailing, &opts) < 0);
	assert_cli_error(unknown_show, "unknown column group/field 'not-a-field'");
	assert_cli_error(unknown_show, "Next: run 'armstat --list'");
	assert_cli_error(unknown_hide, "unknown column group/field 'not-a-group'");
	assert_cli_error(unknown_hide, "Next: run 'armstat --list'");
}

static void test_pmu_event_parse_validation(void)
{
	struct armstat_options opts;
	unsigned long long config;
	int type;
	char *unknown_argv[] = {"armstat", "-p", "cycles,not-real", NULL};
	char *duplicate_argv[] = {"armstat", "-p", "cycles,cycles", NULL};
	char *too_many_argv[] = {
		"armstat", "-p",
		"cycles,instructions,cache-references,cache-misses,branches,"
		"branch-misses,mem-access,mem-read,mem-write,l1d-cache-refill,"
		"l1d-cache,l1i-cache-refill,l1i-cache,l2d-cache-refill,"
		"l2d-cache,l3d-cache-refill,l3d-cache",
		NULL
	};
	char *valid_argv[] = {"armstat", "-p", "cycles,l3d-cache-refill,0x11", NULL};
	char *ipc_overflow_argv[] = {
		"armstat", "-I", "-p",
		"cycles,cache-references,cache-misses,branches,branch-misses,"
		"mem-access,mem-read,mem-write,l1d-cache-refill,l1d-cache,"
		"l1i-cache-refill,l1i-cache,l2d-cache-refill,l2d-cache,"
		"l3d-cache-refill,l3d-cache",
		NULL
	};

	assert(parse_test_args_result(3, unknown_argv, &opts) < 0);
	assert(parse_test_args_result(3, duplicate_argv, &opts) < 0);
	assert(parse_test_args_result(3, too_many_argv, &opts) < 0);
	assert(parse_test_args_result(3, valid_argv, &opts) == 0);
	assert(parse_test_args_result(4, ipc_overflow_argv, &opts) == 0);
	assert(apply_default_pmu_events(&opts) < 0);

	/* Match Linux's architectural Arm PMUv3 event definitions. */
	assert(resolve_pmu_event("mem-access", &type, &config) == 0);
	assert(type == 4 && config == 0x13);
	assert(resolve_pmu_event("mem-read", &type, &config) == 0);
	assert(type == 4 && config == 0x06);
	assert(resolve_pmu_event("mem-write", &type, &config) == 0);
	assert(type == 4 && config == 0x07);
	assert(resolve_pmu_event("l1i-cache", &type, &config) == 0);
	assert(type == 4 && config == 0x14);
	assert(resolve_pmu_event("l2d-cache-refill", &type, &config) == 0);
	assert(type == 4 && config == 0x17);
	assert(resolve_pmu_event("l2d-cache", &type, &config) == 0);
	assert(type == 4 && config == 0x16);
	assert(resolve_pmu_event("l3d-cache-refill", &type, &config) == 0);
	assert(type == 4 && config == 0x2a);
	assert(resolve_pmu_event("l3d-cache", &type, &config) == 0);
	assert(type == 4 && config == 0x2b);
	assert(resolve_pmu_event("0X11", &type, &config) == 0);
	assert(type == 4 && config == 0x11);
	assert(resolve_pmu_event("0x-1", &type, &config) < 0);
	assert(resolve_pmu_event("0x+11", &type, &config) < 0);
	assert(resolve_pmu_event("0x 11", &type, &config) < 0);
	assert(resolve_pmu_event("0x0x11", &type, &config) < 0);
	assert(resolve_pmu_event("0xffffffffffffffff", &type, &config) == 0);
	assert(config == ULLONG_MAX);
	assert(resolve_pmu_event("0x10000000000000000", &type, &config) < 0);
	assert(resolve_pmu_event("0x11junk", &type, &config) < 0);
}

struct cli_error_args {
	int argc;
	char **argv;
	struct armstat_options opts;
	int result;
};

static void emit_cli_parse(void *arg)
{
	struct cli_error_args *ctx = arg;

	ctx->result = parse_test_args_result(ctx->argc, ctx->argv, &ctx->opts);
}

static void emit_cli_parse_without_help(void *arg)
{
	char *help = capture_stdout(emit_cli_parse, arg);

	free(help);
}

static int test_argc(char **argv)
{
	int argc = 0;

	while (argv[argc])
		argc++;
	return argc;
}

static struct armstat_options assert_cli_error(char **argv, const char *message)
{
	struct cli_error_args args = { .argc = test_argc(argv), .argv = argv };
	char *error = capture_stderr(emit_cli_parse_without_help, &args);

	assert(args.result < 0);
	if (message)
		assert(strstr(error, message) != NULL);
	free(error);
	return args.opts;
}

static void test_long_option_aliases_and_error_messages(void)
{
	char *canonical[] = {
		"armstat", "--num_iterations", "9", "--header_iterations", "2",
		"--Summary", "--out", "selected-output", "--no-perf", NULL,
	};
	char *old[][4] = {
		{"armstat", "--export", "output", NULL},
		{"armstat", "-O", "output", NULL},
	};
	char *dump[] = {"armstat", "--Dump", NULL};
	char *dump_short[] = {"armstat", "--dump", NULL};
	char *probe_before[] = {"armstat", "--probe", "-P", NULL};
	char *probe_after[] = {"armstat", "-P", "--probe", NULL};
	char *source[] = {"armstat", "-P", "--busy-source", "task-clock", NULL};
	char *source_alias[] = {"armstat", "-P", "--busy_source", "task-clock", NULL};
	char *with_cpu[] = {"armstat", "--with-cpu", NULL};
	char *with_cpu_alias[] = {"armstat", "--with_cpu", NULL};
	char *all_alias[] = {"armstat", "--all", NULL};
	char *no_headers[] = {"armstat", "--no-headers", "--list", NULL};
	char *no_headers_alias[] = {"armstat", "--no_headers", "--list", NULL};
	char *pmu_events_alias[] = {"armstat", "--pmu_events", "cycles", NULL};
	char *help_after_all[] = {"armstat", "--all", "--help", NULL};
	char *hyphen_aliases[] = {
		"armstat", "--num-iterations", "7", "--header-iterations", "3",
		"--summary", "--output", "hyphen-output",
		"--no_perf", "--busy_source", "procstat", NULL,
	};
	char *removed_j[] = {"armstat", "-J", NULL};
	char *removed_joules[] = {"armstat", "--joules", NULL};
	char *removed_energy[] = {"armstat", "-H", "energy", NULL};
	char *removed_membw_show[] = {"armstat", "-s", "membw", NULL};
	char *removed_mem_alias[] = {"armstat", "-s", "mem", NULL};
	char *removed_mem_bw[] = {"armstat", "-s", "mem_bw", NULL};
	char *removed_membw_hide[] = {"armstat", "-H", "membw", NULL};
	char *removed_membw_union[] = {"armstat", "-s", "all,membw", NULL};
	struct armstat_options opts = parse_test_args(test_argc(canonical), canonical);

	assert(opts.iterations == 9 && opts.header_interval == 2);
	assert(opts.summary_mode == 1 && opts.no_perf == 1);
	assert(strcmp(opts.output_file, "selected-output") == 0);
	assert(show_power == 1);
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "energy_joules"));
	assert(opts.command_argv == NULL);
	for (int i = 0; i < ARRAY_SIZE(old); i++)
		assert_cli_error(old[i], "unrecognized option");
	assert_cli_error(old[0], "Next: run 'armstat --help' for all options.");
	assert_cli_error(old[1], "did you mean '-o'?");
	assert_cli_error(removed_j, "unrecognized option");
	assert_cli_error(removed_joules, "unrecognized option");
	assert_cli_error(removed_energy, "unknown column group/field 'energy'");
	assert_cli_error(removed_membw_show,
			 "unknown column group/field 'membw'");
	assert_cli_error(removed_mem_alias,
			 "unknown column group/field 'mem'");
	assert_cli_error(removed_mem_bw,
			 "unknown column group/field 'mem_bw'");
	assert_cli_error(removed_membw_hide,
			 "unknown column group/field 'membw'");
	assert_cli_error(removed_membw_union,
			 "unknown column group/field 'membw'");

	/* This verifies raw-mode selection only; raw serialization has its own tests. */
	opts = parse_test_args(test_argc(dump), dump);
	assert(opts.dump_raw == 1 && opts.pmu_events == NULL && !opts.pmu_auto);
	opts = parse_test_args(test_argc(dump_short), dump_short);
	assert(opts.dump_raw == 1 && opts.pmu_events == NULL && !opts.pmu_auto);
	opts = parse_test_args(test_argc(probe_before), probe_before);
	assert(opts.probe_only == 1 && opts.no_perf == 1);
	opts = parse_test_args(test_argc(probe_after), probe_after);
	assert(opts.probe_only == 1 && opts.no_perf == 1);
	opts = parse_test_args(test_argc(source), source);
	assert(opts.no_perf == 1 && get_busy_source_mode() == BUSY_SOURCE_TASK_CLOCK);
	opts = parse_test_args(test_argc(source_alias), source_alias);
	assert(opts.no_perf == 1 && get_busy_source_mode() == BUSY_SOURCE_TASK_CLOCK);
	opts = parse_test_args(test_argc(with_cpu), with_cpu);
	assert(opts.summary_mode == 0 && opts.pmu_auto == 1);
	assert(show_cpu == 1 && section_emit_cpu() == 1);
	assert(section_emit_package() == 0);
	assert(show_power == 1);
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "freq_mhz"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "governor"));
	opts = parse_test_args(test_argc(with_cpu_alias), with_cpu_alias);
	assert(show_cpu == 1 && section_emit_package() == 0);
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "freq_mhz"));

	/* --all is now the full view (package + CPU rows). */
	opts = parse_test_args(test_argc(all_alias), all_alias);
	assert(show_package == 1 && show_cpu == 1);
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ctx_switches"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "idle_state_usage0"));
	assert(section_emit_package() == 1);
	/* Full view includes IPC; automatic IPC initializes without raw PMU columns. */
	assert(show_pmu == 0);
	assert(opts.pmu_auto == 1);
	assert(strcmp(opts.pmu_events, "cycles,instructions") == 0);

	opts = parse_test_args(test_argc(no_headers), no_headers);
	assert(opts.quiet == 1 && opts.quiet_all == 1);
	opts = parse_test_args(test_argc(no_headers_alias), no_headers_alias);
	assert(opts.quiet == 1 && opts.quiet_all == 1);
	opts = parse_test_args(test_argc(pmu_events_alias), pmu_events_alias);
	assert(strcmp(opts.pmu_events, "cycles") == 0);
	opts = parse_test_args(test_argc(hyphen_aliases), hyphen_aliases);
	assert(opts.iterations == 7 && opts.header_interval == 3);
	assert(opts.summary_mode == 1 && opts.no_perf == 1);
	assert(strcmp(opts.output_file, "hyphen-output") == 0);
	assert(show_power == 1);
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "energy_joules"));
	assert(get_busy_source_mode() == BUSY_SOURCE_PROCSTAT);

	/* Rejected options stay short: no help dump on stdout. */
	{
		struct cli_error_args args = {
			.argc = test_argc(old[0]),
			.argv = old[0],
		};
		char *output = capture_stdout(emit_cli_parse, &args);

		assert(args.result < 0);
		assert(strstr(output, "Usage:") == NULL);
		assert(strstr(output, "Common tasks:") == NULL);
		free(output);
	}

	/* --help remains a successful early exit even after --all. */
	{
		struct cli_error_args args = {
			.argc = test_argc(help_after_all),
			.argv = help_after_all,
		};
		char *output = capture_stdout(emit_cli_parse, &args);

		assert(args.result == 1);
		assert(strstr(output, "Common tasks:") != NULL);
		free(output);
	}
}

static void test_no_perf_rejects_explicit_requests_in_both_orders(void)
{
	char *requests[][8] = {
		{"-I", NULL},
		{"-p", "cycles", NULL},
		{"-s", "ipc", NULL},
		{"-s", "IPC", NULL},
		{"-s", "cpu_ipc", NULL},
		{"-s", "pmu", NULL},
		{"-s", "all,ipc", NULL},
		{"-s", "ipc", "-a", NULL},
		{"-I", "-H", "ipc,pmu", NULL},
		{"-s", "ipc", "-H", "ipc", "-s", "freq", NULL},
		{"-p", "cycles", "-H", "pmu", NULL},
		{"-s", "pmu", "-H", "pmu", NULL},
	};

	for (int i = 0; i < ARRAY_SIZE(requests); i++) {
		for (int first = 0; first < 2; first++) {
			char *argv[12] = {"armstat"};
			int argc = 1;

			if (first)
				argv[argc++] = "-P";
			for (int j = 0; requests[i][j]; j++)
				argv[argc++] = requests[i][j];
			if (!first)
				argv[argc++] = "-P";
			assert_cli_error(argv, "--no-perf cannot be combined");
		}
	}
}

static void test_raw_dump_rejects_interval_and_perf_options(void)
{
	char *conflicts[][4] = {
		{"-i", "1", NULL},
		{"-n", "0", NULL},
		{"--probe", NULL},
		{"-l", NULL},
		{"-f", "json", NULL},
		{"-f", "csv", NULL},
		{"-I", NULL},
		{"-p", "cycles", NULL},
		{"-s", "ipc", NULL},
		{"-s", "pmu", NULL},
		{"-s", "cpu_ipc", NULL},
	};
	char *valid[][6] = {
		{"armstat", "-D", "-P", NULL},
		{"armstat", "-D", "-s", "all", NULL},
		{"armstat", "-D", "-a", NULL},
		{"armstat", "-D", "--all", NULL},
		{"armstat", "-D", "-H", "all", NULL},
		{"armstat", "-D", "-S", "-s", "all", NULL},
		{"armstat", "-D", "-N", "0", "-q", NULL},
	};

	for (int i = 0; i < ARRAY_SIZE(conflicts); i++) {
		for (int first = 0; first < 2; first++) {
			char *argv[8] = {"armstat"};
			int argc = 1;

			if (first)
				argv[argc++] = "-D";
			for (int j = 0; conflicts[i][j]; j++)
				argv[argc++] = conflicts[i][j];
			if (!first)
				argv[argc++] = "-D";
			assert_cli_error(argv, "--Dump requires text");
		}
	}
	for (int i = 0; i < ARRAY_SIZE(valid); i++) {
		struct armstat_options opts = parse_test_args(test_argc(valid[i]), valid[i]);

		assert(opts.dump_raw == 1 && opts.pmu_events == NULL && !opts.pmu_auto);
	}
}

static void test_probe_and_list_option_validation(void)
{
	char *probe_list[] = {"armstat", "--probe", "-l", NULL};
	char *list_probe[] = {"armstat", "-l", "--probe", NULL};
	char *probe_i[] = {"armstat", "--probe", "-i", "1", NULL};
	char *probe_n[] = {"armstat", "--probe", "-n", "1", NULL};
	char *probe_header[] = {"armstat", "--probe", "-N", "1", NULL};
	char *probe_joules[] = {"armstat", "--probe", "-J", NULL};
	char *probe_csv[] = {"armstat", "--probe", "-f", "csv", NULL};
	char *probe_ndjson[] = {"armstat", "--probe", "-f", "ndjson", NULL};
	char *list_csv[] = {"armstat", "-l", "-f", "csv", NULL};
	char *list_ndjson[] = {"armstat", "-l", "-f", "ndjson", NULL};
	char *probe_json[] = {"armstat", "--probe", "-f", "json", NULL};
	char *list_json[] = {
		"armstat", "--list", "-f", "json", "-o", "probe-list.json", NULL,
	};
	char *probe_pmu[] = {"armstat", "--probe", "-p", "cache-misses", NULL};
	char *probe_ipc[] = {"armstat", "--probe", "-I", NULL};
	char *probe_ipc_selection[] = {"armstat", "--probe", "-s", "ipc", NULL};
	struct armstat_options opts;

	assert_cli_error(probe_list, "--probe cannot be combined with --list");
	assert_cli_error(list_probe, "--probe cannot be combined with --list");
	assert_cli_error(probe_i, "--probe cannot be combined with");
	assert_cli_error(probe_n, "--probe cannot be combined with");
	assert_cli_error(probe_header, "--probe cannot be combined with");
	/* -J was removed entirely; --probe no longer lists it as a conflict. */
	assert_cli_error(probe_joules, "unrecognized option");
	assert_cli_error(probe_csv, "--probe supports only text or json output");
	assert_cli_error(probe_ndjson, "--probe supports only text or json output");
	assert_cli_error(list_csv, "--list supports only text or json output");
	assert_cli_error(list_ndjson, "--list supports only text or json output");

	assert(parse_test_args_result(4, probe_json, &opts) == 0);
	assert(opts.probe_only == 1 && opts.format == FORMAT_JSON);
	assert(parse_test_args_result(6, list_json, &opts) == 0);
	assert(opts.list_counters == 1 && opts.format == FORMAT_JSON);
	assert(strcmp(opts.output_file, "probe-list.json") == 0);

	opts = parse_test_args(4, probe_pmu);
	assert(opts.probe_only == 1 && opts.pmu_auto == 0);
	assert(strcmp(opts.pmu_events, "cache-misses") == 0);
	opts = parse_test_args(3, probe_ipc);
	assert(opts.probe_only == 1 && opts.pmu_auto == 0);
	assert(strcmp(opts.pmu_events, "cycles,instructions") == 0);
	opts = parse_test_args(4, probe_ipc_selection);
	assert(opts.probe_only == 1 && opts.pmu_auto == 0);
	assert(strcmp(opts.pmu_events, "cycles,instructions") == 0);
}

static void test_command_separator_preserves_arguments_and_rejects_conflicts(void)
{
	char *command[] = {
		"armstat", "-P", "--", "printf", "-i", "1", "--num_iterations",
		"7", "--quiet-all", "--", NULL,
	};
	char *dash_file[] = {"armstat", "-o", "--", NULL};
	char *dash_file_command[] = {"armstat", "-o", "--", "--", "printf", NULL};
	char *headers[] = {"armstat", "-N", "0", "-P", "--", "true", NULL};
	char *bare[] = {"armstat", "printf", "-n", "7", NULL};
	char *empty[] = {"armstat", "--", NULL};
	char *empty_name[] = {"armstat", "--", "", NULL};
	char *conflicts[][4] = {
		{"-i", "1", NULL},
		{"--interval=1", NULL},
		{"-n", "0", NULL},
		{"--num_iterations", "0", NULL},
		{"-D", NULL},
		{"--Dump", NULL},
		{"--probe", NULL},
		{"-l", NULL},
	};
	struct armstat_options opts = parse_test_args(test_argc(command), command);

	assert(opts.command_argv == command + 3);
	for (int i = 3; command[i]; i++)
		assert(opts.command_argv[i - 3] == command[i]);
	assert(opts.interval == default_options.interval && opts.iterations == 0);
	assert(opts.quiet_all == 0 && opts.no_perf == 1);
	opts = parse_test_args(test_argc(dash_file), dash_file);
	assert(strcmp(opts.output_file, "--") == 0 && opts.command_argv == NULL);
	opts = parse_test_args(test_argc(dash_file_command), dash_file_command);
	assert(strcmp(opts.output_file, "--") == 0);
	assert(opts.command_argv == dash_file_command + 4);
	opts = parse_test_args(test_argc(headers), headers);
	assert(opts.header_interval == 0 && opts.command_argv == headers + 5);
	opts = assert_cli_error(bare, "Use -- before a command");
	assert(opts.iterations == 0);
	assert_cli_error(empty, "-- requires a command");
	assert_cli_error(empty_name, "-- requires a command");
	for (int i = 0; i < ARRAY_SIZE(conflicts); i++) {
		char *argv[8] = {"armstat"};
		int argc = 1;

		for (int j = 0; conflicts[i][j]; j++)
			argv[argc++] = conflicts[i][j];
		argv[argc++] = "--";
		argv[argc++] = "true";
		assert_cli_error(argv, "command mode cannot be combined");
	}
}

static void test_quiet_and_quiet_all_have_distinct_text_output(void)
{
	struct armstat_options opts;
	SINGLE_CPU_SERIALIZER_FIXTURE();
	struct header_args hargs;
	char *quiet_argv[] = {"armstat", "-q", NULL};
	char *quiet_header_argv[] = {"armstat", "-q", "-N", "1", NULL};
	char *quiet_all[] = {"armstat", "--quiet-all", NULL};
	char *quiet_all_then_quiet[] = {"armstat", "--quiet-all", "-q", NULL};
	char *quiet_then_quiet_all[] = {"armstat", "-q", "--quiet-all", NULL};
	char **fully_quiet[] = {quiet_all, quiet_all_then_quiet, quiet_then_quiet_all};
	int counts[] = {2, 3, 3};

	hargs.opts = &opts;
	hargs.interval = 1.0;

	assert(parse_test_args_result(2, quiet_argv, &opts) == 0);
	assert(opts.quiet == 1 && opts.quiet_all == 0);
	output = capture_stdout(emit_interval_header, &hargs);
	assert(strcmp(output, "") == 0);
	free(output);

	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	output = capture_stdout(emit_text_record, &args);
	assert(strstr(output, "Timestamp") != NULL);
	assert(strstr(output, "Freq[MHz]") != NULL);
	assert(strstr(output, ".123+00:00") != NULL);
	assert(strstr(output, "armstat") == NULL);
	free(output);

	assert(parse_test_args_result(4, quiet_header_argv, &opts) == 0);
	output = capture_stdout(emit_interval_header, &hargs);
	assert(strcmp(output, "") == 0);
	free(output);
	output = capture_stdout(emit_two_text_records, &args);
	assert(count_output_matches(output, "Timestamp") == 2);
	assert(count_output_matches(output, ".123+00:00") == 2);
	free(output);

	for (int i = 0; i < ARRAY_SIZE(fully_quiet); i++) {
		assert(parse_test_args_result(counts[i], fully_quiet[i], &opts) == 0);
		assert(opts.quiet == 1 && opts.quiet_all == 1);
		output = capture_stdout(emit_interval_header, &hargs);
		assert(output[0] == '\0');
		free(output);
		output = capture_stdout(emit_text_record, &args);
		assert(strstr(output, "Timestamp") == NULL);
		assert(strstr(output, "Freq[MHz]") == NULL);
		assert(strstr(output, ".123+00:00") == NULL);
		assert(strncmp(output, "SUM", 3) == 0);
		free(output);
	}
}

static void test_interval_header_preserves_subsecond_precision(void)
{
	struct armstat_options opts = default_options;
	struct header_args hargs = {
		.opts = &opts,
	};
	static const struct {
		double interval;
		const char *text;
	} cases[] = {
		{1.0, "Sampling interval: 1 second(s)"},
		{0.01, "Sampling interval: 0.01 second(s)"},
		{0.000001, "Sampling interval: 0.000001 second(s)"},
	};

	for (unsigned int i = 0; i < ARRAY_SIZE(cases); i++) {
		hargs.interval = cases[i].interval;
		char *output = capture_stdout(emit_interval_header, &hargs);

		assert(strstr(output, cases[i].text) != NULL);
		free(output);
	}
}

static void test_list_counters_includes_full_pmu_catalog(void)
{
	char *output;

	reset_test_state();
	output = capture_stdout(emit_list_counters, NULL);
	assert(strstr(output, "l1d-cache-refill") != NULL);
	assert(strstr(output, "l2d-cache-refill") != NULL);
	assert(strstr(output, "l3d-cache-refill") != NULL);
	assert(strstr(output, "l3d-cache") != NULL);
	assert(strstr(output, "type=number") != NULL);
	assert(strstr(output, "unit=MHz") != NULL);
	assert(strstr(output, "unit=MiB/s") == NULL);
	assert(strstr(output, "type=boolean") != NULL);
	assert(strstr(output, "  * summary_freq_mhz") != NULL);
	assert(strstr(output, "    pkg_id") != NULL);
	assert(strstr(output, "* marks default/common fields") != NULL);
	assert(strstr(output, "--cpu accepts real CPU IDs/ranges") != NULL);
	assert(strstr(output,
		      "-a/--all and -s all select all registered fields and package rows; "
		      "raw PMU stays explicit (-p/-I or -s pmu).") != NULL);
	assert(strstr(output, "membw") == NULL);
	assert(strstr(output, "MemBW") == NULL);
	free(output);
}

static void emit_list_json(void *arg)
{
	(void)arg;
	list_counters_json_to(stdout);
}

static void test_list_json_metadata_counts(void)
{
	char *output;

	reset_test_state();
	output = capture_stdout(emit_list_json, NULL);
	assert(strstr(output, "\"list_schema_version\": 2") != NULL);
	assert(count_output_matches(output, "\"id\":") == 80);
	assert(count_output_matches(output, "\"common\": true") == 55);
	assert(count_output_matches(output, "\"common\": false") == 25);
	assert(count_output_matches(output, "\"enables_cpu_rows\": true") == 10);
	assert(count_output_matches(output, "\"enables_cpu_rows\": false") == 5);
	assert(count_output_matches(output, "\"included_in_all\": true") == 13);
	assert(count_output_matches(output, "\"included_in_all\": false") == 2);
	assert(count_output_matches(output, "\"opt_in\": true") == 1);
	assert(count_output_matches(output, "\"opt_in\": false") == 14);
	assert(strstr(output, "\"name\": \"uncore\", "
			     "\"aliases\": [\"uncore\", \"uncore_freq\"]") != NULL);
	assert(strstr(output, "\"id\": \"uncore00\"") != NULL);
	assert(strstr(output, "\"id\": \"uncore03\"") != NULL);
	assert(strstr(output, "\"label\": \"Uncore00\"") != NULL);
	assert(strstr(output, "\"json_path\": \"summary.uncore00\"") != NULL);
	assert(count_output_matches(output, "\"groups\": [\"freq\", \"uncore\"]") == 4);
	assert(strstr(output, "\"id\": \"uncore_freq\"") == NULL);
	assert(strstr(output, "\"name\": \"power\", "
			     "\"aliases\": [\"power\"]") != NULL);
	assert(strstr(output, "\"id\": \"power00\"") != NULL);
	assert(strstr(output, "\"id\": \"power05\"") != NULL);
	assert(strstr(output, "\"json_path\": \"summary.power00\"") != NULL);
	assert(strstr(output, "\"json_path\": \"summary.power05\"") != NULL);
	assert(strstr(output, "\"id\": \"temp0\"") != NULL);
	assert(strstr(output, "\"id\": \"temp15\"") != NULL);
	assert(strstr(output, "\"label\": \"Temp1\"") != NULL);
	assert(strstr(output, "\"label\": \"Temp16\"") != NULL);
	assert(strstr(output, "\"json_path\": \"summary.temp0\"") != NULL);
	assert(strstr(output, "\"json_path\": \"summary.temp15\"") != NULL);
	assert(count_output_matches(output, "\"groups\": [\"temp\"]") == 16);
	assert(strstr(output, "\"id\": \"temp_vdie0\"") == NULL);
	assert(strstr(output, "\"id\": \"power_mw\"") == NULL);
	assert(strstr(output, "\"id\": \"energy_joules\"") == NULL);
	assert(strstr(output, "\"name\": \"energy\"") == NULL);
	assert(strstr(output, "\"name\": \"membw\"") == NULL);
	assert(strstr(output, "\"id\": \"mem_bw\"") == NULL);
	assert(strstr(output, "MemBW") == NULL);
	assert(strstr(output, "membw") == NULL);
	assert(strstr(output, "Selections are declarative and order-independent") != NULL);
	assert(strstr(output, "--with-cpu adds common CPU fields") != NULL);
	assert(strstr(output, "explicit -s pmu") != NULL);
	free(output);
}

static void test_help_text_reflects_declarative_cli(void)
{
	char *help[] = {"armstat", "--help", NULL};
	struct cli_error_args args = {
		.argc = test_argc(help),
		.argv = help,
	};
	char *output = capture_stdout(emit_cli_parse, &args);

	assert(args.result == 1);
	assert(strstr(output, "Common tasks:") != NULL);
	assert(strstr(output, "Selection is declarative and order-independent:") != NULL);
	assert(strstr(output, "-a, --all") != NULL);
	assert(strstr(output, "--with-cpu") != NULL);
	assert(strstr(output, "-H/--hide always subtracts") != NULL);
	assert(strstr(output, "-c filters sampling resources and CPU-derived SUM") != NULL);
	assert(strstr(output, "Short options are case-sensitive") != NULL);
	assert(strstr(output, "Long options ignore case") != NULL);
	assert(strstr(output,
		      "common summary (37 common SUM fields; absent sensors are hidden); "
		      "--with-cpu adds the 18 common CPU fields/rows.") != NULL);
	assert(strstr(output,
		      "-s uncore or -s uncore_freq selects all uncore UID fields") != NULL);
	assert(strstr(output, "-s uncore00 selects one UID") != NULL);
	assert(strstr(output, "-s power selects all ACPI power meters") != NULL);
	assert(strstr(output, "-s power00 selects one meter") != NULL);
	assert(strstr(output,
		      "-s temp selects all discovered temperature sensors (up to 16); "
		      "-s temp0 selects one.") != NULL);
	assert(strstr(output, "-J, --joules") == NULL);
	assert(strstr(output, "Energy") == NULL);
	assert(strstr(output, "MemBW") == NULL);
	assert(strstr(output, "membw") == NULL);
	assert(strstr(output,
		      "Narrow terminal: -S -s summary_freq_mhz,busy_percent is reliable") != NULL);
	assert(strstr(output,
		      "-S -s freq stays") != NULL);
	assert(strstr(output,
		      "few/no uncore UID columns are exposed") != NULL);
	assert(strstr(output, "Migration: --all is now the full view") != NULL);
	free(output);
}

static void test_default_busy_source_uses_procstat(void)
{
	struct sys_snapshot raw = {0};
	struct interval_stats stats;
	unsigned long long idle = 0, iowait = 0, runtime = 0;
	unsigned char runtime_valid = 1;

	reset_test_state();
	seed_single_cpu_inventory();
	set_busy_source_mode(BUSY_SOURCE_AUTO);
	assert(strcmp(get_busy_source_effective_name(), "procstat") == 0);
	for (int cpu = 0; cpu < MAX_CPUS; cpu++)
		assert(!busy_source_uses_schedstat_cpu(cpu));
	init_aggregator();
	raw.cpu_count = 1;
	raw.effective_cpu_count = 1;
	raw.authoritative_idle_jiffies = &idle;
	raw.authoritative_iowait_jiffies = &iowait;
	raw.authoritative_runtime_ns = &runtime;
	raw.authoritative_runtime_valid = &runtime_valid;
	calculate_interval_stats(&raw, &stats);

	/* A continuously running task has no new idle or settled runtime. */
	raw.interval_delta_us = 1000000ULL;
	calculate_interval_stats(&raw, &stats);
	assert(stats.per_cpu_busy[0] == 100.0);
	assert(stats.per_cpu_idle[0] == 0.0);

	/* Later schedstat settlement must not distort procstat's half-idle row. */
	idle = (unsigned long long)get_kernel_hz() / 2;
	runtime = 3000000000ULL;
	calculate_interval_stats(&raw, &stats);
	assert(stats.per_cpu_busy[0] > 49.0 && stats.per_cpu_busy[0] < 51.0);
	reset_aggregator();
}

static void test_schedstat_invalid_falls_back_to_procstat(void)
{
	struct sys_snapshot raw;
	struct interval_stats stats;
	unsigned long long idle_jiffies[1] = {0};
	unsigned long long iowait_jiffies[1] = {0};
	unsigned long long runtime_ns[1] = {0};
	unsigned char runtime_valid[1] = {0};
	int hz = get_kernel_hz();

	reset_test_state();
	seed_single_cpu_inventory();
	set_busy_source_mode(BUSY_SOURCE_SCHEDSTAT);
	init_aggregator();

	memset(&raw, 0, sizeof(raw));
	raw.cpu_count = 1;
	raw.effective_cpu_count = 1;
	raw.interval_delta_us = 0;
	raw.authoritative_idle_jiffies = idle_jiffies;
	raw.authoritative_iowait_jiffies = iowait_jiffies;
	raw.authoritative_runtime_ns = runtime_ns;
	raw.authoritative_runtime_valid = runtime_valid;
	calculate_interval_stats(&raw, &stats);

	idle_jiffies[0] = (unsigned long long)hz / 2ULL;
	raw.interval_delta_us = 1000000ULL;
	calculate_interval_stats(&raw, &stats);

	assert(stats.avg_idle_percent > 49.0);
	assert(stats.avg_idle_percent < 51.0);
	assert(stats.busy_percent > 49.0);
	assert(stats.busy_percent < 51.0);

	reset_aggregator();
	set_busy_source_mode(BUSY_SOURCE_AUTO);
}

static int synthetic_pmu_init_calls;
static int synthetic_pmu_init_result;
static int synthetic_pmu_init_errno;
static int synthetic_pmu_init_diagnostics;
static char synthetic_pmu_init_events[512];

static int synthetic_pmu_init(const char *events)
{
	synthetic_pmu_init_calls++;
	synthetic_pmu_init_diagnostics = pmu_diagnostics_enabled();
	snprintf(synthetic_pmu_init_events, sizeof(synthetic_pmu_init_events),
		 "%s", events);
	errno = synthetic_pmu_init_errno;
	return synthetic_pmu_init_result;
}

struct pmu_startup_args {
	const struct armstat_options *opts;
	int result;
};

static void emit_pmu_startup(void *arg)
{
	struct pmu_startup_args *ctx = arg;

	ctx->result = initialize_selected_pmu(ctx->opts, synthetic_pmu_init);
}

static char *capture_pmu_startup_errno(const struct armstat_options *opts,
				       int init_result, int init_errno,
				       int *startup_result)
{
	struct pmu_startup_args args = {opts, INT_MIN};
	char *output;

	synthetic_pmu_init_calls = 0;
	synthetic_pmu_init_result = init_result;
	synthetic_pmu_init_errno = init_errno;
	synthetic_pmu_init_diagnostics = -1;
	synthetic_pmu_init_events[0] = '\0';
	output = capture_stderr(emit_pmu_startup, &args);
	*startup_result = args.result;
	return output;
}

static char *capture_pmu_startup(const struct armstat_options *opts,
			       int init_result, int *startup_result)
{
	return capture_pmu_startup_errno(opts, init_result, 0,
					 startup_result);
}

static void test_automatic_ipc_success_preserves_selected_scopes(void)
{
	char *default_view[] = {"armstat", NULL};
	char *live[] = {"armstat", "--with-cpu", NULL};
	char *full[] = {"armstat", "-s", "all", NULL};
	char *cpu[] = {"armstat", "-s", "cpu", NULL};
	char **views[] = {default_view, live, full, cpu};
	int counts[] = {1, 2, 3, 3};

	for (int i = 0; i < ARRAY_SIZE(views); i++) {
		struct armstat_options opts = parse_test_args(counts[i], views[i]);
		int result;
		char *diagnostics;

		assert(opts.pmu_auto == 1);
		assert(strcmp(opts.pmu_events, "cycles,instructions") == 0);
		assert(apply_default_pmu_events(&opts) == 0);
		assert(opts.pmu_auto == 1);
		assert(strcmp(opts.pmu_events, "cycles,instructions") == 0);
		diagnostics = capture_pmu_startup(&opts, 0, &result);
		assert(result == 0 && synthetic_pmu_init_calls == 1);
		assert(synthetic_pmu_init_diagnostics == 0);
		assert(strcmp(synthetic_pmu_init_events, "cycles,instructions") == 0);
		assert(diagnostics[0] == '\0');
		assert(show_pmu == 0);
		assert(section_emit_cpu() == (i != 0));
		assert(section_emit_default_summary() == (i != 3));
		assert(section_emit_package() == (i == 2));
		assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ipc") == (i != 3));
		assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_ipc") == (i != 0));
		/* Closing counters later must not change a selected output layout. */
		close_pmu_events();
		assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ipc") == (i != 3));
		assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_ipc") == (i != 0));
		free(diagnostics);
	}
}

static void test_automatic_ipc_failure_hides_fields_and_clears_events(void)
{
	char *argv[] = {"armstat", "--with-cpu", NULL};
	struct armstat_options opts = parse_test_args(2, argv);
	int result;
	char *diagnostics;

	/* Parsed metadata exists even if this host cannot open perf counters. */
	seed_single_cpu_inventory();
	set_pmu_diagnostics(0);
	(void)init_pmu_events("cycles,instructions");
	assert(get_pmu_event_count() == 2);
	diagnostics = capture_pmu_startup(&opts, -1, &result);
	assert(result < 0 && synthetic_pmu_init_calls == 1);
	assert(synthetic_pmu_init_diagnostics == 0);
	assert(diagnostics[0] == '\0');
	assert(get_pmu_event_count() == 0);
	assert(rebuild_pmu_events() == 0);
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ipc"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_ipc"));
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "busy_percent"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "freq_mhz"));
	assert(section_emit_cpu() == 1 && show_pmu == 0);
	free(diagnostics);
}

static void test_debug_enables_automatic_ipc_diagnostics(void)
{
	char *argv[] = {"armstat", "-d", NULL};
	struct armstat_options opts = parse_test_args(2, argv);
	int result;
	char *diagnostics;

	diagnostics = capture_pmu_startup(&opts, -1, &result);
	assert(opts.pmu_auto == 1);
	assert(synthetic_pmu_init_calls == 1);
	assert(synthetic_pmu_init_diagnostics == 1);
	assert(result < 0);
	assert(strstr(diagnostics,
		      "Automatic IPC unavailable; skipping IPC columns") != NULL);
	free(diagnostics);
}

static void test_unselected_ipc_does_not_initialize_perf(void)
{
	char *hidden[] = {"armstat", "-H", "ipc", NULL};
	char *frequency[] = {"armstat", "-s", "freq", NULL};
	char *hidden_cpu[] = {"armstat", "-s", "cpu", "-H", "ipc", NULL};
	char *hidden_summary[] = {"armstat", "-S", "-s", "power", NULL};
	char *all_hidden_ipc[] = {"armstat", "-s", "all", "-H", "ipc", NULL};
	char **views[] = {
		hidden, frequency, hidden_cpu, hidden_summary, all_hidden_ipc,
	};
	int counts[] = {3, 3, 5, 4, 5};

	for (int i = 0; i < ARRAY_SIZE(views); i++) {
		struct armstat_options opts = parse_test_args(counts[i], views[i]);
		int result;
		char *diagnostics = capture_pmu_startup(&opts, -1, &result);

		assert(opts.pmu_auto == 0 && opts.pmu_events == NULL);
		assert(result == 0 && synthetic_pmu_init_calls == 0);
		assert(diagnostics[0] == '\0');
		free(diagnostics);
	}
}

static void seed_pmu_metadata_without_opening_counters(void)
{
	close_pmu_events();
	assert(set_cpu_inventory_filter("1023") == 0);
	seed_single_cpu_inventory();
	assert(get_tracked_cpu_count() == 0);
	set_pmu_diagnostics(0);
	assert(init_pmu_events("cycles,instructions") < 0);
	assert(get_pmu_event_count() == 2);
	assert(!pmu_is_active());
	assert(set_cpu_inventory_filter(NULL) == 0);
	seed_single_cpu_inventory();
}

static void test_no_perf_and_raw_dump_clear_metadata_without_initialization(void)
{
	char *no_perf[] = {"armstat", "-P", NULL};
	char *no_perf_probe[] = {"armstat", "--probe", "-P", NULL};
	char *raw_dump[] = {"armstat", "-D", NULL};
	char **modes[] = {no_perf, no_perf_probe, raw_dump};

	for (int i = 0; i < ARRAY_SIZE(modes); i++) {
		struct armstat_options opts;
		int result;
		char *diagnostics;

		assert(parse_test_args_result(test_argc(modes[i]), modes[i], &opts) == 0);
		seed_pmu_metadata_without_opening_counters();
		/* The startup API must also defend callers that have not applied defaults. */
		diagnostics = capture_pmu_startup(&opts, -1, &result);
		assert(result == 0 && synthetic_pmu_init_calls == 0);
		assert(diagnostics[0] == '\0' && get_pmu_event_count() == 0);
		free(diagnostics);

		seed_pmu_metadata_without_opening_counters();
		assert(apply_default_pmu_events(&opts) == 0);
		assert(opts.pmu_auto == 0 && opts.pmu_events == NULL);
		assert(get_pmu_event_count() == 0 && rebuild_pmu_events() == 0);
		assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ipc"));
		assert(!scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_ipc"));
		diagnostics = capture_pmu_startup(&opts, -1, &result);
		assert(result == 0 && synthetic_pmu_init_calls == 0);
		assert(diagnostics[0] == '\0');
		free(diagnostics);
	}
	set_pmu_diagnostics(1);
}

static void test_explicit_pmu_failure_keeps_requested_columns(void)
{
	char *ipc[] = {"armstat", "-I", NULL};
	char *ipc_group[] = {"armstat", "-s", "ipc", NULL};
	char *cpu_ipc[] = {"armstat", "-s", "cpu_ipc", NULL};
	char *custom[] = {"armstat", "-p", "cache-misses", NULL};
	char **views[] = {ipc, ipc_group, cpu_ipc, custom};
	int counts[] = {2, 3, 3, 3};

	for (int i = 0; i < ARRAY_SIZE(views); i++) {
		struct armstat_options opts = parse_test_args(counts[i], views[i]);
		SINGLE_CPU_SERIALIZER_FIXTURE();
		int result;
		char *diagnostics = capture_pmu_startup(&opts, -1, &result);

		assert(opts.pmu_auto == 0);
		assert(result < 0 && synthetic_pmu_init_calls == 1);
		assert(synthetic_pmu_init_diagnostics == 1);
		assert(strstr(diagnostics, "Warning: PMU init failed") != NULL);
		assert(show_pmu == (i == 0 || i == 3));
		assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ipc") ==
		       (i == 0 || i == 1));
		assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_ipc") ==
		       (i != 3));
		assert(strcmp(opts.pmu_events, i == 3 ? "cache-misses" :
			      "cycles,instructions") == 0);
		reset_machine_state();
		make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
		output = capture_stdout(emit_json_record, &args);
		assert((strstr(output, "\"ipc\": null") != NULL) == (i != 3));
		assert((strstr(output, "\"pmu\": null") != NULL) ==
		       (i == 0 || i == 3));
		free(output);
		free(diagnostics);
	}
}

static void test_pmu_init_failure_reports_errno_hint(void)
{
	char *argv[] = {"armstat", "-p", "cache-misses", NULL};
	struct armstat_options opts = parse_test_args(3, argv);
	int result;
	char *diagnostics;

	diagnostics = capture_pmu_startup_errno(&opts, -1, EACCES, &result);
	assert(result < 0);
	assert(strstr(diagnostics, "Warning: PMU init failed") != NULL);
	assert(strstr(diagnostics, "perf_event_paranoid") != NULL);
	free(diagnostics);

	diagnostics = capture_pmu_startup_errno(&opts, -1, EMFILE, &result);
	assert(result < 0);
	assert(strstr(diagnostics, "ulimit -n") != NULL);
	free(diagnostics);
}

static void test_explicit_ipc_event_merge_and_hide_order(void)
{
	char *hidden[] = {"armstat", "-I", "-H", "ipc", "-p", "cache-misses", NULL};
	char *spaced[] = {"armstat", "-I", "-p", " cycles , cache-misses ", NULL};
	char *ipc_spaced[] = {"armstat", "-s", "ipc", "-p", " instructions , cache-misses ", NULL};
	char *restore[] = {"armstat", "-H", "ipc", "-I", NULL};
	struct armstat_options opts = parse_test_args(6, hidden);

	assert(strcmp(opts.pmu_events, "cycles,instructions,cache-misses") == 0);
	assert(opts.pmu_auto == 0 && show_pmu == 1);
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ipc"));
	opts = parse_test_args(4, spaced);
	assert(strcmp(opts.pmu_events, "instructions, cycles , cache-misses ") == 0);
	opts = parse_test_args(5, ipc_spaced);
	assert(strcmp(opts.pmu_events, "cycles, instructions , cache-misses ") == 0);
	assert(show_pmu == 1 && opts.pmu_auto == 0);
	opts = parse_test_args(4, restore);
	assert(opts.ipc_requested == 1 && opts.pmu_auto == 0 && show_pmu == 1);
	/* -H ipc always wins: a later -I keeps raw PMU but does not restore IPC. */
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ipc"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_ipc"));
}

static void test_custom_pmu_baseline_pair_enables_ipc(void)
{
	SINGLE_CPU_SERIALIZER_FIXTURE();
	char *pair[] = {"armstat", "-p", "cycles,instructions", NULL};
	char *spaced[] = {"armstat", "-p", " cycles , instructions ", NULL};
	char *comma_space[] = {"armstat", "-p", "cycles, instructions", NULL};
	char *reversed[] = {"armstat", "-p", "instructions,cycles", NULL};
	char *extended[] = {
		"armstat", "-p", "cycles,instructions,cache-misses", NULL,
	};
	char *missing_instructions[] = {"armstat", "-p", "cycles", NULL};
	char *missing_cycles[] = {"armstat", "-p", "instructions", NULL};
	char *raw_hex[] = {"armstat", "-p", "0x11,instructions", NULL};
	char *cache_cycles[] = {"armstat", "-p", "cache-misses,cycles", NULL};
	char *hidden_ipc[] = {
		"armstat", "-H", "ipc", "-p", "cycles,instructions", NULL,
	};
	char *hidden_pmu[] = {
		"armstat", "-p", "cycles,instructions", "-H", "pmu", NULL,
	};
	char *explicit_ipc[] = {
		"armstat", "-I", "-p", "cycles,instructions", NULL,
	};
	char *ipc_group[] = {
		"armstat", "-s", "ipc", "-p", "cycles,instructions", NULL,
	};
	char *summary[] = {
		"armstat", "-S", "-p", "cycles,instructions", NULL,
	};
	char *cpu_only[] = {
		"armstat", "-s", "cpu", "-p", "cycles,instructions", NULL,
	};
	char *freq_only[] = {
		"armstat", "-s", "freq", "-p", "cycles,instructions", NULL,
	};
	struct {
		char **argv;
		int argc;
		const char *events;
		int show_pmu;
		int summary_ipc;
		int cpu_ipc;
		int output_ipc;
		int output_pmu;
		int output_cpus;
	} cases[] = {
		{pair, 3, "cycles,instructions", 1, 1, 1, 2, 2, 1},
		{spaced, 3, " cycles , instructions ", 1, 1, 1, 2, 2, 1},
		{comma_space, 3, "cycles, instructions", 1, 1, 1, 2, 2, 1},
		{reversed, 3, "instructions,cycles", 1, 1, 1, 2, 2, 1},
		{extended, 3, "cycles,instructions,cache-misses", 1, 1, 1, 2, 2, 1},
		{missing_instructions, 3, "cycles", 1, 0, 0, 0, 2, 1},
		{missing_cycles, 3, "instructions", 1, 0, 0, 0, 2, 1},
		{raw_hex, 3, "0x11,instructions", 1, 0, 0, 0, 2, 1},
		{cache_cycles, 3, "cache-misses,cycles", 1, 0, 0, 0, 2, 1},
		{hidden_ipc, 5, "cycles,instructions", 1, 0, 0, 0, 2, 1},
		{hidden_pmu, 5, "cycles,instructions", 0, 1, 0, 1, 0, 0},
		{explicit_ipc, 4, "cycles,instructions", 1, 1, 1, 2, 2, 1},
		{ipc_group, 5, "cycles,instructions", 1, 1, 1, 2, 2, 1},
		{summary, 4, "cycles,instructions", 1, 1, 0, 1, 1, 0},
		{cpu_only, 5, "cycles,instructions", 1, 0, 1, 1, 2, 1},
		{freq_only, 5, "cycles,instructions", 1, 0, 0, 0, 2, 1},
	};

	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	for (unsigned int i = 0; i < ARRAY_SIZE(cases); i++) {
		struct armstat_options opts =
			parse_test_args(cases[i].argc, cases[i].argv);

		assert(opts.pmu_auto == 0);
		assert(strcmp(opts.pmu_events, cases[i].events) == 0);
		assert(show_pmu == cases[i].show_pmu);
		assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ipc") ==
		       cases[i].summary_ipc);
		assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_ipc") ==
		       cases[i].cpu_ipc);
		/* Reapplying defaults keeps custom -p behavior unchanged. */
		assert(apply_default_pmu_events(&opts) == 0);
		assert(opts.pmu_auto == 0);
		assert(strcmp(opts.pmu_events, cases[i].events) == 0);

		reset_machine_state();
		output = capture_stdout(emit_json_record, &args);
		assert(count_output_matches(output, "\"ipc\":") ==
		       cases[i].output_ipc);
		assert(count_output_matches(output, "\"pmu\":") ==
		       cases[i].output_pmu);
		assert(count_output_matches(output, "\"cpus\":") ==
		       cases[i].output_cpus);
		free(output);
	}
}

static void test_custom_pmu_pair_failure_keeps_ipc_columns(void)
{
	SINGLE_CPU_SERIALIZER_FIXTURE();
	char *argv[] = {"armstat", "-p", "cycles,instructions", NULL};
	struct armstat_options opts = parse_test_args(3, argv);
	int result;
	char *diagnostics;

	assert(opts.pmu_auto == 0);
	assert(strcmp(opts.pmu_events, "cycles,instructions") == 0);
	diagnostics = capture_pmu_startup(&opts, -1, &result);
	assert(result < 0 && synthetic_pmu_init_calls == 1);
	assert(synthetic_pmu_init_diagnostics == 1);
	assert(strcmp(synthetic_pmu_init_events, "cycles,instructions") == 0);
	assert(strstr(diagnostics, "Warning: PMU init failed") != NULL);
	assert(show_pmu == 1);
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ipc"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_ipc"));

	reset_machine_state();
	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	output = capture_stdout(emit_json_record, &args);
	assert(strstr(output, "\"ipc\": null") != NULL);
	assert(strstr(output, "\"pmu\": null") != NULL);
	assert(strstr(output, "\"cpus\": [") != NULL);
	free(output);
	free(diagnostics);
}

static void test_cpu_scope_group_row_semantics(void)
{
	SINGLE_CPU_SERIALIZER_FIXTURE();
	char *freq[] = {"armstat", "-s", "freq", NULL};
	char *idle[] = {"armstat", "-s", "idle", NULL};
	char *ipc[] = {"armstat", "-s", "ipc", NULL};
	char *pmu_group[] = {"armstat", "-s", "pmu", NULL};
	char *all[] = {"armstat", "-s", "all", NULL};
	char *freq_idle[] = {"armstat", "-s", "freq,idle", NULL};
	char *cpu_freq[] = {"armstat", "-s", "cpu,freq", NULL};
	char *summary_freq[] = {"armstat", "-S", "-s", "freq", NULL};
	char *summary_idle[] = {"armstat", "-S", "-s", "idle", NULL};
	char *summary_ipc[] = {"armstat", "-S", "-s", "ipc", NULL};
	char *freq_hide_cpu[] = {"armstat", "-s", "freq", "-H", "cpu", NULL};

	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	rec.package_count = 1;
	rec.packages[0].package_id = 0;
	rec.packages[0].cpu_count = 1;

	parse_test_args(3, freq);
	assert(show_cpu == 1 && section_emit_cpu() == 1);
	assert(section_emit_package() == 0);
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(count_output_matches(output, "\"freq\":") == 2);
	assert(count_output_matches(output, "\"cpus\":") == 1);
	assert(count_output_matches(output, "\"packages\":") == 0);
	free(output);

	parse_test_args(3, idle);
	assert(show_cpu == 1 && section_emit_cpu() == 1);
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(count_output_matches(output, "\"busy_percent\":") == 2);
	assert(count_output_matches(output, "\"idle_percent\":") == 2);
	assert(count_output_matches(output, "\"iowait_percent\":") == 2);
	assert(count_output_matches(output, "\"total_busy_percent\":") == 1);
	assert(count_output_matches(output, "\"any_busy_min_percent\":") == 1);
	assert(count_output_matches(output, "\"any_busy_max_percent\":") == 1);
	assert(count_output_matches(output, "\"cpus\":") == 1);
	assert(count_output_matches(output, "\"packages\":") == 0);
	free(output);

	parse_test_args(3, ipc);
	assert(show_cpu == 1 && section_emit_cpu() == 1);
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(count_output_matches(output, "\"ipc\":") == 2);
	assert(count_output_matches(output, "\"cpus\":") == 1);
	assert(count_output_matches(output, "\"packages\":") == 0);
	free(output);

	parse_test_args(3, all);
	assert(show_cpu == 1 && section_emit_cpu() == 1);
	assert(section_emit_package() == 1);
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(count_output_matches(output, "\"cpus\":") == 1);
	assert(count_output_matches(output, "\"packages\":") == 1);
	assert(count_output_matches(output, "\"mem_bw\":") == 0);
	assert(count_output_matches(output, "\"pmu\":") == 0);
	assert(count_output_matches(output, "\"ctx_switches\":") == 1);
	assert(count_output_matches(output, "\"interrupts\":") == 1);
	assert(count_output_matches(output, "\"irq\":") == 1);
	assert(count_output_matches(output, "\"total_busy_percent\":") == 1);
	assert(count_output_matches(output, "\"any_busy_min_percent\":") == 1);
	assert(count_output_matches(output, "\"any_busy_max_percent\":") == 1);
	free(output);

	/* -s pmu keeps raw PMU output and implies CPU rows. */
	parse_test_args(3, pmu_group);
	assert(show_pmu == 1 && show_cpu == 1 && section_emit_cpu() == 1);
	assert(!any_fields_enabled(FIELD_SCOPE_SYSTEM));
	assert(!any_fields_enabled(FIELD_SCOPE_CPU));
	assert(section_has_output() == 1);

	parse_test_args(3, freq_idle);
	assert(show_cpu == 1 && show_freq == 1 && show_idle == 1);
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(count_output_matches(output, "\"freq\":") == 2);
	assert(count_output_matches(output, "\"busy_percent\":") == 2);
	assert(count_output_matches(output, "\"idle_percent\":") == 2);
	assert(count_output_matches(output, "\"iowait_percent\":") == 2);
	assert(count_output_matches(output, "\"total_busy_percent\":") == 1);
	assert(count_output_matches(output, "\"any_busy_min_percent\":") == 1);
	assert(count_output_matches(output, "\"any_busy_max_percent\":") == 1);
	assert(count_output_matches(output, "\"cpus\":") == 1);
	free(output);

	/* cpu,freq is the union of freq fields and the CPU common shortcut. */
	parse_test_args(3, cpu_freq);
	assert(show_cpu == 1 && show_freq == 1);
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(count_output_matches(output, "\"freq\":") == 2);
	assert(count_output_matches(output, "\"busy_percent\":") == 1);
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "governor"));
	assert(count_output_matches(output, "\"cpus\":") == 1);
	assert(count_output_matches(output, "\"packages\":") == 0);
	free(output);

	parse_test_args(4, summary_freq);
	assert(section_is_summary_mode() == 1);
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(count_output_matches(output, "\"freq\":") == 1);
	assert(count_output_matches(output, "\"cpus\":") == 0);
	assert(count_output_matches(output, "\"packages\":") == 0);
	free(output);

	parse_test_args(4, summary_idle);
	assert(section_is_summary_mode() == 1);
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(count_output_matches(output, "\"busy_percent\":") == 1);
	assert(count_output_matches(output, "\"idle_percent\":") == 1);
	assert(count_output_matches(output, "\"iowait_percent\":") == 1);
	assert(count_output_matches(output, "\"total_busy_percent\":") == 1);
	assert(count_output_matches(output, "\"any_busy_min_percent\":") == 1);
	assert(count_output_matches(output, "\"any_busy_max_percent\":") == 1);
	assert(count_output_matches(output, "\"cpus\":") == 0);
	free(output);

	parse_test_args(4, summary_ipc);
	assert(section_is_summary_mode() == 1);
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(count_output_matches(output, "\"ipc\":") == 1);
	assert(count_output_matches(output, "\"cpus\":") == 0);
	free(output);

	parse_test_args(5, freq_hide_cpu);
	assert(show_cpu == 0 && section_emit_cpu() == 0);
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(count_output_matches(output, "\"freq\":") == 1);
	assert(count_output_matches(output, "\"cpus\":") == 0);
	assert(count_output_matches(output, "\"packages\":") == 0);
	free(output);
}

static void test_parse_summary_all_selects_all_summary_fields(void)
{
	char *argv[] = {"armstat", "-S", "-a", NULL};
	struct armstat_options opts = parse_test_args(3, argv);

	assert(opts.summary_mode == 1);
	assert(show_freq == 1);
	assert(show_idle == 1);
	assert(show_iowait == 1);
	assert(show_power == 1);
	assert(show_temp == 1);
	assert(show_sysstat == 1);
	assert(show_idle_usage == 0);
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ctx_switches"));
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "total_busy_percent"));
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "any_busy_min_percent"));
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "any_busy_max_percent"));
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "busy_percent"));
	assert(show_power == 1);
	assert(!any_fields_enabled(FIELD_SCOPE_CPU));
	assert(!any_fields_enabled(FIELD_SCOPE_PACKAGE));
	assert(show_pmu == 0);
	assert(show_cpu == 0);
	assert(show_package == 0);
	assert(show_ipc == 1);
	assert(opts.pmu_auto == 1);
	assert(section_is_summary_mode() == 1);
	assert(section_emit_cpu() == 0 && section_emit_package() == 0);
	assert(selected_field_count(FIELD_SCOPE_SYSTEM) == 45);
	assert(selected_field_count(FIELD_SCOPE_CPU) == 0);
	assert(selected_field_count(FIELD_SCOPE_PACKAGE) == 0);
}

static void test_sysstat_group_rows_and_cpu_irq(void)
{
	SINGLE_CPU_SERIALIZER_FIXTURE();
	char *sysstat[] = {"armstat", "-s", "sysstat", NULL};
	char *irq_alias[] = {"armstat", "-s", "irq", NULL};
	char *summary_sysstat[] = {"armstat", "-S", "-s", "sysstat", NULL};
	char *cpu_irq[] = {"armstat", "-s", "cpu_irq", NULL};
	char *hide_cpu[] = {"armstat", "-s", "sysstat", "-H", "cpu", NULL};
	char *hide_cpu_irq[] = {
		"armstat", "-s", "sysstat", "-H", "cpu_irq", NULL,
	};
	char *total_busy[] = {
		"armstat", "-s", "total_busy_percent", NULL,
	};

	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	rec.package_count = 1;
	rec.packages[0].package_id = 0;
	rec.packages[0].cpu_count = 1;

	parse_test_args(3, sysstat);
	assert(show_sysstat == 1 && show_cpu == 1);
	assert(section_emit_cpu() == 1);
	assert(section_emit_default_summary() == 1);
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ctx_switches"));
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "interrupts"));
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "soft_interrupts"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_irq"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_busy_percent"));
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(count_output_matches(output, "\"ctx_switches\": 123") == 1);
	assert(count_output_matches(output, "\"interrupts\": 456") == 1);
	assert(count_output_matches(output, "\"soft_interrupts\": 789") == 1);
	assert(count_output_matches(output, "\"irq\": 42") == 1);
	assert(count_output_matches(output, "\"cpus\":") == 1);
	free(output);

	output = capture_stdout(emit_text_record, &args);
	assert(strstr(output, "CtxSw[/int]") != NULL);
	assert(strstr(output, "IRQ[/int]") != NULL);
	assert(strstr(output, "42") != NULL);
	free(output);

	reset_machine_state();
	output = capture_stdout(emit_csv_mixed_scope, &args);
	assert(strstr(output, "summary.ctx_switches") != NULL);
	assert(strstr(output, "cpu.irq") != NULL);
	assert(strstr(output, "42") != NULL);
	assert_csv_rows_are_rectangular(output);
	free(output);

	/* -s irq is the sysstat group alias, not the CPU field alone. */
	parse_test_args(3, irq_alias);
	assert(show_sysstat == 1 && show_cpu == 1);
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "interrupts"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_irq"));
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(count_output_matches(output, "\"irq\": 42") == 1);
	free(output);

	parse_test_args(4, summary_sysstat);
	assert(section_is_summary_mode() == 1);
	assert(section_emit_mixed_csv() == 0);
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(count_output_matches(output, "\"ctx_switches\": 123") == 1);
	assert(count_output_matches(output, "\"irq\":") == 0);
	assert(count_output_matches(output, "\"cpus\":") == 0);
	free(output);

	parse_test_args(3, cpu_irq);
	assert(show_sysstat == 1 && show_cpu == 1);
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_irq"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ctx_switches"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "interrupts"));
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(count_output_matches(output, "\"irq\": 42") == 1);
	assert(count_output_matches(output, "\"summary\":") == 0);
	assert(count_output_matches(output, "\"cpus\":") == 1);
	free(output);

	parse_test_args(5, hide_cpu);
	assert(show_cpu == 0 && section_emit_cpu() == 0);
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(count_output_matches(output, "\"ctx_switches\": 123") == 1);
	assert(count_output_matches(output, "\"irq\":") == 0);
	assert(count_output_matches(output, "\"cpus\":") == 0);
	free(output);

	parse_test_args(5, hide_cpu_irq);
	assert(show_cpu == 1 && section_emit_cpu() == 1);
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(count_output_matches(output, "\"ctx_switches\": 123") == 1);
	assert(count_output_matches(output, "\"irq\":") == 0);
	assert(count_output_matches(output, "\"cpus\":") == 1);
	free(output);

	/* Exact summary field selects no CPU rows and no sysstat siblings. */
	parse_test_args(3, total_busy);
	assert(show_idle == 1);
	assert(show_cpu == 0 && section_emit_cpu() == 0);
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "total_busy_percent"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "busy_percent"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ctx_switches"));
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(count_output_matches(output, "\"total_busy_percent\": 2.00") == 1);
	assert(count_output_matches(output, "\"cpus\":") == 0);
	free(output);
}

static void test_new_uncommon_fields_in_default_live_and_all_views(void)
{
	SINGLE_CPU_SERIALIZER_FIXTURE();
	char *default_view[] = {"armstat", NULL};
	char *live[] = {"armstat", "--with-cpu", NULL};
	char *idle[] = {"armstat", "-s", "idle", NULL};
	char *all[] = {"armstat", "-s", "all", NULL};
	char *hide_idle[] = {"armstat", "-s", "all", "-H", "idle", NULL};
	char *hide_sysstat[] = {
		"armstat", "-s", "all", "-H", "sysstat", NULL,
	};
	char *hide_cpu_irq[] = {
		"armstat", "-s", "all", "-H", "cpu_irq", NULL,
	};

	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	rec.package_count = 1;
	rec.packages[0].package_id = 0;
	rec.packages[0].cpu_count = 1;

	parse_test_args(1, default_view);
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(count_output_matches(output, "\"total_busy_percent\":") == 0);
	assert(count_output_matches(output, "\"any_busy_min_percent\":") == 0);
	assert(count_output_matches(output, "\"any_busy_max_percent\":") == 0);
	assert(count_output_matches(output, "\"irq\":") == 0);
	free(output);

	parse_test_args(2, live);
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(count_output_matches(output, "\"cpus\":") == 1);
	assert(count_output_matches(output, "\"total_busy_percent\":") == 0);
	assert(count_output_matches(output, "\"any_busy_min_percent\":") == 0);
	assert(count_output_matches(output, "\"any_busy_max_percent\":") == 0);
	assert(count_output_matches(output, "\"irq\":") == 0);
	free(output);

	parse_test_args(3, idle);
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(count_output_matches(output, "\"total_busy_percent\":") == 1);
	assert(count_output_matches(output, "\"any_busy_min_percent\":") == 1);
	assert(count_output_matches(output, "\"any_busy_max_percent\":") == 1);
	assert(count_output_matches(output, "\"irq\":") == 0);
	assert(count_output_matches(output, "\"cpus\":") == 1);
	free(output);

	parse_test_args(3, all);
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(count_output_matches(output, "\"total_busy_percent\":") == 1);
	assert(count_output_matches(output, "\"any_busy_min_percent\":") == 1);
	assert(count_output_matches(output, "\"any_busy_max_percent\":") == 1);
	assert(count_output_matches(output, "\"irq\":") == 1);
	assert(count_output_matches(output, "\"interrupts\":") == 1);
	free(output);

	parse_test_args(5, hide_idle);
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(count_output_matches(output, "\"total_busy_percent\":") == 0);
	assert(count_output_matches(output, "\"any_busy_min_percent\":") == 0);
	assert(count_output_matches(output, "\"any_busy_max_percent\":") == 0);
	assert(count_output_matches(output, "\"busy_percent\":") == 0);
	assert(count_output_matches(output, "\"irq\":") == 1);
	free(output);

	parse_test_args(5, hide_sysstat);
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(count_output_matches(output, "\"ctx_switches\":") == 0);
	assert(count_output_matches(output, "\"interrupts\":") == 0);
	assert(count_output_matches(output, "\"irq\":") == 0);
	assert(count_output_matches(output, "\"total_busy_percent\":") == 1);
	/* Hiding sysstat fields does not remove CPU rows. */
	assert(count_output_matches(output, "\"cpus\":") == 1);
	free(output);

	parse_test_args(5, hide_cpu_irq);
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(count_output_matches(output, "\"irq\":") == 0);
	assert(count_output_matches(output, "\"interrupts\":") == 1);
	assert(count_output_matches(output, "\"cpus\":") == 1);
	free(output);
}

static void test_parse_all_ipc_enables_default_pmu_pair(void)
{
	char *argv[] = {"armstat", "-a", "-I", NULL};
	char *reverse[] = {"armstat", "-I", "-a", NULL};
	char *default_ipc[] = {"armstat", "-I", NULL};
	struct field_desc *expected_cpu[MAX_FIELDS], *expected_sum[MAX_FIELDS];
	struct field_desc *actual[MAX_FIELDS];
	int cpu_count, sum_count, actual_count;
	struct armstat_options opts = parse_test_args(3, argv);

	assert(show_pmu == 1);
	assert(show_ipc == 1);
	assert(opts.pmu_events != NULL);
	assert(strcmp(opts.pmu_events, "cycles,instructions") == 0);
	assert(show_power == 1);
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "busy_percent"));
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ctx_switches"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "freq_mhz"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_busy_percent"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_ipc"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "governor"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "min_freq_mhz"));
	assert(section_emit_package() == 1);
	get_enabled_fields(FIELD_SCOPE_CPU, expected_cpu, &cpu_count);
	get_enabled_fields(FIELD_SCOPE_SYSTEM, expected_sum, &sum_count);
	assert(selected_field_count(FIELD_SCOPE_SYSTEM) == 45);
	assert(selected_field_count(FIELD_SCOPE_CPU) == 29);
	assert(selected_field_count(FIELD_SCOPE_PACKAGE) == 6);

	opts = parse_test_args(3, reverse);
	assert(strcmp(opts.pmu_events, "cycles,instructions") == 0);
	get_enabled_fields(FIELD_SCOPE_CPU, actual, &actual_count);
	assert(actual_count == cpu_count);
	assert(memcmp(actual, expected_cpu, cpu_count * sizeof(*actual)) == 0);
	get_enabled_fields(FIELD_SCOPE_SYSTEM, actual, &actual_count);
	assert(actual_count == sum_count);
	assert(memcmp(actual, expected_sum, sum_count * sizeof(*actual)) == 0);
	assert(section_emit_package() == 1);

	parse_test_args(2, default_ipc);
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "summary_freq_mhz"));
	assert(show_power == 1);
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "busy_percent"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "idle_percent"));
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ipc"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "freq_mhz"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_busy_percent"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_ipc"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "governor"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "package"));
	assert(show_sysstat == 0);
}

static void test_independent_metric_options_are_order_independent(void)
{
	char *ipc_before[] = {"armstat", "-I", "-s", "freq", NULL};
	char *ipc_after[] = {"armstat", "-s", "freq", "-I", NULL};
	char *pmu_before[] = {"armstat", "-p", "cycles", "-s", "freq", NULL};

	parse_test_args(4, ipc_before);
	assert(show_pmu == 1);
	assert(show_ipc == 1);
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ipc"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_ipc"));

	parse_test_args(4, ipc_after);
	assert(show_pmu == 1);
	assert(show_ipc == 1);
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ipc"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_ipc"));

	parse_test_args(5, pmu_before);
	assert(show_pmu == 1);
}

static void test_repeated_show_options_form_a_union(void)
{
	char *argv[] = {"armstat", "-s", "freq", "-s", "idle", NULL};

	parse_test_args(5, argv);
	assert(show_freq == 1);
	assert(show_idle == 1);
	assert(any_fields_enabled(FIELD_SCOPE_CPU));
}

static void test_repeated_show_does_not_restore_hidden_independent_requests(void)
{
	char *ipc[] = {"armstat", "-s", "cpu", "-I", "-H", "ipc", "-s", "freq", NULL};
	char *pmu[] = {"armstat", "-s", "cpu", "-p", "cycles", "-H", "pmu", "-s", "freq", NULL};

	parse_test_args(8, ipc);
	assert(show_pmu == 1);
	assert(show_ipc == 0);
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ipc"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_ipc"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "freq_mhz"));

	parse_test_args(9, pmu);
	assert(show_pmu == 0);
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "freq_mhz"));
}

static void test_repeated_show_all_preserves_explicit_hides(void)
{
	char *hide_power[] = {
		"armstat", "-s", "all", "-H", "power", "-s", "all", NULL,
	};
	char *reshow_power[] = {
		"armstat", "-s", "all", "-H", "power", "-s", "all",
		"-s", "power", NULL,
	};
	char *hide_ipc[] = {
		"armstat", "-s", "all", "-H", "ipc", "-s", "all", NULL,
	};
	char *hide_field[] = {
		"armstat", "-s", "all", "-H", "freq_mhz", "-s", "all", NULL,
	};
	char *hide_idle[] = {
		"armstat", "-s", "all", "-H", "idle", "-s", "all", NULL,
	};
	char *hide_cpu[] = {
		"armstat", "-s", "all", "-H", "cpu", "-s", "all", NULL,
	};
	char *reshow_cpu[] = {
		"armstat", "-s", "all", "-H", "cpu", "-s", "all",
		"-s", "cpu", NULL,
	};
	char *hide_pkg[] = {
		"armstat", "-s", "all", "-H", "pkg", "-s", "all", NULL,
	};
	char *reshow_pkg[] = {
		"armstat", "-s", "all", "-H", "pkg", "-s", "all",
		"-s", "pkg", NULL,
	};

	parse_test_args(7, hide_power);
	assert(show_power == 0);
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "busy_percent"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "freq_mhz"));

	/* Hide always wins: later -s tokens do not undo an earlier -H. */
	parse_test_args(9, reshow_power);
	assert(show_power == 0);
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "busy_percent"));

	parse_test_args(7, hide_ipc);
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ipc"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_ipc"));
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "busy_percent"));
	assert(show_cpu == 1 && section_emit_cpu() == 1);

	parse_test_args(7, hide_field);
	assert(!scope_has_enabled_field(FIELD_SCOPE_CPU, "freq_mhz"));
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "summary_freq_mhz"));

	parse_test_args(7, hide_idle);
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "busy_percent"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "idle_percent"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "total_busy_percent"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "any_busy_min_percent"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "any_busy_max_percent"));
	assert(show_power == 1);

	parse_test_args(7, hide_cpu);
	assert(show_cpu == 0 && section_emit_cpu() == 0);
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "busy_percent"));

	parse_test_args(9, reshow_cpu);
	assert(show_cpu == 0 && section_emit_cpu() == 0);
	assert(!any_fields_enabled(FIELD_SCOPE_CPU));
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "busy_percent"));

	parse_test_args(7, hide_pkg);
	assert(show_package == 0 && section_emit_package() == 0);
	assert(!scope_has_enabled_field(FIELD_SCOPE_PACKAGE, "pkg_id"));
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "busy_percent"));

	parse_test_args(9, reshow_pkg);
	assert(show_package == 0 && section_emit_package() == 0);
	assert(!any_fields_enabled(FIELD_SCOPE_PACKAGE));
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "busy_percent"));
}

static void test_full_and_live_views_survive_repeated_show_options(void)
{
	char *full[] = {"armstat", "-s", "all", "-s", "freq", NULL};
	char *hide_config[] = {"armstat", "-s", "all", "-H", "freq-config", "-s", "idle", NULL};
	char *reshow_freq[] = {"armstat", "-s", "all", "-H", "freq", "-s", "freq", NULL};
	char *live[] = {"armstat", "-s", "freq", "--with-cpu", "-s", "idle", NULL};

	parse_test_args(5, full);
	assert(section_emit_package() == 1);
	assert(show_power == 1);
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ctx_switches"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "freq_mhz"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "governor"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_busy_percent"));
	assert(show_idle_usage == 1);

	parse_test_args(7, hide_config);
	assert(section_emit_package() == 1);
	assert(show_power == 1);
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "freq_mhz"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_busy_percent"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_CPU, "governor"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_CPU, "min_freq_mhz"));

	parse_test_args(7, reshow_freq);
	assert(show_power == 1);
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "summary_freq_mhz"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_CPU, "freq_mhz"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "governor"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_busy_percent"));

	parse_test_args(6, live);
	assert(section_emit_package() == 0);
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ctx_switches"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "numa_node"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "freq_mhz"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_busy_percent"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "governor"));
	assert(show_idle_usage == 0);
}

static void test_parse_probe_and_busy_source(void)
{
	char *argv[] = {"armstat", "--probe", "--busy-source", "task-clock", NULL};
	struct armstat_options opts = parse_test_args(4, argv);

	assert(opts.probe_only == 1);
	assert(get_busy_source_mode() == BUSY_SOURCE_TASK_CLOCK);
}

static void test_live_and_full_selection_have_distinct_data_surfaces(void)
{
	char *live[] = {"armstat", "--with-cpu", NULL};
	char *full[] = {"armstat", "-s", "ALL", NULL};
	char *core[] = {"armstat", "-s", "core", NULL};
	char *node[] = {"armstat", "-s", "numa", NULL};

	parse_test_args(2, live);
	assert(section_emit_cpu() == 1);
	assert(section_emit_default_summary() == 1);
	assert(section_emit_package() == 0);
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "package"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "core"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "numa_node"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "min_freq_mhz"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "governor"));
	assert(show_idle_usage == 0);
	assert(show_pmu == 0 && show_ipc == 1);

	parse_test_args(3, full);
	assert(section_emit_cpu() == 1);
	assert(section_emit_default_summary() == 1);
	assert(section_emit_package() == 1);
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "min_freq_mhz"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "governor"));
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ctx_switches"));
	assert(show_idle_usage == 1);
	assert(show_pmu == 0 && show_ipc == 1);

	parse_test_args(3, core);
	assert(section_emit_cpu() == 1);
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "core"));
	assert(section_has_output() == 1);

	parse_test_args(3, node);
	assert(section_emit_cpu() == 1);
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "numa_node"));
	assert(section_has_output() == 1);
}

static void test_cpu_shortcut_retains_hidden_fields_and_independent_requests(void)
{
	char *cpu[] = {"armstat", "-s", "cpu", NULL};
	char *hide_freq[] = {"armstat", "-s", "cpu", "-H", "freq", NULL};
	char *hide_idle[] = {"armstat", "-s", "cpu", "-H", "idle", NULL};
	char *power[] = {"armstat", "-s", "cpu", "-s", "power", NULL};
	char *ipc[] = {"armstat", "-s", "cpu", "-I", NULL};
	char *pmu[] = {"armstat", "-s", "cpu", "-p", "cycles", NULL};
	char *pmu_first[] = {"armstat", "-p", "cycles", "-s", "cpu", NULL};
	char *hide_ipc[] = {"armstat", "-s", "cpu", "-I", "-H", "ipc", NULL};
	char *expand[] = {"armstat", "-s", "cpu", "-a", NULL};
	char *narrow[] = {"armstat", "-a", "-s", "cpu", NULL};

	parse_test_args(3, cpu);
	assert(section_emit_cpu() == 1);
	assert(section_emit_default_summary() == 0);
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "freq_mhz"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_busy_percent"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_iowait_percent"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "min_freq_mhz"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "governor"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "package"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "core"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "numa_node"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "idle_state0"));

	parse_test_args(5, hide_freq);
	assert(!scope_has_enabled_field(FIELD_SCOPE_CPU, "freq_mhz"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "min_freq_mhz"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_busy_percent"));
	assert(section_emit_default_summary() == 0);

	parse_test_args(5, hide_idle);
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "freq_mhz"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_busy_percent"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_iowait_percent"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_CPU, "idle_state0"));
	assert(get_requested_series_mask(FIELD_SCOPE_CPU,
		FIELD_SERIES_IDLE_STATE_RESIDENCY) == 0U);

	parse_test_args(5, power);
	assert(section_default_summary_output() == 1);
	assert(show_power == 1);
	assert(section_emit_cpu() == 1);

	parse_test_args(4, ipc);
	assert(section_emit_default_summary() == 1);
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ipc"));

	parse_test_args(5, pmu);
	assert(section_emit_default_summary() == 1);
	assert(show_pmu == 1);

	parse_test_args(5, pmu_first);
	assert(section_emit_default_summary() == 1);
	assert(show_pmu == 1);

	parse_test_args(6, hide_ipc);
	assert(section_emit_default_summary() == 1);
	assert(show_pmu == 1);
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ipc"));

	parse_test_args(4, expand);
	assert(section_emit_default_summary() == 1);
	assert(show_sysstat == 1);
	assert(show_idle_usage == 1);
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_irq"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_idle_percent"));
	assert(section_emit_package() == 1);

	/* Declarative union: -a/--all wins regardless of -s cpu order. */
	parse_test_args(4, narrow);
	assert(section_emit_default_summary() == 1);
	assert(section_emit_package() == 1);
	assert(show_sysstat == 1);
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_irq"));
}

static void test_cpu_filter_preserves_selected_scopes_in_all_serializers(void)
{
	char *live[] = {"armstat", "--with-cpu", "-c", "0", "-P", NULL};
	char *full[] = {"armstat", "-s", "all", "-c", "0", "-P", NULL};
	char *cpu[] = {"armstat", "-s", "cpu", "-c", "0", "-P", NULL};
	char *package[] = {"armstat", "-s", "pkg", "-c", "0", "-P", NULL};
	char *summary[] = {"armstat", "-s", "sysstat", "-c", "0", "-P", NULL};
	struct {
		char **argv;
		int summary;
		int package;
		int cpu;
	} cases[] = {
		{live, 1, 0, 1},
		{full, 1, 1, 1},
		{cpu, 0, 0, 1},
		{package, 0, 1, 0},
		{summary, 1, 0, 1},
	};
	SINGLE_CPU_SERIALIZER_FIXTURE();

	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	rec.package_count = 1;
	rec.packages[0].package_id = 0;
	rec.packages[0].cpu_count = 1;
	rec.packages[0].avg_mhz = 2200;
	for (int i = 0; i < ARRAY_SIZE(cases); i++) {

		parse_test_args(test_argc(cases[i].argv), cases[i].argv);
		assert(section_emit_default_summary() == cases[i].summary);
		assert(section_emit_package() == cases[i].package);
		assert(section_emit_cpu() == cases[i].cpu);
		reset_machine_state();
		output = capture_stdout(emit_json_record, &args);
		assert((strstr(output, "\"summary\": {") != NULL) == cases[i].summary);
		assert((strstr(output, "\"packages\": [") != NULL) == cases[i].package);
		assert((strstr(output, "\"cpus\": [") != NULL) == cases[i].cpu);
		free(output);

		reset_machine_state();
		output = capture_stdout(emit_csv_mixed_scope, &args);
		assert((strstr(output, ",SUM,") != NULL) == cases[i].summary);
		if (cases[i].summary + cases[i].package + cases[i].cpu > 1) {
			assert((strstr(output, ",PKG,") != NULL) == cases[i].package);
			assert((strstr(output, ",CPU,") != NULL) == cases[i].cpu);
		}
		assert_csv_rows_are_rectangular(output);
		free(output);

		output = capture_stdout(emit_text_record, &args);
		assert((strstr(output, "SUM") != NULL) == cases[i].summary);
		assert((strstr(output, "Pkg0") != NULL) == cases[i].package);
		assert((strstr(output, "\n0    ") != NULL) == cases[i].cpu);
		free(output);
	}
	reset_machine_state();
}

static void test_mixed_scope_csv_serializer_uses_scoped_headers(void)
{
	SINGLE_CPU_SERIALIZER_FIXTURE();
	char *argv[] = {"armstat", "-f", "csv", "-s", "cpu,freq,idle", NULL};

	parse_test_args(5, argv);
	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	rec.interval = 2147483648ULL;

	output = capture_stdout(emit_csv_mixed_scope, &args);
	assert(strstr(output, "9,2147483648,1000000,") != NULL);
	assert(strstr(output, "summary.freq") != NULL);
	assert(strstr(output, "summary.busy_percent") != NULL);
	assert(strstr(output, "cpu.freq") != NULL);
	assert(strstr(output, "Scope,CPU,Package") != NULL);
	free(output);
}

static void test_summary_json_serializer_emits_schema_and_summary_only(void)
{
	SINGLE_CPU_SERIALIZER_FIXTURE();
	char *argv[] = {"armstat", "-S", "-a", "-f", "json", NULL};

	parse_test_args(5, argv);
	reset_machine_state();
	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	rec.interval = 2147483648ULL;
	rec.package_count = 1;
	rec.packages[0].package_id = 0;
	rec.packages[0].cpu_count = 1;

	output = capture_stdout(emit_json_record, &args);
	assert(strstr(output, "\"schema_version\": 9") != NULL);
	assert(strstr(output, "\"interval\": 2147483648") != NULL);
	assert(strstr(output, "\"duration_us\": 1000000") != NULL);
	assert(strstr(output, "\"timestamp_ns\": 1774665600123456789") != NULL);
	assert(strstr(output, ".123456789+00:00") != NULL);
	/* -S -a keeps every summary field (sysstat/idle bounds included). */
	assert(strstr(output, "\"ctx_switches\"") != NULL);
	assert(strstr(output, "\"mem_bw\"") == NULL);
	assert(strstr(output, "\"idle_percent\": 99.00") != NULL);
	assert(strstr(output, "\"total_busy_percent\": 2.00") != NULL);
	assert(strstr(output, "\"any_busy_min_percent\": 2.00") != NULL);
	assert(strstr(output, "\"any_busy_max_percent\": 2.00") != NULL);
	assert(strstr(output, "\"energy\"") == NULL);
	assert(strstr(output, "\"busy_percent\": 1.00") != NULL);
	assert(strstr(output, "\"summary\": {") != NULL);
	assert(strstr(output, "\"ipc\": null") != NULL);
	assert(strstr(output, "\"pmu\"") == NULL);
	assert(strstr(output, "\"cpus\": [") == NULL);
	assert(strstr(output, "\"packages\": [") == NULL);
	free(output);
	assert(get_summary_power0(&rec, 0) == 120000.0);
	assert(get_summary_power5(&rec, 0) == 125000.0);
}

static void test_unavailable_sensor_values_are_not_fake_zeroes(void)
{
	SINGLE_CPU_SERIALIZER_FIXTURE();
	char *argv[] = {"armstat", "-S", "-s", "freq", "-f", "json", NULL};

	parse_test_args(6, argv);
	reset_machine_state();
	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	assert(get_summary_uncore0(&rec, 0) == 1600.0);
	assert(isnan(get_summary_uncore1(&rec, 0)));
	assert(isnan(get_summary_uncore2(&rec, 0)));
	assert(isnan(get_summary_uncore3(&rec, 0)));
	rec.summary.power_mw[0] = INFINITY;
	rec.summary.power_mw[1] = NAN;
	rec.summary.avg_mhz = NAN;
	for (int uid = 0; uid < MAX_UNCORE_FREQS; uid++)
		rec.summary.uncore_freq_mhz[uid] = NAN;
	rec.temp_valid_mask = 0;
	rec.cpu_rows[0].freq.cur_freq_valid = 0;
	rec.cpu_rows[0].freq.min_freq_valid = 0;
	rec.cpu_rows[0].freq.max_freq_valid = 0;

	output = capture_stdout(emit_json_record, &args);
	assert(strstr(output, "\"freq\": null") != NULL);
	free(output);

	assert(!isfinite(get_summary_power0(&rec, 0)));
	assert(isnan(get_summary_power1(&rec, 0)));
	assert(get_summary_power5(&rec, 0) == 125000.0);
	assert(isnan(get_temp_slot0(&rec, 0)));
	assert(isnan(get_cpu_freq_mhz(&rec, 0)));
	assert(isnan(get_cpu_min_freq_mhz(&rec, 0)));
	assert(isnan(get_cpu_max_freq_mhz(&rec, 0)));
	assert(isnan(get_summary_avg_mhz(&rec, 0)));
	assert(isnan(get_summary_uncore0(&rec, 0)));
	assert(isnan(get_summary_uncore1(&rec, 0)));
	assert(isnan(get_summary_uncore2(&rec, 0)));
	assert(isnan(get_summary_uncore3(&rec, 0)));

	rec.temp_count = 3;
	rec.temp_valid_mask = 1U << 2;
	rec.temps[2] = -500;
	assert(isnan(get_temp_slot0(&rec, 0)));
	assert(get_temp_slot2(&rec, 0) == -0.5);
	assert(isnan(get_temp_slot15(&rec, 0)));

	/* Slot 15 is a full temperature field, not a legacy four-slot cap. */
	rec.temp_count = 16;
	rec.temp_valid_mask = 1U << 15;
	rec.temps[15] = 61500;
	assert(get_temp_slot15(&rec, 0) == 61.5);
	assert(isnan(get_temp_slot14(&rec, 0)));
}

static void test_machine_string_and_boolean_semantics(void)
{
	SINGLE_CPU_SERIALIZER_FIXTURE();
	struct field_desc *governor;
	struct field_desc *boost;
	char value[32];
	char *argv[] = {"armstat", "-f", "json", "-s",
			"governor,boost", NULL};

	parse_test_args(5, argv);
	reset_machine_state();
	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	output = capture_stdout(emit_json_record, &args);
	assert(strstr(output, "\"governor\": \"performance\"") != NULL);
	assert(strstr(output, "\"boost\": true") != NULL);
	free(output);

	rec.cpu_rows[0].freq.governor[0] = '\0';
	rec.cpu_rows[0].freq.boost = -1;
	output = capture_stdout(emit_json_record, &args);
	assert(strstr(output, "\"governor\": null") != NULL);
	assert(strstr(output, "\"boost\": null") != NULL);
	free(output);

	governor = get_field_desc("governor");
	boost = get_field_desc("boost");
	assert(governor != NULL && boost != NULL);
	format_field_value(governor, &rec, 0, "", value, sizeof(value));
	assert(strcmp(value, "") == 0);
	format_field_value(boost, &rec, 0, "-", value, sizeof(value));
	assert(strcmp(value, "-") == 0);

	rec.cpu_rows[0].freq.boost = 0;
	output = capture_stdout(emit_json_record, &args);
	assert(strstr(output, "\"boost\": false") != NULL);
	free(output);
}

static void test_default_machine_output_emits_summary_only(void)
{
	SINGLE_CPU_SERIALIZER_FIXTURE();

	reset_test_state();
	reset_machine_state();
	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	rec.package_count = 1;
	rec.packages[0].package_id = 7;
	rec.packages[0].cpu_count = 1;

	output = capture_stdout(emit_json_record, &args);
	assert(strstr(output, "\"schema_version\": 9") != NULL);
	assert(strstr(output, "\"summary\": {") != NULL);
	assert(strstr(output, "\"packages\": [") == NULL);
	assert(strstr(output, "\"cpus\": [") == NULL);
	free(output);

	output = capture_stdout(emit_csv_mixed_scope, &args);
	assert(strstr(output, "timestamp_iso,Scope,freq") != NULL);
	assert(strstr(output, ",SUM,") != NULL);
	assert(strstr(output, "Package") == NULL);
	assert(strstr(output, "CPU") == NULL);
	assert(strstr(output, "summary.") == NULL);
	assert(strstr(output, ",ipc") != NULL);
	assert(strstr(output, "pmu.") == NULL);
	assert(strstr(output, ",PKG,") == NULL);
	assert_csv_rows_are_rectangular(output);
	free(output);
}

static void test_default_pmu_cpu_output_retains_package_topology(void)
{
	SINGLE_CPU_SERIALIZER_FIXTURE();
	struct cpu_inventory_seed cpus[1] = {
		{0, 1, 1, 7, 0, 0},
	};
	char *argv[] = {"armstat", "-I", "-f", "json", NULL};

	parse_test_args(4, argv);
	reset_machine_state();
	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	assert(cpu_inventory_seed(cpus, 1) == 0);
	rec.package_count = 1;
	rec.packages[0].package_id = 7;

	output = capture_stdout(emit_json_record, &args);
	assert(strstr(output, "\"summary\": {") != NULL);
	assert(strstr(output, "\"cpus\": [") != NULL);
	assert(strstr(output, "\"cpu\": 0, \"package\": 7") != NULL);
	assert(strstr(output, "\"packages\": [") == NULL);
	free(output);

	/* Explicit hiding still removes topology without removing CPU rows. */
	assert(parse_column_option("pkg", 0) == 0);
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(strstr(output, "\"cpus\": [") != NULL);
	assert(strstr(output, "\"package\":") == NULL);
	assert(strstr(output, "\"packages\": [") == NULL);
	free(output);
}

static void test_selected_json_package_has_unique_package_key(void)
{
	SINGLE_CPU_SERIALIZER_FIXTURE();
	char *package_key;
	char *package_object_end;
	char *second_package_key;
	char *argv[] = {"armstat", "-f", "json", "-s", "pkg", NULL};

	parse_test_args(5, argv);
	reset_machine_state();
	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	rec.package_count = 1;
	rec.packages[0].package_id = 7;
	rec.packages[0].cpu_count = 1;

	output = capture_stdout(emit_json_record, &args);
	assert(strstr(output, "\"packages\": [") != NULL);
	assert(strstr(output, "\"package\": 7") != NULL);
	package_key = strstr(output, "\"package\":");
	assert(package_key != NULL);
	package_object_end = strstr(package_key, "}");
	assert(package_object_end != NULL);
	second_package_key = strstr(package_key + strlen("\"package\":"),
				    "\"package\":");
	assert(second_package_key == NULL || second_package_key > package_object_end);
	assert(strstr(output, "\"package_id\"") == NULL);
	free(output);
}

static void test_empty_json_selection_has_no_dangling_comma(void)
{
	SINGLE_CPU_SERIALIZER_FIXTURE();

	/* -H all is now rejected by parse_args; exercise the empty serializer state directly. */
	reset_test_state();
	clear_columns();
	reset_machine_state();
	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);

	output = capture_stdout(emit_json_record, &args);
	assert(strstr(output, "\"cpus\": [") == NULL);
	assert(strstr(output, "\"summary\": {") == NULL);
	assert(strstr(output, ",\n  }") == NULL);
	free(output);
}

static void test_empty_json_stream_closes_as_empty_array(void)
{
	char *output;

	reset_test_state();
	reset_machine_state();

	output = capture_stdout(emit_close_machine_json, NULL);
	assert(strcmp(output, "[\n]\n") == 0);
	free(output);
}

/* Compare JSON tokens while preserving all whitespace inside string values. */
static char *json_without_layout(const char *output)
{
	char *tokens = malloc(strlen(output) + 1);
	int quoted = 0;
	int escaped = 0;
	size_t length = 0;

	assert(tokens != NULL);
	for (const char *p = output; *p; p++) {
		if (quoted) {
			tokens[length++] = *p;
			if (escaped)
				escaped = 0;
			else if (*p == '\\')
				escaped = 1;
			else if (*p == '"')
				quoted = 0;
		} else if (*p == '"') {
			quoted = 1;
			tokens[length++] = *p;
		} else if (*p != ' ' && *p != '\t' && *p != '\n' && *p != '\r') {
			tokens[length++] = *p;
		}
	}
	tokens[length] = '\0';
	return tokens;
}

static void test_ndjson_matches_json_with_one_complete_object_per_line(void)
{
	SINGLE_CPU_SERIALIZER_FIXTURE();
	struct armstat_options opts;
	char *json;
	char *ndjson;
	char *argv[] = {"armstat", "-f", "ndjson", "-s", "all", NULL};
	char *summary_argv[] = {"armstat", "-S", "-f", "ndjson", NULL};
	char *freq_argv[] = {
		"armstat", "-f", "ndjson", "-S", "-s", "freq", NULL,
	};
	char *cpu_argv[] = {"armstat", "-f", "ndjson", "-s",
			   "cpu_busy_percent", NULL};
	char *pmu_argv[] = {"armstat", "-S", "-f", "ndjson", "-p",
			   "cycles", NULL};
	char **views[] = {argv, summary_argv, freq_argv, cpu_argv, pmu_argv};
	int counts[] = {5, 4, 6, 5, 6};

	for (int view = 0; view < ARRAY_SIZE(views); view++) {
		opts = parse_test_args(counts[view], views[view]);
		assert(opts.format == FORMAT_NDJSON);
		reset_machine_state();
		make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
		rec.package_count = 1;
		rec.packages[0].package_id = 7;
		rec.packages[0].cpu_count = 1;
		for (int meter = 0; meter < MAX_POWER_METERS; meter++)
			rec.summary.power_mw[meter] = NAN;
		rec.cpu_rows[0].freq.boost = -1;
		snprintf(rec.cpu_rows[0].freq.governor,
			 sizeof(rec.cpu_rows[0].freq.governor), "a \"b\"\\c\n\t");

		output = capture_stdout(emit_json_record, &args);
		json = json_without_layout(output);
		free(output);
		assert(json[0] == '[' && json[strlen(json) - 1] == ']');
		json[strlen(json) - 1] = '\0';

		output = capture_stdout(emit_ndjson_record, &args);
		assert(output[0] == '{');
		assert(strchr(output, '\n') == output + strlen(output) - 1);
		assert(output[strlen(output) - 2] == '}');
		ndjson = json_without_layout(output);
		assert(strcmp(json + 1, ndjson) == 0);
		if (view == 0) {
			assert(strstr(output, "\"packages\": [") != NULL);
			assert(strstr(output, "\"governor\": \"a \\\"b\\\"\\\\c\\n\\t\"") != NULL);
		}
		if (view == 3) {
			assert(strstr(output, "\"cpus\": [") != NULL);
			assert(strstr(output, "\"summary\": {") == NULL);
			assert(strstr(output, "\"governor\":") == NULL);
		}
		if (view == 4)
			assert(strstr(output, "\"pmu\": null") != NULL);
		free(output);
		free(json);
		free(ndjson);

		output = capture_stdout(emit_interval_header,
			 &(struct header_args){&opts, 1.0});
		assert(output[0] == '\0');
		free(output);
	}

	output = capture_stdout(emit_two_ndjson_records, &args);
	assert(strstr(output, "\"interval\": 1,") != NULL);
	assert(strstr(output, "\"interval\": 2,") != NULL);
	assert(strstr(output, "}\n{") != NULL);
	assert(strchr(strchr(output, '\n') + 1, '\n') ==
	       output + strlen(output) - 1);
	free(output);
	/* NDJSON never opens a JSON array, even after multiple intervals. */
	output = capture_stdout(emit_close_machine_json, NULL);
	assert(strcmp(output, "[\n]\n") == 0);
	free(output);
}

/* ============================================================================
 * TEST COVERAGE: Text serializer content validation
 * ============================================================================ */

static void test_text_serializer_emits_column_headers_and_values(void)
{
	SINGLE_CPU_SERIALIZER_FIXTURE();
	char *default_argv[] = {"armstat", NULL};

	parse_test_args(1, default_argv);
	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);

	output = capture_stdout(emit_text_record, &args);

	/* Header row should contain the selected column names */
	assert(strstr(output, "Freq") != NULL);
	assert(strstr(output, "Freq[MHz]") != NULL);
	assert(strstr(output, "IPC[insn/cyc]") != NULL);
	assert(strstr(output, "Busy%") != NULL);
	assert(strstr(output, "Idle%") == NULL);

	/* Data row should contain the actual frequency value (2200 MHz) */
	assert(strstr(output, "2200") != NULL);

	free(output);
}

static void test_text_header_interval_counts_complete_data_rows(void)
{
	SINGLE_CPU_SERIALIZER_FIXTURE();

	reset_test_state();
	set_text_header_interval(2);
	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);

	static const struct {
		int interval;
		int has_header;
	} cases[] = {
		{1, 1},
		{2, 0},
		{3, 1},
	};

	for (unsigned int i = 0; i < ARRAY_SIZE(cases); i++) {
		rec.interval = cases[i].interval;
		output = capture_stdout(emit_text_record, &args);

		assert((strstr(output, "Freq") != NULL) == cases[i].has_header);
		free(output);
	}
	set_text_header_interval(0);
}

static void test_compact_pmu_only_summary_headers_quiet_and_refresh(void)
{
	SINGLE_CPU_SERIALIZER_FIXTURE();
	char *argv[] = {"armstat", "-S", "-s", "pmu", "-p", "cycles", NULL};

	parse_test_args(6, argv);
	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	/* Event metadata survives unavailable perf access on the host/VM. */
	(void)init_pmu_events("cycles");
	assert(get_pmu_event_count() == 1);
	assert(!any_fields_enabled(FIELD_SCOPE_SYSTEM));
	output = capture_stdout(emit_two_text_records, &args);
	assert(count_output_matches(output, "Timestamp") == 1);
	assert(count_output_matches(output, "cycles[/int]") == 1);
	assert(count_output_matches(output, "\n") == 3);
	assert(strstr(output, "--- interval") == NULL);
	assert(strstr(output, "\n\n") == NULL);
	free(output);

	set_text_quiet(0);
	set_text_header_interval(1);
	output = capture_stdout(emit_two_text_records, &args);
	assert(count_output_matches(output, "cycles[/int]") == 2);
	assert(count_output_matches(output, "\n") == 4);
	free(output);

	set_text_quiet(1);
	output = capture_stdout(emit_two_text_records, &args);
	assert(strstr(output, "Timestamp") == NULL);
	assert(strstr(output, "cycles[/int]") == NULL);
	assert(strstr(output, ".123+00:00") == NULL);
	assert(count_output_matches(output, "\n") == 2);
	free(output);
	close_pmu_events();
	reset_test_state();
}

static void test_changed_columns_reprint_text_and_reject_csv(void)
{
	SINGLE_CPU_SERIALIZER_FIXTURE();

	reset_test_state();
	reset_machine_state();
	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	set_section_summary_mode(1);
	output = capture_stdout(emit_text_record, &args);
	free(output);
	output = capture_stdout(emit_csv_mixed_scope, &args);
	assert(strstr(output, "freq") != NULL);
	free(output);

	rec.interval = 2;
	/* Simulate a capability-dependent column disappearing after rebuild. */
	parse_column_option("freq", 0);
	output = capture_stdout(emit_text_record, &args);
	assert(strstr(output, "Busy%") != NULL);
	assert(strstr(output, "Freq[MHz]") == NULL);
	free(output);
	output = capture_stdout(emit_rejected_csv_record, &args);
	assert(output[0] == '\0');
	free(output);

	/* A new stream can establish a different, internally consistent header. */
	reset_machine_state();
	output = capture_stdout(emit_csv_mixed_scope, &args);
	assert(strstr(output, "schema_version") != NULL);
	assert(strstr(output, "freq") == NULL);
	assert_csv_rows_are_rectangular(output);
	free(output);
}


static const char *const common_summary_ids[] = {
	"summary_freq_mhz",
	"uncore00", "uncore01", "uncore02", "uncore03",
	"busy_percent", "ipc",
	"power00", "power01", "power02", "power03", "power04", "power05",
	"temp0", "temp1", "temp2", "temp3", "temp4", "temp5", "temp6",
	"temp7", "temp8", "temp9", "temp10", "temp11", "temp12", "temp13",
	"temp14", "temp15",
	"sum_idle_state0", "sum_idle_state1", "sum_idle_state2",
	"sum_idle_state3", "sum_idle_state4", "sum_idle_state5",
	"sum_idle_state6", "sum_idle_state7",
};

static const char *const common_cpu_ids[] = {
	"package", "core", "numa_node", "freq_mhz", "min_freq_mhz",
	"max_freq_mhz", "governor", "boost", "cpu_busy_percent", "cpu_ipc",
	"idle_state0", "idle_state1", "idle_state2", "idle_state3",
	"idle_state4", "idle_state5", "idle_state6", "idle_state7",
};

static int common_id_index(const char *const *ids, int count, const char *id)
{
	for (int i = 0; i < count; i++) {
		if (strcmp(ids[i], id) == 0)
			return i;
	}
	return -1;
}

static void assert_summary_common_order(int expect_ipc)
{
	struct field_desc *fields[MAX_FIELDS];
	int count;
	int last = -1;
	int ipc_seen = 0;

	get_enabled_fields(FIELD_SCOPE_SYSTEM, fields, &count);
	for (int i = 0; i < count; i++) {
		const char *id = fields[i]->id;
		int pos = common_id_index(common_summary_ids,
					  ARRAY_SIZE(common_summary_ids), id);

		assert(pos >= 0);
		assert(pos > last);
		last = pos;
		if (strcmp(id, "ipc") == 0)
			ipc_seen = 1;
	}
	assert(ipc_seen == expect_ipc);
}

static void assert_cpu_common_order(int expect_ipc)
{
	struct field_desc *fields[MAX_FIELDS];
	int count;
	int out = 0;

	get_enabled_fields(FIELD_SCOPE_CPU, fields, &count);
	assert(count == ARRAY_SIZE(common_cpu_ids) - (expect_ipc ? 0 : 1));
	for (int i = 0; i < ARRAY_SIZE(common_cpu_ids); i++) {
		if (!expect_ipc && strcmp(common_cpu_ids[i], "cpu_ipc") == 0)
			continue;
		assert(strcmp(fields[out++]->id, common_cpu_ids[i]) == 0);
	}
}

static void test_common_default_view_matrix(void)
{
	char *default_view[] = {"armstat", NULL};
	char *summary_view[] = {"armstat", "-S", NULL};
	char *live[] = {"armstat", "--with-cpu", NULL};
	char *cpu[] = {"armstat", "-s", "cpu", NULL};
	char *cpu_power[] = {"armstat", "-s", "cpu", "-s", "power", NULL};
	char *live_power[] = {"armstat", "--with-cpu", "-s", "power", NULL};
	char *power_live[] = {"armstat", "-s", "power", "--with-cpu", NULL};
	char *power_only[] = {"armstat", "-s", "power", NULL};
	char *pmu[] = {"armstat", "-p", "cycles", NULL};
	char *ipc[] = {"armstat", "-I", NULL};
	char *no_perf[] = {"armstat", "-P", NULL};
	char *no_perf_live[] = {"armstat", "--with-cpu", "-P", NULL};
	char *live_hide_cpu[] = {"armstat", "--with-cpu", "-H", "cpu", NULL};
	char *live_hide_freq[] = {"armstat", "--with-cpu", "-H", "freq", NULL};
	char *live_hide_idle[] = {"armstat", "--with-cpu", "-H", "idle", NULL};
	char *live_hide_ipc[] = {"armstat", "--with-cpu", "-H", "ipc", NULL};
	char *explicit_live[] = {"armstat", "-s", "busy_percent", "-a", NULL};
	char *live_explicit[] = {"armstat", "-a", "-s", "busy_percent", NULL};
	char *cpu_ipc[] = {"armstat", "-s", "cpu", "-I", NULL};
	char *cpu_hide_power[] = {
		"armstat", "-s", "cpu", "-s", "power", "-H", "power", NULL,
	};

	parse_test_args(1, default_view);
	assert_summary_common_order(1);
	assert(selected_field_count(FIELD_SCOPE_SYSTEM) == 37);
	assert(selected_field_count(FIELD_SCOPE_CPU) == 0);
	assert(selected_field_count(FIELD_SCOPE_PACKAGE) == 0);
	assert(show_power == 1);
	assert(!any_fields_enabled(FIELD_SCOPE_CPU));
	assert(!any_fields_enabled(FIELD_SCOPE_PACKAGE));
	assert(any_fields_enabled(FIELD_SCOPE_SYSTEM));
	assert(section_emit_cpu() == 0);
	assert(section_emit_package() == 0);

	parse_test_args(2, summary_view);
	assert_summary_common_order(1);
	assert(selected_field_count(FIELD_SCOPE_SYSTEM) == 37);
	assert(selected_field_count(FIELD_SCOPE_CPU) == 0);
	assert(!any_fields_enabled(FIELD_SCOPE_CPU));

	parse_test_args(2, live);
	assert_summary_common_order(1);
	assert_cpu_common_order(1);
	assert(selected_field_count(FIELD_SCOPE_SYSTEM) == 37);
	assert(selected_field_count(FIELD_SCOPE_CPU) == 18);
	assert(selected_field_count(FIELD_SCOPE_PACKAGE) == 0);
	assert(section_emit_cpu() == 1);
	assert(section_emit_package() == 0);

	parse_test_args(3, cpu);
	assert(!any_fields_enabled(FIELD_SCOPE_SYSTEM));
	assert_cpu_common_order(1);
	assert(section_emit_cpu() == 1);
	assert(section_emit_default_summary() == 0);

	parse_test_args(5, cpu_power);
	assert(show_power == 1);
	assert_summary_common_order(0);
	assert_cpu_common_order(1);
	assert(section_default_summary_output() == 1);

	parse_test_args(4, live_power);
	assert(show_power == 1);
	assert_summary_common_order(0);
	assert_cpu_common_order(1);

	parse_test_args(4, power_live);
	assert(show_power == 1);
	assert_summary_common_order(0);
	assert_cpu_common_order(1);

	parse_test_args(3, power_only);
	assert(show_power == 1);
	assert_summary_common_order(0);
	assert(!any_fields_enabled(FIELD_SCOPE_CPU));
	assert(section_emit_cpu() == 0);

	parse_test_args(3, pmu);
	assert(show_pmu == 1);
	assert_summary_common_order(0);
	assert_cpu_common_order(0);

	parse_test_args(2, ipc);
	assert(show_pmu == 1);
	assert_summary_common_order(1);
	assert_cpu_common_order(1);

	parse_test_args(2, no_perf);
	assert_summary_common_order(0);
	assert(!any_fields_enabled(FIELD_SCOPE_CPU));

	parse_test_args(3, no_perf_live);
	assert_summary_common_order(0);
	assert_cpu_common_order(0);

	parse_test_args(4, live_hide_cpu);
	assert_summary_common_order(1);
	assert(!any_fields_enabled(FIELD_SCOPE_CPU));
	assert(section_emit_cpu() == 0);

	parse_test_args(4, live_hide_freq);
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "summary_freq_mhz"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_CPU, "freq_mhz"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "min_freq_mhz"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "governor"));
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "busy_percent"));

	parse_test_args(4, live_hide_idle);
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "busy_percent"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "total_busy_percent"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "any_busy_min_percent"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "any_busy_max_percent"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_busy_percent"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_CPU, "idle_state0"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "freq_mhz"));

	parse_test_args(4, live_hide_ipc);
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ipc"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_ipc"));
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "busy_percent"));

	/* -a/--all with an explicit -s token is still the full view, in any order. */
	parse_test_args(4, explicit_live);
	assert(show_sysstat == 1 && show_idle_usage == 1);
	assert(selected_field_count(FIELD_SCOPE_SYSTEM) == 45);
	assert(selected_field_count(FIELD_SCOPE_CPU) == 29);
	assert(selected_field_count(FIELD_SCOPE_PACKAGE) == 6);
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ctx_switches"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_irq"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "governor"));
	assert(section_emit_package() == 1);

	parse_test_args(4, live_explicit);
	assert(show_sysstat == 1 && show_idle_usage == 1);
	assert(selected_field_count(FIELD_SCOPE_SYSTEM) == 45);
	assert(selected_field_count(FIELD_SCOPE_CPU) == 29);
	assert(selected_field_count(FIELD_SCOPE_PACKAGE) == 6);
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ctx_switches"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_irq"));
	assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "governor"));
	assert(section_emit_package() == 1);

	parse_test_args(4, cpu_ipc);
	assert_summary_common_order(1);
	assert_cpu_common_order(1);
	assert(show_pmu == 1);

	parse_test_args(7, cpu_hide_power);
	assert(show_power == 0);
	assert(!any_fields_enabled(FIELD_SCOPE_SYSTEM));
	assert_cpu_common_order(1);
}

static void test_hide_all_and_empty_selections_fail_parse(void)
{
	char *hide_all[] = {"armstat", "-H", "all", NULL};
	char *a_hide_all[] = {"armstat", "-a", "-H", "all", NULL};
	char *hide_all_a[] = {"armstat", "-H", "all", "-a", NULL};
	char *all_hide_all[] = {"armstat", "-s", "all", "-H", "all", NULL};
	char *hide_all_ipc[] = {"armstat", "-H", "all", "-I", NULL};
	char *ipc_hide_all[] = {"armstat", "-I", "-H", "all", NULL};
	char *hide_all_pmu[] = {"armstat", "-H", "all", "-p", "cycles", NULL};
	char *pmu_hide_all[] = {
		"armstat", "-p", "cycles", "-H", "all", NULL,
	};
	char *summary_cpu[] = {"armstat", "-S", "-s", "cpu", NULL};
	char *summary_cpu_irq[] = {"armstat", "-S", "-s", "cpu_irq", NULL};
	char *summary_pkg[] = {"armstat", "-S", "-s", "pkg", NULL};
	char *pmu_hide_pmu[] = {"armstat", "-s", "pmu", "-H", "pmu", NULL};
	char *ipc_hide_ipc[] = {"armstat", "-s", "ipc", "-H", "ipc", NULL};
	char *uncore_hide_all[] = {"armstat", "-s", "uncore", "-H", "all", NULL};
	char *uncore_uid_hidden[] = {
		"armstat", "-s", "uncore00", "-H", "uncore00", NULL,
	};
	char *uncore_alias_hidden[] = {
		"armstat", "-s", "uncore_freq",
		"-H", "uncore00,uncore01,uncore02,uncore03", NULL,
	};
	char *uncore_freq_hidden[] = {
		"armstat", "-s", "freq",
		"-H", "freq_mhz,summary_freq_mhz,uncore", NULL,
	};
	char *power_hide_all[] = {
		"armstat", "-s", "power",
		"-H", "power00,power01,power02,power03,power04,power05", NULL,
	};
	char *power_uid_hidden[] = {
		"armstat", "-s", "power00", "-H", "power00", NULL,
	};
	char *power_group_hidden[] = {
		"armstat", "-s", "power", "-H", "power", NULL,
	};
	char *temp_hide_all[] = {
		"armstat", "-s", "temp",
		"-H",
		"temp0,temp1,temp2,temp3,temp4,temp5,temp6,temp7,"
		"temp8,temp9,temp10,temp11,temp12,temp13,temp14,temp15",
		NULL,
	};
	char *temp_uid_hidden[] = {
		"armstat", "-s", "temp0", "-H", "temp0", NULL,
	};
	char *temp_group_hidden[] = {
		"armstat", "-s", "temp", "-H", "temp", NULL,
	};
	char **empty_views[] = {
		hide_all, a_hide_all, hide_all_a, all_hide_all,
		hide_all_ipc, ipc_hide_all,
		hide_all_pmu, pmu_hide_all, summary_cpu, summary_cpu_irq,
		summary_pkg, pmu_hide_pmu, ipc_hide_ipc,
		uncore_hide_all, uncore_uid_hidden, uncore_alias_hidden,
		uncore_freq_hidden, power_hide_all, power_uid_hidden,
		power_group_hidden, temp_hide_all, temp_uid_hidden,
		temp_group_hidden,
	};
	char *temp[] = {"armstat", "-s", "temp", NULL};
	char *summary_temp[] = {"armstat", "-S", "-s", "temp", NULL};
	char *uncore[] = {"armstat", "-s", "uncore_freq", NULL};
	char *uncore_group[] = {"armstat", "-s", "uncore", NULL};
	char *uncore_uid[] = {"armstat", "-s", "uncore00", NULL};
	char *summary_uncore[] = {"armstat", "-S", "-s", "uncore00", NULL};
	char *hide_uncore[] = {"armstat", "-H", "uncore", NULL};
	char *hide_uncore_alias[] = {"armstat", "-H", "uncore_freq", NULL};
	char *power_group[] = {"armstat", "-s", "power", NULL};
	char *power_one[] = {"armstat", "-s", "power00", NULL};
	char *hide_power[] = {"armstat", "-H", "power", NULL};
	char *power_one_hide_sibling[] = {
		"armstat", "-s", "power00", "-H", "power01", NULL,
	};
	char *temp_group[] = {"armstat", "-s", "temp", NULL};
	char *temp_one[] = {"armstat", "-s", "temp0", NULL};
	char *hide_temp[] = {"armstat", "-H", "temp", NULL};
	char *temp_one_hide_sibling[] = {
		"armstat", "-s", "temp0", "-H", "temp1", NULL,
	};
	char *pkg_field[] = {"armstat", "-s", "pkg_freq_mhz", NULL};
	char *dump_hide_all[] = {"armstat", "-D", "-H", "all", NULL};
	char *probe_hide_all[] = {"armstat", "--probe", "-H", "all", NULL};
	char *list_hide_all[] = {"armstat", "-l", "-H", "all", NULL};
	struct armstat_options opts;

	for (unsigned int i = 0; i < ARRAY_SIZE(empty_views); i++) {
		assert_cli_error(empty_views[i],
				 "selected columns cannot produce data");
	}
	assert_cli_error(hide_all,
			 "Next: run 'armstat --list' for field scopes");

	/* Parse-time empty-selection errors must not truncate an existing -o file. */
	{
		char path[] = "/tmp/armstat-hide-all.XXXXXX";
		char *with_out[6] = {"armstat", "-H", "all", "-o", path, NULL};
		char buffer[16];
		FILE *file;
		int fd = mkstemp(path);

		assert(fd >= 0);
		file = fdopen(fd, "w");
		assert(file != NULL);
		fputs("keep", file);
		assert(fclose(file) == 0);
		assert(parse_test_args_result(test_argc(with_out), with_out,
					      &opts) < 0);
		file = fopen(path, "r");
		assert(file != NULL);
		assert(fgets(buffer, sizeof(buffer), file) != NULL);
		assert(strcmp(buffer, "keep") == 0);
		assert(fclose(file) == 0);
		assert(unlink(path) == 0);
	}

	/* Runtime discovery/availability gates belong to startup, not parse_args. */
	assert(parse_test_args_result(test_argc(temp), temp, &opts) == 0);
	assert(parse_test_args_result(test_argc(summary_temp), summary_temp,
				      &opts) == 0);
	assert(parse_test_args_result(test_argc(uncore), uncore, &opts) == 0);
	assert(show_freq == 1 && show_cpu == 0);
	assert(!any_fields_enabled(FIELD_SCOPE_SYSTEM));
	assert(parse_test_args_result(test_argc(uncore_group), uncore_group,
				      &opts) == 0);
	assert(show_freq == 1 && show_cpu == 0);
	assert(!any_fields_enabled(FIELD_SCOPE_SYSTEM));
	assert(parse_test_args_result(test_argc(uncore_uid), uncore_uid,
				      &opts) == 0);
	assert(show_freq == 1 && show_cpu == 0);
	assert(!any_fields_enabled(FIELD_SCOPE_SYSTEM));
	assert(parse_test_args_result(test_argc(summary_uncore),
				      summary_uncore, &opts) == 0);
	assert(opts.summary_mode == 1);
	assert(show_freq == 1 && show_cpu == 0);
	assert(parse_test_args_result(test_argc(hide_uncore), hide_uncore,
				      &opts) == 0);
	assert(show_freq == 1 && show_cpu == 0);
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "summary_freq_mhz"));
	assert(parse_test_args_result(test_argc(hide_uncore_alias),
				      hide_uncore_alias, &opts) == 0);
	assert(show_freq == 1 && show_cpu == 0);
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "summary_freq_mhz"));
	assert(parse_test_args_result(test_argc(power_group), power_group,
				      &opts) == 0);
	assert(show_power == 1 && show_cpu == 0);
	assert(section_emit_cpu() == 0);
	assert(parse_test_args_result(test_argc(power_one), power_one,
				      &opts) == 0);
	assert(show_power == 1 && show_cpu == 0);
	assert(parse_test_args_result(test_argc(hide_power), hide_power,
				      &opts) == 0);
	assert(show_power == 0 && show_cpu == 0);
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "summary_freq_mhz"));
	assert(parse_test_args_result(test_argc(power_one_hide_sibling),
				      power_one_hide_sibling, &opts) == 0);
	assert(show_power == 1 && show_cpu == 0);
	assert(parse_test_args_result(test_argc(temp_group), temp_group,
				      &opts) == 0);
	assert(show_temp == 1 && show_cpu == 0);
	assert(section_emit_cpu() == 0);
	assert(parse_test_args_result(test_argc(temp_one), temp_one,
				      &opts) == 0);
	assert(show_temp == 1 && show_cpu == 0);
	assert(parse_test_args_result(test_argc(hide_temp), hide_temp,
				      &opts) == 0);
	assert(show_temp == 0 && show_cpu == 0);
	assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "summary_freq_mhz"));
	assert(parse_test_args_result(test_argc(temp_one_hide_sibling),
				      temp_one_hide_sibling, &opts) == 0);
	assert(show_temp == 1 && show_cpu == 0);
	assert(parse_test_args_result(test_argc(pkg_field), pkg_field, &opts) == 0);

	/* Dump, probe, and list modes ignore column selection for empty-output checks. */
	assert(parse_test_args_result(test_argc(dump_hide_all), dump_hide_all,
				      &opts) == 0);
	assert(parse_test_args_result(test_argc(probe_hide_all), probe_hide_all,
				      &opts) == 0);
	assert(parse_test_args_result(test_argc(list_hide_all), list_hide_all,
				      &opts) == 0);
}

static void test_no_perf_with_broad_views_and_dump_modes(void)
{
	char *all_short[] = {"armstat", "-a", "-P", NULL};
	char *all_long[] = {"armstat", "-s", "all", "-P", NULL};
	char *with_cpu[] = {"armstat", "--with-cpu", "-P", NULL};
	char *dump_all[] = {"armstat", "-D", "-a", NULL};
	char *dump_no_perf[] = {"armstat", "-D", "-P", NULL};
	struct armstat_options opts;

	/* -P does not conflict with broad views; it only makes IPC unavailable. */
	char **broad[] = {all_short, all_long, with_cpu};
	for (unsigned int i = 0; i < ARRAY_SIZE(broad); i++) {
		opts = parse_test_args(test_argc(broad[i]), broad[i]);
		assert(opts.no_perf == 1);
		assert(opts.pmu_auto == 0 && opts.pmu_events == NULL);
		assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ipc"));
		assert(!scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_ipc"));
		assert(show_pmu == 0);
		assert(scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "busy_percent"));
		assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "freq_mhz"));
		if (i < 2) {
			assert(show_package == 1);
			assert(show_sysstat == 1 && show_idle_usage == 1);
			assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
			assert(scope_has_enabled_field(FIELD_SCOPE_CPU, "cpu_irq"));
			assert(section_emit_package() == 1);
		} else {
			assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
			assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ctx_switches"));
			assert(section_emit_package() == 0);
		}
	}

	/* Dump ignores column selection, including -a and -P. */
	opts = parse_test_args(test_argc(dump_all), dump_all);
	assert(opts.dump_raw == 1 && opts.no_perf == 0);
	assert(opts.pmu_auto == 0 && opts.pmu_events == NULL);
	assert(show_package == 1);
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ipc"));

	opts = parse_test_args(test_argc(dump_no_perf), dump_no_perf);
	assert(opts.dump_raw == 1 && opts.no_perf == 1);
	assert(opts.pmu_auto == 0 && opts.pmu_events == NULL);
	assert(!scope_has_enabled_field(FIELD_SCOPE_SYSTEM, "ipc"));
}

static void test_default_live_and_full_text_views(void)
{
	SINGLE_CPU_SERIALIZER_FIXTURE();
	char *live_argv[] = {"armstat", "--with-cpu", NULL};
	char *full_argv[] = {"armstat", "-s", "all", NULL};

	reset_test_state();
	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	rec.package_count = 1;
	rec.packages[0].package_id = 0;
	rec.packages[0].cpu_count = 1;

	/* Default mode: SUM only, even when package data is available. */
	output = capture_stdout(emit_text_record, &args);
	assert(strstr(output, "Pkg0") == NULL);
	assert(strstr(output, "SUM") != NULL);
	assert(section_emit_cpu() == 0);
	free(output);

	/* The daily CPU view keeps dynamic data and topology without duplicates. */
	parse_test_args(2, live_argv);
	output = capture_stdout(emit_text_record, &args);
	assert(strstr(output, "Pkg0") == NULL);
	assert(strstr(output, "CPU") != NULL);
	assert(strstr(output, "SUM") != NULL);
	assert(strstr(output, "Freq[MHz]") != NULL);
	assert(strstr(output, "Min[MHz]") != NULL);
	assert(strstr(output, "Governor") != NULL);
	assert(strstr(output, "_usage") == NULL);
	free(output);

	/* The explicit full view preserves configuration and package sections. */
	parse_test_args(3, full_argv);
	output = capture_stdout(emit_text_record, &args);
	assert(strstr(output, "Pkg0") != NULL);
	assert(strstr(output, "SUM") != NULL);
	assert(strstr(output, "Min[MHz]") != NULL);
	assert(strstr(output, "Governor") != NULL);
	assert(section_emit_cpu() == 1);
	/* The SUM, Pkg, and CPU sections are separated by blank lines. */
	assert(strstr(output, "\n\n") != NULL);
	/* The package id is shown once, in the row key — the redundant
	 * pkg_id column is dropped from text output. */
	assert(strstr(output, "Pkg    Freq") != NULL);
	assert(strstr(output, "Pkg    Pkg") == NULL);
	free(output);
}

static void test_text_package_rows_align_large_sparse_ids(void)
{
	SINGLE_CPU_SERIALIZER_FIXTURE();
	char *small_row;
	char *large_row;

	reset_test_state();
	enable_package(1);
	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	rec.package_count = 2;
	rec.packages[0].package_id = 0;
	rec.packages[0].avg_mhz = 2200;
	rec.packages[1].package_id = 10000;
	rec.packages[1].avg_mhz = 2400;

	output = capture_stdout(emit_text_record, &args);
	small_row = strstr(output, "\nPkg0 ");
	large_row = strstr(output, "\nPkg10000 ");
	assert(small_row != NULL && large_row != NULL);
	assert(strstr(small_row, "2200") != NULL);
	assert(strstr(large_row, "2400") != NULL);
	assert(strstr(small_row, "2200") - small_row ==
	       strstr(large_row, "2400") - large_row);
	assert(strstr(output, "\nPkg       Freq[MHz]") != NULL);
	free(output);

	/* A wider package identity after hotplug also needs a fresh header. */
	rec.interval = 2;
	rec.packages[1].package_id = 100000;
	output = capture_stdout(emit_text_record, &args);
	assert(strstr(output, "\nPkg        Freq[MHz]") != NULL);
	free(output);
}

static void test_text_sample_blocks_have_visible_interval_boundaries(void)
{
	SINGLE_CPU_SERIALIZER_FIXTURE();

	reset_test_state();
	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	rec.package_count = 1;
	rec.packages[0].package_id = 0;
	rec.packages[0].cpu_count = 1;

	output = capture_stdout(emit_two_text_records, &args);
	assert(strstr(output, "--- interval") == NULL);
	assert(strstr(output, "\n\n") == NULL);
	assert(count_output_matches(output, "Timestamp") == 1);
	assert(count_output_matches(output, "\n") == 3);
	assert(strstr(output, ".123+00:00") != NULL);
	assert(strstr(output, ".123456789") == NULL);
	free(output);

	/* Multiple rows need a boundary identifying their complete interval. */
	enable_cpu(1);
	set_text_quiet(0);
	output = capture_stdout(emit_two_text_records, &args);
	assert(strstr(output, "--- interval 1 | ") != NULL);
	assert(strstr(output, "\n\n--- interval 2 | ") != NULL);
	assert(strstr(output, "duration 1.000000 s ---\n") != NULL);
	assert(strstr(output, ".123+00:00") != NULL);
	assert(strstr(output, ".123456789") == NULL);
	free(output);

	set_text_quiet(1);
	output = capture_stdout(emit_two_text_records, &args);
	assert(strstr(output, "--- interval") == NULL);
	assert(strstr(output, ".123456789") == NULL);
	free(output);

	set_text_quiet(0);
	set_section_summary_mode(1);
	output = capture_stdout(emit_two_text_records, &args);
	assert(strstr(output, "--- interval") == NULL);
	assert(strstr(output, "Timestamp") != NULL);
	assert(strstr(output, ".123+00:00") != NULL);
	free(output);

	/* Machine timestamps retain the independent nanosecond contract. */
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(strstr(output, ".123456789+00:00") != NULL);
	free(output);
}

/* ============================================================================
 * TEST COVERAGE: Sparse CPU identity across serializers
 * ============================================================================ */

static void seed_multi_cpu_inventory(void)
{
	struct cpu_inventory_seed cpus[3] = {
		{0, 1, 1, 0, 0, 0},
		{4, 1, 1, 0, 1, 0},
		{9, 1, 1, 0, 2, 0},
	};

	cpu_inventory_seed(cpus, 3);
}

static void make_multi_cpu_synthetic_record(struct interval_record *rec,
					    struct sys_snapshot *raw,
					    struct interval_stats *stats,
					    struct cpu_row *cpu_rows,
					    struct cpu_freq_info *freqs)
{
	static const int cpu_ids[3] = {0, 4, 9};
	static const int tracked_order[3] = {2, 0, 1};

	memset(rec, 0, sizeof(*rec));
	memset(raw, 0, sizeof(*raw));
	memset(stats, 0, sizeof(*stats));
	memset(cpu_rows, 0, 3 * sizeof(*cpu_rows));
	memset(freqs, 0, 3 * sizeof(*freqs));

	seed_multi_cpu_inventory();

	for (int i = 0; i < 3; i++) {
		freqs[i].cpu_id = cpu_ids[tracked_order[i]];
		freqs[i].cur_freq = (2000 + i * 100) * 1000;
		freqs[i].cur_freq_valid = 1;
		freqs[i].min_freq = 1700000;
		freqs[i].min_freq_valid = 1;
		freqs[i].max_freq = 2500000;
		freqs[i].max_freq_valid = 1;
		freqs[i].boost = 1;
		snprintf(freqs[i].governor, sizeof(freqs[i].governor),
			 "performance");

		cpu_rows[i].tracked_idx = tracked_order[i];
		stats->per_cpu_idle[i] = 90.0 + i;
		stats->per_cpu_iowait[i] = 0.5;
		stats->per_cpu_ipc[i] = 1.0 + i * 0.1;

		cpu_rows[i].freq = freqs[i];
		cpu_rows[i].idle_percent = stats->per_cpu_idle[i];
		cpu_rows[i].iowait_percent = stats->per_cpu_iowait[i];
		cpu_rows[i].busy_percent = 100.0 - stats->per_cpu_idle[i];
		cpu_rows[i].ipc = stats->per_cpu_ipc[i];
	}

	raw->cpu_count = 3;
	raw->effective_cpu_count = 3;
	raw->freqs = freqs;
	raw->interval_delta_us = 1000000ULL;
	raw->temp_count = 0;

	stats->avg_mhz = 2100.0;
	stats->busy_percent = 10.0;
	stats->avg_idle_percent = 90.0;
	stats->avg_iowait_percent = 0.5;
	stats->per_cpu_idle[0] = 90.0;
	stats->per_cpu_idle[1] = 91.0;
	stats->per_cpu_idle[2] = 92.0;

	rec->interval = 1;
	rec->timestamp = 1774665600;
	rec->timestamp_ns = 1774665600123456789ULL;
	rec->duration_us = raw->interval_delta_us;
	rec->cpu_row_count = 3;
	rec->cpu_rows = cpu_rows;
	rec->summary.avg_mhz = stats->avg_mhz;
	rec->summary.busy_percent = stats->busy_percent;
	rec->summary.idle_percent = stats->avg_idle_percent;
	rec->summary.iowait_percent = stats->avg_iowait_percent;
}

static void test_sparse_cpu_identity_is_stable_across_serializers(void)
{
	MULTI_CPU_SERIALIZER_FIXTURE();

	reset_test_state();
	set_section_default_summary_output(1);
	parse_column_option("cpu,freq,idle", 1);
	reset_machine_state();
	make_multi_cpu_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	assert(get_cpu_row_id(&rec, 0) == 9);
	assert(get_cpu_row_id(&rec, 1) == 0);
	assert(get_cpu_row_id(&rec, 2) == 4);
	assert(get_cpu_core(&rec, 0) == 2);
	assert(get_cpu_core(&rec, 1) == 0);
	assert(get_cpu_core(&rec, 2) == 1);

	output = capture_stdout(emit_csv_mixed_scope, &args);

	/* Header should contain Scope and CPU columns */
	assert(strstr(output, "Scope") != NULL);
	assert(strstr(output, "CPU") != NULL);
	assert(strstr(output, "schema_version") != NULL);

	/* Sparse Linux IDs remain paired with values from their record row. */
	assert(output_line_contains(output, ",CPU,9,", "2000.00"));
	assert(output_line_contains(output, ",CPU,0,", "2100.00"));
	assert(output_line_contains(output, ",CPU,4,", "2200.00"));

	/* Should contain a summary row */
	assert(strstr(output, ",SUM,") != NULL);
	assert_csv_rows_are_rectangular(output);

	free(output);

	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(output_line_contains(output, "\"cpu\": 9", "\"freq\": 2000.00"));
	assert(output_line_contains(output, "\"cpu\": 0", "\"freq\": 2100.00"));
	assert(output_line_contains(output, "\"cpu\": 4", "\"freq\": 2200.00"));
	free(output);

	output = capture_stdout(emit_text_record, &args);
	assert(output_line_contains(output, "9    ", "2000.00"));
	assert(output_line_contains(output, "0    ", "2100.00"));
	assert(output_line_contains(output, "4    ", "2200.00"));
	free(output);
}

static void test_package_csv_serializer_emits_package_rows(void)
{
	SINGLE_CPU_SERIALIZER_FIXTURE();
	char *argv[] = {"armstat", "-f", "csv", "-s", "pkg_freq_mhz", NULL};

	parse_test_args(5, argv);
	reset_machine_state();
	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	rec.package_count = 1;
	rec.packages[0].package_id = 7;
	rec.packages[0].cpu_count = 1;
	rec.packages[0].avg_mhz = 2134.5;

	output = capture_stdout(emit_csv_mixed_scope, &args);
	assert(strstr(output, "Package,freq") != NULL);
	assert(strstr(output, "9,1,1000000,") != NULL);
	assert(strstr(output, ",7,2134.50") != NULL);
	assert(strstr(output, "Scope") == NULL);
	assert_csv_rows_are_rectangular(output);
	free(output);
}

static void test_all_scope_csv_serializer_emits_package_rows(void)
{
	SINGLE_CPU_SERIALIZER_FIXTURE();
	char *argv[] = {"armstat", "-s", "all", "-f", "csv", NULL};

	parse_test_args(5, argv);
	reset_machine_state();
	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	rec.package_count = 1;
	rec.packages[0].package_id = 3;
	rec.packages[0].cpu_count = 1;
	rec.packages[0].avg_mhz = 2200.0;
	rec.packages[0].idle_percent = 98.0;
	rec.packages[0].busy_percent = 2.0;
	rec.packages[0].iowait_percent = 0.5;

	output = capture_stdout(emit_csv_mixed_scope, &args);
	assert(strstr(output, "Scope,CPU,Package") != NULL);
	assert(strstr(output, "package.freq") != NULL);
	assert(strstr(output, ",SUM,,,") != NULL);
	assert(strstr(output, ",PKG,,3,") != NULL);
	assert(strstr(output, ",CPU,0,,") != NULL);
	assert_csv_rows_are_rectangular(output);
	free(output);
}

/* ============================================================================
 * TEST COVERAGE: Summary CSV serializer (-S -f csv)
 * ============================================================================ */

static void test_summary_csv_serializer_emits_metadata_and_summary_fields(void)
{
	SINGLE_CPU_SERIALIZER_FIXTURE();

	reset_test_state();
	set_section_summary_mode(1);
	set_section_default_summary_output(1);
	parse_column_option("freq,busy_percent", 1);
	reset_machine_state();
	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);

	output = capture_stdout(emit_csv_mixed_scope, &args);

	/* Header should contain metadata columns */
	assert(strstr(output, "schema_version") != NULL);
	assert(strstr(output, "interval") != NULL);
	assert(strstr(output, "timestamp") != NULL);
	assert(strstr(output, "timestamp_ns") != NULL);
	assert(strstr(output, "duration_us") != NULL);

	/* Machine formats always use stable JSON field names. */
	assert(strstr(output, "timestamp_iso,Scope,freq,busy_percent") != NULL);

	/* Data row should have the schema_version value */
	assert(strstr(output, "9,") != NULL);
	assert(strstr(output, "timestamp_iso,Scope,") != NULL);

	/* Should contain a summary row */
	assert(strstr(output, ",SUM,") != NULL);

	free(output);

	set_section_summary_mode(0);
}

/* ============================================================================
 * TEST COVERAGE: interval_record materialization (owned values + independent LPI values)
 * ============================================================================ */

/*
 * Build a real interval_record from a fake raw snapshot + interval stats and
 * verify that all per-interval dynamic values are copied into the record's own
 * storage (cpu_rows, packages, temps, summary) instead of dangling
 * pointers into the raw data. Also checks the build-time independent LPI values rule.
 */
static void test_interval_record_materializes_owned_values(void)
{
	struct sys_snapshot raw;
	struct interval_stats stats;
	struct cpu_freq_info freqs[1];
	struct idle_state states[2];
	struct idle_state *idle_arr[1];
	struct interval_record *rec;
	struct interval_record *pooled_rec;
	struct cpu_row *pooled_cpu_rows;

	reset_test_state();
	enable_cpu(1);
	enable_package(1);
	seed_single_cpu_inventory();
	cleanup_formatter_pool();
	assert(setup_formatter_pool(-1) < 0);
	assert(setup_formatter_pool(MAX_CPUS + 1) < 0);
	assert(setup_formatter_pool(1) == 0);

	memset(&raw, 0, sizeof(raw));
	memset(&stats, 0, sizeof(stats));
	memset(freqs, 0, sizeof(freqs));
	memset(states, 0, sizeof(states));

	freqs[0].cpu_id = 0;
	freqs[0].cur_freq = 2000000;
	freqs[0].cur_freq_valid = 1;
	freqs[0].min_freq = 1700000;
	freqs[0].min_freq_valid = 1;
	freqs[0].max_freq = 2500000;
	freqs[0].max_freq_valid = 1;
	freqs[0].boost = 1;
	snprintf(freqs[0].governor, sizeof(freqs[0].governor), "schedutil");

	/* Two usable idle states: state0 (20%), state1 (60%). */
	states[0].available = 1;
	states[0].disabled = 0;
	states[0].percentage = 20.0;
	states[0].usage_per_sec = 100.0;
	states[1].available = 1;
	states[1].disabled = 0;
	states[1].percentage = 60.0;
	states[1].usage_per_sec = 10.0;
	idle_arr[0] = states;

	raw.cpu_count = 1;
	raw.effective_cpu_count = 1;
	raw.freqs = freqs;
	raw.idle = idle_arr;
	raw.idle_state_count = 2;
	raw.temp_count = 1;
	raw.temps[0] = 40000;
	raw.temp_valid_mask = 1U;
	raw.interval_delta_us = 1000000ULL;
	raw.sample_timestamp = 1774665600;
	raw.sample_timestamp_ns = 1774665600123456789ULL;

	stats.per_cpu_idle[0] = 95.0;
	stats.per_cpu_iowait[0] = 0.5;
	stats.per_cpu_ipc[0] = 2.0;
	stats.avg_mhz = 2000.0;
	stats.busy_percent = 5.0;
	stats.avg_idle_percent = 95.0;
	stats.avg_iowait_percent = 0.5;
	stats.total_busy_percent = 5.0;
	stats.any_busy_min_percent = 5.0;
	stats.any_busy_max_percent = 5.0;
	stats.per_cpu_irq[0] = 42.0;
	for (int meter = 0; meter < MAX_POWER_METERS; meter++)
		stats.avg_power_mw[meter] = 100000 + meter * 1000;
	stats.package_count = 1;
	stats.packages[0].package_id = 3;
	stats.packages[0].cpu_count = 1;
	stats.packages[0].avg_mhz = 2000.0;

	rec = build_interval_record(&raw, &stats, 1);
	assert(rec != NULL);
	assert(!rec->cpu_rows_is_temp);
	pooled_rec = rec;
	pooled_cpu_rows = rec->cpu_rows;
	assert(rec->timestamp == raw.sample_timestamp);
	assert(rec->timestamp_ns == raw.sample_timestamp_ns);
	assert(rec->duration_us == raw.interval_delta_us);

	/* Owned per-CPU freq is a copy, not a pointer into raw. */
	assert(rec->cpu_rows[0].freq.cur_freq == 2000000);
	assert(rec->cpu_rows[0].freq.min_freq == 1700000);
	assert(rec->cpu_rows[0].freq.max_freq == 2500000);
	assert(rec->cpu_rows[0].freq.boost == 1);
	assert(strcmp(rec->cpu_rows[0].freq.governor, "schedutil") == 0);

	/* Owned per-CPU busy/idle/iowait/ipc. */
	assert(rec->cpu_rows[0].idle_percent == 95.0);
	assert(rec->cpu_rows[0].busy_percent == 5.0);
	assert(rec->cpu_rows[0].iowait_percent == 0.5);
	assert(rec->cpu_rows[0].ipc == 2.0);
	assert(rec->cpu_rows[0].irq == 42.0);

	/* Owned sensor slots remain summary-level; CPU rows carry no temperature. */
	assert(rec->temp_count == 1);
	assert(rec->temps[0] == 40000);

	/* Owned package rows. */
	assert(rec->package_count == 1);
	assert(rec->packages[0].package_id == 3);
	assert(rec->packages[0].cpu_count == 1);
	assert(rec->packages[0].avg_mhz == 2000.0);

	/* Owned summary. */
	assert(rec->summary.avg_mhz == 2000.0);
	assert(rec->summary.busy_percent == 5.0);
	assert(rec->summary.idle_percent == 95.0);
	assert(rec->summary.total_busy_percent == 5.0);
	assert(rec->summary.any_busy_min_percent == 5.0);
	assert(rec->summary.any_busy_max_percent == 5.0);
	for (int meter = 0; meter < MAX_POWER_METERS; meter++)
		assert(rec->summary.power_mw[meter] == 100000 + meter * 1000);

	/* LPI values retain the sysfs deltas even when their sum differs from Idle%. */
	assert(rec->cpu_rows[0].idle_state_pct[0] == 20.0);
	assert(rec->cpu_rows[0].idle_state_pct[1] == 60.0);
	assert(rec->cpu_rows[0].idle_state_pct[0] +
	       rec->cpu_rows[0].idle_state_pct[1] == 80.0);
	assert(isnan(rec->cpu_rows[0].idle_state_pct[2]));
	assert(isnan(rec->cpu_rows[0].idle_state_pct[3]));
	/* Usage rates are owned per state; hidden states remain unavailable. */
	assert(rec->cpu_rows[0].idle_state_usage[0] == 100.0);
	assert(rec->cpu_rows[0].idle_state_usage[1] == 10.0);
	assert(isnan(rec->cpu_rows[0].idle_state_usage[2]));

	/* Summary states average the independent values and preserve missing data. */
	assert(rec->summary_idle_state_pct[0] == 20.0);
	assert(rec->summary_idle_state_pct[1] == 60.0);
	assert(isnan(rec->summary_idle_state_pct[2]));

	free_interval_record(rec);

	/* A rejected reconfiguration leaves the existing formatter pool usable. */
	assert(setup_formatter_pool(-1) < 0);

	/* Summary/package output must not materialize unused per-CPU rows. */
	enable_cpu(0);
	rec = build_interval_record(&raw, &stats, 2);
	assert(rec != NULL);
	assert(rec == pooled_rec);
	assert(rec->cpu_rows == pooled_cpu_rows);
	assert(rec->cpu_row_count == 0);
	assert(rec->package_count == 1);
	free_interval_record(rec);

	/* Summary-only mode also omits package rows, even if selected globally. */
	set_section_summary_mode(1);
	enable_cpu(1);
	rec = build_interval_record(&raw, &stats, 3);
	assert(rec != NULL);
	assert(rec->cpu_row_count == 0);
	assert(rec->package_count == 0);
	free_interval_record(rec);
	cleanup_formatter_pool();
}

static void test_temperature_remains_summary_only(void)
{
	struct sys_snapshot raw = {0};
	struct interval_stats stats = {0};
	struct interval_record *rec;

	seed_single_cpu_inventory();
	set_section_summary_mode(0);
	set_section_default_summary_output(1);
	enable_cpu(1);
	assert(setup_formatter_pool(1) == 0);
	raw.cpu_count = 1;
	raw.effective_cpu_count = 1;
	raw.temp_count = 1;
	raw.temps[0] = 40000;
	raw.temp_valid_mask = 1U;

	rec = build_interval_record(&raw, &stats, 1);
	assert(rec != NULL);
	assert(rec->cpu_row_count == 1);
	assert(rec->temp_count == 1 && rec->temps[0] == 40000);
	assert(get_temp_slot0(rec, 0) == 40.0);
	free_interval_record(rec);
	cleanup_formatter_pool();
}

static void test_lpi_records_preserve_independent_states(void)
{
	struct sys_snapshot raw = {0};
	struct interval_stats stats = {0};
	struct idle_state states[2][2] = {0};
	struct idle_state *idle_arr[2] = {states[0], states[1]};
	struct interval_record *rec;
	struct serializer_args args;
	char *output;

	reset_test_state();
	seed_two_cpu_inventory();
	enable_cpu(1);
	for (int s = 0; s < MAX_VISIBLE_IDLE_STATES; s++) {
		show_idle_state[s] = s < 2;
		show_summary_idle_state[s] = s < 2;
	}
	for (int i = 0; i < 2; i++) {
		states[i][0].available = 1;
		states[i][1].available = 1;
		stats.per_cpu_idle[i] = NAN;
	}
	states[0][0].percentage = 10.0;
	states[1][0].percentage = 30.0;
	states[0][1].percentage = 50.0;
	states[1][1].percentage = 200.0;
	raw.effective_cpu_count = 2;
	raw.cpu_count = 2;
	raw.idle = idle_arr;
	raw.idle_state_count = 2;
	raw.interval_delta_us = 1000000;

	rec = build_interval_record(&raw, &stats, 1);
	assert(rec != NULL);
	assert(rec->cpu_rows[0].idle_state_pct[0] == 10.0);
	assert(rec->cpu_rows[1].idle_state_pct[1] == 200.0);
	assert(rec->summary_idle_state_pct[0] == 20.0);
	assert(rec->summary_idle_state_pct[1] == 125.0);
	args.rec = rec;

	/* Every serializer retains delayed settlement above 100%. */
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(strstr(output, "\"lpi1\": 125.00") != NULL);
	assert(output_line_contains(output, "\"cpu\": 4", "\"lpi1\": 200.00"));
	free(output);
	reset_machine_state();
	output = capture_stdout(emit_csv_mixed_scope, &args);
	assert(output_line_contains(output, ",SUM,", "125.00"));
	assert(output_line_contains(output, ",CPU,4,", "200.00"));
	assert_csv_rows_are_rectangular(output);
	free(output);
	output = capture_stdout(emit_text_record, &args);
	assert(strstr(output, "125.00") != NULL);
	assert(strstr(output, "200.00") != NULL);
	free(output);
	free_interval_record(rec);

	/* A missing state on one CPU invalidates only that summary state. */
	states[1][0].disabled = 1;
	rec = build_interval_record(&raw, &stats, 2);
	assert(rec != NULL);
	assert(rec->cpu_rows[0].idle_state_pct[0] == 10.0);
	assert(isnan(rec->cpu_rows[1].idle_state_pct[0]));
	assert(isnan(rec->summary_idle_state_pct[0]));
	assert(rec->summary_idle_state_pct[1] == 125.0);
	free_interval_record(rec);

	states[1][0].disabled = 0;
	states[1][1].percentage = NAN;
	rec = build_interval_record(&raw, &stats, 3);
	assert(rec != NULL);
	assert(rec->cpu_rows[0].idle_state_pct[1] == 50.0);
	assert(rec->summary_idle_state_pct[0] == 20.0);
	assert(isnan(rec->summary_idle_state_pct[1]));
	args.rec = rec;
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(strstr(output, "\"lpi1\": null") != NULL);
	free(output);
	free_interval_record(rec);

	/* CPU and summary selections affect visibility only, independently. */
	states[1][1].percentage = 200.0;
	show_idle_state[0] = 0;
	show_summary_idle_state[1] = 0;
	rec = build_interval_record(&raw, &stats, 4);
	assert(rec != NULL);
	assert(isnan(rec->cpu_rows[0].idle_state_pct[0]));
	assert(rec->cpu_rows[0].idle_state_pct[1] == 50.0);
	assert(rec->cpu_rows[1].idle_state_pct[1] == 200.0);
	assert(rec->summary_idle_state_pct[0] == 20.0);
	assert(isnan(rec->summary_idle_state_pct[1]));
	free_interval_record(rec);
}

/* Driven by test_text_terminal.py through a real PTY or a redirected pipe. */
static int run_text_fixture(int argc, char **argv)
{
	struct interval_record rec;
	struct sys_snapshot raw;
	struct interval_stats stats;
	struct cpu_row cpu_rows[128];
	struct cpu_freq_info freqs[1];
	struct cpu_inventory_seed cpus[128];
	struct armstat_options opts;
	char command[32];
	int count;
	int tracked;

	if (argc < 2)
		return 2;
	count = atoi(argv[1]);
	if (count < 1 || count > ARRAY_SIZE(cpu_rows))
		return 2;
	opts = parse_test_args(argc - 1, argv + 1);
	make_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	if (opts.pmu_events && !opts.pmu_auto) {
		set_pmu_diagnostics(0);
		(void)init_pmu_events(opts.pmu_events);
		rec.pmu_event_count = get_pmu_event_count();
	}
	for (int i = 0; i < count; i++)
		cpus[i] = (struct cpu_inventory_seed){i, 1, 1, i, i, 0};
	assert(cpu_inventory_seed(cpus, count) == 0);
	tracked = get_tracked_cpu_count();
	for (int i = 0; i < tracked; i++) {
		int cpu_id = get_cpu_id_by_tracked_idx(i);

		cpu_rows[i] = cpu_rows[0];
		cpu_rows[i].tracked_idx = i;
		cpu_rows[i].freq.cpu_id = cpu_id;
		rec.packages[i].package_id = cpu_id;
		rec.packages[i].cpu_count = 1;
		rec.packages[i].avg_mhz = 2200;
		rec.packages[i].idle_percent = 98;
		rec.packages[i].busy_percent = 2;
	}
	rec.cpu_row_count = tracked;
	rec.package_count = tracked;
	reset_machine_state();
	while (fgets(command, sizeof(command), stdin)) {
		if (strcmp(command, "quit\n") == 0)
			break;
		if (strcmp(command, "emit\n") != 0)
			return 2;
		switch (opts.format) {
		case FORMAT_TEXT:
			serialize_text(&rec);
			break;
		case FORMAT_CSV:
			assert(serialize_csv(&rec) == 0);
			break;
		case FORMAT_JSON:
			serialize_json(&rec);
			break;
		case FORMAT_NDJSON:
			serialize_ndjson(&rec);
			break;
		default:
			return 2;
		}
		/* Frame completion on stdout: a stderr ack can overtake PTY data. */
		fputs("\036armstat-fixture-end\n", stdout);
		assert(fflush(stdout) == 0);
		fputs("ready\n", stderr);
		assert(fflush(stderr) == 0);
		rec.interval++;
		rec.timestamp++;
		rec.timestamp_ns += 1000000000ULL;
	}
	if (opts.format == FORMAT_JSON)
		close_machine_json();
	close_pmu_events();
	return 0;
}


static getter_double original_text_freq_getter;
static int text_freq_getter_calls;

static double count_text_freq_getter(const struct interval_record *rec,
				    int row_idx)
{
	text_freq_getter_calls++;
	return original_text_freq_getter(rec, row_idx);
}

static void test_text_values_refresh_grow_and_reuse_after_cleanup(void)
{
	MULTI_CPU_SERIALIZER_FIXTURE();
	struct field_desc *freq = get_field_desc("freq_mhz");
	char *freq_argv[] = {"armstat", "-s", "freq_mhz", NULL};
	char *busy_argv[] = {"armstat", "-s", "cpu_busy_percent", NULL};
	char *expanded_argv[] = {"armstat", "-s",
				"governor,cpu_busy_percent", NULL};

	assert(freq && freq->type == FIELD_TYPE_DOUBLE);
	parse_test_args(3, freq_argv);
	set_text_quiet(1);
	make_multi_cpu_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	original_text_freq_getter = freq->getter.get_double;
	freq->getter.get_double = count_text_freq_getter;

	rec.cpu_row_count = 1;
	text_freq_getter_calls = 0;
	output = capture_stdout(emit_text_record, &args);
	assert(text_freq_getter_calls == 1);
	assert(count_output_matches(output, "2000.00") == 1);
	free(output);

	/* The next interval grows the row set and contains wider/missing values. */
	rec.interval = 2;
	rec.cpu_row_count = 3;
	cpu_rows[0].freq.cur_freq_valid = 0;
	cpu_rows[1].freq.cur_freq = 123456000U;
	cpu_rows[2].freq.cur_freq = 0;
	text_freq_getter_calls = 0;
	output = capture_stdout(emit_text_record, &args);
	assert(text_freq_getter_calls == 3);
	assert(strstr(output, "2000.00") == NULL);
	assert(strstr(output, "123456.00") != NULL);
	assert(strstr(output, "0.00") != NULL);
	assert(strchr(output, '-') != NULL);
	free(output);

	/* Equal field counts in the same scope must still use the new field. */
	parse_test_args(3, busy_argv);
	set_text_quiet(1);
	cpu_rows[0].busy_percent = 37.25;
	text_freq_getter_calls = 0;
	output = capture_stdout(emit_text_record, &args);
	assert(text_freq_getter_calls == 0);
	assert(strstr(output, "37.25") != NULL);
	assert(strstr(output, "123456.00") == NULL);
	free(output);

	parse_test_args(3, expanded_argv);
	set_text_quiet(1);
	snprintf(cpu_rows[0].freq.governor, sizeof(cpu_rows[0].freq.governor),
		 "long-governor-for-width-growth");
	output = capture_stdout(emit_text_record, &args);
	assert(strstr(output, "long-governor-for-width-growth") != NULL);
	assert(strstr(output, "37.25") != NULL);
	free(output);

	cleanup_formatter_pool();
	parse_test_args(3, freq_argv);
	set_text_quiet(1);
	cpu_rows[0].freq.cur_freq = 99999000U;
	cpu_rows[0].freq.cur_freq_valid = 1;
	text_freq_getter_calls = 0;
	output = capture_stdout(emit_text_record, &args);
	assert(text_freq_getter_calls == 3);
	assert(strstr(output, "99999.00") != NULL);
	free(output);
	freq->getter.get_double = original_text_freq_getter;
	cleanup_formatter_pool();
	reset_test_state();
}

static void test_csv_cached_layout_refreshes_values_and_rejects_same_scope_change(void)
{
	MULTI_CPU_SERIALIZER_FIXTURE();
	char *both_argv[] = {"armstat", "-s", "freq_mhz,governor", NULL};
	char *governor_argv[] = {"armstat", "-s", "governor", NULL};
	char *freq_argv[] = {"armstat", "-s", "freq_mhz", NULL};

	parse_test_args(3, both_argv);
	reset_machine_state();
	make_multi_cpu_synthetic_record(&rec, &raw, &stats, cpu_rows, freqs);
	snprintf(cpu_rows[0].freq.governor, sizeof(cpu_rows[0].freq.governor),
		 "comma,\"quotes\"");
	output = capture_stdout(emit_csv_mixed_scope, &args);
	assert(strstr(output, ",freq,governor\n") != NULL);
	assert(strstr(output, "\"comma,\"\"quotes\"\"\"") != NULL);
	assert(count_output_matches(output, ".123456789+00:00") == 3);
	assert_csv_rows_are_rectangular(output);
	free(output);

	rec.interval = 2;
	rec.timestamp_ns += 500000000ULL;
	cpu_rows[0].freq.cur_freq_valid = 0;
	snprintf(cpu_rows[0].freq.governor, sizeof(cpu_rows[0].freq.governor),
		 "schedutil");
	output = capture_stdout(emit_csv_mixed_scope, &args);
	assert(strstr(output, "schema_version") == NULL);
	assert(strstr(output, ",,schedutil\n") != NULL);
	assert(strstr(output, "comma") == NULL);
	assert(count_output_matches(output, ".623456789+00:00") == 3);
	assert_csv_rows_are_rectangular(output);
	free(output);

	parse_test_args(3, governor_argv);
	output = capture_stdout(emit_rejected_csv_record, &args);
	assert(output[0] == '\0');
	free(output);
	reset_machine_state();
	output = capture_stdout(emit_csv_mixed_scope, &args);
	assert(strstr(output, ",governor\n") != NULL);
	assert(strstr(output, ",freq,") == NULL);
	free(output);

	/* Same number of fields and rows, different field identity. */
	parse_test_args(3, freq_argv);
	output = capture_stdout(emit_rejected_csv_record, &args);
	assert(output[0] == '\0');
	free(output);
	reset_machine_state();
	cpu_rows[0].freq.cur_freq_valid = 1;
	cpu_rows[0].freq.cur_freq = 76543000U;
	output = capture_stdout(emit_csv_mixed_scope, &args);
	assert(strstr(output, ",freq\n") != NULL);
	assert(strstr(output, "76543.00\n") != NULL);
	assert(strstr(output, "governor") == NULL);
	free(output);
	reset_machine_state();
	reset_test_state();
}


static void test_pooled_package_rows_hide_and_restore_without_stale_values(void)
{
	struct sys_snapshot raw;
	struct interval_stats stats;
	struct interval_record *rec;
	struct interval_record *pooled_rec;
	struct serializer_args args;
	char *output;
	char *argv[] = {"armstat", "-s", "pkg_freq_mhz,pkg_busy_percent", NULL};

	parse_test_args(3, argv);
	seed_single_cpu_inventory();
	cleanup_formatter_pool();
	assert(setup_formatter_pool(0) == 0);
	memset(&raw, 0, sizeof(raw));
	memset(&stats, 0, sizeof(stats));
	raw.cpu_count = 1;
	raw.effective_cpu_count = 1;
	raw.interval_delta_us = 1000000ULL;
	raw.sample_timestamp = 1774665600;
	raw.sample_timestamp_ns = 1774665600123456789ULL;
	stats.package_count = 2;
	stats.packages[0] = (struct package_row){99, 2, 1234, 75, 25, 2};
	stats.packages[1] = (struct package_row){333, 1, 5678, NAN, NAN, 0};

	rec = build_interval_record(&raw, &stats, 1);
	assert(rec && rec->package_count == 2 && rec->cpu_row_count == 0);
	assert(rec->packages[0].package_id == 99);
	assert(rec->packages[1].avg_mhz == 5678);
	pooled_rec = rec;
	args.rec = rec;
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(strstr(output, "\"package\": 99") != NULL);
	assert(strstr(output, "\"package\": 333") != NULL);
	free(output);
	free_interval_record(rec);

	enable_package(0);
	rec = build_interval_record(&raw, &stats, 2);
	assert(rec == pooled_rec && rec->package_count == 0);
	args.rec = rec;
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(strstr(output, "\"packages\"") == NULL);
	assert(strstr(output, "\"package\": 99") == NULL);
	free(output);
	free_interval_record(rec);

	enable_package(1);
	stats.package_count = 1;
	stats.packages[0] = (struct package_row){7, 1, NAN, 100, 0, NAN};
	rec = build_interval_record(&raw, &stats, 3);
	assert(rec == pooled_rec && rec->package_count == 1);
	assert(rec->packages[0].package_id == 7);
	assert(rec->packages[0].cpu_count == 1);
	assert(isnan(rec->packages[0].avg_mhz));
	assert(rec->packages[0].busy_percent == 0);
	assert(isnan(rec->packages[0].iowait_percent));
	args.rec = rec;
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(strstr(output, "\"package\": 7") != NULL);
	assert(strstr(output, "\"freq\": null") != NULL);
	assert(strstr(output, "\"busy_percent\": 0") != NULL);
	assert(strstr(output, "\"package\": 99") == NULL);
	assert(strstr(output, "\"package\": 333") == NULL);
	free(output);
	free_interval_record(rec);

	stats.package_count = 0;
	rec = build_interval_record(&raw, &stats, 4);
	assert(rec == pooled_rec && rec->package_count == 0);
	args.rec = rec;
	reset_machine_state();
	output = capture_stdout(emit_json_record, &args);
	assert(strstr(output, "\"packages\"") == NULL);
	assert(strstr(output, "\"package\": 7") == NULL);
	free(output);
	free_interval_record(rec);
	cleanup_formatter_pool();
	reset_machine_state();
	reset_test_state();
}

int main(int argc, char **argv)
{
	assert(setenv("TZ", "UTC0", 1) == 0);
	tzset();
	if (argc > 1 && strcmp(argv[1], "--text-fixture") == 0)
		return run_text_fixture(argc - 1, argv + 1);
	assert(argc == 1);
	test_invalid_interval_args_fail();
	test_cpu_filter_parse_validation();
	test_column_list_parse_validation();
	test_pmu_event_parse_validation();
	test_long_option_aliases_and_error_messages();
	test_no_perf_rejects_explicit_requests_in_both_orders();
	test_raw_dump_rejects_interval_and_perf_options();
	test_probe_and_list_option_validation();
	test_command_separator_preserves_arguments_and_rejects_conflicts();
	test_quiet_and_quiet_all_have_distinct_text_output();
	test_interval_header_preserves_subsecond_precision();
	test_list_counters_includes_full_pmu_catalog();
	test_list_json_metadata_counts();
	test_help_text_reflects_declarative_cli();
	test_schedstat_invalid_falls_back_to_procstat();
	test_default_busy_source_uses_procstat();
	test_automatic_ipc_success_preserves_selected_scopes();
	test_automatic_ipc_failure_hides_fields_and_clears_events();
	test_debug_enables_automatic_ipc_diagnostics();
	test_unselected_ipc_does_not_initialize_perf();
	test_no_perf_and_raw_dump_clear_metadata_without_initialization();
	test_explicit_pmu_failure_keeps_requested_columns();
	test_pmu_init_failure_reports_errno_hint();
	test_explicit_ipc_event_merge_and_hide_order();
	test_custom_pmu_baseline_pair_enables_ipc();
	test_custom_pmu_pair_failure_keeps_ipc_columns();
	test_cpu_scope_group_row_semantics();
	test_sysstat_group_rows_and_cpu_irq();
	test_new_uncommon_fields_in_default_live_and_all_views();
	test_parse_summary_all_selects_all_summary_fields();
	test_parse_all_ipc_enables_default_pmu_pair();
	test_independent_metric_options_are_order_independent();
	test_repeated_show_options_form_a_union();
	test_repeated_show_does_not_restore_hidden_independent_requests();
	test_repeated_show_all_preserves_explicit_hides();
	test_full_and_live_views_survive_repeated_show_options();
	test_parse_probe_and_busy_source();
	test_live_and_full_selection_have_distinct_data_surfaces();
	test_cpu_shortcut_retains_hidden_fields_and_independent_requests();
	test_cpu_filter_preserves_selected_scopes_in_all_serializers();
	test_mixed_scope_csv_serializer_uses_scoped_headers();
	test_summary_json_serializer_emits_schema_and_summary_only();
	test_unavailable_sensor_values_are_not_fake_zeroes();
	test_machine_string_and_boolean_semantics();
	test_default_machine_output_emits_summary_only();
	test_default_pmu_cpu_output_retains_package_topology();
	test_selected_json_package_has_unique_package_key();
	test_empty_json_selection_has_no_dangling_comma();
	test_empty_json_stream_closes_as_empty_array();
	test_ndjson_matches_json_with_one_complete_object_per_line();
	test_text_serializer_emits_column_headers_and_values();
	test_text_values_refresh_grow_and_reuse_after_cleanup();
	test_csv_cached_layout_refreshes_values_and_rejects_same_scope_change();
	test_text_header_interval_counts_complete_data_rows();
	test_compact_pmu_only_summary_headers_quiet_and_refresh();
	test_default_live_and_full_text_views();
	test_common_default_view_matrix();
	test_hide_all_and_empty_selections_fail_parse();
	test_no_perf_with_broad_views_and_dump_modes();
	test_text_package_rows_align_large_sparse_ids();
	test_changed_columns_reprint_text_and_reject_csv();
	test_text_sample_blocks_have_visible_interval_boundaries();
	test_sparse_cpu_identity_is_stable_across_serializers();
	test_package_csv_serializer_emits_package_rows();
	test_all_scope_csv_serializer_emits_package_rows();
	test_summary_csv_serializer_emits_metadata_and_summary_fields();
	test_interval_record_materializes_owned_values();
	test_temperature_remains_summary_only();
	test_pooled_package_rows_hide_and_restore_without_stale_values();
	test_lpi_records_preserve_independent_states();
	test_hotplug_rebuild_refreshes_cpufreq_state();
	return 0;
}
