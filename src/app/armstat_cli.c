/* SPDX-License-Identifier: GPL-2.0 */
/*
 * armstat_cli.c - Command-line parsing and column selection
 *
 * Parses CLI options into struct armstat_options and applies column
 * visibility selections.  Separated from armstat.c so the column-
 * selection tests can link against this layer without pulling in the
 * main event loop.
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <stdint.h>
#include <ctype.h>
#include <unistd.h>
#include <errno.h>
#include <limits.h>
#include <math.h>
#include <sys/stat.h>

#include "armstat_cli.h"
#include "collector.h"
#include "aggregator.h"
#include "diagnostics.h"
#include "formatter.h"
#include "formatter_machine.h"
#include "formatter_section.h"
#include "pmu.h"

#ifndef ARMSTAT_VERSION
#define ARMSTAT_VERSION "development"
#endif
#include "cpuidle.h"
#include "idle_backend.h"
#include "power.h"
#include "cpu_inventory.h"


/* Default options */
struct armstat_options default_options = {
	.interval = 1.0,
	.iterations = 0,
	.header_interval = TEXT_HEADER_AUTO,
	.output_file = NULL,
	.quiet = 0,
	.quiet_all = 0,
	.summary_mode = 0,
	.format = 0,  /* FORMAT_TEXT */
	.cpu_filter = NULL,
	.busy_source = NULL,
	.pmu_events = NULL,
	.ipc_requested = 0,
	.pmu_auto = 0,
	.no_perf = 0,
	.debug = 0,
	.list_counters = 0,
	.dump_raw = 0,
	.probe_only = 0,
	.command_argv = NULL,
	.diagnostics_json = 0,
	.require_complete = 0,
	.bundle_dir = NULL,
	.format_explicit = 0,
};

/* ============================================================================
 * COMMAND LINE PARSING
 * ============================================================================ */

enum cli_option_value {
	OPT_PROBE = 256,
	OPT_QUIET_ALL,
	OPT_DIAGNOSTICS,
	OPT_REQUIRE_COMPLETE,
	OPT_BUNDLE,
	OPT_WITH_CPU,
};

/*
 * Long option table. Names are matched after normalizing ASCII case and
 * treating '-' and '_' as equivalent, so --Summary/--summary and
 * --num-iterations/--num_iterations all resolve here. Short options remain
 * case-sensitive.
 */
enum cli_long_arg {
	CLI_ARG_NONE = 0,
	CLI_ARG_REQUIRED,
};

struct cli_long_option {
	const char *name;
	enum cli_long_arg arg;
	int code;
};

static const struct cli_long_option cli_long_options[] = {
	{"interval", CLI_ARG_REQUIRED, 'i'},
	{"dump", CLI_ARG_NONE, 'D'},
	{"num-iterations", CLI_ARG_REQUIRED, 'n'},
	{"header-iterations", CLI_ARG_REQUIRED, 'N'},
	{"cpu", CLI_ARG_REQUIRED, 'c'},
	{"busy-source", CLI_ARG_REQUIRED, 'B'},
	{"out", CLI_ARG_REQUIRED, 'o'},
	{"output", CLI_ARG_REQUIRED, 'o'},
	{"quiet", CLI_ARG_NONE, 'q'},
	{"quiet-all", CLI_ARG_NONE, OPT_QUIET_ALL},
	{"no-headers", CLI_ARG_NONE, OPT_QUIET_ALL},
	{"show", CLI_ARG_REQUIRED, 's'},
	{"hide", CLI_ARG_REQUIRED, 'H'},
	{"debug", CLI_ARG_NONE, 'd'},
	{"version", CLI_ARG_NONE, 'v'},
	{"help", CLI_ARG_NONE, 'h'},
	{"format", CLI_ARG_REQUIRED, 'f'},
	{"pmu-events", CLI_ARG_REQUIRED, 'p'},
	{"list", CLI_ARG_NONE, 'l'},
	{"summary", CLI_ARG_NONE, 'S'},
	{"joules", CLI_ARG_NONE, 'J'},
	{"ipc", CLI_ARG_NONE, 'I'},
	{"all", CLI_ARG_NONE, 'a'},
	{"with-cpu", CLI_ARG_NONE, OPT_WITH_CPU},
	{"no-perf", CLI_ARG_NONE, 'P'},
	{"probe", CLI_ARG_NONE, OPT_PROBE},
	{"diagnostics", CLI_ARG_REQUIRED, OPT_DIAGNOSTICS},
	{"require-complete", CLI_ARG_NONE, OPT_REQUIRE_COMPLETE},
	{"bundle", CLI_ARG_REQUIRED, OPT_BUNDLE},
};

/*
 * Column group catalog.
 *
 * Single source for group aliases, field-group masks, row-level side effects,
 * and apply actions. Help, --list text/JSON, and parse_column_option() all
 * consume this table; do not add parallel group lists.
 */
enum column_group_row {
	COLUMN_GROUP_ROW_NONE,
	COLUMN_GROUP_ROW_CPU,
	COLUMN_GROUP_ROW_PACKAGE,
};

enum column_group_all_policy {
	COLUMN_ALL_SKIP = 0,        /* "all" itself: never recurse */
	COLUMN_ALL_APPLY,           /* included in broad views */
	COLUMN_ALL_DISABLE_ONLY,    /* opt-in group, cleared with broad views */
};

struct column_group_desc {
	const char *field_group_name;  /* canonical field-group name; NULL if none */
	const char *aliases[3];        /* up to two aliases + NULL; first is display name */
	const char *description;       /* agent-facing semantics of the group */
	unsigned int field_group_mask; /* FIELD_GROUP_NONE when not a field group */
	void (*apply)(int enable);
	enum column_group_row row_group;
	int enables_cpu_rows;          /* selecting the group requests CPU rows */
	enum column_group_all_policy all_policy;
};

static void set_idle_columns(int enable)
{
	enable_idle(enable);
	enable_iowait(enable);
	if (enable)
		enable_cpuidle(1);
}

static void set_idle_usage_columns(int enable)
{
	enable_idle_usage(enable);
	if (enable)
		enable_cpuidle(1);
}

static void set_core_columns(int enable)
{
	enable_core(enable);
	if (enable)
		enable_cpu(1);
}

static void set_numa_columns(int enable)
{
	enable_numa(enable);
	if (enable)
		enable_cpu(1);
}

static void apply_all_columns(int enable);

static const struct column_group_desc column_groups[] = {
	{NULL, {"cpu"},
	 "CPU-only shortcut with common live CPU metrics; implies CPU rows and omits the summary row.",
	 FIELD_GROUP_NONE, enable_cpu, COLUMN_GROUP_ROW_CPU, 1, COLUMN_ALL_APPLY},
	{"package", {"pkg", "package"},
	 "Package-scoped rows and metrics: identity, frequency, utilization, and CPU count.",
	 FIELD_GROUP_PACKAGE, enable_package, COLUMN_GROUP_ROW_PACKAGE, 0,
	 COLUMN_ALL_APPLY},
	{"core", {"core"}, "Per-CPU core identity fields; implies CPU rows.",
	 FIELD_GROUP_CORE, set_core_columns, COLUMN_GROUP_ROW_NONE, 1,
	 COLUMN_ALL_APPLY},
	{"numa", {"numa", "node"},
	 "Per-CPU NUMA node identity fields; implies CPU rows.",
	 FIELD_GROUP_NUMA, set_numa_columns, COLUMN_GROUP_ROW_NONE, 1,
	 COLUMN_ALL_APPLY},
	{"freq", {"freq"},
	 "Current frequency fields, including uncore frequency; implies CPU rows.",
	 FIELD_GROUP_FREQ, enable_freq, COLUMN_GROUP_ROW_NONE, 1,
	 COLUMN_ALL_APPLY},
	{"freq-config", {"freq-config"},
	 "Per-CPU minimum/maximum frequency, governor, and boost state; implies CPU rows.",
	 FIELD_GROUP_FREQ_CONFIG, enable_freq_config, COLUMN_GROUP_ROW_NONE, 1,
	 COLUMN_ALL_APPLY},
	{"idle", {"idle"},
	 "Busy/Idle/IOWait utilization and idle-state (LPI) residency; implies CPU rows.",
	 FIELD_GROUP_IDLE, set_idle_columns, COLUMN_GROUP_ROW_NONE, 1,
	 COLUMN_ALL_APPLY},
	{"idle-usage", {"idle-usage"},
	 "Per-CPU idle-state entry rates in entries per second; implies CPU rows.",
	 FIELD_GROUP_IDLE_USAGE, set_idle_usage_columns, COLUMN_GROUP_ROW_NONE,
	 1, COLUMN_ALL_APPLY},
	{"power", {"power"},
	 "Summary power from the unique power meter source.",
	 FIELD_GROUP_POWER, enable_power, COLUMN_GROUP_ROW_NONE, 0,
	 COLUMN_ALL_APPLY},
	{"temp", {"temp"},
	 "Summary temperature slots mapped from labeled sensors.",
	 FIELD_GROUP_TEMP, enable_temp, COLUMN_GROUP_ROW_NONE, 0,
	 COLUMN_ALL_APPLY},
	{NULL, {"pmu"},
	 "Explicit raw PMU counters; opt-in and not enabled by --all, --with-cpu, or -s all; implies CPU rows.",
	 FIELD_GROUP_NONE, enable_pmu, COLUMN_GROUP_ROW_NONE, 1,
	 COLUMN_ALL_DISABLE_ONLY},
	{"sysstat", {"sysstat", "irq"},
	 "Context-switch, interrupt, and per-CPU IRQ counts; implies CPU rows; -s irq is this group alias, use cpu_irq for the CPU field alone.",
	 FIELD_GROUP_SYSSTAT, enable_sysstat, COLUMN_GROUP_ROW_NONE, 1,
	 COLUMN_ALL_APPLY},
	{"membw", {"membw", "mem"},
	 "Memory bandwidth from the unique mem_bytes_read source; included by --all/-s all, omitted from common views.",
	 FIELD_GROUP_MEMBW, enable_membw, COLUMN_GROUP_ROW_NONE, 0,
	 COLUMN_ALL_APPLY},
	{"ipc", {"ipc"},
	 "Instructions per cycle from PMU cycles and instructions; implies CPU rows.",
	 FIELD_GROUP_IPC, enable_ipc, COLUMN_GROUP_ROW_NONE, 1,
	 COLUMN_ALL_APPLY},
	{"energy", {"energy", "joules"},
	 "Estimated interval energy from sampled power.",
	 FIELD_GROUP_ENERGY, enable_energy, COLUMN_GROUP_ROW_NONE, 0,
	 COLUMN_ALL_APPLY},
	{NULL, {"all"},
	 "Full view: all built-in fields and package rows (MemBW included); raw PMU events remain explicit.",
	 FIELD_GROUP_NONE, apply_all_columns, COLUMN_GROUP_ROW_NONE, 0,
	 COLUMN_ALL_SKIP},
};

static void print_column_group_aliases(FILE *out,
				       const struct column_group_desc *group)
{
	for (int i = 0; group->aliases[i]; i++)
		fprintf(out, "%s%s", i ? ", " : "", group->aliases[i]);
}

