/* SPDX-License-Identifier: GPL-2.0 */
/*
 * formatter_csv.c - CSV stream serialization
 */

#include <stdio.h>
#include <string.h>

#include "formatter_machine.h"
#include "formatter_section.h"
#include "pmu.h"
#include "diagnostics.h"

static int csv_header_printed;

struct csv_layout {
	struct field_desc *fields[3][MACHINE_FIELD_CAPACITY];
	int counts[3];
	int sections[3];
	int cpu_identity;
	int pmu_count;
	int mixed;
};

static struct csv_layout initial_csv_layout;
static struct csv_layout active_csv_layout;
static char active_csv_timestamp_iso[64];

static void get_csv_layout(struct csv_layout *layout)
{
	const enum field_scope scopes[] = {
		FIELD_SCOPE_SYSTEM, FIELD_SCOPE_PACKAGE, FIELD_SCOPE_CPU
	};

	memset(layout, 0, sizeof(*layout));
	layout->sections[0] = section_is_summary_mode() ||
		section_emit_default_summary();
	layout->sections[1] = !section_is_summary_mode() && section_emit_package();
	layout->sections[2] = !section_is_summary_mode() && section_emit_cpu();
	layout->cpu_identity = layout->sections[2] && section_emit_cpu_identity();
	layout->pmu_count = is_pmu_enabled() ? get_pmu_event_count() : 0;
	layout->mixed = section_emit_mixed_csv();
	for (int i = 0; i < 3; i++) {
		if (layout->sections[i])
			machine_get_serialized_fields(scopes[i], layout->fields[i],
						      &layout->counts[i]);
	}
}

static int csv_needs_quotes(const char *value)
{
	if (!value || !*value)
		return 0;

	for (const char *p = value; *p; p++) {
		if (*p == ',' || *p == '"' || *p == '\n' || *p == '\r')
			return 1;
	}
	return 0;
}

static void print_csv_cell(const char *value)
{
	const char *p = value ? value : "";

	if (!csv_needs_quotes(p)) {
		fputs(p, stdout);
		return;
	}

	putchar('"');
	for (; *p; p++) {
		if (*p == '"')
			putchar('"');
		putchar(*p);
	}
	putchar('"');
}

static void print_pmu_csv_headers(const char *prefix, const char *fallback)
{
	char header[128];

	for (int i = 0; i < get_pmu_event_count(); i++) {
		const char *name = get_pmu_event_name(i);

		putchar(',');
		if (prefix)
			snprintf(header, sizeof(header), "%s.pmu.%s", prefix,
				 name ? name : fallback);
		else
			snprintf(header, sizeof(header), "pmu.%s",
				 name ? name : fallback);
		print_csv_cell(header);
	}
}

static void print_pmu_csv_cpu_values(const struct interval_record *rec,
				     int row_idx)
{
	for (int i = 0; i < rec->pmu_event_count; i++) {
		if (!pmu_is_active() || !rec->cpu_rows[row_idx].pmu_valid)
			printf(",");
		else
			printf(",%llu", rec->cpu_rows[row_idx].pmu[i]);
	}
}

static void print_pmu_csv_summary_values(const struct interval_record *rec)
{
	for (int i = 0; i < rec->pmu_event_count; i++) {
		if (!pmu_is_active() || !rec->summary.pmu_valid)
			printf(",");
		else
			printf(",%llu", rec->summary.pmu[i]);
	}
}

static void print_csv_metadata_header(void)
{
	printf("schema_version,interval,duration_us,timestamp,timestamp_ns,timestamp_iso,");
}

static void print_csv_metadata_prefix(const struct interval_record *rec)
{
	const char *timestamp_iso = active_csv_timestamp_iso;

	printf("%d,%llu,%llu,%ld,%llu,", MACHINE_SCHEMA_VERSION, rec->interval,
	       rec->duration_us, (long)rec->timestamp,
	       machine_record_timestamp_ns(rec));
	print_csv_cell(timestamp_iso);
	putchar(',');
}

static void print_empty_csv_cells(int count)
{
	for (int i = 0; i < count; i++)
		putchar(',');
}

static void print_mixed_scope_csv_field_name(const char *scope_prefix,
					     const struct field_desc *field)
{
	char name[128];
	const char *base = field && field->json_label ?
		field->json_label : "field";

	snprintf(name, sizeof(name), "%s.%s", scope_prefix, base);
	print_csv_cell(name);
}

