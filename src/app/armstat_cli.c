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
#include <unistd.h>
#include <errno.h>
#include <getopt.h>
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
};

static struct option long_options[] = {
	{"interval", required_argument, 0, 'i'},
	{"Dump", no_argument, 0, 'D'},
	{"num_iterations", required_argument, 0, 'n'},
	{"header_iterations", required_argument, 0, 'N'},
	{"cpu", required_argument, 0, 'c'},
	{"busy-source", required_argument, 0, 'B'},
	{"out", required_argument, 0, 'o'},
	{"quiet", no_argument, 0, 'q'},
	{"quiet-all", no_argument, 0, OPT_QUIET_ALL},
	{"show", required_argument, 0, 's'},
	{"hide", required_argument, 0, 'H'},
	{"debug", no_argument, 0, 'd'},
	{"version", no_argument, 0, 'v'},
	{"help", no_argument, 0, 'h'},
	{"format", required_argument, 0, 'f'},
	{"pmu-events", required_argument, 0, 'p'},
	{"list", no_argument, 0, 'l'},
	{"Summary", no_argument, 0, 'S'},
	{"Joules", no_argument, 0, 'J'},
	{"ipc", no_argument, 0, 'I'},
	{"with-cpu", no_argument, 0, 'a'},
	{"no-perf", no_argument, 0, 'P'},
	{"probe", no_argument, 0, OPT_PROBE},
	{"diagnostics", required_argument, 0, OPT_DIAGNOSTICS},
	{"require-complete", no_argument, 0, OPT_REQUIRE_COMPLETE},
	{"bundle", required_argument, 0, OPT_BUNDLE},
	{0, 0, 0, 0}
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
	int enables_cpu_rows;          /* explicit show restores hidden CPU rows */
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
	 "Explicit raw PMU counters; opt-in and not enabled by -a/--with-cpu or -s all; implies CPU rows.",
	 FIELD_GROUP_NONE, enable_pmu, COLUMN_GROUP_ROW_NONE, 1,
	 COLUMN_ALL_DISABLE_ONLY},
	{"sysstat", {"sysstat", "irq"},
	 "Context-switch, interrupt, and per-CPU IRQ counts; implies CPU rows; -s irq is this group alias, use cpu_irq for the CPU field alone.",
	 FIELD_GROUP_SYSSTAT, enable_sysstat, COLUMN_GROUP_ROW_NONE, 1,
	 COLUMN_ALL_APPLY},
	{"membw", {"membw", "mem"},
	 "Memory bandwidth from the unique mem_bytes_read source; opt-in.",
	 FIELD_GROUP_MEMBW, enable_membw, COLUMN_GROUP_ROW_NONE, 0,
	 COLUMN_ALL_DISABLE_ONLY},
	{"ipc", {"ipc"},
	 "Instructions per cycle from PMU cycles and instructions; implies CPU rows.",
	 FIELD_GROUP_IPC, enable_ipc, COLUMN_GROUP_ROW_NONE, 1,
	 COLUMN_ALL_APPLY},
	{"energy", {"energy", "joules"},
	 "Estimated interval energy from sampled power.",
	 FIELD_GROUP_ENERGY, enable_energy, COLUMN_GROUP_ROW_NONE, 0,
	 COLUMN_ALL_APPLY},
	{NULL, {"all"},
	 "Full base view: expanded CPU/package data with configuration, LPI usage, and energy; PMU and memory bandwidth remain opt-in.",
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
/* Set by -H all; cleared by -a or an explicit -s selection. */
static int hide_all_override;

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
	fprintf(out, "Default: SUM common columns only (-S same). -a/--with-cpu: SUM common + CPU common.\n");
	fprintf(out, "Common SUM: Freq, UncoreFreq, Busy%%, IPC, Power, Temp0-3, LPI-0..7.\n");
	fprintf(out, "Common CPU: Pkg, Core, Node, Freq, Min, Max, Governor, Boost, Busy%%, IPC, LPI-0..7.\n");
	fprintf(out, "Uncommon fields require -s: Idle%%, IOWait%%, TotlBusy%%/AnyBusyMin%%/AnyBusyMax%%, Energy (-J also),\n");
	fprintf(out, "MemBW, CtxSw/IRQs/SoftIRQs, LPI usage, CPU Idle%%/IOWait%%/IRQ; -s all selects all base fields and package rows, while\n");
	fprintf(out, "MemBW and raw PMU remain opt-in.\n");
	fprintf(out, "Groups that select CPU rows (cpu, core, numa, freq, freq-config, idle, idle-usage, pmu, sysstat, ipc)\n");
	fprintf(out, "add CPU rows; -S suppresses CPU/package rows and keeps summary-only fields.\n");
	fprintf(out, "-s sysstat/irq adds summary sysstat + CPU IRQ rows; -s cpu_irq selects the CPU IRQ field alone.\n");
	fprintf(out, "-J adds Energy to common views; -p/-I append raw PMU and include CPU common rows.\n");
	fprintf(out, "-p cycles,instructions also enables IPC; the requested raw PMU columns remain shown.\n");
	fprintf(out, "Package rows require -s pkg/package, a stable package field ID, or -s all.\n");
	fprintf(out, "Narrow terminal: -S -s freq (or -S -s freq,idle) or -s/-H to choose fewer columns.\n");
	fprintf(out, "Migration: the former --all long option is now --with-cpu; -s all remains the full base view.\n");
	fprintf(out, "Text headers repeat to fit the terminal height by default.\n");
	fprintf(out, "\nOptions:\n");
	fprintf(out, "  -i, --interval <sec>   Measurement interval (default: 1.0)\n");
	fprintf(out, "  -n, --num_iterations <count> Samples to print (default: 0 = unlimited)\n");
	fprintf(out, "  -N, --header_iterations <count> Override automatic headers: every N samples (0 = startup/layout changes only)\n");
	fprintf(out, "  -c, --cpu <list>       Real CPU IDs to monitor (e.g. 0,1,4-7)\n");
	fprintf(out, "  -B, --busy-source <src> Busy/Idle source hint: auto, procstat, schedstat, task-clock\n");
	fprintf(out, "  -o, --out <file>       Write statistics/metadata to file ('-' writes stdout)\n");
	fprintf(out, "  -q, --quiet            Suppress the startup banner\n");
	fprintf(out, "      --quiet-all        Also suppress text headers, timestamps, and markers\n");
	fprintf(out, "  -D, --Dump             Dump one raw proc/sysfs snapshot in text and exit\n");
	fprintf(out, "  -S, --Summary          Summary mode (SUM only)\n");
	fprintf(out, "  -a, --with-cpu         Add CPU common columns and rows (use -s all for uncommon fields and package rows)\n");
	fprintf(out, "  -f, --format <fmt>     Output format: text, json, ndjson, csv (--probe/--list: text or json)\n");
	fprintf(out, "  -s, --show <items>     Show only selected groups or exact field names\n");
	fprintf(out, "  -H, --hide <items>     Hide selected groups or exact field names\n");
	fprintf(out, "  -p, --pmu-events <evts> Show raw PMU counters (cycles+instructions also enable IPC)\n");
	fprintf(out, "  -I, --ipc              Enable cycles,instructions PMU + IPC columns\n");
	fprintf(out, "  -J, --Joules           Show interval energy in Joules alongside power\n");
	fprintf(out, "  -l, --list             List groups, exact fields, and PMU events (text or JSON)\n");
	fprintf(out, "  -P, --no-perf          Disable perf-backed PMU collection\n");
	fprintf(out, "      --probe            Probe platform identity/capabilities (text or JSON)\n");
	fprintf(out, "      --diagnostics <fmt>  Stderr diagnostics: text (default) or json (JSON Lines)\n");
	fprintf(out, "      --require-complete  Bounded interval capture exits nonzero if -n N is not reached\n");
	fprintf(out, "      --bundle <dir>      Write capture, probe, fields, version, and manifest to a new directory\n");
	fprintf(out, "  -d, --debug            Enable debug output\n");
	fprintf(out, "  -v, --version          Show version\n");
	fprintf(out, "  -h, --help             Show help\n");
	fprintf(out, "\nCommand mode measures one interval across the command's execution.\n");
	fprintf(out, "Statistics go to stderr unless -o is used; the command retains its stdout.\n");
	fprintf(out, "With -f json/ndjson/csv, use -o FILE so child stderr cannot mix with statistics.\n");
	fprintf(out, "Use an explicit -- separator; -i, -n, -D, --probe, and -l cannot be combined with a command.\n");
	fprintf(out, "--Dump cannot be combined with -i, -n, --probe, -l, non-text formats, or explicit IPC/PMU requests.\n");
	fprintf(out, "--probe cannot be combined with -i, -n, -N, -J, -l, or non-text/json formats; -s/-H do not restrict discovery.\n");
	fprintf(out, "--list is static metadata: it accepts text or JSON, -o, and ignores measurement/view options.\n");
	fprintf(out, "--bundle writes interval evidence only (default NDJSON); it conflicts with -o, --probe, --list, -D, and commands.\n");
	fprintf(out, "--require-complete requires interval mode (or --bundle) with bounded -n N (N > 0).\n");
	fprintf(out, "--diagnostics=json writes JSON Lines to stderr and ends with a result event.\n");
	fprintf(out, "\nColumn groups:\n");
	print_column_group_lines(out);
	fprintf(out, "\nGroups are case-insensitive and take precedence over stable IDs and aliases.\n");
	fprintf(out, "Automation: -n defaults to unlimited; prefer -n N, -o FILE, and JSON/NDJSON for bounded captures.\n");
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
	printf("Groups that select CPU rows (cpu, core, numa, freq, freq-config, idle, idle-usage, pmu, sysstat, ipc) add CPU rows; -S suppresses CPU/package rows and keeps summary-only fields.\n");
	printf("-s all selects the full base view: all base fields and package rows; MemBW and raw PMU remain opt-in.\n");
	printf("\nExact fields (stable ID; scope; type; unit; text label; JSON key; groups):\n");
	for (int i = 0; i < field_count; i++) {
		format_list_groups(fields[i].group_mask, groups, sizeof(groups));
		printf("  %-24s [%-7s] type=%-7s unit=%-18s text=%-12s json=%-*s groups=%s\n",
		       fields[i].id ? fields[i].id : "",
		       field_scope_name(fields[i].scope),
		       field_type_name(fields[i].type),
		       fields[i].unit && fields[i].unit[0] ? fields[i].unit : "-",
		       fields[i].label ? fields[i].label : "",
		       json_width,
		       fields[i].json_label ? fields[i].json_label : "",
		       groups);
	}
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
	"Use -s/--show to select groups or fields and -H/--hide to exclude them; the first -s starts a new whitelist and repeated -s extends it. Groups that select CPU rows (cpu, core, numa, freq, freq-config, idle, idle-usage, pmu, sysstat, ipc) add CPU rows; -S suppresses CPU/package rows and keeps summary-only fields; -s all selects the full base view with package rows and leaves MemBW/raw PMU opt-in.",
	"Field availability lists special platform prerequisites; null means no special source requirement, but transient read failures can still yield null values.",
	"Selected fields can still be unavailable for an interval; unavailable values are null in JSON and empty cells in CSV.",
	"Raw PMU counters are selected with -p/--pmu-events or -I/--ipc. Counts are scaled interval deltas; summary counts require all selected CPUs; optional events depend on CPU PMU support.",
	"JSON paths are relative to one interval object. CSV PMU columns are pmu.<event> for summary-only output and summary.pmu.<event> or cpu.pmu.<event> for mixed output.",
	"included_in_all marks groups in the full base view (-s all); opt_in groups are not enabled by -a or -s all.",
	"common marks fields in the default common view: default/-S show common SUM fields, -a adds common CPU fields, and -s all includes uncommon base fields while MemBW and raw PMU remain opt-in.",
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

static void set_live_columns_enabled(void)
{
	set_all_columns_enabled(1);
	enable_freq_config(0);
	enable_idle_usage(0);
	set_section_package_output(0);
}

static void select_view_fields(int live_only)
{
	struct field_desc *fields = get_all_fields();
	int field_count = get_field_count();

	/* Keep broad views explicit so later -s additions remain a union. */
	for (int i = 0; i < field_count; i++) {
		/* Repeated -s unions must not undo an explicit -H. */
		if (field_is_hidden_by_override(i))
			continue;
		if ((fields[i].group_mask & FIELD_GROUP_IPC) && !is_ipc_enabled())
			continue;
		if ((fields[i].group_mask & FIELD_GROUP_MEMBW) && !is_membw_enabled())
			continue;
		if (live_only && (fields[i].group_mask &
		    (FIELD_GROUP_FREQ_CONFIG | FIELD_GROUP_IDLE_USAGE)))
			continue;
		set_field_override_by_index(i, 1, 1);
	}
}

static void apply_all_columns(int enable)
{
	set_all_columns_enabled(enable);
	if (enable) {
		if (cpu_row_hide_override_active())
			enable_cpu(0);
		if (package_row_hide_override_active())
			enable_package(0);
		select_view_fields(0);
	} else {
		clear_field_overrides();
	}
}

static int column_list_is_cpu_only(const char *arg)
{
	const char *start = arg;

	while (start && *start) {
		const char *end = strchr(start, ',');
		const char *trim_end = end ? end : start + strlen(start);

		while (*start == ' ' || *start == '\t')
			start++;
		while (trim_end > start &&
		       (trim_end[-1] == ' ' || trim_end[-1] == '\t'))
			trim_end--;
		if (trim_end - start != 3 || strncasecmp(start, "cpu", 3))
			return 0;
		start = end ? end + 1 : NULL;
	}
	return 1;
}

static int parse_positive_double_arg(const char *option, const char *arg,
				     double *value)
{
	const double min_interval = 0.000001;
	char *end = NULL;
	double parsed;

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

static int apply_show_option(const char *arg, int reset_selection)
{
	/* The first -s starts a whitelist; repeated -s options extend it. */
	if (!arg || !*arg) {
		diag_error("cli.show_empty",
			   "pass one or more groups or field IDs; run 'armstat --list'",
			   "--show requires at least one column group or field name");
		return -1;
	}
	if (reset_selection) {
		clear_columns();
		ipc_selection_explicit = 0;
		hide_all_override = 0;
	}
	if (parse_column_option(arg, 1) < 0)
		return -1;
	set_section_default_summary_output(1);
	return 0;
}

static int apply_hide_option(const char *arg)
{
	/* Hide blacklist: disable specified columns */
	if (!arg || !*arg) {
		diag_error("cli.hide_empty",
			   "pass one or more groups or field IDs; run 'armstat --list'",
			   "--hide requires at least one column group or field name");
		return -1;
	}
	if (parse_column_option(arg, 0) < 0)
		return -1;
	return 0;
}

static void apply_ipc_option(struct armstat_options *opts)
{
	/* IPC - enable PMU and show IPC.
	 * pmu_events is not set here; apply_default_pmu_events() merges
	 * cycles,instructions into whatever -p already provided. */
	opts->ipc_requested = 1;
	enable_pmu(1);
	enable_ipc(1);
}

static int apply_format_option(struct armstat_options *opts, const char *arg)
{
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
	if (strcmp(arg, "json") == 0) {
		opts->diagnostics_json = 1;
		diagnostics_set_format(DIAGNOSTICS_JSON);
	} else if (strcmp(arg, "text") == 0) {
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

void diagnostics_prescan_argv(int argc, char *argv[])
{
	for (int i = 1; i < argc; i++) {
		const char *value = NULL;

		if (strcmp(argv[i], "--") == 0)
			break;
		if (strncmp(argv[i], "--diagnostics=", 14) == 0) {
			value = argv[i] + 14;
		} else if (strcmp(argv[i], "--diagnostics") == 0 &&
			   i + 1 < argc) {
			value = argv[++i];
		}
		if (!value)
			continue;
		if (strcmp(value, "json") == 0)
			diagnostics_set_format(DIAGNOSTICS_JSON);
		else if (strcmp(value, "text") == 0)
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
	if (group->all_policy == COLUMN_ALL_SKIP)
		hide_all_override = enable ? 0 : 1;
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
	int interval_option_seen;
	int iterations_option_seen;
	int header_option_seen;
	int explicit_perf_requested;
	int energy_requested;
	int show_option_seen;
	int view_option_seen;
	int cpu_only_selection;
};

static void reset_cli_selection_state(const struct armstat_options *opts)
{
	ipc_selection_explicit = 0;
	hide_all_override = 0;
	set_cpu_inventory_filter(NULL);
	set_section_summary_mode(0);
	set_section_default_summary_output(1);
	set_text_quiet(opts->quiet_all);
	clear_row_hide_overrides();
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
	if (parse_non_negative_int_arg("--num_iterations", arg,
				       &opts->iterations) < 0)
		return -1;
	state->iterations_option_seen = 1;
	return 0;
}

static int handle_header_option(struct armstat_options *opts,
				struct cli_parse_state *state, const char *arg)
{
	if (parse_non_negative_int_arg("--header_iterations", arg,
				       &opts->header_interval) < 0)
		return -1;
	set_text_header_interval(opts->header_interval);
	state->header_option_seen = 1;
	return 0;
}

static void handle_live_view_option(struct cli_parse_state *state)
{
	state->cpu_only_selection = 0;
	state->view_option_seen = 1;
	ipc_selection_explicit = 0;
	hide_all_override = 0;
	clear_field_overrides();
	clear_row_hide_overrides();
	if (state->show_option_seen) {
		/*
		 * Explicit -s selections keep their existing -a extension
		 * semantics: add the live fields on top of the selection.
		 */
		set_live_columns_enabled();
		select_view_fields(1);
	} else {
		/* No explicit -s: common SUM + CPU columns are applied at end. */
		show_cpu = 1;
	}
	set_section_default_summary_output(1);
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
	if (!state->show_option_seen)
		state->cpu_only_selection = column_list_is_cpu_only(arg);
	else
		state->cpu_only_selection &= column_list_is_cpu_only(arg);
	if (apply_show_option(arg, !state->show_option_seen) < 0)
		return -1;
	/* Only the first whitelist clears independent metric requests. */
	if (!state->show_option_seen) {
		if (opts->pmu_events)
			enable_pmu(1);
		if (opts->ipc_requested) {
			enable_pmu(1);
			enable_ipc(1);
			set_group_field_overrides(FIELD_GROUP_IPC, 1, 1);
		}
		if (state->energy_requested) {
			enable_energy(1);
			set_group_field_overrides(FIELD_GROUP_ENERGY, 1, 1);
		}
	}
	state->show_option_seen = 1;
	state->view_option_seen = 1;
	state->explicit_perf_requested |= ipc_selection_explicit || is_pmu_enabled();
	return 0;
}

static void handle_joules_option(struct cli_parse_state *state)
{
	state->energy_requested = 1;
	reset_energy();
	enable_energy(1);
	if (state->view_option_seen)
		set_group_field_overrides(FIELD_GROUP_ENERGY, 1, 1);
}

static void handle_ipc_option(struct armstat_options *opts,
			      struct cli_parse_state *state)
{
	state->explicit_perf_requested = 1;
	apply_ipc_option(opts);
	set_group_field_overrides(FIELD_GROUP_IPC, 1, state->view_option_seen);
}

static int handle_pmu_option(struct armstat_options *opts,
			     struct cli_parse_state *state, char *arg)
{
	if (validate_pmu_event_list(arg) < 0)
		return -1;
	opts->pmu_events = arg;
	state->explicit_perf_requested = 1;
	enable_pmu(1);
	return 0;
}

/* Walk argv with getopt and dispatch each option; early-exits for -h/-v/-?. */
static int parse_cli_options(int argc, char *argv[],
			     struct armstat_options *opts,
			     struct cli_parse_state *state)
{
	int opt;

	for (;;) {
		int option_position = optind > 0 ? optind : 1;

		opt = getopt_long(argc, argv, "+i:n:N:c:B:o:qDSf:s:H:df:p:lJIPv?ah",
				  long_options, NULL);
		if (opt == -1) {
			state->command_separator = option_position < argc &&
				!strcmp(argv[option_position], "--");
			break;
		}
		switch (opt) {
		case 'i':
			if (handle_interval_option(opts, state, optarg) < 0)
				return -1;
			break;
		case 'n':
			if (handle_iterations_option(opts, state, optarg) < 0)
				return -1;
			break;
		case 'N':
			if (handle_header_option(opts, state, optarg) < 0)
				return -1;
			break;
		case 'q':
			opts->quiet = 1;
			break;
		case OPT_QUIET_ALL:
			opts->quiet = 1;
			opts->quiet_all = 1;
			set_text_quiet(1);
			break;
		case 'D':
			opts->dump_raw = 1;
			break;
		case 'S':
			opts->summary_mode = 1;
			set_section_summary_mode(1);
			break;
		case 'a':
			handle_live_view_option(state);
			break;
		case 'c':
			if (handle_cpu_option(opts, optarg) < 0)
				return -1;
			break;
		case 'B':
			if (apply_busy_source_option(opts, optarg) < 0)
				return -1;
			break;
		case 'o':
			opts->output_file = optarg;
			break;
		case 's':
			if (handle_show_option(opts, state, optarg) < 0)
				return -1;
			break;
		case 'H':
			if (apply_hide_option(optarg) < 0)
				return -1;
			break;
		case 'd':
			opts->debug = 1;
			break;
		case 'l':
			opts->list_counters = 1;
			break;
		case 'J':
			handle_joules_option(state);
			break;
		case 'I':
			handle_ipc_option(opts, state);
			break;
		case 'P':
			opts->no_perf = 1;
			break;
		case OPT_PROBE:
			opts->probe_only = 1;
			break;
		case OPT_DIAGNOSTICS:
			if (apply_diagnostics_option(opts, optarg) < 0)
				return -1;
			break;
		case OPT_REQUIRE_COMPLETE:
			opts->require_complete = 1;
			break;
		case OPT_BUNDLE:
			if (apply_bundle_option(opts, optarg) < 0)
				return -1;
			break;
		case 'f':
			if (apply_format_option(opts, optarg) < 0)
				return -1;
			break;
		case 'p':
			if (handle_pmu_option(opts, state, optarg) < 0)
				return -1;
			break;
		case 'v':
			print_version();
			return 1;  /* Exit without error */
		case 'h':
			diagnostics_set_mode(DIAGNOSTICS_MODE_HELP);
			print_help(stdout);
			return 1;  /* Exit without error */
		case '?':
			if (optind > 0 && strcmp(argv[optind - 1], "-?") == 0) {
				diagnostics_set_mode(DIAGNOSTICS_MODE_HELP);
				print_help(stdout);
				return 1;  /* Exit without error */
			}
			print_help(stderr);
			return -1;  /* Exit with error */
		default:
			print_help(stderr);
			return -1;  /* Exit with error */
		}
	}
	return 0;
}

static int parse_command_arguments(int argc, char *argv[],
				   struct armstat_options *opts,
				   const struct cli_parse_state *state)
{
	if (state->command_separator) {
		if (optind >= argc || !argv[optind][0]) {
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
		opts->command_argv = argv + optind;
	} else if (optind < argc) {
		diag_error("cli.unexpected_argument",
			   "Use -- before a command and its arguments",
			   "unexpected argument: %s", argv[optind]);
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

static int group_fields_all_hidden(unsigned int group_mask)
{
	struct field_desc *fields = get_all_fields();
	int field_count = get_field_count();
	int found = 0;

	for (int i = 0; i < field_count; i++) {
		if (!(fields[i].group_mask & group_mask))
			continue;
		found = 1;
		if (!field_is_hidden_by_override(i))
			return 0;
	}
	return found;
}

/*
 * -s cpu shortcut: select the common CPU columns while keeping explicit
 * -I/-J field overrides and all hide overrides.
 */
static void apply_cpu_only_selection(struct armstat_options *opts,
				     const struct cli_parse_state *state)
{
	int include_energy;

	if (!state->show_option_seen || !state->cpu_only_selection || !show_cpu)
		return;

	include_energy = state->energy_requested;
	if (!group_fields_all_hidden(FIELD_GROUP_FREQ))
		show_freq = 1;
	show_freq_config = !group_fields_all_hidden(FIELD_GROUP_FREQ_CONFIG);
	if (!group_fields_all_hidden(FIELD_GROUP_IDLE))
		show_idle = 1;
	show_idle_usage = 0;
	show_iowait = 0;
	show_power = 0;
	show_temp = 0;
	show_sysstat = 0;
	show_membw = 0;
	if (!group_fields_all_hidden(FIELD_GROUP_IPC))
		show_ipc = 1;
	show_package = !group_fields_all_hidden(FIELD_GROUP_PACKAGE);
	show_core = !group_fields_all_hidden(FIELD_GROUP_CORE);
	show_numa = !group_fields_all_hidden(FIELD_GROUP_NUMA);
	show_energy = include_energy &&
		!group_fields_all_hidden(FIELD_GROUP_ENERGY);
	set_section_package_output(0);

	select_common_fields(FIELD_SCOPE_MASK(FIELD_SCOPE_CPU), include_energy);
	set_section_default_summary_output(include_energy ||
					   opts->ipc_requested || opts->pmu_events);
}

/*
 * No explicit -s: apply the common default view after every option has been
 * parsed so -H/-J/-a/-p/-I order is respected.  -a and -p/-I may have enabled
 * CPU rows; common CPU columns then accompany them.
 */
static void apply_common_view(struct cli_parse_state *state,
			      struct armstat_options *opts)
{
	unsigned int scopes;
	int include_cpu;
	int include_energy;

	if (state->show_option_seen || hide_all_override)
		return;

	include_cpu = !opts->summary_mode && (show_cpu || show_pmu);
	include_energy = state->energy_requested;
	scopes = FIELD_SCOPE_MASK(FIELD_SCOPE_SYSTEM);
	if (include_cpu)
		scopes |= FIELD_SCOPE_MASK(FIELD_SCOPE_CPU);

	if (!group_fields_all_hidden(FIELD_GROUP_FREQ))
		show_freq = 1;
	show_freq_config = include_cpu &&
		!group_fields_all_hidden(FIELD_GROUP_FREQ_CONFIG);
	if (!group_fields_all_hidden(FIELD_GROUP_IDLE))
		show_idle = 1;
	show_idle_usage = 0;
	show_iowait = 0;
	if (!group_fields_all_hidden(FIELD_GROUP_POWER))
		show_power = 1;
	if (!group_fields_all_hidden(FIELD_GROUP_TEMP))
		show_temp = 1;
	show_sysstat = 0;
	show_membw = 0;
	show_energy = include_energy &&
		!group_fields_all_hidden(FIELD_GROUP_ENERGY);
	if (!group_fields_all_hidden(FIELD_GROUP_IPC))
		show_ipc = 1;
	show_package = !group_fields_all_hidden(FIELD_GROUP_PACKAGE);
	show_core = include_cpu && !group_fields_all_hidden(FIELD_GROUP_CORE);
	show_numa = include_cpu && !group_fields_all_hidden(FIELD_GROUP_NUMA);
	if (opts->summary_mode)
		show_cpu = 0;
	set_section_package_output(0);

	select_common_fields(scopes, include_energy);
}

/*
 * Parse command line arguments.
 * Returns 0 to continue, >0 for a successful early exit, and <0 for a
 * command-line error.
 */
int parse_args(int argc, char *argv[], struct armstat_options *opts)
{
	struct cli_parse_state state = {
		.explicit_perf_requested = opts->ipc_requested || opts->pmu_events,
		.cpu_only_selection = 1,
	};
	int result;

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
	apply_cpu_only_selection(opts, &state);
	apply_common_view(&state, opts);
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
	if (!opts->pmu_events && (is_pmu_enabled() || want_ipc))
		opts->pmu_events = "cycles,instructions";

	/*
	 * If IPC was explicitly selected, ensure its baseline pair is in the event
	 * list so IPC can actually be computed.  Merge them in front of any
	 * existing -p events without duplicating.
	 */
	if ((opts->ipc_requested || (ipc_selection_explicit && want_ipc)) &&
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