static void print_column_group_lines(FILE *out)
{
	for (int i = 0; i < ARRAY_SIZE(column_groups); i++) {
		fprintf(out, "  ");
		print_column_group_aliases(out, &column_groups[i]);
		fputc('\n', out);
	}
}

static int ipc_selection_explicit;

const char *armstat_version_string(void)
{
	return ARMSTAT_VERSION;
}

void write_version_report(FILE *out)
{
	fprintf(out, "armstat version %s\n", ARMSTAT_VERSION);
	fprintf(out, "ARM Server performance monitoring tool\n");
	fprintf(out, "\n");
	fprintf(out, "License GPLv2: GNU GPL version 2\n");
}

static void print_version(void)
{
	diagnostics_set_mode(DIAGNOSTICS_MODE_VERSION);
	write_version_report(stdout);
}

static void print_help(FILE *out)
{
	fprintf(out, "Usage: armstat [options] [-- command [args...]]\n");
	fprintf(out, "\n");
	fprintf(out, "Monitor ARM64 Linux CPU frequency, utilization, idle states, power, temperature, and PMU.\n");
	fprintf(out, "\nCommon tasks:\n");
	fprintf(out, "  armstat                          common summary\n");
	fprintf(out, "  armstat --with-cpu               common summary + common per-CPU rows\n");
	fprintf(out, "  armstat -s idle                  utilization, LPI residency, busy bounds\n");
	fprintf(out, "  armstat -s sysstat               sysstat counters + per-CPU IRQ\n");
	fprintf(out, "  armstat -S -s freq               narrow summary only\n");
	fprintf(out, "  armstat --all                    all registered fields + package rows (MemBW included)\n");
	fprintf(out, "  armstat -i 1 -n 5 -- ./bench     measure a command\n");
	fprintf(out, "  armstat --list                   field/group metadata\n");
	fprintf(out, "  armstat --probe                  platform capabilities\n");
	fprintf(out, "\nSelection is declarative and order-independent:\n");
	fprintf(out, "  - No -s: common summary (17 SUM fields); --with-cpu adds the 18 common CPU fields/rows.\n");
	fprintf(out, "  - Any -s/--show tokens form one union; -a/--all and -s all select every registered\n");
	fprintf(out, "    field and package rows, including MemBW. Raw PMU stays explicit via -p/-I (or -s pmu).\n");
	fprintf(out, "  - -J adds Energy; -I adds IPC + raw cycles/instructions; -p adds raw PMU events.\n");
	fprintf(out, "  - -S keeps summary-only fields and suppresses CPU/package rows.\n");
	fprintf(out, "  - -H/--hide always subtracts, regardless of order; -H all leaves no output and fails\n");
	fprintf(out, "    startup. Select a single metric with -s (e.g. -S -s energy) instead of -H all tricks.\n");
	fprintf(out, "  - Groups that select CPU rows (cpu, core, numa, freq, freq-config, idle, idle-usage,\n");
	fprintf(out, "    pmu, sysstat, ipc) add CPU rows. cpu alone is the CPU-only common shortcut.\n");
	fprintf(out, "  - -c filters sampling resources and CPU-derived SUM, not just displayed rows.\n");
	fprintf(out, "  - Short options are case-sensitive: -s show vs -S summary, -p PMU vs -P no-perf,\n");
	fprintf(out, "    -d debug vs -D Dump. Long options ignore case; '-' and '_' are interchangeable\n");
	fprintf(out, "    (--summary/--Summary, --with-cpu/--with_cpu, --num-iterations/--num_iterations).\n");
	fprintf(out, "\nSampling:\n");
	fprintf(out, "  -i, --interval <sec>          Measurement interval (default: 1.0)\n");
	fprintf(out, "  -n, --num-iterations <count>  Samples to print (default: 0 = unlimited)\n");
	fprintf(out, "  -N, --header-iterations <count>\n");
	fprintf(out, "                                Repeat headers every N samples (0 = startup/layout changes)\n");
	fprintf(out, "  -c, --cpu <list>              Real CPU IDs/ranges (0,1,4-7 or 0..3), or core/package\n");
	fprintf(out, "                                for one CPU per core/package; filters sampling and SUM\n");
	fprintf(out, "  -B, --busy-source <src>       Busy/Idle source hint: auto, procstat, schedstat, task-clock\n");
	fprintf(out, "\nViews:\n");
	fprintf(out, "  -S, --summary                 Summary-only (suppress CPU/package rows)\n");
	fprintf(out, "  -a, --all                     Full view: all registered fields + package rows (MemBW included)\n");
	fprintf(out, "      --with-cpu                Add common CPU fields/rows to the selected view\n");
	fprintf(out, "  -s, --show <items>            Select groups or exact field names (repeatable; union)\n");
	fprintf(out, "  -H, --hide <items>            Hide groups or exact field names (always wins; -H all clears all)\n");
	fprintf(out, "\nMetrics:\n");
	fprintf(out, "  -J, --joules                  Add interval Energy (joules)\n");
	fprintf(out, "  -I, --ipc                     Add IPC + raw cycles/instructions PMU columns\n");
	fprintf(out, "  -p, --pmu-events <evts>       Show raw PMU counters (cycles+instructions also enable IPC)\n");
	fprintf(out, "  -P, --no-perf                 Disable perf-backed PMU collection (conflicts with explicit PMU/IPC)\n");
	fprintf(out, "\nOutput:\n");
	fprintf(out, "  -f, --format <fmt>            Output format: text, json, ndjson, csv (--probe/--list: text or json)\n");
	fprintf(out, "  -o, --out, --output <file>    Write statistics/metadata to file ('-' writes stdout)\n");
	fprintf(out, "  -q, --quiet                   Suppress the startup banner\n");
	fprintf(out, "      --quiet-all, --no-headers Suppress text headers, timestamps, and markers\n");
	fprintf(out, "  -D, --dump                    Dump one raw proc/sysfs snapshot in text and exit\n");
	fprintf(out, "\nAutomation:\n");
	fprintf(out, "      --diagnostics <fmt>       Stderr diagnostics: text (default) or json (JSON Lines)\n");
	fprintf(out, "      --require-complete        Bounded capture exits nonzero unless -n N is reached\n");
	fprintf(out, "      --bundle <dir>            Write capture, probe, fields, version, manifest to a new directory\n");
	fprintf(out, "\nDiscovery and help:\n");
	fprintf(out, "  -l, --list                    List groups, fields, and PMU events (text or json)\n");
	fprintf(out, "      --probe                   Probe platform identity/capabilities (text or json)\n");
	fprintf(out, "  -d, --debug                   Enable debug output\n");
	fprintf(out, "  -v, --version                 Show version\n");
	fprintf(out, "  -h, --help                    Show help\n");
	fprintf(out, "\nNotes:\n");
	fprintf(out, "  - -s sysstat/irq adds summary sysstat + CPU IRQ rows; -s cpu_irq selects CPU IRQ alone.\n");
	fprintf(out, "  - -s all includes CPU common and uncommon fields; --with-cpu adds only common CPU fields.\n");
	fprintf(out, "  - -p cycles,instructions enables IPC while the requested raw PMU columns stay shown;\n");
	fprintf(out, "    single-event or nonliteral lists do not compute IPC. -I supplies any missing pair event.\n");
	fprintf(out, "  - -a/--all includes MemBW and package rows; default, -S, and --with-cpu omit MemBW.\n");
	fprintf(out, "  - Narrow terminal: -S -s freq (typically under 80 columns), or -S -s freq,idle with\n");
	fprintf(out, "    few LPI states; use -s/-H to choose fewer columns. Headers repeat to fit terminal height.\n");
	fprintf(out, "  - Command mode measures one interval across command execution; stats go to stderr unless\n");
	fprintf(out, "    -o is used, and the child keeps stdout. Use an explicit -- separator; cannot combine\n");
	fprintf(out, "    with -i, -n, -D, --probe, or -l. With -f json/ndjson/csv, use -o FILE.\n");
	fprintf(out, "  - -D cannot be combined with -i, -n, --probe, -l, non-text formats, or explicit IPC/PMU.\n");
	fprintf(out, "  - --probe cannot be combined with -i, -n, -N, -J, -l, or non-text/json formats;\n");
	fprintf(out, "    -s/-H do not restrict discovery.\n");
	fprintf(out, "  - --list is static metadata: accepts text/json and -o; ignores measurement/view options.\n");
	fprintf(out, "  - --bundle writes interval evidence only (default NDJSON); conflicts with -o, --probe,\n");
	fprintf(out, "    --list, -D, and commands.\n");
	fprintf(out, "  - --require-complete requires interval mode (or --bundle) with bounded -n N (N > 0).\n");
	fprintf(out, "  - --diagnostics=json writes JSON Lines to stderr and ends with a result event.\n");
	fprintf(out, "  - Migration: --all is now the full view (-a) and --with-cpu is the common CPU view;\n");
	fprintf(out, "    -H all no longer re-enables fields. MemBW is included by --all/-s all.\n");
	fprintf(out, "  - Groups are case-insensitive and take precedence over stable IDs and aliases.\n");
	fprintf(out, "  - Automation: -n defaults to unlimited; prefer -n N, -o FILE, and JSON/NDJSON captures.\n");
	fprintf(out, "\nColumn groups (aliases):\n");
	print_column_group_lines(out);
}

static const char *field_scope_name(enum field_scope scope)
{
	switch (scope) {
	case FIELD_SCOPE_SYSTEM:
		return "summary";
	case FIELD_SCOPE_PACKAGE:
		return "package";
	case FIELD_SCOPE_CPU:
		return "cpu";
	default:
		return "unknown";
	}
}

static const char *field_type_name(enum field_type type)
{
	switch (type) {
	case FIELD_TYPE_INT:
		return "int";
	case FIELD_TYPE_DOUBLE:
		return "number";
	case FIELD_TYPE_STRING:
		return "string";
	case FIELD_TYPE_BOOL:
		return "boolean";
	default:
		return "unknown";
	}
}

static void format_list_groups(unsigned int mask, char *buf, size_t len)
{
	int first = 1;

	if (!buf || len == 0)
		return;
	buf[0] = '\0';
	for (int i = 0; i < ARRAY_SIZE(column_groups); i++) {
		const struct column_group_desc *group = &column_groups[i];
		size_t used;

		if (!group->field_group_name || !(mask & group->field_group_mask))
			continue;
		used = strlen(buf);
		snprintf(buf + used, len - used, "%s%s",
			 first ? "" : ",", group->field_group_name);
		first = 0;
	}
	if (first)
		snprintf(buf, len, "-");
}