static void csv_print_fields(enum field_scope scope,
			     const struct interval_record *rec,
			     int row_idx, int first)
{
	const struct csv_layout *layout = &active_csv_layout;

	for (int i = 0; i < layout->counts[scope]; i++) {
		char value[64];

		format_field_value(layout->fields[scope][i], rec, row_idx, "",
				   value, sizeof(value));
		printf("%s", first ? "" : ",");
		print_csv_cell(value);
		first = 0;
	}
}

static void serialize_csv_mixed_header(const struct csv_layout *layout)
{
	print_csv_metadata_header();
	printf("Scope,CPU,Package");
	for (int i = 0; i < layout->counts[FIELD_SCOPE_SYSTEM]; i++) {
		putchar(',');
		print_mixed_scope_csv_field_name("summary",
						 layout->fields[FIELD_SCOPE_SYSTEM][i]);
	}
	for (int i = 0; i < layout->counts[FIELD_SCOPE_PACKAGE]; i++) {
		putchar(',');
		print_mixed_scope_csv_field_name("package",
						 layout->fields[FIELD_SCOPE_PACKAGE][i]);
	}
	for (int i = 0; i < layout->counts[FIELD_SCOPE_CPU]; i++) {
		putchar(',');
		print_mixed_scope_csv_field_name("cpu",
						 layout->fields[FIELD_SCOPE_CPU][i]);
	}
	if (layout->pmu_count) {
		if (layout->sections[FIELD_SCOPE_SYSTEM])
			print_pmu_csv_headers("summary", "pmu");
		if (layout->sections[FIELD_SCOPE_CPU])
			print_pmu_csv_headers("cpu", "pmu");
	}
	printf("\n");
}

static void serialize_csv_header(const struct csv_layout *layout)
{
	if (layout->mixed) {
		serialize_csv_mixed_header(layout);
		return;
	}

	print_csv_metadata_header();
	if (layout->sections[FIELD_SCOPE_SYSTEM]) {
		printf("Scope");
		for (int i = 0; i < layout->counts[FIELD_SCOPE_SYSTEM]; i++) {
			putchar(',');
			print_csv_cell(layout->fields[FIELD_SCOPE_SYSTEM][i]->json_label);
		}
	} else if (layout->sections[FIELD_SCOPE_PACKAGE]) {
		printf("Package");
		for (int i = 0; i < layout->counts[FIELD_SCOPE_PACKAGE]; i++) {
			putchar(',');
			print_csv_cell(layout->fields[FIELD_SCOPE_PACKAGE][i]->json_label);
		}
	} else if (layout->sections[FIELD_SCOPE_CPU] && layout->cpu_identity) {
		printf("CPU");
		for (int i = 0; i < layout->counts[FIELD_SCOPE_CPU]; i++) {
			putchar(',');
			print_csv_cell(layout->fields[FIELD_SCOPE_CPU][i]->json_label);
		}
	}

	/* PMU data is defined at summary and CPU scope, not package scope. */
	if (is_pmu_enabled() && !layout->sections[FIELD_SCOPE_PACKAGE])
		print_pmu_csv_headers(NULL, "event");
	printf("\n");
}

static void serialize_csv_cpu_row(const struct interval_record *rec,
				  int row_idx)
{
	print_csv_metadata_prefix(rec);
	if (active_csv_layout.cpu_identity)
		printf("%d", get_cpu_row_id(rec, row_idx));
	csv_print_fields(FIELD_SCOPE_CPU, rec, row_idx,
			 !active_csv_layout.cpu_identity);

	if (is_pmu_enabled())
		print_pmu_csv_cpu_values(rec, row_idx);
	printf("\n");
}

static void serialize_csv_package_row(const struct interval_record *rec,
				      int package_idx)
{
	print_csv_metadata_prefix(rec);
	printf("%d", rec->packages[package_idx].package_id);
	csv_print_fields(FIELD_SCOPE_PACKAGE, rec, package_idx, 0);
	printf("\n");
}

static void serialize_csv_summary_row(const struct interval_record *rec)
{
	print_csv_metadata_prefix(rec);
	printf("SUM");
	csv_print_fields(FIELD_SCOPE_SYSTEM, rec, 0, 0);
	if (is_pmu_enabled())
		print_pmu_csv_summary_values(rec);
	printf("\n");
}