void list_counters(void)
{
	struct field_desc *fields = get_all_fields();
	int field_count = get_field_count();
	char groups[128];
	int json_width = 0;

	for (int i = 0; i < field_count; i++) {
		int width = fields[i].json_label ?
			(int)strlen(fields[i].json_label) : 0;

		if (width > json_width)
			json_width = width;
	}

	printf("Built-in column groups:\n");
	print_column_group_lines(stdout);
	printf("\n");
	printf("Group names are case-insensitive. cpu alone selects its usual live metrics.\n");
	printf("--cpu accepts real CPU IDs/ranges (e.g. 0,1,4-7 or 0..3) or core/package for one CPU per core/package.\n");
	printf("Groups that select CPU rows (cpu, core, numa, freq, freq-config, idle, idle-usage, pmu, sysstat, ipc) add CPU rows; -S suppresses CPU/package rows and keeps summary-only fields.\n");
	printf("-a/--all and -s all select all registered fields and package rows, including MemBW; raw PMU stays explicit (-p/-I or -s pmu).\n");
	printf("\nExact fields (* = default common; stable ID; scope; type; unit; text label; JSON key; groups):\n");
	for (int i = 0; i < field_count; i++) {
		format_list_groups(fields[i].group_mask, groups, sizeof(groups));
		printf("  %c %-24s [%-7s] type=%-7s unit=%-18s text=%-12s json=%-*s groups=%s\n",
		       fields[i].common ? '*' : ' ',
		       fields[i].id ? fields[i].id : "",
		       field_scope_name(fields[i].scope),
		       field_type_name(fields[i].type),
		       fields[i].unit && fields[i].unit[0] ? fields[i].unit : "-",
		       fields[i].label ? fields[i].label : "",
		       json_width,
		       fields[i].json_label ? fields[i].json_label : "",
		       groups);
	}
	printf("* marks default/common fields (same as JSON \"common\": true).\n");
	printf("Group names take precedence; other stable IDs match one field before labels/JSON aliases.\n");
	printf("CPU-only aliases such as Min and lpi0_usage enable CPU rows; shared aliases do not.\n");
	printf("-s irq is the sysstat group alias (summary sysstat + CPU IRQ); use -s cpu_irq for the CPU IRQ field alone.\n");
	printf("Use pkg/package for package rows; labels never implicitly enable package rows.\n");
	printf("Machine output uses JSON null / empty CSV cells for unavailable values.\n");
	printf("Use -f json for field descriptions, JSON paths, availability, common flags, group roles, and PMU event semantics.\n");
	printf("\n");
	printf("Built-in PMU events:\n");
	printf("Counts are per interval; mem-read/write count retired load/store instructions, not bytes.\n");
	list_builtin_pmu_events();
}

static const char *column_group_name(const struct column_group_desc *group)
{
	return group->field_group_name ? group->field_group_name :
		group->aliases[0];
}

static const char *column_group_row_name(enum column_group_row row)
{
	switch (row) {
	case COLUMN_GROUP_ROW_CPU:
		return "cpu";
	case COLUMN_GROUP_ROW_PACKAGE:
		return "package";
	default:
		return "none";
	}
}

static void print_list_json_groups(FILE *out, unsigned int mask)
{
	int first = 1;

	fputc('[', out);
	for (int i = 0; i < ARRAY_SIZE(column_groups); i++) {
		const struct column_group_desc *group = &column_groups[i];

		if (!group->field_group_name || !(mask & group->field_group_mask))
			continue;
		if (!first)
			fputs(", ", out);
		machine_write_json_string(out, group->field_group_name);
		first = 0;
	}
	fputc(']', out);
}

static void print_list_json_group_objects(FILE *out)
{
	for (int i = 0; i < ARRAY_SIZE(column_groups); i++) {
		const struct column_group_desc *group = &column_groups[i];
		int first_alias = 1;

		fputs("    {\"name\": ", out);
		machine_write_json_string(out, column_group_name(group));
		fputs(", \"aliases\": [", out);
		for (int j = 0; group->aliases[j]; j++) {
			if (!first_alias)
				fputs(", ", out);
			machine_write_json_string(out, group->aliases[j]);
			first_alias = 0;
		}
		fputs("], \"description\": ", out);
		machine_write_json_string(out, group->description);
		fputs(", \"field_group\": ", out);
		if (group->field_group_name)
			machine_write_json_string(out, group->field_group_name);
		else
			fputs("null", out);
		fputs(", \"row_group\": ", out);
		machine_write_json_string(out, column_group_row_name(group->row_group));
		fputs(", \"enables_cpu_rows\": ", out);
		fputs(group->enables_cpu_rows ? "true" : "false", out);
		fputs(", \"included_in_all\": ", out);
		fputs(group->all_policy == COLUMN_ALL_APPLY ? "true" : "false", out);
		fputs(", \"opt_in\": ", out);
		fputs(group->all_policy == COLUMN_ALL_DISABLE_ONLY ? "true" : "false",
		      out);
		fputs(i + 1 < ARRAY_SIZE(column_groups) ? "},\n" : "}\n", out);
	}
}

static void print_list_json_path(FILE *out, const struct field_desc *field)
{
	const char *section;
	char path[128];

	switch (field->scope) {
	case FIELD_SCOPE_PACKAGE:
		section = "packages[]";
		break;
	case FIELD_SCOPE_CPU:
		section = "cpus[]";
		break;
	default:
		section = "summary";
		break;
	}
	snprintf(path, sizeof(path), "%s.%s", section,
		 field->json_label ? field->json_label : "");
	machine_write_json_string(out, path);
}

static const char *const list_json_notes[] = {
	"Groups are case-insensitive and take precedence over stable field IDs and aliases.",
	"Selections are declarative and order-independent: repeated -s tokens form one union, -a/--all and -s all select all registered fields and package rows (MemBW included), --with-cpu adds common CPU fields/rows, -S suppresses CPU/package rows and keeps summary-only fields, and -H/--hide always subtracts (including -H all, which leaves no output); raw PMU remains explicit via -p/-I or -s pmu. Groups that select CPU rows (cpu, core, numa, freq, freq-config, idle, idle-usage, pmu, sysstat, ipc) add CPU rows.",
	"Field availability lists special platform prerequisites; null means no special source requirement, but transient read failures can still yield null values.",
	"Selected fields can still be unavailable for an interval; unavailable values are null in JSON and empty cells in CSV.",
	"Raw PMU counters are selected with -p/--pmu-events, -I/--ipc, or explicit -s pmu. Counts are scaled interval deltas; summary counts require all selected CPUs; optional events depend on CPU PMU support.",
	"JSON paths are relative to one interval object. CSV PMU columns are pmu.<event> for summary-only output and summary.pmu.<event> or cpu.pmu.<event> for mixed output.",
	"included_in_all marks groups selected by -a/--all and -s all; opt_in marks groups that remain explicit even in the full view. membw is included in all; pmu stays opt-in and raw events need -p/-I (or -s pmu).",
	"common marks fields in the default common view: default/-S show common SUM fields, --with-cpu adds common CPU fields, and -a/--all and -s all include every registered field (including MemBW) and package rows while raw PMU remains explicit via -p/-I.",
	"Schema versions: interval exports 9, probe 2, list 2, diagnostics 1, evidence manifest 1.",
};

void list_counters_json_to(FILE *out)
{
	struct field_desc *fields = get_all_fields();
	int field_count = get_field_count();

	fputs("{\n", out);
	fputs("  \"list_schema_version\": 2,\n", out);
	fputs("  \"groups\": [\n", out);
	print_list_json_group_objects(out);
	fputs("  ],\n", out);
	fputs("  \"fields\": [\n", out);
	for (int i = 0; i < field_count; i++) {
		const struct field_desc *field = &fields[i];
		int has_unit = field->unit && field->unit[0];

		fputs("    {\"id\": ", out);
		machine_write_json_string(out, field->id);
		fputs(", \"scope\": ", out);
		machine_write_json_string(out, field_scope_name(field->scope));
		fputs(", \"type\": ", out);
		machine_write_json_string(out, field_type_name(field->type));
		fputs(", \"unit\": ", out);
		if (has_unit)
			machine_write_json_string(out, field->unit);
		else
			fputs("null", out);
		fputs(", \"label\": ", out);
		machine_write_json_string(out, field->label);
		fputs(", \"json_key\": ", out);
		machine_write_json_string(out, field->json_label);
		fputs(", \"json_path\": ", out);
		print_list_json_path(out, field);
		fputs(", \"description\": ", out);
		machine_write_json_string(out,
					  field->description ? field->description : "");
		fputs(", \"availability\": ", out);
		if (field->availability && *field->availability)
			machine_write_json_string(out, field->availability);
		else
			fputs("null", out);
		fputs(", \"common\": ", out);
		fputs(field->common ? "true" : "false", out);
		fputs(", \"groups\": ", out);
		print_list_json_groups(out, field->group_mask);
		fputs(i + 1 < field_count ? "},\n" : "}\n", out);
	}
	fputs("  ],\n", out);
	fputs("  \"pmu_events\": [\n", out);
	for (int i = 0; i < get_builtin_pmu_event_count(); i++) {
		const char *name = get_builtin_pmu_event_name(i);
		char summary_path[128];
		char cpu_path[128];

		fputs("    {\"name\": ", out);
		machine_write_json_string(out, name);
		fputs(", \"description\": ", out);
		machine_write_json_string(out,
					  get_builtin_pmu_event_description(i));
		fputs(", \"unit\": ", out);
		machine_write_json_string(out, get_builtin_pmu_event_unit(i));
		fputs(", \"json_paths\": [", out);
		snprintf(summary_path, sizeof(summary_path),
			 "summary.pmu.%s", name ? name : "event");
		machine_write_json_string(out, summary_path);
		fputs(", ", out);
		snprintf(cpu_path, sizeof(cpu_path),
			 "cpus[].pmu.%s", name ? name : "event");
		machine_write_json_string(out, cpu_path);
		fputs(i + 1 < get_builtin_pmu_event_count() ? "]},\n" : "]}\n",
		      out);
	}
	fputs("  ],\n", out);
	fputs("  \"notes\": [\n", out);
	for (size_t i = 0; i < ARRAY_SIZE(list_json_notes); i++) {
		fputs("    ", out);
		machine_write_json_string(out, list_json_notes[i]);
		fputs(i + 1 < ARRAY_SIZE(list_json_notes) ? ",\n" : "\n", out);
	}
	fputs("  ]\n}\n", out);
}

void list_counters_json(void)
{
	list_counters_json_to(stdout);
}

/*
 * Print the startup banner for text mode. Suppressed for machine-readable
 * formats and for explicit -q. Declared in armstat_cli.h.
 */
void print_interval_header(const struct armstat_options *opts, double interval)
{
	char interval_text[64];
	char *end;

	if (opts->format != FORMAT_TEXT)
		return;
	if (opts->quiet)
		return;

	snprintf(interval_text, sizeof(interval_text), "%.6f", interval);
	end = interval_text + strlen(interval_text);
	while (end > interval_text && end[-1] == '0')
		*--end = '\0';
	if (end > interval_text && end[-1] == '.')
		*--end = '\0';

	printf("armstat - ARM Server Performance Monitor\n");
	printf("Sampling interval: %s second(s)\n", interval_text);
	printf("\n");
}

static void set_group_field_overrides(unsigned int group_mask, int enable, int whitelist)
{
	struct field_desc *fields = get_all_fields();
	int field_count = get_field_count();

	for (int i = 0; i < field_count; i++) {
		if (group_mask != FIELD_GROUP_NONE &&
		    (fields[i].group_mask & group_mask) != 0)
			set_field_override_by_index(i, enable, whitelist);
	}
}