static void serialize_csv_mixed_cpu_row(const struct interval_record *rec,
					int row_idx)
{
	const struct csv_layout *layout = &active_csv_layout;

	print_csv_metadata_prefix(rec);
	printf("CPU,%d,", get_cpu_row_id(rec, row_idx));
	print_empty_csv_cells(layout->counts[FIELD_SCOPE_SYSTEM]);
	print_empty_csv_cells(layout->counts[FIELD_SCOPE_PACKAGE]);
	csv_print_fields(FIELD_SCOPE_CPU, rec, row_idx, 0);
	if (is_pmu_enabled() && layout->sections[FIELD_SCOPE_SYSTEM])
		print_empty_csv_cells(rec->pmu_event_count);
	if (is_pmu_enabled())
		print_pmu_csv_cpu_values(rec, row_idx);
	printf("\n");
}

static void serialize_csv_mixed_package_row(const struct interval_record *rec,
					    int package_idx)
{
	const struct csv_layout *layout = &active_csv_layout;

	print_csv_metadata_prefix(rec);
	printf("PKG,,%d", rec->packages[package_idx].package_id);
	print_empty_csv_cells(layout->counts[FIELD_SCOPE_SYSTEM]);
	csv_print_fields(FIELD_SCOPE_PACKAGE, rec, package_idx, 0);
	print_empty_csv_cells(layout->counts[FIELD_SCOPE_CPU]);
	if (is_pmu_enabled() && layout->sections[FIELD_SCOPE_SYSTEM])
		print_empty_csv_cells(rec->pmu_event_count);
	if (is_pmu_enabled() && layout->sections[FIELD_SCOPE_CPU])
		print_empty_csv_cells(rec->pmu_event_count);
	printf("\n");
}

static void serialize_csv_mixed_summary_row(const struct interval_record *rec)
{
	const struct csv_layout *layout = &active_csv_layout;

	print_csv_metadata_prefix(rec);
	printf("SUM,,");
	csv_print_fields(FIELD_SCOPE_SYSTEM, rec, 0, 0);
	print_empty_csv_cells(layout->counts[FIELD_SCOPE_PACKAGE]);
	print_empty_csv_cells(layout->counts[FIELD_SCOPE_CPU]);
	if (is_pmu_enabled())
		print_pmu_csv_summary_values(rec);
	if (is_pmu_enabled() && layout->sections[FIELD_SCOPE_CPU])
		print_empty_csv_cells(rec->pmu_event_count);
	printf("\n");
}

static void serialize_csv_mixed_rows(const struct interval_record *rec)
{
	const struct csv_layout *layout = &active_csv_layout;

	if (layout->sections[FIELD_SCOPE_SYSTEM])
		serialize_csv_mixed_summary_row(rec);
	if (layout->sections[FIELD_SCOPE_PACKAGE]) {
		for (int i = 0; i < rec->package_count; i++)
			serialize_csv_mixed_package_row(rec, i);
	}
	if (layout->sections[FIELD_SCOPE_CPU]) {
		for (int i = 0; i < rec->cpu_row_count; i++)
			serialize_csv_mixed_cpu_row(rec, i);
	}
}

int serialize_csv(const struct interval_record *rec)
{
	struct csv_layout layout;

	get_csv_layout(&layout);
	if (csv_header_printed &&
	    memcmp(&layout, &initial_csv_layout, sizeof(layout))) {
		diag_error("output.csv_columns_changed", NULL,
			   "CSV columns changed during sampling; stopped before "
			   "writing a mismatched row.\n"
			   "  Restart capture for the new capabilities, or use JSON/NDJSON "
			   "for changing column sets.");
		return -1;
	}
	active_csv_layout = layout;
	machine_format_timestamp_iso(rec, active_csv_timestamp_iso,
				      sizeof(active_csv_timestamp_iso));
	if (!csv_header_printed) {
		initial_csv_layout = layout;
		serialize_csv_header(&layout);
		csv_header_printed = 1;
	}

	if (layout.mixed)
		serialize_csv_mixed_rows(rec);
	else if (layout.sections[FIELD_SCOPE_SYSTEM])
		serialize_csv_summary_row(rec);
	else if (layout.sections[FIELD_SCOPE_PACKAGE]) {
		for (int i = 0; i < rec->package_count; i++)
			serialize_csv_package_row(rec, i);
	} else if (layout.sections[FIELD_SCOPE_CPU]) {
		for (int i = 0; i < rec->cpu_row_count; i++)
			serialize_csv_cpu_row(rec, i);
	}

	fflush(stdout);
	return 0;
}

void reset_csv_state(void)
{
	csv_header_printed = 0;
}