static int field_matches_token(const struct field_desc *field, const char *token)
{
	if (!field || !token || !*token)
		return 0;

	if (field->id && strcmp(field->id, token) == 0)
		return 1;
	if (field->label && strcmp(field->label, token) == 0)
		return 1;
	if (field->json_label && strcmp(field->json_label, token) == 0)
		return 1;

	return 0;
}

void set_all_columns_enabled(int enable)
{
	for (int i = 0; i < ARRAY_SIZE(column_groups); i++) {
		const struct column_group_desc *group = &column_groups[i];

		if (group->all_policy == COLUMN_ALL_APPLY)
			group->apply(enable);
		else if (!enable &&
			 group->all_policy == COLUMN_ALL_DISABLE_ONLY)
			group->apply(0);
	}
}

static void select_view_fields(void)
{
	struct field_desc *fields = get_all_fields();
	int field_count = get_field_count();

	for (int i = 0; i < field_count; i++) {
		if (field_is_hidden_by_override(i))
			continue;
		if ((fields[i].group_mask & FIELD_GROUP_IPC) && !is_ipc_enabled())
			continue;
		if ((fields[i].group_mask & FIELD_GROUP_MEMBW) && !is_membw_enabled())
			continue;
		set_field_override_by_index(i, 1, 1);
	}
}

static void apply_all_columns(int enable)
{
	if (enable) {
		set_all_columns_enabled(1);
		if (cpu_row_hide_override_active())
			enable_cpu(0);
		if (package_row_hide_override_active())
			enable_package(0);
		select_view_fields();
	} else {
		int field_count = get_field_count();

		clear_columns();
		for (int i = 0; i < field_count; i++)
			set_field_override_by_index(i, 0, 1);
		set_cpu_row_hide_override(1);
		set_package_row_hide_override(1);
	}
}

static int parse_positive_double_arg(const char *option, const char *arg,
				     double *value)
{
	const double min_interval = 0.000001;
	char *end = NULL;
	double parsed;

	if (!arg) {
		diag_error("cli.interval_range",
			   "use a value between 0.000001 and 31536000 seconds",
			   "%s requires a value", option);
		return -1;
	}
	errno = 0;
	parsed = strtod(arg, &end);
	if (errno || end == arg || (end && *end) ||
	    !isfinite(parsed) || parsed < min_interval || parsed > 31536000.0) {
		diag_error("cli.interval_range",
			   "use a value between 0.000001 and 31536000 seconds",
			   "%s requires a value from %.6f to 31536000 seconds: %s",
			   option, min_interval, arg ? arg : "");
		return -1;
	}

	*value = parsed;
	return 0;
}

static int parse_non_negative_int_arg(const char *option, const char *arg,
				      int *value)
{
	char *end = NULL;
	long parsed;

	if (!arg) {
		diag_error("cli.non_negative_integer",
			   "use a non-negative integer",
			   "%s requires a value", option);
		return -1;
	}
	errno = 0;
	parsed = strtol(arg, &end, 10);
	if (errno || end == arg || (end && *end) ||
	    parsed < 0 || parsed > INT_MAX) {
		diag_error("cli.non_negative_integer",
			   "use a non-negative integer",
			   "%s requires a non-negative integer: %s",
			   option, arg ? arg : "");
		return -1;
	}

	*value = (int)parsed;
	return 0;
}

static int apply_busy_source_option(struct armstat_options *opts, const char *arg)
{
	if (!arg) {
		diag_error("cli.busy_source",
			   "use auto, procstat, schedstat, or task-clock",
			   "unknown busy source '' (expected auto, procstat, schedstat, or task-clock)");
		return -1;
	}
	opts->busy_source = (char *)arg;

	if (strcmp(arg, "procstat") == 0)
		set_busy_source_mode(BUSY_SOURCE_PROCSTAT);
	else if (strcmp(arg, "schedstat") == 0)
		set_busy_source_mode(BUSY_SOURCE_SCHEDSTAT);
	else if (strcmp(arg, "task-clock") == 0)
		set_busy_source_mode(BUSY_SOURCE_TASK_CLOCK);
	else if (strcmp(arg, "auto") == 0)
		set_busy_source_mode(BUSY_SOURCE_AUTO);
	else {
		diag_error("cli.busy_source",
			   "use auto, procstat, schedstat, or task-clock",
			   "unknown busy source '%s' (expected auto, procstat, schedstat, or task-clock)",
			   arg);
		return -1;
	}

	return 0;
}

static int apply_format_option(struct armstat_options *opts, const char *arg)
{
	if (!arg) {
		diag_error("cli.output_format",
			   "use text, json, ndjson, or csv",
			   "unknown output format '' (expected text, json, ndjson, or csv)");
		return -1;
	}
	if (strcmp(arg, "json") == 0)
		opts->format = FORMAT_JSON;
	else if (strcmp(arg, "ndjson") == 0)
		opts->format = FORMAT_NDJSON;
	else if (strcmp(arg, "csv") == 0)
		opts->format = FORMAT_CSV;
	else if (strcmp(arg, "text") == 0)
		opts->format = FORMAT_TEXT;
	else {
		diag_error("cli.output_format",
			   "use text, json, ndjson, or csv",
			   "unknown output format '%s' (expected text, json, ndjson, or csv)",
			   arg);
		return -1;
	}

	opts->format_explicit = 1;
	return 0;
}

static int apply_diagnostics_option(struct armstat_options *opts,
				    const char *arg)
{
	if (!arg) {
		diag_error("cli.diagnostics_format", "use text or json",
			   "unknown diagnostics format '' (expected text or json)");
		return -1;
	}
	if (strcasecmp(arg, "json") == 0) {
		opts->diagnostics_json = 1;
		diagnostics_set_format(DIAGNOSTICS_JSON);
	} else if (strcasecmp(arg, "text") == 0) {
		opts->diagnostics_json = 0;
		diagnostics_set_format(DIAGNOSTICS_TEXT);
	} else {
		diag_error("cli.diagnostics_format", "use text or json",
			   "unknown diagnostics format '%s' (expected text or json)",
			   arg ? arg : "");
		return -1;
	}
	return 0;
}

static int apply_bundle_option(struct armstat_options *opts, const char *arg)
{
	if (!arg || !*arg) {
		diag_error("cli.bundle_dir",
			   "provide a new directory path for the evidence bundle",
			   "--bundle requires a directory");
		return -1;
	}
	opts->bundle_dir = (char *)arg;
	return 0;
}

static int normalize_cli_long_name(const char *src, size_t len,
				   char *dst, size_t dst_len)
{
	if (!src || !dst || dst_len == 0 || len == 0 || len >= dst_len ||
	    len >= 128)
		return -1;
	for (size_t i = 0; i < len; i++) {
		unsigned char c = (unsigned char)src[i];

		if (c >= 'A' && c <= 'Z')
			c = (unsigned char)(c - 'A' + 'a');
		else if (c == '_')
			c = '-';
		dst[i] = (char)c;
	}
	dst[len] = '\0';
	return 0;
}

static const struct cli_long_option *find_cli_long_option(const char *name)
{
	for (size_t i = 0; i < ARRAY_SIZE(cli_long_options); i++) {
		if (strcmp(cli_long_options[i].name, name) == 0)
			return &cli_long_options[i];
	}
	return NULL;
}

void diagnostics_prescan_argv(int argc, char *argv[])
{
	for (int i = 1; i < argc; i++) {
		const char *value = NULL;
		const char *body;
		const char *eq;
		char normalized[128];
		size_t name_len;
		const struct cli_long_option *entry;

		if (strcmp(argv[i], "--") == 0)
			break;
		if (strncmp(argv[i], "--", 2) != 0 || argv[i][2] == '\0')
			continue;
		body = argv[i] + 2;
		eq = strchr(body, '=');
		name_len = eq ? (size_t)(eq - body) : strlen(body);
		if (normalize_cli_long_name(body, name_len, normalized,
					    sizeof(normalized)) < 0)
			continue;
		entry = find_cli_long_option(normalized);
		if (!entry)
			continue;
		if (strcmp(entry->name, "diagnostics") == 0) {
			if (eq)
				value = eq + 1;
			else if (i + 1 < argc)
				value = argv[++i];
		} else if (entry->arg == CLI_ARG_REQUIRED && !eq &&
			   i + 1 < argc) {
			i++;
		}
		if (!value)
			continue;
		if (strcasecmp(value, "json") == 0)
			diagnostics_set_format(DIAGNOSTICS_JSON);
		else if (strcasecmp(value, "text") == 0)
			diagnostics_set_format(DIAGNOSTICS_TEXT);
	}
}

/* Reject empty or whitespace-only tokens before strtok_r() collapses them. */
static int column_list_has_empty_token(const char *list)
{
	int need_value = 1;

	for (const char *p = list; p && *p; p++) {
		if (*p == ',') {
			if (need_value)
				return 1;
			need_value = 1;
			continue;
		}
		if (*p != ' ' && *p != '\t')
			need_value = 0;
	}

	return need_value;
}

static const struct column_group_desc *find_column_group(const char *token)
{
	for (int i = 0; i < ARRAY_SIZE(column_groups); i++) {
		const struct column_group_desc *group = &column_groups[i];

		for (int j = 0; group->aliases[j]; j++) {
			if (strcasecmp(token, group->aliases[j]) == 0)
				return group;
		}
	}
	return NULL;
}

static void apply_column_group(const struct column_group_desc *group, int enable)
{
	if (enable) {
		if (group->enables_cpu_rows) {
			set_cpu_row_hide_override(0);
			enable_cpu(1);
		}
		if (group->row_group == COLUMN_GROUP_ROW_PACKAGE)
			set_package_row_hide_override(0);
	} else {
		if (group->row_group == COLUMN_GROUP_ROW_CPU)
			set_cpu_row_hide_override(1);
		if (group->row_group == COLUMN_GROUP_ROW_PACKAGE)
			set_package_row_hide_override(1);
	}
	group->apply(enable);
	if (enable && (group->field_group_mask & FIELD_GROUP_IPC))
		ipc_selection_explicit = 1;
	set_group_field_overrides(group->field_group_mask, enable, enable);
}

static char *trim_column_token(char *token)
{
	char *end;

	while (*token == ' ' || *token == '\t')
		token++;
	end = token + strlen(token);
	while (end > token && (end[-1] == ' ' || end[-1] == '\t'))
		*--end = '\0';
	return token;
}

static void find_field_token_matches(const char *token, int *exact_id,
				     unsigned int *alias_scopes)
{
	struct field_desc *fields = get_all_fields();
	int field_count = get_field_count();

	*exact_id = 0;
	*alias_scopes = 0;
	for (int i = 0; i < field_count; i++) {
		if (field_matches_token(&fields[i], token))
			*alias_scopes |= 1U << fields[i].scope;
		if (fields[i].id && strcmp(fields[i].id, token) == 0)
			*exact_id = 1;
	}
}

static int apply_field_token(const char *token, int enable)
{
	struct field_desc *fields = get_all_fields();
	int field_count = get_field_count();
	unsigned int alias_scopes;
	int exact_id;
	int matched = 0;

	find_field_token_matches(token, &exact_id, &alias_scopes);
	for (int i = 0; i < field_count; i++) {
		if (exact_id ? strcmp(fields[i].id, token) != 0 :
		    !field_matches_token(&fields[i], token))
			continue;

		/*
		 * Exact field tokens refine a group, they do not redefine the
		 * whole group.
		 *
		 * - Show/whitelist mode still needs the coarse group flag so the
		 *   data source gets sampled.
		 * - Hide/blacklist mode must not clear the group flag, otherwise
		 *   hiding a single field such as "uncore_freq" would also hide
		 *   its sibling current-frequency fields.
		 */
		if (enable)
			*fields[i].enabled_ptr = 1;
		if (enable && (fields[i].group_mask & FIELD_GROUP_IPC))
			ipc_selection_explicit = 1;
		if (enable && exact_id && fields[i].scope == FIELD_SCOPE_PACKAGE) {
			set_package_row_hide_override(0);
			enable_package(1);
		}
		if (enable && fields[i].scope == FIELD_SCOPE_CPU &&
		    (exact_id || alias_scopes == (1U << FIELD_SCOPE_CPU))) {
			set_cpu_row_hide_override(0);
			enable_cpu(1);
		}
		set_field_override_by_index(i, enable, enable);
		matched = 1;

		if (field_series_is_idle_state(fields[i].series) &&
		    fields[i].series_index >= 0 && enable)
			enable_cpuidle(1);
	}
	return matched;
}

static void apply_column_token(char *token, int enable, int *unknown_count)
{
	const struct column_group_desc *group;

	token = trim_column_token(token);
	if (!*token)
		return;
	group = find_column_group(token);
	if (group) {
		apply_column_group(group, enable);
		return;
	}
	if (apply_field_token(token, enable))
		return;
	diag_error("cli.unknown_field",
		   "run 'armstat --list' to see valid groups and stable field IDs",
		   "unknown column group/field '%s'", token);
	(*unknown_count)++;
}

/*
 * Parse column visibility string (for -s/-H options)
 */
int parse_column_option(const char *arg, int enable)
{
	char *arg_copy, *token, *saveptr = NULL;
	int unknown_count = 0;

	if (!arg || !*arg || column_list_has_empty_token(arg)) {
		diag_error("cli.empty_column_token",
			   "remove empty commas or whitespace-only tokens",
			   "column list contains an empty token");
		return -1;
	}

	arg_copy = strdup(arg);
	if (!arg_copy) {
		diag_error("cli.out_of_memory", NULL,
			   "out of memory while parsing column list");
		return -1;
	}

	for (token = strtok_r(arg_copy, ",", &saveptr);
	     token;
	     token = strtok_r(NULL, ",", &saveptr))
		apply_column_token(token, enable, &unknown_count);

	free(arg_copy);
	return unknown_count > 0 ? -1 : 0;
}

/* Detect -o paths that resolve to stdout (used by command-mode validation). */
static int output_path_aliases_stdout(const char *path)
{
	struct stat target;
	struct stat standard_output;
	char resolved[PATH_MAX];

	if (!path)
		return 0;
	if (strcmp(path, "-") == 0 ||
	    strcmp(path, "/dev/stdout") == 0 ||
	    strcmp(path, "/dev/fd/1") == 0 ||
	    strcmp(path, "/proc/self/fd/1") == 0)
		return 1;
	/*
	 * /dev/stdout and /dev/fd/1 can expose a different st_dev through
	 * stat() than fstat() reports on some hosts (notably macOS pipes).
	 * Check their resolved alias explicitly, then compare file identity.
	 */
	if (realpath(path, resolved) &&
	    (strcmp(resolved, "/dev/fd/1") == 0 ||
	     strcmp(resolved, "/proc/self/fd/1") == 0))
		return 1;
	if (fstat(STDOUT_FILENO, &standard_output) == 0 &&
	    stat(path, &target) == 0 &&
	    target.st_dev == standard_output.st_dev &&
	    target.st_ino == standard_output.st_ino)
		return 1;
	/*
	 * On hosts where a redirected /dev/stdout has a different st_dev,
	 * match a symlink target by inode and file type as a fallback.
	 */
	if (lstat(path, &target) == 0 && S_ISLNK(target.st_mode) &&
	    fstat(STDOUT_FILENO, &standard_output) == 0 &&
	    stat(path, &target) == 0 &&
	    target.st_ino == standard_output.st_ino &&
	    (target.st_mode & S_IFMT) ==
		    (standard_output.st_mode & S_IFMT))
		return 1;
	return 0;
}

/* Mutable parse state shared by option handlers and validation steps. */
struct cli_parse_state {
	int command_separator;
	int operand_index;
	int interval_option_seen;
	int iterations_option_seen;
	int header_option_seen;
	int explicit_perf_requested;
	int energy_requested;
	int show_option_seen;
	int summary_mode;
	int with_cpu;
	uint64_t show_fields;
	uint64_t hide_fields;
	int show_all;
	int cpu_shortcut;
	int cpu_row_requested;
	int package_row_requested;
	int pmu_group_requested;
	int hide_pmu;
	int hide_cpu_rows;
	int hide_package_rows;
	int hide_all;
	int ipc_selection_explicit;
	int pmu_requested;
	int ipc_requested;
};

static void reset_cli_selection_state(const struct armstat_options *opts)
{
	ipc_selection_explicit = 0;
	set_cpu_inventory_filter(NULL);
	set_section_summary_mode(0);
	set_section_default_summary_output(1);
	set_section_package_output(0);
	set_text_quiet(opts->quiet_all);
	clear_columns();
	clear_row_hide_overrides();
}

static uint64_t all_field_mask(void)
{
	int count = get_field_count();

	return count >= 64 ? UINT64_MAX : ((1ULL << count) - 1);
}

static uint64_t scope_field_mask(enum field_scope scope)
{
	struct field_desc *fields = get_all_fields();
	int count = get_field_count();
	uint64_t mask = 0;

	for (int i = 0; i < count; i++) {
		if (fields[i].scope == scope)
			mask |= 1ULL << i;
	}
	return mask;
}

static uint64_t common_field_mask(enum field_scope scope)
{
	struct field_desc *fields = get_all_fields();
	int count = get_field_count();
	uint64_t mask = 0;

	for (int i = 0; i < count; i++) {
		if (fields[i].common && fields[i].scope == scope)
			mask |= 1ULL << i;
	}
	return mask;
}

static uint64_t group_field_bits(unsigned int group_mask)
{
	struct field_desc *fields = get_all_fields();
	int count = get_field_count();
	uint64_t mask = 0;

	if (group_mask == FIELD_GROUP_NONE)
		return 0;
	for (int i = 0; i < count; i++) {
		if (fields[i].group_mask & group_mask)
			mask |= 1ULL << i;
	}
	return mask;
}

static int record_show_token(const char *token, struct cli_parse_state *state)
{
	struct field_desc *fields = get_all_fields();
	int field_count = get_field_count();
	const struct column_group_desc *group;
	unsigned int alias_scopes;
	int exact_id;
	int matched = 0;

	group = find_column_group(token);
	if (group) {
		if (group->all_policy == COLUMN_ALL_SKIP) {
			state->show_all = 1;
			state->cpu_row_requested = 1;
			state->package_row_requested = 1;
			return 0;
		}
		if (group->field_group_mask == FIELD_GROUP_NONE) {
			if (strcasecmp(group->aliases[0], "cpu") == 0) {
				state->cpu_shortcut = 1;
				state->cpu_row_requested = 1;
			} else if (strcasecmp(group->aliases[0], "pmu") == 0) {
				state->pmu_group_requested = 1;
				state->explicit_perf_requested = 1;
			}
			return 0;
		}
		state->show_fields |= group_field_bits(group->field_group_mask);
		if (group->enables_cpu_rows)
			state->cpu_row_requested = 1;
		if (group->row_group == COLUMN_GROUP_ROW_PACKAGE)
			state->package_row_requested = 1;
		if (group->field_group_mask & FIELD_GROUP_IPC) {
			state->ipc_selection_explicit = 1;
			state->explicit_perf_requested = 1;
		}
		return 0;
	}

	find_field_token_matches(token, &exact_id, &alias_scopes);
	for (int i = 0; i < field_count; i++) {
		if (exact_id ? strcmp(fields[i].id, token) != 0 :
		    !field_matches_token(&fields[i], token))
			continue;
		state->show_fields |= 1ULL << i;
		if (fields[i].group_mask & FIELD_GROUP_IPC) {
			state->ipc_selection_explicit = 1;
			state->explicit_perf_requested = 1;
		}
		if (exact_id && fields[i].scope == FIELD_SCOPE_PACKAGE)
			state->package_row_requested = 1;
		if (fields[i].scope == FIELD_SCOPE_CPU &&
		    (exact_id || alias_scopes == (1U << FIELD_SCOPE_CPU)))
			state->cpu_row_requested = 1;
		matched = 1;
	}
	if (!matched) {
		diag_error("cli.unknown_field",
			   "run 'armstat --list' to see valid groups and stable field IDs",
			   "unknown column group/field '%s'", token);
		return -1;
	}
	return 0;
}

static int record_hide_token(const char *token, struct cli_parse_state *state)
{
	struct field_desc *fields = get_all_fields();
	int field_count = get_field_count();
	const struct column_group_desc *group;
	unsigned int alias_scopes;
	int exact_id;
	int matched = 0;

	group = find_column_group(token);
	if (group) {
		if (group->all_policy == COLUMN_ALL_SKIP) {
			state->hide_all = 1;
			state->hide_fields = all_field_mask();
			state->hide_pmu = 1;
			state->hide_cpu_rows = 1;
			state->hide_package_rows = 1;
			return 0;
		}
		if (group->field_group_mask == FIELD_GROUP_NONE) {
			if (strcasecmp(group->aliases[0], "cpu") == 0) {
				state->hide_cpu_rows = 1;
				state->hide_fields |= scope_field_mask(
					FIELD_SCOPE_CPU);
			} else if (strcasecmp(group->aliases[0], "pmu") == 0) {
				state->hide_pmu = 1;
			}
			return 0;
		}
		state->hide_fields |= group_field_bits(group->field_group_mask);
		if (group->row_group == COLUMN_GROUP_ROW_PACKAGE) {
			state->hide_package_rows = 1;
			state->hide_fields |= scope_field_mask(
				FIELD_SCOPE_PACKAGE);
		}
		if (group->row_group == COLUMN_GROUP_ROW_CPU) {
			state->hide_cpu_rows = 1;
			state->hide_fields |= scope_field_mask(FIELD_SCOPE_CPU);
		}
		return 0;
	}

	find_field_token_matches(token, &exact_id, &alias_scopes);
	for (int i = 0; i < field_count; i++) {
		if (exact_id ? strcmp(fields[i].id, token) != 0 :
		    !field_matches_token(&fields[i], token))
			continue;
		state->hide_fields |= 1ULL << i;
		matched = 1;
	}
	if (!matched) {
		diag_error("cli.unknown_field",
			   "run 'armstat --list' to see valid groups and stable field IDs",
			   "unknown column group/field '%s'", token);
		return -1;
	}
	return 0;
}

static int record_column_list(const char *arg, int enable,
			      struct cli_parse_state *state)
{
	char *copy;
	char *token;
	char *saveptr = NULL;
	int result = 0;

	if (!arg || !*arg) {
		if (enable)
			diag_error("cli.show_empty",
				   "pass one or more groups or field IDs; run 'armstat --list'",
				   "--show requires at least one column group or field name");
		else
			diag_error("cli.hide_empty",
				   "pass one or more groups or field IDs; run 'armstat --list'",
				   "--hide requires at least one column group or field name");
		return -1;
	}
	if (column_list_has_empty_token(arg)) {
		diag_error("cli.empty_column_token",
			   "remove empty commas or whitespace-only tokens",
			   "column list contains an empty token");
		return -1;
	}

	copy = strdup(arg);
	if (!copy) {
		diag_error("cli.out_of_memory", NULL,
			   "out of memory while parsing column list");
		return -1;
	}
	for (token = strtok_r(copy, ",", &saveptr); token;
	     token = strtok_r(NULL, ",", &saveptr)) {
		token = trim_column_token(token);
		if (!*token) {
			diag_error("cli.empty_column_token",
				   "remove empty commas or whitespace-only tokens",
				   "column list contains an empty token");
			result = -1;
			break;
		}
		result = enable ? record_show_token(token, state) :
			record_hide_token(token, state);
		if (result < 0)
			break;
	}
	free(copy);
	if (result < 0)
		return -1;
	if (enable)
		state->show_option_seen = 1;
	return 0;
}

static int handle_interval_option(struct armstat_options *opts,
				  struct cli_parse_state *state, const char *arg)
{
	if (parse_positive_double_arg("--interval", arg, &opts->interval) < 0)
		return -1;
	state->interval_option_seen = 1;
	return 0;
}

static int handle_iterations_option(struct armstat_options *opts,
				    struct cli_parse_state *state,
				    const char *arg)
{
	if (parse_non_negative_int_arg("--num-iterations", arg,
				       &opts->iterations) < 0)
		return -1;
	state->iterations_option_seen = 1;
	return 0;
}

static int handle_header_option(struct armstat_options *opts,
				struct cli_parse_state *state, const char *arg)
{
	if (parse_non_negative_int_arg("--header-iterations", arg,
				       &opts->header_interval) < 0)
		return -1;
	set_text_header_interval(opts->header_interval);
	state->header_option_seen = 1;
	return 0;
}

static int handle_cpu_option(struct armstat_options *opts, char *arg)
{
	opts->cpu_filter = arg;
	if (set_cpu_inventory_filter(arg) < 0)
		return -1;
	return 0;
}

static int handle_show_option(struct armstat_options *opts,
			      struct cli_parse_state *state, const char *arg)
{
	(void)opts;
	return record_column_list(arg, 1, state);
}

static void handle_joules_option(struct cli_parse_state *state)
{
	state->energy_requested = 1;
	reset_energy();
}

static void handle_ipc_option(struct armstat_options *opts,
			      struct cli_parse_state *state)
{
	state->explicit_perf_requested = 1;
	state->ipc_requested = 1;
	opts->ipc_requested = 1;
}

static int handle_pmu_option(struct armstat_options *opts,
			     struct cli_parse_state *state, char *arg)
{
	if (validate_pmu_event_list(arg) < 0)
		return -1;
	opts->pmu_events = arg;
	state->pmu_requested = 1;
	state->explicit_perf_requested = 1;
	return 0;
}

static int short_option_requires_argument(int code)
{
	switch (code) {
	case 'i':
	case 'n':
	case 'N':
	case 'c':
	case 'B':
	case 'o':
	case 'f':
	case 's':
	case 'H':
	case 'p':
		return 1;
	default:
		return 0;
	}
}

static int short_option_is_valid(int code)
{
	switch (code) {
	case 'i':
	case 'n':
	case 'N':
	case 'c':
	case 'B':
	case 'o':
	case 'q':
	case 'D':
	case 'S':
	case 'a':
	case 'd':
	case 'l':
	case 'J':
	case 'I':
	case 'P':
	case 'v':
	case 'h':
	case 'f':
	case 's':
	case 'H':
	case 'p':
		return 1;
	default:
		return 0;
	}
}

static int edit_distance(const char *a, const char *b)
{
	size_t a_len = strlen(a);
	size_t b_len = strlen(b);
	int *previous;
	int *current;
	int result;
	int i;

	previous = malloc((b_len + 1) * sizeof(*previous));
	current = malloc((b_len + 1) * sizeof(*current));
	if (!previous || !current) {
		free(previous);
		free(current);
		return INT_MAX;
	}
	for (size_t j = 0; j <= b_len; j++)
		previous[j] = (int)j;
	for (i = 1; i <= (int)a_len; i++) {
		current[0] = i;
		for (size_t j = 1; j <= b_len; j++) {
			int deletion = previous[j] + 1;
			int insertion = current[j - 1] + 1;
			int substitution = previous[j - 1] +
				(a[i - 1] == b[j - 1] ? 0 : 1);
			int best = deletion < insertion ? deletion : insertion;

			current[j] = best < substitution ? best : substitution;
		}
		{
			int *swap = previous;

			previous = current;
			current = swap;
		}
	}
	result = previous[b_len];
	free(previous);
	free(current);
	return result;
}

static const char *suggest_long_option(const char *normalized,
				       char *buffer, size_t buffer_len)
{
	const char *best_name = NULL;
	int best_distance = INT_MAX;

	for (size_t i = 0; i < ARRAY_SIZE(cli_long_options); i++) {
		int distance = edit_distance(normalized,
					     cli_long_options[i].name);

		if (distance < best_distance) {
			best_distance = distance;
			best_name = cli_long_options[i].name;
		}
	}
	if (!best_name || best_distance > 2)
		return NULL;
	snprintf(buffer, buffer_len, "--%s", best_name);
	return buffer;
}

static int suggest_short_option(int code)
{
	static const char valid[] = "inNcBoqDSadlJIPvHhfsp";

	if (!isalpha((unsigned char)code))
		return 0;
	for (size_t i = 0; valid[i]; i++) {
		if (valid[i] != code &&
		    tolower((unsigned char)valid[i]) ==
		    tolower((unsigned char)code))
			return valid[i];
	}
	return 0;
}

static int report_unrecognized_option(const char *display,
				      const char *suggestion)
{
	char next[320];

	if (suggestion)
		snprintf(next, sizeof(next),
			 "did you mean '%s'? Run 'armstat --help' for all options.",
			 suggestion);
	else
		snprintf(next, sizeof(next),
			 "run 'armstat --help' for all options.");
	diag_error("cli.unrecognized_option", next,
		   "unrecognized option '%s'", display);
	return -1;
}

static int report_missing_option_argument(const char *display)
{
	diag_error("cli.missing_option_argument",
		   "run 'armstat --help' for usage.",
		   "option '%s' requires an argument", display);
	return -1;
}

static int report_unexpected_option_argument(const char *display)
{
	diag_error("cli.unexpected_option_argument",
		   "run 'armstat --help' for usage.",
		   "option '%s' does not take an argument", display);
	return -1;
}

static int dispatch_cli_option(int code, const char *value,
			       struct armstat_options *opts,
			       struct cli_parse_state *state)
{
	switch (code) {
	case 'i':
		return handle_interval_option(opts, state, value);
	case 'n':
		return handle_iterations_option(opts, state, value);
	case 'N':
		return handle_header_option(opts, state, value);
	case 'q':
		opts->quiet = 1;
		return 0;
	case OPT_QUIET_ALL:
		opts->quiet = 1;
		opts->quiet_all = 1;
		set_text_quiet(1);
		return 0;
	case 'D':
		opts->dump_raw = 1;
		return 0;
	case 'S':
		opts->summary_mode = 1;
		state->summary_mode = 1;
		return 0;
	case 'a':
		if (record_show_token("all", state) < 0)
			return -1;
		state->show_option_seen = 1;
		return 0;
	case OPT_WITH_CPU:
		state->with_cpu = 1;
		return 0;
	case 'c':
		return handle_cpu_option(opts, (char *)value);
	case 'B':
		return apply_busy_source_option(opts, value);
	case 'o':
		opts->output_file = (char *)value;
		return 0;
	case 's':
		return handle_show_option(opts, state, value);
	case 'H':
		return record_column_list(value, 0, state);
	case 'd':
		opts->debug = 1;
		return 0;
	case 'l':
		opts->list_counters = 1;
		return 0;
	case 'J':
		handle_joules_option(state);
		return 0;
	case 'I':
		handle_ipc_option(opts, state);
		return 0;
	case 'P':
		opts->no_perf = 1;
		return 0;
	case OPT_PROBE:
		opts->probe_only = 1;
		return 0;
	case OPT_DIAGNOSTICS:
		return apply_diagnostics_option(opts, value);
	case OPT_REQUIRE_COMPLETE:
		opts->require_complete = 1;
		return 0;
	case OPT_BUNDLE:
		return apply_bundle_option(opts, value);
	case 'f':
		return apply_format_option(opts, value);
	case 'p':
		return handle_pmu_option(opts, state, (char *)value);
	case 'v':
		print_version();
		return 1;
	case 'h':
		diagnostics_set_mode(DIAGNOSTICS_MODE_HELP);
		print_help(stdout);
		return 1;
	default:
		return -1;
	}
}

/*
 * Walk argv and dispatch each option; early-exits for -h/-v/-?.
 *
 * This intentionally keeps getopt_long's '+' behavior (stop at the first
 * operand; command mode requires the explicit -- separator) while handling
 * long-option aliases and concise errors directly.
 */
static int parse_cli_options(int argc, char *argv[],
			     struct armstat_options *opts,
			     struct cli_parse_state *state)
{
	int i = 1;

	state->operand_index = argc;
	while (i < argc) {
		const char *arg = argv[i];

		if (strcmp(arg, "--") == 0) {
			state->command_separator = 1;
			state->operand_index = i + 1;
			return 0;
		}
		if (arg[0] != '-' || arg[1] == '\0') {
			state->operand_index = i;
			return 0;
		}
		if (arg[1] == '-') {
			const char *body = arg + 2;
			const char *eq = strchr(body, '=');
			const struct cli_long_option *entry;
			char normalized[128];
			char display[128];
			char suggestion[160];
			char option_display[160];
			const char *value = NULL;
			size_t name_len = eq ? (size_t)(eq - body) :
				strlen(body);
			int result;

			if (name_len == 0 ||
			    normalize_cli_long_name(body, name_len, normalized,
						    sizeof(normalized)) < 0)
				return report_unrecognized_option(arg, NULL);
			if (name_len >= sizeof(display))
				return report_unrecognized_option(arg, NULL);
			memcpy(display, body, name_len);
			display[name_len] = '\0';
			snprintf(option_display, sizeof(option_display),
				 "--%s", display);

			entry = find_cli_long_option(normalized);
			if (!entry) {
				const char *found = suggest_long_option(
					normalized, suggestion,
					sizeof(suggestion));

				return report_unrecognized_option(arg, found);
			}
			if (entry->arg == CLI_ARG_NONE) {
				if (eq)
					return report_unexpected_option_argument(
						option_display);
			} else {
				if (eq)
					value = eq + 1;
				else if (i + 1 < argc)
					value = argv[++i];
				else
					return report_missing_option_argument(
						option_display);
			}
			result = dispatch_cli_option(entry->code, value,
						     opts, state);
			if (result != 0)
				return result;
		} else {
			const char *p = arg + 1;

			while (*p) {
				int code = (unsigned char)*p;

				if (code == '?') {
					diagnostics_set_mode(
						DIAGNOSTICS_MODE_HELP);
					print_help(stdout);
					return 1;
				}
				if (!short_option_is_valid(code)) {
					char short_display[3] = {
						'-', (char)code, '\0'
					};
					int suggested =
						suggest_short_option(code);

					if (suggested) {
						char short_suggestion[16];

						snprintf(short_suggestion,
							 sizeof(short_suggestion),
							 "-%c", suggested);
						return report_unrecognized_option(
							short_display,
							short_suggestion);
					}
					return report_unrecognized_option(
						short_display, NULL);
				}
				if (short_option_requires_argument(code)) {
					const char *value;
					int result;

					if (p[1]) {
						value = p + 1;
					} else if (i + 1 < argc) {
						value = argv[++i];
					} else {
						char short_display[3] = {
							'-', (char)code, '\0'
						};

						return report_missing_option_argument(
							short_display);
					}
					result = dispatch_cli_option(
						code, value, opts, state);
					if (result != 0)
						return result;
					break;
				}
				{
					int result = dispatch_cli_option(
						code, NULL, opts, state);

					if (result != 0)
						return result;
				}
				p++;
			}
		}
		i++;
	}
	return 0;
}

static int parse_command_arguments(int argc, char *argv[],
				   struct armstat_options *opts,
				   const struct cli_parse_state *state)
{
	if (state->command_separator) {
		if (state->operand_index >= argc ||
		    !argv[state->operand_index][0]) {
			diag_error("cli.command_missing",
				   "put the command and its arguments after --",
				   "-- requires a command");
			return -1;
		}
		if (state->interval_option_seen || state->iterations_option_seen ||
		    opts->dump_raw || opts->probe_only || opts->list_counters) {
			diag_error("cli.command_conflict",
				   "remove -i/-n/-D/--probe/-l when using command mode",
				   "command mode cannot be combined with -i, -n, -D, --probe, or -l");
			return -1;
		}
		opts->command_argv = argv + state->operand_index;
	} else if (state->operand_index < argc) {
		diag_error("cli.unexpected_argument",
			   "Use -- before a command and its arguments",
			   "unexpected argument: %s",
			   argv[state->operand_index]);
		return -1;
	}
	return 0;
}

static int validate_command_output(const struct armstat_options *opts)
{
	if (!opts->command_argv || !opts->output_file)
		return 0;
	if (strcmp(opts->output_file, "-") == 0) {
		diag_error("cli.command_stdout_conflict",
			   "omit -o to send statistics to stderr, or use -o FILE for machine output",
			   "command mode cannot use '-o -'; statistics and child stdout would share a stream");
		return -1;
	}
	if (output_path_aliases_stdout(opts->output_file)) {
		diag_error("cli.command_stdout_conflict",
			   "omit -o to send statistics to stderr, or use -o FILE for machine output",
			   "command mode cannot use '-o %s'; it resolves to stdout, so statistics and child stdout would share a stream",
			   opts->output_file);
		return -1;
	}
	return 0;
}

static int validate_mode_conflicts(const struct armstat_options *opts,
				   const struct cli_parse_state *state)
{
	if (opts->no_perf && state->explicit_perf_requested) {
		diag_error("cli.no_perf_conflict",
			   "drop -P or remove explicit IPC/PMU requests",
			   "--no-perf cannot be combined with explicit IPC or PMU requests");
		return -1;
	}
	if (opts->dump_raw && (state->interval_option_seen ||
	    state->iterations_option_seen || opts->probe_only ||
	    opts->list_counters || opts->format != FORMAT_TEXT ||
	    state->explicit_perf_requested)) {
		diag_error("cli.dump_conflict",
			   "use text output and remove -i/-n/--probe/-l/IPC/PMU selections",
			   "--Dump requires text and cannot be combined with -i, -n, --probe, -l, or explicit IPC/PMU requests");
		return -1;
	}
	if (opts->probe_only && opts->list_counters) {
		diag_error("cli.mode_conflict",
			   "use either --probe or --list, not both",
			   "--probe cannot be combined with --list");
		return -1;
	}
	if (opts->probe_only && (state->interval_option_seen ||
	    state->iterations_option_seen || state->header_option_seen ||
	    state->energy_requested)) {
		diag_error("cli.probe_conflict",
			   "run --probe without -i, -n, -N, or -J",
			   "--probe cannot be combined with -i, -n, -N, or -J");
		return -1;
	}
	if (opts->probe_only && opts->format != FORMAT_TEXT &&
	    opts->format != FORMAT_JSON) {
		diag_error("cli.probe_format", "use -f json or omit -f",
			   "--probe supports only text or json output");
		return -1;
	}
	if (opts->list_counters && opts->format != FORMAT_TEXT &&
	    opts->format != FORMAT_JSON) {
		diag_error("cli.list_format", "use -f json or omit -f",
			   "--list supports only text or json output");
		return -1;
	}
	if (opts->bundle_dir) {
		if (opts->command_argv) {
			diag_error("cli.bundle_conflict",
				   "run --bundle for an interval capture, or run command mode separately",
				   "--bundle cannot be combined with command mode");
			return -1;
		}
		if (opts->probe_only || opts->list_counters) {
			diag_error("cli.bundle_conflict",
				   "run --bundle for interval evidence, or use --probe/--list separately",
				   "--bundle cannot be combined with --probe or --list");
			return -1;
		}
		if (opts->dump_raw) {
			diag_error("cli.bundle_conflict",
				   "omit -D/--Dump when using --bundle",
				   "--bundle cannot be combined with -D/--Dump");
			return -1;
		}
		if (opts->output_file) {
			diag_error("cli.bundle_conflict",
				   "omit -o; --bundle writes capture, probe, fields, version, and manifest itself",
				   "--bundle writes its own files and cannot be combined with -o");
			return -1;
		}
	}
	if (opts->require_complete) {
		if (opts->command_argv || opts->probe_only ||
		    opts->list_counters || opts->dump_raw) {
			diag_error("cli.require_complete_mode",
				   "use --require-complete with interval capture or --bundle",
				   "--require-complete applies only to interval captures");
			return -1;
		}
		if (opts->iterations <= 0) {
			diag_error("cli.require_complete_unbounded",
				   "add -n N with N > 0",
				   "--require-complete requires a bounded capture with -n N (N > 0)");
			return -1;
		}
	}
	return 0;
}

/*
 * Resolve the declarative selection after all options have been parsed.
 *
 * -s tokens are a union; -a/--all and -s all select every registered field
 * plus package rows; --with-cpu adds common CPU fields/rows; -S keeps only
 * summary-scope fields; -J/-I/-p add metrics; and -H always subtracts last.
 * Raw PMU columns remain controlled by -p/-I (or explicit -s pmu).
 */
static int resolve_column_selection(struct armstat_options *opts,
				    struct cli_parse_state *state)
{
	struct field_desc *fields = get_all_fields();
	int field_count = get_field_count();
	uint64_t all_fields = all_field_mask();
	uint64_t hidden = state->hide_fields;
	uint64_t selected = 0;
	int raw_pmu_requested;
	int raw_pmu_visible;
	int explicit_selection;
	int cpu_rows = 0;
	int package_rows = 0;
	int want_freq = 0;
	int want_freq_config = 0;
	int want_idle = 0;
	int want_idle_usage = 0;
	int want_iowait = 0;
	int want_power = 0;
	int want_temp = 0;
	int want_sysstat = 0;
	int want_membw = 0;
	int want_ipc = 0;
	int want_energy = 0;
	int want_core = 0;
	int want_numa = 0;
	int want_package = 0;

	raw_pmu_requested = opts->pmu_events != NULL || opts->ipc_requested ||
		state->pmu_requested || state->ipc_requested ||
		state->pmu_group_requested;
	raw_pmu_visible = raw_pmu_requested && !state->hide_pmu &&
		!state->hide_all;

	explicit_selection = state->show_option_seen || state->show_all;
	if (state->show_all) {
		selected = all_fields;
	} else if (explicit_selection) {
		selected = state->show_fields;
	} else {
		selected = common_field_mask(FIELD_SCOPE_SYSTEM);
		if (!opts->summary_mode && !state->hide_cpu_rows &&
		    (state->with_cpu || raw_pmu_visible))
			selected |= common_field_mask(FIELD_SCOPE_CPU);
	}
	if (state->cpu_shortcut)
		selected |= common_field_mask(FIELD_SCOPE_CPU);
	if (state->with_cpu && !opts->summary_mode)
		selected |= common_field_mask(FIELD_SCOPE_CPU);
	if (state->energy_requested)
		selected |= group_field_bits(FIELD_GROUP_ENERGY);
	if (opts->ipc_requested || state->ipc_requested)
		selected |= group_field_bits(FIELD_GROUP_IPC);

	if (state->hide_all)
		hidden = all_fields;
	if (state->hide_cpu_rows)
		hidden |= scope_field_mask(FIELD_SCOPE_CPU);
	if (state->hide_package_rows) {
		hidden |= scope_field_mask(FIELD_SCOPE_PACKAGE);
		hidden |= group_field_bits(FIELD_GROUP_PACKAGE);
	}
	selected &= ~hidden;
	if (opts->summary_mode)
		selected &= scope_field_mask(FIELD_SCOPE_SYSTEM);

	if (!opts->summary_mode && !state->hide_cpu_rows &&
	    !state->hide_all) {
		if (state->show_all || state->with_cpu ||
		    state->cpu_row_requested || raw_pmu_visible)
			cpu_rows = 1;
	}
	if (!opts->summary_mode && !state->hide_package_rows &&
	    !state->hide_all &&
	    (state->show_all || state->package_row_requested))
		package_rows = 1;

	for (int i = 0; i < field_count; i++) {
		uint64_t bit = 1ULL << i;
		unsigned int group_mask;

		if (!(selected & bit))
			continue;
		group_mask = fields[i].group_mask;
		if (group_mask & FIELD_GROUP_FREQ)
			want_freq = 1;
		if (group_mask & FIELD_GROUP_FREQ_CONFIG)
			want_freq_config = 1;
		if (group_mask & FIELD_GROUP_IDLE)
			want_idle = 1;
		if (group_mask & FIELD_GROUP_IDLE_USAGE)
			want_idle_usage = 1;
		if (fields[i].enabled_ptr == &show_iowait)
			want_iowait = 1;
		if (group_mask & FIELD_GROUP_POWER)
			want_power = 1;
		if (group_mask & FIELD_GROUP_TEMP)
			want_temp = 1;
		if (group_mask & FIELD_GROUP_SYSSTAT)
			want_sysstat = 1;
		if (group_mask & FIELD_GROUP_MEMBW)
			want_membw = 1;
		if (group_mask & FIELD_GROUP_IPC)
			want_ipc = 1;
		if (group_mask & FIELD_GROUP_ENERGY)
			want_energy = 1;
		if (group_mask & FIELD_GROUP_CORE)
			want_core = 1;
		if (group_mask & FIELD_GROUP_NUMA)
			want_numa = 1;
		if (fields[i].scope == FIELD_SCOPE_PACKAGE ||
		    (group_mask & FIELD_GROUP_PACKAGE))
			want_package = 1;
	}

	clear_columns();
	ipc_selection_explicit = state->ipc_selection_explicit;
	set_section_summary_mode(opts->summary_mode);
	set_section_default_summary_output(1);

	enable_cpu(cpu_rows);
	enable_freq(want_freq);
	enable_freq_config(want_freq_config);
	enable_idle(want_idle);
	enable_idle_usage(want_idle_usage);
	enable_iowait(want_iowait);
	enable_power(want_power);
	enable_temp(want_temp);
	enable_pmu(raw_pmu_visible);
	enable_sysstat(want_sysstat);
	enable_membw(want_membw);
	enable_package(want_package);
	enable_core(want_core);
	enable_numa(want_numa);
	enable_ipc(want_ipc);
	enable_energy(want_energy);
	set_section_package_output(package_rows);

	for (int i = 0; i < field_count; i++) {
		const struct field_desc *field = &fields[i];
		uint64_t bit = 1ULL << i;

		if (!(selected & bit) ||
		    !field_series_is_idle_state(field->series) ||
		    field->series_index < 0 ||
		    field->series_index >= MAX_VISIBLE_IDLE_STATES)
			continue;
		if (field->scope == FIELD_SCOPE_SYSTEM)
			show_summary_idle_state[field->series_index] = 1;
		else if (field->scope == FIELD_SCOPE_CPU)
			show_idle_state[field->series_index] = 1;
	}
	for (int i = 0; i < field_count; i++)
		set_field_override_by_index(i, (selected & (1ULL << i)) != 0, 1);

	if (want_idle || want_idle_usage)
		enable_cpuidle(1);

	/*
	 * Report only structural emptiness here. Platform-discovery gates
	 * (temperature slots, uncore devfreq, idle states) are evaluated by the
	 * startup check after discovery, so a temp-only selection is not
	 * rejected just because sensors have not been scanned yet.
	 */
	if (opts->summary_mode)
		return ((selected & scope_field_mask(FIELD_SCOPE_SYSTEM)) != 0) ||
		       raw_pmu_visible;
	return raw_pmu_visible ||
	       ((selected & scope_field_mask(FIELD_SCOPE_SYSTEM)) != 0) ||
	       (cpu_rows && (selected & scope_field_mask(FIELD_SCOPE_CPU)) != 0) ||
	       (package_rows &&
		(selected & scope_field_mask(FIELD_SCOPE_PACKAGE)) != 0);
}

/*
 * Parse command line arguments.
 * Returns 0 to continue, >0 for a successful early exit, and <0 for a
 * command-line error.
 */
int parse_args(int argc, char *argv[], struct armstat_options *opts)
{
	struct cli_parse_state state;
	int has_structural_output;
	int result;

	memset(&state, 0, sizeof(state));
	state.operand_index = argc;
	state.explicit_perf_requested = opts->ipc_requested ||
		opts->pmu_events != NULL;
	state.pmu_requested = opts->pmu_events != NULL;
	state.ipc_requested = opts->ipc_requested;

	reset_cli_selection_state(opts);
	result = parse_cli_options(argc, argv, opts, &state);
	if (result != 0)
		return result;
	/* Preserve validation order: command syntax, output aliasing, conflicts. */
	if (parse_command_arguments(argc, argv, opts, &state) < 0)
		return -1;
	if (validate_command_output(opts) < 0)
		return -1;
	if (validate_mode_conflicts(opts, &state) < 0)
		return -1;
	has_structural_output = resolve_column_selection(opts, &state);
	if (!opts->probe_only && !opts->list_counters && !opts->dump_raw &&
	    !has_structural_output) {
		diag_error("runtime.no_output_columns",
			   "run 'armstat --list' for field scopes and 'armstat --probe' for platform capabilities.\n"
			   "  If you used -S with CPU-only fields, drop -S or add summary fields; check -s/-H selections.",
			   "selected columns cannot produce data in this mode/platform");
		return -1;
	}
	if (opts->bundle_dir && !opts->format_explicit)
		opts->format = FORMAT_NDJSON;
	return 0;  /* Continue execution */
}

static int selected_ipc_fields(void)
{
	struct field_desc *fields[64];
	int count;

	for (int scope = FIELD_SCOPE_SYSTEM; scope <= FIELD_SCOPE_CPU; scope++) {
		if (scope == FIELD_SCOPE_PACKAGE ||
		    (scope == FIELD_SCOPE_SYSTEM && !section_is_summary_mode() &&
		     !section_emit_default_summary()) ||
		    (scope == FIELD_SCOPE_CPU &&
		     (section_is_summary_mode() || !section_emit_cpu())))
			continue;
		get_enabled_fields(scope, fields, &count);
		for (int i = 0; i < count; i++) {
			if (fields[i]->group_mask & FIELD_GROUP_IPC)
				return 1;
		}
	}
	return 0;
}

static void find_pmu_baseline_events(const char *events,
				     int *has_cycles, int *has_instructions)
{
	const char *p = events;

	*has_cycles = 0;
	*has_instructions = 0;
	while (p && *p) {
		const char *start = p;
		const char *next = strchr(p, ',');
		const char *end = next ? next : p + strlen(p);

		while (start < end && (*start == ' ' || *start == '\t'))
			start++;
		while (end > start && (end[-1] == ' ' || end[-1] == '\t'))
			end--;
		if ((end - start) == 6 && strncmp(start, "cycles", 6) == 0)
			*has_cycles = 1;
		if ((end - start) == 12 &&
		    strncmp(start, "instructions", 12) == 0)
			*has_instructions = 1;
		p = next ? next + 1 : p + strlen(p);
	}
}

int apply_default_pmu_events(struct armstat_options *opts)
{
	int explicit_ipc = opts->ipc_requested || ipc_selection_explicit;
	int want_ipc;

	if (opts->no_perf || opts->dump_raw) {
		opts->pmu_auto = 0;
		opts->pmu_events = NULL;
		enable_pmu(0);
		close_pmu_events();
		set_ipc_field_availability(0);
		return 0;
	}

	/*
	 * A custom raw event list must not silently acquire additional events.
	 * IPC is still computable when the list already contains both baseline
	 * events; otherwise it stays hidden unless IPC was explicitly requested.
	 */
	if (opts->pmu_events && !explicit_ipc) {
		int has_cycles, has_instructions;

		find_pmu_baseline_events(opts->pmu_events, &has_cycles,
					 &has_instructions);
		if (!has_cycles || !has_instructions)
			set_ipc_field_availability(0);
	}
	want_ipc = selected_ipc_fields();
	/*
	 * A custom -p list keeps pmu_events set while pmu_auto stays 0; do not
	 * treat it as automatic IPC. Reapplying defaults to an already-automatic
	 * view keeps pmu_auto set.
	 */
	opts->pmu_auto = want_ipc && !explicit_ipc && !is_pmu_enabled() &&
			 (!opts->pmu_events || opts->pmu_auto);
	/*
	 * Probe discovery must not be narrowed by -s/-H display selection:
	 * an explicit IPC request still asks the probe to open its baseline
	 * events even when those columns are hidden.
	 */
	if (!opts->pmu_events &&
	    (is_pmu_enabled() || want_ipc ||
	     (opts->probe_only && explicit_ipc)))
		opts->pmu_events = "cycles,instructions";

	/*
	 * If IPC was explicitly selected, ensure its baseline pair is in the event
	 * list so IPC can actually be computed.  Merge them in front of any
	 * existing -p events without duplicating.
	 */
	if ((opts->ipc_requested ||
	     (ipc_selection_explicit && want_ipc) ||
	     (opts->probe_only && explicit_ipc)) &&
	    opts->pmu_events) {
		static char merged[512];
		int has_cycles, has_instructions;
		int written = 0;

		find_pmu_baseline_events(opts->pmu_events, &has_cycles,
					 &has_instructions);

		if (!has_cycles || !has_instructions) {
			if (!has_cycles && !has_instructions)
				written = snprintf(merged, sizeof(merged),
						   "cycles,instructions,%s", opts->pmu_events);
			else if (!has_cycles)
				written = snprintf(merged, sizeof(merged),
						   "cycles,%s", opts->pmu_events);
			else
				written = snprintf(merged, sizeof(merged),
						   "instructions,%s", opts->pmu_events);
			if (written < 0 || (size_t)written >= sizeof(merged)) {
				diag_error("cli.pmu_list_too_long",
					   "shorten -p/--pmu-events",
					   "combined PMU event list is too long");
				return -1;
			}
			opts->pmu_events = merged;
		}
	}

	if (opts->pmu_events && validate_pmu_event_list(opts->pmu_events) < 0)
		return -1;

	return 0;
}

static const char *pmu_init_failure_hint(int err)
{
	switch (err) {
	case EACCES:
	case EPERM:
		return "perf_event_paranoid may be too strict; run as root or grant CAP_PERFMON";
	case EMFILE:
	case ENFILE:
		return "file descriptor limit reached; reduce --cpu/events or raise ulimit -n";
	case ENODEV:
	case ENOENT:
		return "a selected CPU or event is not available";
	case EINVAL:
	case EOPNOTSUPP:
		return "the event or group is not supported by this PMU";
	case ENOSYS:
		return "perf_event_open() is not available on this kernel";
	default:
		return NULL;
	}
}

int initialize_selected_pmu(const struct armstat_options *opts,
			    int (*init_events)(const char *events))
{
	int result;
	int saved_errno = 0;

	if (opts->no_perf || opts->dump_raw) {
		close_pmu_events();
		set_ipc_field_availability(0);
		return 0;
	}

	set_pmu_diagnostics(!opts->pmu_auto || opts->debug);
	if (!opts->pmu_events || (!is_pmu_enabled() && !selected_ipc_fields()))
		return 0;
	if (opts->debug)
		diag_debug("Initializing PMU: %s", opts->pmu_events);
	errno = 0;
	result = init_events(opts->pmu_events);
	if (result < 0) {
		saved_errno = errno;
		if (opts->pmu_auto) {
			/* Do not retry an unavailable automatic source during hotplug. */
			close_pmu_events();
			set_ipc_field_availability(0);
			if (opts->debug)
				diag_debug("Automatic IPC unavailable; skipping IPC columns%s%s",
					   saved_errno ? ": " : "",
					   saved_errno ? strerror(saved_errno) : "");
		} else {
			const char *hint = pmu_init_failure_hint(saved_errno);

			if (hint)
				diag_warning("pmu.init_failed",
					     "PMU init failed; PMU columns will be shown as unavailable\n  Events: %s\n  Note: %s",
					     opts->pmu_events, hint);
			else if (saved_errno)
				diag_warning("pmu.init_failed",
					     "PMU init failed; PMU columns will be shown as unavailable\n  Events: %s\n  Note: %s",
					     opts->pmu_events,
					     strerror(saved_errno));
			else
				diag_warning("pmu.init_failed",
					     "PMU init failed; PMU columns will be shown as unavailable\n  Events: %s\n  Note: check perf permissions, kernel support, or event availability",
					     opts->pmu_events);
		}
	} else if (opts->debug) {
		diag_debug("PMU initialized successfully");
	}
	return result;
}
